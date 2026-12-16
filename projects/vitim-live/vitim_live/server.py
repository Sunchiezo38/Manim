"""Loopback event API and OBS audio source; this does not buffer source video."""
from __future__ import annotations

import hmac
import json
import math
import queue
import re
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .core import Clip, Config, Engine, Event, commentary
from .speech import SpeechClient
from .web import OPERATOR_HTML, OVERLAY_HTML


class Runtime:
    def __init__(self, config: Config, output_dir: Path, speech=None):
        self.config, self.engine = config, Engine(config)
        self.speech = speech if speech is not None else SpeechClient.from_env()
        self.output_dir = output_dir.resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.token, self.started = secrets.token_urlsafe(32), time.monotonic()
        self.jobs = queue.Queue(maxsize=64)
        self.closed = threading.Event()
        self.lock = threading.RLock()
        self.files = OrderedDict()
        self.claims = {}
        self.consumer, self.lease_until = None, 0.0
        self.errors, self.last_error = 0, None
        self.worker = threading.Thread(target=self._work, name="speech", daemon=True)
        self.worker.start()

    def now(self):
        return time.monotonic() - self.started

    def stop(self):
        self.closed.set()
        self.worker.join(timeout=1)
        with self.lock:
            for name in list(self.files):
                self._delete_file(name)
            self.claims.clear()

    def submit(self, event):
        result = self.engine.submit(event, self.now())
        if result == "accepted":
            try:
                self.jobs.put_nowait(event)
            except queue.Full:
                self.engine.cancel(event.id)
                return "overloaded"
        return result

    def _error(self, message):
        # Never expose exception strings: upstream URLs can contain credentials.
        with self.lock:
            self.errors += 1
            self.last_error = message

    def _delete_file(self, name):
        entry = self.files.pop(name, None)
        self.claims.pop(name, None)
        if entry:
            try:
                entry[0].unlink(missing_ok=True)
            except OSError:
                self._error("Не удалось очистить временное аудио.")

    def cancel(self, event_id):
        with self.lock:
            cancelled = self.engine.cancel(event_id)
            for name, claim in list(self.claims.items()):
                if claim["event_id"] == event_id:
                    self._delete_file(name)
                    cancelled = True
            # Queued files also carry their event ID; delete before claim.
            for name, entry in list(self.files.items()):
                if entry[2] == event_id:
                    self._delete_file(name)
                    cancelled = True
            return cancelled

    def _prune(self):
        with self.lock:
            now = self.now()
            for name, (_path, deadline, _event_id) in list(self.files.items()):
                if now > deadline or len(self.files) > 128:
                    self._delete_file(name)

    def _work(self):
        while not self.closed.is_set():
            try:
                event = self.jobs.get(timeout=0.2)
            except queue.Empty:
                self._prune()
                continue
            path = self.output_dir / (uuid.uuid4().hex + ".wav")
            try:
                if not self.speech.enabled:
                    self._error("Синтез речи не настроен; звук не создан.")
                    self.engine.cancel(event.id)
                    continue
                if not self.engine.is_active(event.id):
                    continue
                if self.now() > event.at + self.config.delay + self.config.max_lateness:
                    self.engine.cancel(event.id)
                    continue
                text = commentary(event, self.config)
                duration = self.speech.synthesize(text, path)
                if self.closed.is_set():
                    self.engine.cancel(event.id)
                    continue
                if (not isinstance(duration, (float, int)) or isinstance(duration, bool)
                        or not math.isfinite(duration) or duration <= 0
                        or duration > self.config.max_clip or not path.is_file()):
                    self.engine.cancel(event.id)
                    self._error("Реплика не уложилась в допустимую длительность.")
                    continue
                clip = Clip(event.id, event.at+self.config.delay, duration,
                            text, "/audio/" + path.name)
                with self.lock:
                    if self.engine.schedule(clip, self.now()):
                        self.files[path.name] = (path, clip.at+self.config.max_lateness,
                                                 event.id)
                        path = None
            except Exception:
                self.engine.cancel(event.id)
                self._error("Ошибка синтеза речи; реплика пропущена.")
            finally:
                if path is not None:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        self._error("Не удалось очистить временное аудио.")
                self.jobs.task_done()
                self._prune()

    def status(self):
        with self.lock:
            self._prune()
            now = self.now()
            return {"source_time": now, "display_time": max(0, now-self.config.delay),
                    "config": asdict(self.config), "engine": self.engine.status(),
                    "tts_enabled": bool(self.speech.enabled), "tts_errors": self.errors,
                    "last_error": self.last_error, "synthesis_queue": self.jobs.qsize(),
                    "video_buffer_implemented": False}


class Handler(BaseHTTPRequestHandler):
    server_version = "VitimLive/0.1"

    @property
    def runtime(self):
        return self.server.runtime

    def log_message(self, fmt, *args):
        pass  # The request path contains a private run token.

    def _send(self, code, body, content_type="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def _host_ok(self, value):
        try:
            parsed = urlsplit("http://" + value)
            return (parsed.hostname in {"127.0.0.1", "localhost"}
                    and (parsed.port or 80) == self.server.server_port
                    and not parsed.username and not parsed.password
                    and not parsed.path and not parsed.query and not parsed.fragment)
        except ValueError:
            return False

    def _authorize(self):
        if not self._host_ok(self.headers.get("Host", "")):
            self._send(403, {"error": "Invalid Host"})
            return False
        query = parse_qs(urlsplit(self.path).query)
        candidate = self.headers.get("X-Token", query.get("token", [""])[0])
        if not hmac.compare_digest(candidate.encode("utf-8"), self.runtime.token.encode("ascii")):
            self._send(401, {"error": "Run token required"})
            return False
        return True

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in {"/", "/overlay"}:
            if not self._host_ok(self.headers.get("Host", "")):
                self._send(403, {"error": "Invalid Host"})
                return
            self._send(200, OVERLAY_HTML if path == "/overlay" else OPERATOR_HTML,
                       "text/html; charset=utf-8")
            return
        if not self._authorize():
            return
        if path == "/api/status":
            self._send(200, self.runtime.status())
        elif path == "/api/next":
            query = parse_qs(urlsplit(self.path).query)
            consumer = query.get("consumer", [""])[0]
            if not re.fullmatch(r"[a-f0-9]{32}", consumer):
                self._send(400, {"error": "consumer must be 32 hex characters"})
                return
            with self.runtime.lock:
                now = self.runtime.now()
                self.runtime._prune()
                if self.runtime.consumer != consumer and now < self.runtime.lease_until:
                    self._send(409, {"error": "Another overlay owns the audio source"})
                    return
                self.runtime.consumer = consumer
                self.runtime.lease_until = now+max(5, self.runtime.config.max_clip+3)
                clip = self.runtime.engine.pop_due(now)
                if clip:
                    name = clip.url.rsplit("/", 1)[-1]
                    self.runtime.claims[name] = {
                        "event_id": clip.event_id, "consumer": consumer,
                        "deadline": clip.at+self.runtime.config.max_lateness,
                    }
                self._send(200, {"clip": asdict(clip) if clip else None, "now": now,
                                 "deadline": (clip.at+self.runtime.config.max_lateness)
                                 if clip else None})
        elif path.startswith("/audio/"):
            name = path[len("/audio/"):]
            if not re.fullmatch(r"[a-f0-9]{32}\.wav", name):
                self._send(404, {"error": "Unknown audio"})
                return
            with self.runtime.lock:
                self.runtime._prune()
                entry = self.runtime.files.get(name)
                claim = self.runtime.claims.get(name)
                consumer = parse_qs(urlsplit(self.path).query).get("consumer", [""])[0]
                if (not claim or claim["consumer"] != consumer
                        or self.runtime.consumer != consumer
                        or self.runtime.now() > claim["deadline"]):
                    self._send(404, {"error": "Audio claim is missing, cancelled or expired"})
                    return
                try:
                    data = entry[0].read_bytes() if entry else None
                except OSError:
                    data = None
                # The audio dispatch is the cancellation boundary. The browser
                # checks its deadline again after download, before playback.
                self.runtime._delete_file(name)
            if data is None:
                self._send(404, {"error": "Unknown or expired audio"})
            else:
                self._send(200, data, "audio/wav")
        else:
            self._send(404, {"error": "Not found"})

    def do_POST(self):
        if not self._authorize():
            return
        origin = self.headers.get("Origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.scheme != "http" or not self._host_ok(parsed.netloc):
                self._send(403, {"error": "Same-origin request required"})
                return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self._send(415, {"error": "application/json required"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16384:
                self._send(413, {"error": "JSON body must be 1..16384 bytes"})
                return
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("JSON object required")
            path = urlsplit(self.path).path
            if path == "/api/event":
                event = Event.from_dict(body)
                result = self.runtime.submit(event)
                self._send(200 if result != "overloaded" else 429,
                           {"result": result, "event_id": event.id,
                            "text": commentary(event, self.runtime.config) if result == "accepted" else None,
                            "tts_enabled": bool(self.runtime.speech.enabled)})
            elif path == "/api/cancel":
                event_id = body.get("event_id")
                if not isinstance(event_id, str) or not 0 < len(event_id) <= 120:
                    raise ValueError("event_id required")
                result = self.runtime.cancel(event_id)
                self._send(200, {"result": "cancelled" if result else
                           "already_dispatched_or_unknown", "event_id": event_id})
            else:
                self._send(404, {"error": "Not found"})
        except (ValueError, TypeError, KeyError) as exc:
            self._send(400, {"error": str(exc)[:300]})


def create_server(host="127.0.0.1", port=8765, config=None, output_dir=None, speech=None):
    """Construct a server without starting its HTTP loop (also useful for tests)."""
    if host not in {"127.0.0.1", "localhost"}:
        raise ValueError("Only loopback binding is supported")
    config = config or Config()
    directory = Path(output_dir) if output_dir is not None else Path(".vitim-audio")
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    try:
        server.runtime = Runtime(config, directory, speech)
    except Exception:
        server.server_close()
        raise
    return server


def serve(host="127.0.0.1", port=8765, config=None, output_dir=None):
    server = create_server(host, port, config, output_dir)
    base = f"http://127.0.0.1:{server.server_port}"
    print(f"Оператор: {base}/?token={server.runtime.token}", flush=True)
    print(f"OBS Browser Source: {base}/overlay?token={server.runtime.token}", flush=True)
    print("Это событийное ядро. Задержка исходного видео здесь НЕ реализована.", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.runtime.stop()
        server.server_close()
