from __future__ import annotations

import argparse
from pathlib import Path
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Vitim Live — событийное ядро комментатора")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--home", default="Витим-Телеком")
    parser.add_argument("--away", default="Соперник")
    parser.add_argument("--delay", type=float, default=10.0,
                        help="Запас на синтез; видеобуфер подключается отдельно")
    parser.add_argument("--max-lateness", type=float, default=2.0)
    parser.add_argument("--max-clip", type=float, default=7.0)
    parser.add_argument("--output-dir", type=Path, default=Path("runtime/audio"))
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be in 0..65535")
    from .core import Config
    from .server import serve
    from .speech import SpeechError
    try:
        config = Config(home=args.home, away=args.away, delay=args.delay,
                        max_lateness=args.max_lateness, max_clip=args.max_clip)
        serve("127.0.0.1", args.port, config, args.output_dir)
    except (ValueError, OSError, SpeechError) as exc:
        print(f"Не удалось запустить: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
