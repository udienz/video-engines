from __future__ import annotations

import logging
import signal
import sys
import threading

from ve_worker import Worker, WorkerSettings
from ve_worker_media.adapter import MediaAdapter


def main() -> int:
    settings = WorkerSettings()
    logging.basicConfig(
        level=settings.log_level,
        format='{"ts":"%(asctime)s","level":"%(levelname)s","service":"worker-media","msg":"%(message)s"}',
    )
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    Worker(settings, MediaAdapter(settings)).run_forever(stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
