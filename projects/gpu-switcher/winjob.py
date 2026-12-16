"""Windows process-tree ownership. No process-name scans or global taskkill."""
import ctypes as C
from ctypes import wintypes as W
import os
import subprocess
import time


class Job:
    def __init__(self):
        if os.name != 'nt':
            raise RuntimeError('Управление майнером доступно только в Windows.')
        self.k = k = C.WinDLL('kernel32', use_last_error=True)
        class Startup(C.Structure):
            _fields_ = [('cb', W.DWORD), ('reserved', W.LPWSTR),
                        ('desktop', W.LPWSTR), ('title', W.LPWSTR),
                        ('x', W.DWORD), ('y', W.DWORD), ('xs', W.DWORD), ('ys', W.DWORD),
                        ('xc', W.DWORD), ('yc', W.DWORD), ('fill', W.DWORD),
                        ('flags', W.DWORD), ('show', W.WORD), ('cb2', W.WORD),
                        ('reserved2', C.POINTER(W.BYTE)), ('stdin', W.HANDLE),
                        ('stdout', W.HANDLE), ('stderr', W.HANDLE)]
        class ProcessInfo(C.Structure):
            _fields_ = [('process', W.HANDLE), ('thread', W.HANDLE),
                        ('pid', W.DWORD), ('tid', W.DWORD)]
        class Limits(C.Structure):
            _fields_ = [('user_process', C.c_int64), ('user_job', C.c_int64),
                        ('flags', W.DWORD), ('min_ws', C.c_size_t), ('max_ws', C.c_size_t),
                        ('active', W.DWORD), ('affinity', C.c_size_t),
                        ('priority', W.DWORD), ('schedule', W.DWORD)]
        class IO(C.Structure):
            _fields_ = [(n, C.c_uint64) for n in ('read', 'write', 'other', 'rb', 'wb', 'ob')]
        class Extended(C.Structure):
            _fields_ = [('basic', Limits), ('io', IO), ('process_memory', C.c_size_t),
                        ('job_memory', C.c_size_t), ('peak_process', C.c_size_t),
                        ('peak_job', C.c_size_t)]
        class Accounting(C.Structure):
            _fields_ = [(n, C.c_int64) for n in ('user', 'kernel', 'period_user', 'period_kernel')] + [
                (n, W.DWORD) for n in ('faults', 'total', 'active', 'terminated')]
        self.Startup, self.ProcessInfo, self.Accounting = Startup, ProcessInfo, Accounting
        declarations = {
            'CreateJobObjectW': ([C.c_void_p, W.LPCWSTR], W.HANDLE),
            'SetInformationJobObject': ([W.HANDLE, C.c_int, C.c_void_p, W.DWORD], W.BOOL),
            'QueryInformationJobObject': ([W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.c_void_p], W.BOOL),
            'CreateProcessW': ([W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL,
                                W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(Startup),
                                C.POINTER(ProcessInfo)], W.BOOL),
            'AssignProcessToJobObject': ([W.HANDLE, W.HANDLE], W.BOOL),
            'ResumeThread': ([W.HANDLE], W.DWORD),
            'TerminateProcess': ([W.HANDLE, W.UINT], W.BOOL),
            'TerminateJobObject': ([W.HANDLE, W.UINT], W.BOOL),
            'CloseHandle': ([W.HANDLE], W.BOOL),
        }
        for name, (args, result) in declarations.items():
            getattr(k, name).argtypes = args
            getattr(k, name).restype = result
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise C.WinError(C.get_last_error())
        limit = Extended()
        limit.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k.SetInformationJobObject(self.handle, 9, C.byref(limit), C.sizeof(limit)):
            error = C.WinError(C.get_last_error())
            k.CloseHandle(self.handle)
            self.handle = None
            raise error

    def start(self, argv, cwd=None, env=None):
        if self.active():
            raise RuntimeError('Процесс уже запущен.')
        startup, info = self.Startup(), self.ProcessInfo()
        startup.cb = C.sizeof(startup)
        # Suspend BEFORE assigning the job, so no descendant can escape the job race.
        environment = dict(os.environ if env is None else env)
        block = C.create_unicode_buffer('\0'.join(f'{k}={v}' for k, v in sorted(
            environment.items(), key=lambda x: x[0].upper())) + '\0\0')
        command = argv if isinstance(argv, str) else subprocess.list2cmdline(argv)
        created = self.k.CreateProcessW(None, C.create_unicode_buffer(command), None, None,
                                       False, 0x4 | 0x400 | 0x10, block, cwd,
                                       C.byref(startup), C.byref(info))
        if not created:
            raise C.WinError(C.get_last_error())
        try:
            if not self.k.AssignProcessToJobObject(self.handle, info.process):
                raise C.WinError(C.get_last_error())
            if self.k.ResumeThread(info.thread) == 0xFFFFFFFF:
                raise C.WinError(C.get_last_error())
        except BaseException:
            self.k.TerminateProcess(info.process, 1)
            raise
        finally:
            self.k.CloseHandle(info.thread)
            self.k.CloseHandle(info.process)

    def active(self):
        if not self.handle:
            return 0
        stats = self.Accounting()
        if not self.k.QueryInformationJobObject(self.handle, 1, C.byref(stats), C.sizeof(stats), None):
            raise C.WinError(C.get_last_error())
        return stats.active

    def stop(self):
        if not self.handle or not self.active():
            return
        if not self.k.TerminateJobObject(self.handle, 0):
            raise C.WinError(C.get_last_error())
        deadline = time.monotonic() + 20
        while self.active():
            if time.monotonic() > deadline:
                raise RuntimeError('Дерево процессов не завершилось. Майнинг заблокирован.')
            time.sleep(0.1)

    def close(self):
        if self.handle:
            self.stop()
            self.k.CloseHandle(self.handle)
            self.handle = None


class Miner:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        if not os.path.isfile(self.path) or not self.path.lower().endswith(('.bat', '.cmd')):
            raise ValueError('Выбери существующий BAT/CMD майнера.')
        # cmd expands percent-delimited environment references even in quoted paths.
        if any(c in self.path for c in '%!\r\n"'):
            raise ValueError('Путь к BAT не должен содержать %, ! или кавычки. Перемести папку.')
        self.job = Job()

    def start(self):
        if not self.job.active():
            command = '"' + os.environ.get('COMSPEC', r'C:\Windows\System32\cmd.exe') + '" /d /s /c ""' + self.path + '""'
            self.job.start(command, cwd=os.path.dirname(self.path))
            time.sleep(0.5)
            if not self.job.active():
                raise RuntimeError('BAT сразу завершился. Проверь его отдельно и настройки пула.')

    def stop(self):
        self.job.stop()

    def close(self):
        self.job.close()
