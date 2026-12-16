"""Serial GPU handover, backend adapters and authenticated loopback proxy."""
from contextlib import contextmanager
import hmac
import http.client
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Backend:
    def __init__(self, kind, port, token='', own_job=None):
        self.kind, self.port, self.token = kind, int(port), token
        self.own_job = own_job
        self.touched = set()

    def open(self, method, path, body=None, timeout=300):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        headers = {'Content-Type': 'application/json'}
        if self.token:
            headers['Authorization'] = 'Bearer ' + self.token
        try:
            connection.request(method, path, None if body is None else json.dumps(body).encode(), headers)
            return connection, connection.getresponse()
        except BaseException:
            connection.close()
            raise

    def json(self, method, path, body=None, timeout=60):
        connection, response = self.open(method, path, body, timeout)
        try:
            raw = response.read(8 * 1024 * 1024)
            if response.status >= 400:
                raise RuntimeError(f'{self.kind}: HTTP {response.status}: {raw[:400].decode(errors="replace")}')
            return json.loads(raw)
        finally:
            connection.close()

    def models(self):
        if self.kind == 'Ollama':
            return [m['name'] for m in self.json('GET', '/api/tags')['models']]
        return [m['key'] for m in self.json('GET', '/api/v1/models')['models']]

    def loaded(self):
        if self.kind == 'Ollama':
            return [(m['name'], m['name']) for m in self.json('GET', '/api/ps')['models']]
        return [(m['key'], instance['id'])
                for m in self.json('GET', '/api/v1/models')['models']
                for instance in m['loaded_instances']]

    def prepare(self, path, payload):
        payload = dict(payload)
        model = payload.get('model')
        if not isinstance(model, str) or not model.strip():
            raise ValueError('В запросе нужно указать model.')
        if self.kind == 'Ollama':
            self.touched.add(model)
            if path.startswith('/api/'):
                payload['keep_alive'] = 0
            return payload
        if path.startswith('/api/'):
            raise ValueError('Для LM Studio используй /v1/chat/completions или /v1/embeddings.')
        # Track the key before loading: recover even if the load response is lost.
        self.touched.add(model)
        result = self.json('POST', '/api/v1/models/load', {'model': model}, timeout=300)
        payload['model'] = result['instance_id']
        self.touched.add(result['instance_id'])
        return payload

    def cleanup(self):
        if self.kind == 'Ollama' and self.own_job is not None:
            # A dedicated server belongs to this app, so stopping its entire job
            # releases the GPU even after a hung request. Restart is handled by owner.
            if not self.own_job.active():
                self.touched.clear()
                return
        loaded = self.loaded()
        for key, instance in loaded:
            if self.kind == 'Ollama' and self.own_job is not None:
                mine = True
            else:
                mine = key in self.touched or instance in self.touched
            if mine:
                if self.kind == 'Ollama':
                    self.json('POST', '/api/generate', {'model': key, 'keep_alive': 0, 'stream': False})
                else:
                    self.json('POST', '/api/v1/models/unload', {'instance_id': instance})
        deadline = time.monotonic() + 30
        while self.loaded():
            if time.monotonic() >= deadline:
                raise RuntimeError('Модель ещё в памяти. Выгрузи модели в сервере и нажми «Восстановить».')
            time.sleep(0.25)
        self.touched.clear()


class Switcher:
    def __init__(self, miner, backend, notify=lambda text: None, settle=1.0):
        self.miner, self.backend, self.notify = miner, backend, notify
        self.settle = settle
        self.lock = threading.Lock()
        self.enabled = False
        self.blocked = False
        self.closing = threading.Event()
        self.state = 'Остановлено'

    def status(self, text):
        self.state = text
        self.notify(text)

    def _resume(self):
        if self.closing.is_set() or not self.enabled or self.blocked:
            return
        try:
            self.miner.start()
            self.status('МАЙНИНГ — BAT запущен, прежние настройки')
        except Exception as error:
            self.blocked = True
            self.status('Ошибка запуска майнера: ' + str(error))
            raise

    def enable(self):
        with self.lock:
            if self.closing.is_set():
                raise RuntimeError('Программа закрывается.')
            self.backend.cleanup()
            self.blocked = False
            self.enabled = True
            self._resume()

    @contextmanager
    def request(self):
        with self.lock:
            if not self.enabled or self.blocked or self.closing.is_set():
                raise RuntimeError('Автоматика выключена или заблокирована. Проверь окно программы.')
            self.status('ОСТАНОВКА МАЙНЕРА')
            try:
                self.miner.stop()
                time.sleep(self.settle)
            except Exception as error:
                self.blocked = True
                self.status('Не удалось остановить майнер: ' + str(error))
                raise
            try:
                self.status('НЕЙРОСЕТЬ — майнер остановлен')
                yield
            finally:
                self.status('ВЫГРУЗКА МОДЕЛИ')
                try:
                    self.backend.cleanup()
                    time.sleep(self.settle)
                except Exception as error:
                    self.blocked = True
                    self.status('Майнинг на паузе: ' + str(error))
                self._resume()

    def disable(self):
        with self.lock:
            self.enabled = False
            self.miner.stop()
            self.status('Остановлено — майнер выключен')

    def close(self):
        self.closing.set()
        with self.lock:
            self.enabled = False
            self.miner.close()
            try:
                self.backend.cleanup()
            finally:
                if self.backend.own_job is not None:
                    self.backend.own_job.close()


class Proxy(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, switcher, port, token):
        self.switcher, self.token = switcher, token
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(('127.0.0.1', int(port)), Handler)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, *args):
        pass  # Never write prompts, Authorization headers or pool secrets to logs.

    def reply(self, status, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Connection', 'close')
        self.end_headers()
        self.close_connection = True
        self.wfile.write(body)

    def authorized(self):
        expected = 'Bearer ' + self.server.token
        if not hmac.compare_digest(self.headers.get('Authorization', '').encode(), expected.encode()):
            self.reply(401, {'error': 'Нужен API-ключ из окна GPU Switcher.'})
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        try:
            if self.path == '/health':
                s = self.server.switcher
                self.reply(200, {'state': s.state, 'enabled': s.enabled, 'blocked': s.blocked})
            elif self.path in ('/v1/models', '/api/tags'):
                models = self.server.switcher.backend.models()
                if self.path == '/v1/models':
                    result = {'object': 'list', 'data': [{'id': m, 'object': 'model',
                              'created': 0, 'owned_by': 'local'} for m in models]}
                else:
                    result = {'models': [{'name': m, 'model': m} for m in models]}
                self.reply(200, result)
            else:
                self.reply(404, {'error': 'Endpoint не поддерживается.'})
        except Exception as error:
            self.reply(502, {'error': str(error)})

    def do_POST(self):
        if not self.authorized():
            return
        allowed = ('/api/chat', '/api/generate', '/api/embed', '/v1/chat/completions', '/v1/embeddings')
        if self.path not in allowed:
            self.reply(404, {'error': 'Endpoint не поддерживается.'})
            return
        if not self.server.slots.acquire(blocking=False):
            self.reply(429, {'error': 'Очередь заполнена.'})
            return
        sent = False
        try:
            if self.headers.get('Transfer-Encoding'):
                raise ValueError('Используй Content-Length, chunked-запросы не поддерживаются.')
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError('Допустимый размер запроса: 1 байт — 8 МБ.')
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError('Запрос передан не полностью.')
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get('model'), str) or not payload['model'].strip():
                raise ValueError('Нужен JSON-объект с полем model.')
            switcher = self.server.switcher
            if switcher.backend.kind == 'LM Studio' and self.path.startswith('/api/'):
                raise ValueError('Для LM Studio используй /v1/chat/completions или /v1/embeddings.')
            with switcher.request():
                body = switcher.backend.prepare(self.path, payload)
                connection, response = switcher.backend.open('POST', self.path, body)
                try:
                    # A disconnected client must NOT restart mining while the model
                    # is still generating: drain upstream, then unload, then resume.
                    self.send_response(response.status)
                    self.send_header('Content-Type', response.getheader('Content-Type', 'application/json'))
                    self.send_header('Connection', 'close')
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.close_connection = True
                    sent = True
                    connected = True
                    while True:
                        chunk = response.read1(65536)
                        if not chunk:
                            break
                        if connected:
                            try:
                                self.wfile.write(chunk)
                                self.wfile.flush()
                            except (OSError, socket.timeout):
                                connected = False
                finally:
                    connection.close()
        except Exception as error:
            if not sent:
                try:
                    self.reply(400 if isinstance(error, (ValueError, json.JSONDecodeError)) else 503,
                               {'error': str(error)})
                except OSError:
                    pass
        finally:
            self.close_connection = True
            self.server.slots.release()
