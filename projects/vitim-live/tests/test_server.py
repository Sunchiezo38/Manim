import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave

from vitim_live.core import Config
from vitim_live.server import create_server


class FakeSpeech:
    """Silence only verifies WAV transport, never represents a speech demo."""
    enabled = True

    def synthesize(self, text, destination):
        with wave.open(str(destination), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(8000)
            output.writeframes(b"\0\0" * 1600)
        return .2


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.server = create_server(port=0, config=Config(delay=1, max_lateness=.5),
                                    output_dir=Path(self.directory.name), speech=FakeSpeech())
        self.clock = [0.0]
        self.server.runtime.now = lambda: self.clock[0]
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.runtime.stop()
        self.server.server_close()
        self.thread.join(2)
        self.directory.cleanup()

    def request(self, path, body=None, *, token=True, headers=None):
        if token:
            path += ('&' if '?' in path else '?') + 'token=' + self.server.runtime.token
        request_headers = dict(headers or {})
        data = None
        if body is not None:
            request_headers.setdefault('Content-Type', 'application/json')
            data = json.dumps(body).encode()
        request = urllib.request.Request(self.base + path, data=data, headers=request_headers)
        try:
            response = urllib.request.urlopen(request, timeout=3)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            payload = response.read()
            if 'application/json' in response.headers.get('Content-Type', ''):
                payload = json.loads(payload)
            return response.status, payload

    def event(self, event_id='score-1', **changes):
        body = dict(id=event_id, at=self.clock[0], kind='score', team='home',
                    points=3, source='operator', confirmed=True)
        body.update(changes)
        return body

    def test_api_authorization_and_origin(self):
        self.assertEqual(self.request('/api/status', token=False)[0], 401)
        self.assertEqual(self.request('/api/status?token=%D1%8F', token=False)[0], 401)
        self.assertEqual(self.request('/api/event', self.event(), headers={
            'Origin': 'http://untrusted.example'})[0], 403)
        self.assertEqual(self.request('/api/status', headers={
            'Host': 'untrusted.example'})[0], 403)
        status, data = self.request('/api/status')
        self.assertEqual(status, 200)
        self.assertTrue(data['tts_enabled'])
        self.assertFalse(data['video_buffer_implemented'])

    def test_event_to_wav_once_and_single_consumer(self):
        body = self.event()
        code, data = self.request('/api/event', body)
        self.assertEqual((code, data['result']), (200, 'accepted'))
        self.server.runtime.jobs.join()
        first = '/api/next?consumer=' + 'a' * 32
        second = '/api/next?consumer=' + 'b' * 32
        self.assertIsNone(self.request(first)[1]['clip'])
        self.assertEqual(self.request(second)[0], 409)
        self.clock[0] = 1.0
        clip = self.request(first)[1]['clip']
        self.assertEqual(clip['event_id'], body['id'])
        self.assertEqual(clip['at'], 1.0)
        self.assertEqual(self.request(clip['url'])[0], 404)
        code, audio = self.request(clip['url'] + '?consumer=' + 'a' * 32)
        self.assertEqual(code, 200)
        with wave.open(io.BytesIO(audio), 'rb') as decoded:
            self.assertEqual(decoded.getnframes(), 1600)
        self.assertEqual(self.request(clip['url'] + '?consumer=' + 'a' * 32)[0], 404)
        self.assertIsNone(self.request(first)[1]['clip'])
        self.assertEqual(self.request('/api/event', body)[1]['result'], 'duplicate')

    def test_cancelled_and_expired_speech_never_leaves_next(self):
        body = self.event()
        self.request('/api/event', body)
        self.server.runtime.jobs.join()
        self.request('/api/cancel', {'event_id': body['id']})
        self.clock[0] = 1.1
        query = '/api/next?consumer=' + 'c' * 32
        self.assertIsNone(self.request(query)[1]['clip'])
        self.request('/api/event', self.event('expired'))
        self.server.runtime.jobs.join()
        self.clock[0] = 3.0
        self.assertIsNone(self.request(query)[1]['clip'])

    def test_validation_and_traversal(self):
        self.assertEqual(self.request('/api/event', self.event(at=2))[0], 400)
        self.assertEqual(self.request('/api/event', self.event(confirmed=False))[1][
            'result'], 'unconfirmed')
        self.assertEqual(self.request('/api/event', self.event('other', source='vision'))[1][
            'result'], 'unconfirmed')
        self.assertEqual(self.request('/api/event', {'garbage': 1})[0], 400)
        self.assertEqual(self.request('/audio/../../README.md')[0], 404)
        self.assertEqual(self.request('/api/event', {'padding': 'x' * 17000})[0], 413)

    def test_cancel_after_claim_and_expired_download(self):
        body = self.event()
        self.request('/api/event', body)
        self.server.runtime.jobs.join()
        self.clock[0] = 1
        query = '/api/next?consumer=' + 'd' * 32
        clip = self.request(query)[1]['clip']
        self.assertEqual(self.request('/api/cancel', {'event_id': body['id']})[1][
            'result'], 'cancelled')
        self.assertEqual(self.request(clip['url'] + '?consumer=' + 'd' * 32)[0], 404)
        self.request('/api/event', self.event('deadline'))
        self.server.runtime.jobs.join()
        self.clock[0] = 2
        clip = self.request(query)[1]['clip']
        self.clock[0] = 3
        self.assertEqual(self.request(clip['url'] + '?consumer=' + 'd' * 32)[0], 404)
        self.assertEqual(len(list(Path(self.directory.name).glob('*.wav'))), 0)


if __name__ == '__main__':
    unittest.main()
