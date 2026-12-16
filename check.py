"""Run offline tests in each project's own directory. No API credentials needed."""
from pathlib import Path
import os
import subprocess
import sys

PROJECTS = Path(__file__).resolve().parent / 'projects'
SUITES = ('chroma-studio', 'nanogpt-telegram', 'gpu-switcher', 'vitim-live', 'karton-phonk', 'dobroe-cafe-bot')


def main():
    failures = []
    for name in SUITES:
        print(f'\n--- {name} ---', flush=True)
        args = [sys.executable, '-B', '-m', 'unittest', 'discover', '-v']
        if name not in ('chroma-studio', 'dobroe-cafe-bot'):
            args.extend(['-s', 'tests'])
        env = dict(os.environ, OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
        if subprocess.run(args, cwd=PROJECTS / name, env=env).returncode:
            failures.append(name)
    if failures:
        print('Failed:', ', '.join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
