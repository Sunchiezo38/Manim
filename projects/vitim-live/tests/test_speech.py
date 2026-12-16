import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import wave

from vitim_live.speech import SpeechClient, SpeechError, wav_duration


def wav_bytes(seconds=0.25):
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * int(8000 * seconds))
    return stream.getvalue()


class SpeechTests(unittest.TestCase):
    def test_duration_and_truncation(self):
        self.assertAlmostEqual(wav_duration(wav_bytes()), .25)
        with self.assertRaises(SpeechError):
            wav_duration(wav_bytes()[:-30])
        with self.assertRaises(SpeechError):
            wav_duration(b"not speech")

    def test_disabled_backend_never_creates_fake_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "test.wav"
            client = SpeechClient()
            self.assertFalse(client.enabled)
            with self.assertRaises(SpeechError):
                client.synthesize("Три очка!", output)
            self.assertFalse(output.exists())

    def test_real_http_wav_contract_and_no_partial_write(self):
        received = []
        response = [wav_bytes()]
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                received.append((self.path, json.loads(self.rfile.read(
                    int(self.headers['Content-Length'])))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(response[0])
            def log_message(self, *_args):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            client = SpeechClient(backend="http", model="test-model", voice="test-voice",
                                  base_url=f"http://127.0.0.1:{server.server_port}/v1")
            with tempfile.TemporaryDirectory() as directory:
                output = Path(directory) / "test.wav"
                self.assertEqual(client.synthesize("Три очка!", output), .25)
                self.assertEqual(output.read_bytes(), wav_bytes())
                self.assertEqual(received[0][0], "/v1/audio/speech")
                self.assertEqual(received[0][1]["response_format"], "wav")
                response[0] = b"provider failed"
                with self.assertRaises(SpeechError):
                    client.synthesize("Три очка!", output)
                self.assertEqual(output.read_bytes(), wav_bytes())
        finally:
            server.shutdown()
            server.server_close()
            worker.join(2)

    def test_credentials_in_url_rejected(self):
        with self.assertRaises(SpeechError):
            SpeechClient(backend="http", base_url="https://secret@example.test/v1",
                         model="x", voice="y")


if __name__ == "__main__":
    unittest.main()
