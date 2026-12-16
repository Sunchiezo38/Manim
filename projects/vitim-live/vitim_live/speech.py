"""Optional real speech backends. No generated tones or pretend speech fallback."""
from __future__ import annotations

from dataclasses import dataclass
import io
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import wave


class SpeechError(RuntimeError):
    """A bounded, user-safe synthesis failure; provider secrets are omitted."""


MAX_BYTES = 8 * 1024 * 1024


def wav_duration(data: bytes) -> float:
    if len(data) > MAX_BYTES:
        raise SpeechError("Speech WAV exceeds 8 MiB")
    try:
        with wave.open(io.BytesIO(data), "rb") as audio:
            rate = audio.getframerate()
            frames = audio.getnframes()
            if not rate or audio.getnchannels() not in (1, 2):
                raise SpeechError("Unsupported WAV format")
            if audio.getsampwidth() not in (1, 2, 3, 4):
                raise SpeechError("Unsupported PCM sample width")
            duration = frames / rate
            expected = frames * audio.getnchannels() * audio.getsampwidth()
            if len(audio.readframes(frames)) != expected:
                raise SpeechError("Truncated WAV payload")
    except (wave.Error, EOFError, ValueError) as exc:
        raise SpeechError("Provider did not return a valid PCM WAV") from exc
    if not math.isfinite(duration) or not 0 < duration <= 30:
        raise SpeechError("Speech duration must be between 0 and 30 seconds")
    return duration


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


@dataclass
class SpeechClient:
    backend: str = "none"
    base_url: str = ""
    model: str = ""
    voice: str = ""
    api_key: str = ""
    piper_bin: str = "piper"
    piper_model: str = ""
    timeout: float = 6.0

    def __post_init__(self):
        if self.backend not in {"none", "http", "piper"}:
            raise SpeechError("Unknown speech backend")
        if not math.isfinite(self.timeout) or not 0 < self.timeout <= 60:
            raise SpeechError("TTS_TIMEOUT must be between 0 and 60 seconds")
        if self.backend == "http":
            uri = urllib.parse.urlsplit(self.base_url)
            if uri.scheme not in {"http", "https"} or not uri.hostname:
                raise SpeechError("TTS_BASE_URL requires an HTTP(S) base URL")
            if uri.username or uri.password or uri.query or uri.fragment:
                raise SpeechError("Use TTS_API_KEY for authentication")
            if not self.model or not self.voice:
                raise SpeechError("Set both TTS_MODEL and TTS_VOICE")
        if self.backend == "piper" and not Path(self.piper_model).is_file():
            raise SpeechError("PIPER_MODEL must point to an existing ONNX model")

    @classmethod
    def from_env(cls) -> "SpeechClient":
        piper_model = os.environ.get("PIPER_MODEL", "")
        base_url = os.environ.get("TTS_BASE_URL", "")
        try:
            timeout = float(os.environ.get("TTS_TIMEOUT", "6"))
        except ValueError as exc:
            raise SpeechError("TTS_TIMEOUT must be numeric") from exc
        return cls(
            backend="piper" if piper_model else "http" if base_url else "none",
            base_url=base_url.rstrip("/"),
            model=os.environ.get("TTS_MODEL", ""),
            voice=os.environ.get("TTS_VOICE", ""),
            api_key=os.environ.get("TTS_API_KEY", ""),
            piper_bin=os.environ.get("PIPER_BIN", "piper"),
            piper_model=piper_model,
            timeout=timeout,
        )

    @property
    def enabled(self) -> bool:
        return self.backend != "none"

    def synthesize(self, text: str, destination: Path) -> float:
        if not self.enabled:
            raise SpeechError("Speech is disabled: configure Piper or an HTTP TTS server")
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            raise SpeechError("Speech text must contain 1–500 characters")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if self.backend == "piper":
            data = self._piper(text, destination.parent)
        else:
            data = self._http(text)
        duration = wav_duration(data)
        handle, temp_path = tempfile.mkstemp(dir=destination.parent, suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as output:
                output.write(data)
            os.replace(temp_path, destination)
        finally:
            Path(temp_path).unlink(missing_ok=True)
        return duration

    def _http(self, text: str) -> bytes:
        payload = json.dumps({"model": self.model, "voice": self.voice,
                              "input": text, "response_format": "wav"}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "audio/wav"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(self.base_url + "/audio/speech", data=payload,
                                         headers=headers, method="POST")
        try:
            with urllib.request.build_opener(_NoRedirect()).open(
                request, timeout=self.timeout
            ) as response:
                data = response.read(MAX_BYTES + 1)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SpeechError("TTS HTTP request failed; check the provider and settings") from exc
        if len(data) > MAX_BYTES:
            raise SpeechError("Speech WAV exceeds 8 MiB")
        return data

    def _piper(self, text: str, directory: Path) -> bytes:
        with tempfile.TemporaryDirectory(prefix="piper-", dir=directory) as temporary:
            output = Path(temporary) / "speech.wav"
            try:
                subprocess.run(
                    [self.piper_bin, "--model", self.piper_model,
                     "--output_file", str(output)],
                    input=text.encode("utf-8"), stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=self.timeout, check=True,
                    shell=False,
                )
                if output.stat().st_size > MAX_BYTES:
                    raise SpeechError("Speech WAV exceeds 8 MiB")
                return output.read_bytes()
            except (OSError, subprocess.SubprocessError) as exc:
                raise SpeechError("Piper failed; check executable, model and timeout") from exc
