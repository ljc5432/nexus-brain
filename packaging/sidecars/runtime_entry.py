from __future__ import annotations

import argparse
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nexus-runtime")
    parser.add_argument("service", choices=("api", "worker"))
    args = parser.parse_args(argv)

    if args.service == "api":
        from nexus_api.server import main as run_api

        run_api()
        return 0

    from nexus_worker.server import main as run_worker

    run_worker()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
