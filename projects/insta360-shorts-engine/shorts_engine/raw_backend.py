from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def discover_sdk(configured: str | None = None) -> dict:
    candidates = [os.getenv("INSTA360_SDK_PATH"), PROJECT_ROOT / "third_party" / "insta360-media-sdk", configured]
    root = next((Path(p).resolve() for p in candidates if p and Path(p).is_dir()), None)
    headers = list(root.rglob("*.h")) + list(root.rglob("*.hpp")) if root else []
    libraries = list(root.rglob("*.lib")) + list(root.rglob("*.dll")) if root else []
    models = list(root.rglob("*.ins")) if root else []
    found = bool(root and headers and libraries)
    version = "unknown"
    if root:
        version_files = list(root.rglob("*version*"))
        if version_files:
            version = version_files[0].stem
    return {"SDK_FOUND": found, "SDK_ROOT": str(root) if root else None, "SDK_VERSION": version,
            "HEADERS_FOUND": len(headers), "LIBRARIES_FOUND": len(libraries), "MODELS_FOUND": len(models),
            "GPU_REQUIREMENTS": "MediaSDK 3.x requires GPU", "CMAKE_READY": found and shutil.which("cmake") is not None}


class OfficialInsta360MediaBackend:
    def __init__(self, sdk_path: str | None = None, bridge: str | None = None):
        self.diagnostics = discover_sdk(sdk_path)
        self.bridge = Path(bridge or PROJECT_ROOT / "native" / "insta360_media_bridge" / "build" / "insta360_media_bridge.exe")

    def is_available(self) -> bool:
        return bool(self.diagnostics["SDK_FOUND"] and self.bridge.is_file())

    def sdk_version(self) -> str:
        return str(self.diagnostics["SDK_VERSION"])

    def capabilities(self) -> dict:
        return {"probe": self.is_available(), "flowstate": self.is_available(), "direction_lock": self.is_available(),
                "range_export": self.is_available(), "master_export": self.is_available()}

    def _call(self, *args: str) -> dict:
        if not self.is_available():
            raise RuntimeError("Official Insta360 Desktop Media SDK/bridge is unavailable")
        result = subprocess.run([str(self.bridge), *args], check=True, text=True, capture_output=True)
        return json.loads(result.stdout)

    def probe_clip(self, insv: str) -> dict:
        return self._call("probe", insv)

    inspect_stream_layout = probe_clip

    def export_range(self, insv: str, output: str, start: float, end: float, **options) -> dict:
        return self._call("export-range", insv, output, str(start), str(end), json.dumps(options))

    export_proxy = export_range
    export_master = export_range


def raw_range_cache_path(root: str | Path, clip_id: str, start: float, end: float, options: dict) -> Path:
    key = hashlib.sha256(json.dumps({"start": start, "end": end, "options": options}, sort_keys=True).encode()).hexdigest()[:16]
    return Path(root) / clip_id / key


def inspect_x5_container(path: str | Path) -> dict:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                            check=True, text=True, capture_output=True)
    data = json.loads(result.stdout)
    videos = [s for s in data["streams"] if s["codec_type"] == "video"]
    audio = [s for s in data["streams"] if s["codec_type"] == "audio"]
    other = [s for s in data["streams"] if s["codec_type"] not in {"video", "audio"}]
    return {"path": str(Path(path).resolve()), "video_track_count": len(videos), "audio_track_count": len(audio),
            "metadata_track_count": len(other), "single_insv_multitrack": len(videos) == 2,
            "video_tracks": [{k: s.get(k) for k in ("index", "codec_name", "width", "height", "avg_frame_rate", "pix_fmt", "bit_rate")} for s in videos],
            "audio_tracks": [{k: s.get(k) for k in ("index", "codec_name", "sample_rate", "channels", "bit_rate")} for s in audio],
            "format": data["format"]}


def validate_production_manifest(manifest: dict) -> None:
    raw_backend = manifest.get("raw_backend")
    validated_open = raw_backend == "open_source_x5_raw" and manifest.get("raw_backend_validated") is True
    validated_official = manifest.get("official_raw_backend") is True
    if not (validated_open or validated_official):
        raise ValueError("Production manifest does not prove a validated RAW backend")
    sources = manifest.get("source_files", [])
    if not sources or any(Path(source).suffix.lower() == ".lrv" for source in sources):
        raise ValueError("Production final source must be RAW INSV, never LRV")
