"""GPU Switcher: Windows desktop controller, Python 3.11+, standard library only."""
import csv
import io
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import socket
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

from core import Backend, Proxy, Switcher
from winjob import Job, Miner

DATA = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'GPU_Switcher'
CONFIG = DATA / 'config.json'


def gpus():
    binary = shutil.which('nvidia-smi')
    if not binary:
        fallback = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'NVIDIA Corporation/NVSMI/nvidia-smi.exe'
        binary = str(fallback) if fallback.is_file() else 'nvidia-smi'
    result = subprocess.run([binary, '--query-gpu=uuid,name', '--format=csv,noheader'],
                            capture_output=True, text=True, timeout=15,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise RuntimeError('nvidia-smi не отвечает. Проверь драйвер NVIDIA.')
    return [(r[0].strip(), r[1].strip()) for r in csv.reader(io.StringIO(result.stdout)) if len(r) == 2]


def start_ollama(gpu_uuid):
    if not gpu_uuid.startswith('GPU-'):
        raise ValueError('Выбери видеокарту NVIDIA из списка.')
    binary = shutil.which('ollama')
    if not binary:
        fallback = Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/Ollama/ollama.exe'
        if fallback.is_file():
            binary = str(fallback)
    if not binary:
        raise RuntimeError('Ollama не найдена. Установи Ollama и скачай модель.')
    # Never attach to somebody else's server on the dedicated port.
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 11436))
    env = dict(os.environ)
    env.update(CUDA_VISIBLE_DEVICES=gpu_uuid, OLLAMA_HOST='127.0.0.1:11436',
               OLLAMA_KEEP_ALIVE='0', OLLAMA_MAX_LOADED_MODELS='1', OLLAMA_NUM_PARALLEL='1',
               OLLAMA_CONTEXT_LENGTH='4096')
    job = Job()
    backend = Backend('Ollama', 11436, own_job=job)
    try:
        job.start([binary, 'serve'], env=env)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if not job.active():
                raise RuntimeError('Сервер Ollama завершился. Посмотри сообщение в его окне.')
            try:
                backend.json('GET', '/api/tags', timeout=1)
                return backend
            except (OSError, RuntimeError):
                time.sleep(0.3)
        raise RuntimeError('Ollama не запустилась за 45 секунд.')
    except BaseException:
        job.close()
        raise


class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.switcher = self.server = None
        self.history = []
        self.working = False
        self.busy = False
        self.gpu_rows = []
        self.controls = []
        self.cfg = {}
        try:
            self.cfg = json.loads(CONFIG.read_text(encoding='utf-8'))
            if not isinstance(self.cfg, dict):
                self.cfg = {}
        except (OSError, ValueError):
            pass
        self.api_key = self.cfg.get('api_key') or secrets.token_urlsafe(24)
        if not isinstance(self.api_key, str):
            self.api_key = secrets.token_urlsafe(24)
        root.title('GPU Switcher · RTX 3060 Ti')
        root.geometry('890x850')
        root.minsize(760, 760)
        root.configure(bg='#111923')
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', font=('Segoe UI', 10))
        style.configure('TFrame', background='#111923')
        style.configure('TLabel', background='#111923', foreground='#d7e5ef')
        style.configure('TButton', padding=(12, 8), background='#24354a', foreground='#ecf7ff')
        style.map('TButton', background=[('active', '#36526e')])
        style.configure('TEntry', fieldbackground='#1d2b3b', foreground='#f2f8ff')
        style.configure('TCombobox', fieldbackground='#1d2b3b')
        frame = ttk.Frame(root, padding=20)
        frame.pack(fill='both', expand=True)
        tk.Label(frame, text='GPU SWITCHER', bg='#111923', fg='#68dfbb',
                 font=('Segoe UI', 22, 'bold')).pack(anchor='w')
        ttk.Label(frame, text='Майнинг → запрос к нейросети → выгрузка модели → майнинг').pack(anchor='w', pady=(4, 14))
        self.status = tk.StringVar(value='Выбери BAT, движок и видеокарту. Затем включи автоматику.')
        tk.Label(frame, textvariable=self.status, wraplength=810, justify='left',
                 bg='#203245', fg='#d4f9ef', padx=12, pady=12, font=('Segoe UI', 11, 'bold')).pack(fill='x')
        settings = ttk.Frame(frame)
        settings.pack(fill='x', pady=12)
        settings.columnconfigure(1, weight=1)
        self.bat = tk.StringVar(value=self.cfg.get('bat', ''))
        self.kind = tk.StringVar(value=self.cfg.get('kind', 'Ollama'))
        self.gpu = tk.StringVar()
        self.lm_port = tk.StringVar(value=str(self.cfg.get('lm_port', 1234)))
        self.lm_token = tk.StringVar(value=self.cfg.get('lm_token', ''))
        self.model = tk.StringVar(value=self.cfg.get('model', ''))
        self.row(settings, 0, 'BAT майнера', ttk.Entry(settings, textvariable=self.bat))
        browse = ttk.Button(settings, text='Выбрать…', command=self.browse)
        browse.grid(row=0, column=2, padx=(8, 0))
        self.controls.append(browse)
        self.row(settings, 1, 'Движок', ttk.Combobox(settings, textvariable=self.kind,
                 values=('Ollama', 'LM Studio'), state='readonly'))
        self.gpu_box = ttk.Combobox(settings, textvariable=self.gpu, state='readonly')
        self.row(settings, 2, 'GPU для Ollama', self.gpu_box)
        self.row(settings, 3, 'Порт LM Studio', ttk.Entry(settings, textvariable=self.lm_port))
        self.row(settings, 4, 'Токен LM Studio', ttk.Entry(settings, textvariable=self.lm_token, show='•'))
        ttk.Label(frame, text='Ollama: карта выбирается автоматически по UUID. LM Studio: выбери 3060 Ti в настройках GPU.').pack(anchor='w')
        ttk.Label(frame, text='Перед стартом закрой старое окно этого майнера. BAT должен запускать майнер напрямую.').pack(anchor='w', pady=(3, 10))
        buttons = ttk.Frame(frame)
        buttons.pack(fill='x')
        self.start_btn = ttk.Button(buttons, text='▶ Включить автоматику', command=self.start)
        self.start_btn.pack(side='left')
        self.stop_btn = ttk.Button(buttons, text='■ Остановить майнинг', command=self.stop, state='disabled')
        self.stop_btn.pack(side='left', padx=8)
        self.recover_btn = ttk.Button(buttons, text='Восстановить', command=self.recover, state='disabled')
        self.recover_btn.pack(side='left')
        api = ttk.Frame(frame)
        api.pack(fill='x', pady=12)
        ttk.Label(api, text='API: http://127.0.0.1:11435/v1').pack(side='left')
        ttk.Button(api, text='Скопировать API-ключ', command=self.copy_key).pack(side='right')
        selector = ttk.Frame(frame)
        selector.pack(fill='x')
        ttk.Label(selector, text='Модель').pack(side='left', padx=(0, 10))
        self.model_box = ttk.Combobox(selector, textvariable=self.model)
        self.model_box.pack(side='left', fill='x', expand=True)
        self.model_box.bind('<<ComboboxSelected>>', lambda e: self.reset_chat())
        self.refresh_btn = ttk.Button(selector, text='Обновить', command=self.refresh_models, state='disabled')
        self.refresh_btn.pack(side='left', padx=(8, 0))
        ttk.Button(selector, text='Новый чат', command=self.reset_chat).pack(side='left', padx=(8, 0))
        self.chat = scrolledtext.ScrolledText(frame, height=10, bg='#172330', fg='#e7f2fa',
                                             insertbackground='white', wrap='word',
                                             font=('Segoe UI', 11), state='disabled')
        self.chat.pack(fill='both', expand=True, pady=10)
        entry = ttk.Frame(frame)
        entry.pack(fill='x')
        self.prompt = tk.Text(entry, height=3, bg='#203245', fg='white', insertbackground='white',
                              font=('Segoe UI', 11), wrap='word')
        self.prompt.pack(side='left', fill='x', expand=True)
        self.prompt.bind('<Control-Return>', lambda e: self.send())
        self.send_btn = ttk.Button(entry, text='Отправить', command=self.send, state='disabled')
        self.send_btn.pack(side='left', padx=(10, 0))
        ttk.Label(frame, text='Ctrl+Enter — отправить. Закрытие программы останавливает её майнер и сервер Ollama.').pack(anchor='w', pady=(8, 0))
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(100, self.poll)
        self.work(self.detect_gpus)

    def row(self, parent, row, label, widget):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky='w', padx=(0, 12), pady=4)
        widget.grid(row=row, column=1, sticky='ew', pady=4)
        self.controls.append(widget)

    def work(self, callback):
        def wrapped():
            try:
                callback()
            except Exception as error:
                self.events.put(('error', str(error)))
        threading.Thread(target=wrapped, daemon=True).start()

    def detect_gpus(self):
        self.events.put(('gpus', gpus()))

    def browse(self):
        path = filedialog.askopenfilename(title='Выбери BAT майнера', filetypes=[('Майнер', '*.bat *.cmd')])
        if path:
            self.bat.set(path)

    def copy_key(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.api_key)
        self.status.set('API-ключ скопирован. В другом приложении укажи его вместе с адресом API.')

    def save(self, values):
        DATA.mkdir(parents=True, exist_ok=True)
        temp = CONFIG.with_suffix('.tmp')
        temp.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(CONFIG)
        self.cfg = dict(values)

    def start(self):
        if self.working or self.switcher:
            return
        try:
            port = int(self.lm_port.get())
            if not 1 <= port <= 65535 or port == 11435:
                raise ValueError()
        except ValueError:
            messagebox.showerror('Порт', 'Укажи порт LM Studio от 1 до 65535, кроме 11435.')
            return
        selection = self.gpu_box.current()
        uuid = self.gpu_rows[selection][0] if 0 <= selection < len(self.gpu_rows) else ''
        values = dict(bat=self.bat.get(), kind=self.kind.get(), gpu_uuid=uuid,
                      lm_port=port, lm_token=self.lm_token.get(), model=self.model.get(), api_key=self.api_key)
        self.save(values)
        self.working = True
        self.start_btn.configure(state='disabled')
        for control in self.controls:
            control.configure(state='disabled')
        self.status.set('Проверка настроек и запуск…')
        def launch():
            miner = backend = server = switcher = None
            try:
                miner = Miner(values['bat'])
                backend = start_ollama(uuid) if values['kind'] == 'Ollama' else Backend(
                    'LM Studio', port, values['lm_token'])
                available = backend.models()
                if backend.loaded():
                    raise RuntimeError('В сервере уже загружена модель. Выгрузи её перед включением автоматики.')
                switcher = Switcher(miner, backend, lambda text: self.events.put(('status', text)))
                server = Proxy(switcher, 11435, self.api_key)
                switcher.enable()
                threading.Thread(target=server.serve_forever, daemon=True).start()
                self.events.put(('started', (switcher, server, available)))
            except Exception:
                if server:
                    server.server_close()
                if miner:
                    miner.close()
                if backend and backend.own_job:
                    backend.own_job.close()
                self.events.put(('start_failed', None))
                raise
        self.work(launch)

    def stop(self):
        if self.switcher:
            self.status.set('Остановка после текущего ответа…')
            self.work(self.switcher.disable)

    def recover(self):
        if self.switcher:
            self.status.set('Проверка выгрузки модели и возврат майнера…')
            self.work(self.switcher.enable)

    def refresh_models(self):
        if self.switcher:
            self.work(lambda: self.events.put(('models', self.switcher.backend.models())))

    def reset_chat(self):
        if self.busy:
            return
        self.history = []
        self.chat.configure(state='normal')
        self.chat.delete('1.0', 'end')
        self.chat.configure(state='disabled')

    def append(self, text):
        self.chat.configure(state='normal')
        self.chat.insert('end', text)
        self.chat.see('end')
        self.chat.configure(state='disabled')

    def send(self):
        if self.busy or not self.switcher:
            return
        prompt = self.prompt.get('1.0', 'end').strip()
        model = self.model.get().strip()
        if not prompt or not model:
            messagebox.showinfo('Чат', 'Выбери скачанную модель и введи сообщение.')
            return
        self.prompt.delete('1.0', 'end')
        self.append('\nТы: ' + prompt + '\n\nМодель: ')
        self.busy = True
        self.send_btn.configure(state='disabled')
        self.model_box.configure(state='disabled')
        messages = self.history + [{'role': 'user', 'content': prompt}]
        self.cfg.update(bat=self.bat.get(), kind=self.kind.get(), gpu_uuid=(
            self.gpu_rows[self.gpu_box.current()][0] if self.gpu_box.current() >= 0 else ''),
            lm_port=int(self.lm_port.get()), lm_token=self.lm_token.get(),
            model=model, api_key=self.api_key)
        self.save(self.cfg)
        def ask():
            client = Backend('Proxy', 11435, self.api_key)
            answer = ''
            connection = None
            try:
                connection, response = client.open('POST', '/v1/chat/completions',
                    {'model': model, 'messages': messages, 'stream': True, 'max_tokens': 2048})
                if response.status != 200:
                    raise RuntimeError(response.read().decode(errors='replace'))
                for line in response:
                    if not line.startswith(b'data:'):
                        continue
                    data = line[5:].strip()
                    if data == b'[DONE]':
                        continue  # Wait for proxy cleanup / connection close as well.
                    part = json.loads(data)
                    if part.get('error'):
                        raise RuntimeError(str(part['error']))
                    choices = part.get('choices', [])
                    delta = choices[0].get('delta', {}) if choices else {}
                    text = delta.get('content') or ''
                    if text:
                        answer += text
                        self.events.put(('text', text))
                self.events.put(('answer', messages + [{'role': 'assistant', 'content': answer}]))
            except Exception as error:
                self.events.put(('text', '\n[Ошибка: ' + str(error) + ']'))
            finally:
                if connection:
                    connection.close()
                self.events.put(('chat_done', None))
        self.work(ask)

    def poll(self):
        try:
            while True:
                event, value = self.events.get_nowait()
                if event == 'status':
                    self.status.set(value)
                elif event == 'error':
                    messagebox.showerror('GPU Switcher', value)
                elif event == 'gpus':
                    self.gpu_rows = value
                    self.gpu_box['values'] = [name + ' · ' + uuid[-8:] for uuid, name in value]
                    selected = next((i for i, (u, n) in enumerate(value) if u == self.cfg.get('gpu_uuid')), None)
                    if selected is None:
                        selected = next((i for i, (u, n) in enumerate(value) if '3060 Ti' in n), 0)
                    if value:
                        self.gpu_box.current(selected)
                elif event == 'started':
                    self.working = False
                    self.switcher, self.server, models = value
                    self.events.put(('models', models))
                    for button in (self.stop_btn, self.recover_btn, self.refresh_btn, self.send_btn):
                        button.configure(state='normal')
                elif event == 'start_failed':
                    self.working = False
                    self.start_btn.configure(state='normal')
                    for control in self.controls:
                        control.configure(state='readonly' if isinstance(control, ttk.Combobox) else 'normal')
                    self.status.set('Запуск не выполнен. Исправь настройки и повтори.')
                elif event == 'models':
                    self.model_box['values'] = value
                    if value and self.model.get() not in value:
                        self.model.set(value[0])
                    if not value:
                        self.append('Нет скачанных моделей. Скачай модель в Ollama/LM Studio и нажми «Обновить».\n')
                elif event == 'text':
                    self.append(value)
                elif event == 'answer':
                    self.history = value
                elif event == 'chat_done':
                    self.busy = False
                    self.send_btn.configure(state='normal')
                    self.model_box.configure(state='normal')
                    self.append('\n')
                elif event == 'closed':
                    self.root.destroy()
                    return
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def close(self):
        if self.working:
            self.status.set('Дождись завершения запуска, затем закрой окно.')
            return
        if not self.switcher:
            self.root.destroy()
            return
        self.status.set('Закрытие: ждём текущий ответ, затем останавливаем майнер и сервер…')
        self.switcher.closing.set()
        for button in (self.start_btn, self.send_btn, self.stop_btn, self.recover_btn):
            button.configure(state='disabled')
        def finish():
            try:
                self.server.shutdown()
                self.server.server_close()
                self.switcher.close()
            except Exception as error:
                self.events.put(('error', str(error)))
            finally:
                self.events.put(('closed', None))
        self.work(finish)


if __name__ == '__main__':
    root = tk.Tk()
    if os.name != 'nt':
        root.withdraw()
        messagebox.showerror('Windows', 'GPU Switcher предназначен для Windows 10/11.')
        root.destroy()
    else:
        App(root)
        root.mainloop()
