import http.client
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import Backend, Proxy, Switcher


class FakeMiner:
    def __init__(self, events):
        self.events = events
        self.running = False
        self.fail_stop = False
        self.fail_start = False

    def start(self):
        if self.fail_start:
            raise RuntimeError('miner start failed')
        self.running = True
        self.events.append('mine')

    def stop(self):
        if self.fail_stop:
            raise RuntimeError('miner stop failed')
        self.running = False
        self.events.append('stop')

    def close(self):
        self.stop()


class FakeBackend:
    own_job = None

    def __init__(self, events):
        self.events = events
        self.fail = False

    def cleanup(self):
        self.events.append('unload')
        if self.fail:
            raise RuntimeError('unload failed')


class HandoverTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.miner = FakeMiner(self.events)
        self.backend = FakeBackend(self.events)
        self.s = Switcher(self.miner, self.backend, settle=0)
        self.s.enable()
        self.events.clear()

    def test_order_and_resume(self):
        with self.s.request():
            self.assertFalse(self.miner.running)
            self.events.append('inference')
        self.assertEqual(self.events, ['stop', 'inference', 'unload', 'mine'])

    def test_model_exception_resumes_after_cleanup(self):
        with self.assertRaisesRegex(RuntimeError, 'model failure'):
            with self.s.request():
                raise RuntimeError('model failure')
        self.assertTrue(self.miner.running)
        self.assertEqual(self.events, ['stop', 'unload', 'mine'])

    def test_failed_unload_blocks_mining_and_recovers(self):
        self.backend.fail = True
        with self.s.request():
            pass
        self.assertTrue(self.s.blocked)
        self.assertFalse(self.miner.running)
        with self.assertRaises(RuntimeError):
            with self.s.request():
                self.fail('must not infer while blocked')
        self.backend.fail = False
        self.s.enable()
        self.assertTrue(self.miner.running)

    def test_failed_miner_stop_never_starts_inference(self):
        self.miner.fail_stop = True
        with self.assertRaisesRegex(RuntimeError, 'miner stop failed'):
            with self.s.request():
                self.fail('must not infer')
        self.assertTrue(self.s.blocked)

    def test_failed_miner_restart_visible(self):
        with self.assertRaisesRegex(RuntimeError, 'miner start failed'):
            with self.s.request():
                self.miner.fail_start = True
        self.assertTrue(self.s.blocked)
        self.assertIn('Ошибка запуска майнера', self.s.state)

    def test_close_request_does_not_restart_miner(self):
        with self.s.request():
            self.s.closing.set()
        self.assertFalse(self.miner.running)
        self.assertNotIn('mine', self.events)

    def test_disabled_rejects_requests(self):
        self.s.disable()
        with self.assertRaises(RuntimeError):
            with self.s.request():
                self.fail('disabled')

    def test_parallel_requests_serialize(self):
        entered = threading.Event()
        release = threading.Event()
        second = threading.Event()
        errors = []
        def first():
            try:
                with self.s.request():
                    entered.set()
                    release.wait(3)
            except Exception as e:
                errors.append(e)
        def next_one():
            try:
                with self.s.request():
                    second.set()
            except Exception as e:
                errors.append(e)
        one, two = threading.Thread(target=first), threading.Thread(target=next_one)
        one.start()
        self.assertTrue(entered.wait(3))
        two.start()
        self.assertFalse(second.wait(0.05))
        release.set()
        one.join(3)
        two.join(3)
        self.assertTrue(second.is_set())
        self.assertFalse(errors)


class FakeAPI(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == '/api/tags':
            self.reply(200, {'models': [{'name': 'test-model'}]})
        elif self.path == '/api/ps':
            self.reply(200, {'models': [{'name': m} for m in self.server.loaded]})
        elif self.path == '/api/v1/models':
            self.reply(200, {'models': [{'key': 'test-model', 'loaded_instances':
                        [{'id': m} for m in self.server.loaded]}]})
        else:
            self.reply(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((self.path, body))
        if self.path == '/api/v1/models/load':
            self.server.loaded = ['instance-1']
            self.reply(200, {'instance_id': 'instance-1'})
        elif self.path == '/api/v1/models/unload' or (self.path == '/api/generate' and 'prompt' not in body):
            if self.server.fail_unload:
                self.reply(500, {'error': 'unload failed'})
                return
            self.server.events.append('unload-api')
            self.server.loaded = []
            self.reply(200, {})
        elif self.path in ('/v1/chat/completions', '/api/chat', '/api/generate'):
            if self.server.miner.running:
                self.server.events.append('COLLISION')
            self.server.events.append('infer')
            if self.server.kind == 'Ollama':
                self.server.loaded = ['test-model']
            if self.server.fail_infer:
                self.reply(500, {'error': 'inference failed'})
            elif body.get('stream'):
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(b'data: {"choices":[{"delta":{"content":"hello"}}]}\n\n')
                self.wfile.flush()
                self.server.streaming.set()
                self.server.release.wait(3)
                self.wfile.write(b'data: [DONE]\n\n')
                self.close_connection = True
            else:
                self.reply(200, {'choices': [{'message': {'content': 'hello'}}]})
        else:
            self.reply(404, {})


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.miner = FakeMiner(self.events)
        self.upstream = ThreadingHTTPServer(('127.0.0.1', 0), FakeAPI)
        self.upstream.daemon_threads = True
        self.upstream.loaded, self.upstream.calls = [], []
        self.upstream.events, self.upstream.miner = self.events, self.miner
        self.upstream.fail_infer = self.upstream.fail_unload = False
        self.upstream.kind = 'Ollama'
        self.upstream.streaming = threading.Event()
        self.upstream.release = threading.Event()
        self.upstream.release.set()
        self.up_thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.up_thread.start()
        self.backend = Backend('Ollama', self.upstream.server_port)
        self.switcher = Switcher(self.miner, self.backend, settle=0)
        self.switcher.enable()
        self.proxy = Proxy(self.switcher, 0, 'secret')
        self.proxy_thread = threading.Thread(target=self.proxy.serve_forever, daemon=True)
        self.proxy_thread.start()
        self.events.clear()

    def tearDown(self):
        self.upstream.release.set()
        self.proxy.shutdown()
        self.proxy.server_close()
        self.proxy_thread.join(2)
        self.upstream.shutdown()
        self.upstream.server_close()
        self.up_thread.join(2)

    def call(self, body=None, path='/v1/chat/completions', token='secret', method='POST'):
        connection = http.client.HTTPConnection('127.0.0.1', self.proxy.server_port, timeout=5)
        connection.request(method, path, json.dumps(body or {'model': 'test-model', 'messages': []}),
                           {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
        response = connection.getresponse()
        result = response.status, response.read()
        connection.close()
        return result

    def test_auth_no_effect_on_miner(self):
        self.assertEqual(self.call(token='bad')[0], 401)
        self.assertEqual(self.events, [])

    def test_openai_request_restores_mining(self):
        status, raw = self.call()
        self.assertEqual(status, 200)
        self.assertIn(b'hello', raw)
        self.assertEqual(self.events, ['stop', 'infer', 'unload-api', 'mine'])
        self.assertFalse(self.upstream.loaded)

    def test_ollama_forces_keep_alive_zero(self):
        self.call({'model': 'test-model', 'messages': [], 'keep_alive': -1}, path='/api/chat')
        self.assertEqual(self.upstream.calls[0][1]['keep_alive'], 0)
        self.assertTrue(self.miner.running)

    def test_upstream_error_cleans_up(self):
        self.upstream.fail_infer = True
        self.assertEqual(self.call()[0], 500)
        self.assertTrue(self.miner.running)
        self.assertFalse(self.upstream.loaded)

    def test_unload_failure_keeps_miner_stopped(self):
        self.upstream.fail_unload = True
        self.call()
        self.assertFalse(self.miner.running)
        self.assertTrue(self.switcher.blocked)
        self.assertEqual(self.call()[0], 503)

    def test_models_does_not_stop_miner(self):
        status, raw = self.call(method='GET', path='/v1/models')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['data'][0]['id'], 'test-model')
        self.assertEqual(self.events, [])

    def test_bad_model_or_unknown_endpoint_no_handover(self):
        self.assertEqual(self.call({'model': 123})[0], 400)
        self.assertEqual(self.call(path='/api/pull')[0], 404)
        self.assertEqual(self.events, [])

    def test_lm_studio_load_uses_instance_id_and_unloads(self):
        self.backend.kind = self.upstream.kind = 'LM Studio'
        status, raw = self.call()
        self.assertEqual(status, 200)
        calls = self.upstream.calls
        self.assertEqual(calls[0], ('/api/v1/models/load', {'model': 'test-model'}))
        self.assertEqual(calls[1][1]['model'], 'instance-1')
        self.assertEqual(calls[2], ('/api/v1/models/unload', {'instance_id': 'instance-1'}))
        self.assertEqual(self.events, ['stop', 'infer', 'unload-api', 'mine'])

    def test_client_disconnect_does_not_resume_mid_generation(self):
        self.upstream.release.clear()
        client = socket.create_connection(('127.0.0.1', self.proxy.server_port))
        data = json.dumps({'model': 'test-model', 'messages': [], 'stream': True}).encode()
        client.sendall(b'POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\n'
                       b'Authorization: Bearer secret\r\nContent-Length: ' + str(len(data)).encode() + b'\r\n\r\n' + data)
        self.assertTrue(self.upstream.streaming.wait(3))
        client.recv(4096)
        client.shutdown(socket.SHUT_RDWR)
        client.close()
        self.assertFalse(self.miner.running)
        self.assertNotIn('mine', self.events)
        self.upstream.release.set()
        deadline = time.monotonic() + 4
        while not self.miner.running and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.miner.running)
        self.assertNotIn('COLLISION', self.events)


@unittest.skipUnless(os.name == 'nt', 'Requires real Windows Job Objects')
class WindowsJobTests(unittest.TestCase):
    def test_real_descendant_tree_terminated_and_restarted(self):
        from winjob import Job
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / 'heartbeats.txt'
            code = ('import time\nfrom pathlib import Path\np=Path(' + repr(str(marker)) + ')\n'
                    'while True:\n with p.open("a") as f: f.write("x")\n time.sleep(.05)\n')
            script = Path(temp) / 'child.py'
            script.write_text(code)
            parent = 'import subprocess,time; subprocess.Popen(' + repr([sys.executable, str(script)]) + '); time.sleep(60)'
            job = Job()
            try:
                for _ in range(2):
                    before = marker.stat().st_size if marker.exists() else 0
                    job.start([sys.executable, '-c', parent])
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline:
                        if marker.exists() and marker.stat().st_size > before:
                            break
                        time.sleep(.05)
                    self.assertGreaterEqual(job.active(), 2)
                    job.stop()
                    self.assertEqual(job.active(), 0)
                    size = marker.stat().st_size
                    time.sleep(.2)
                    self.assertEqual(marker.stat().st_size, size)
            finally:
                job.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
