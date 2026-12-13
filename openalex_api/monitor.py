"""One measured disk-usage cache shared by all project workers."""

import signal
import time
import logging
import threading
from . import diagnostics
from .config import ROOT, atomic_json, config
from .ingest import project_usage_bytes


def run():
    logging.basicConfig(level=logging.INFO)
    stop = threading.Event()

    def _handle_stop(signum, frame):
        stop.set()

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    threading.Thread(target=diagnostics.sample_loop, args=(stop,), daemon=True).start()

    def admission_loop():
        from .resources import monitor_tick

        while not stop.wait(5):
            try:
                monitor_tick()
            except Exception:
                logging.exception("Resource admission monitor failed")

    threading.Thread(target=admission_loop, daemon=True).start()
    while not stop.is_set():
        try:
            interval = int(config().get("disk_usage_scan_interval", 1800))
        except Exception:
            interval = 1800
        if interval <= 0:
            stop.wait(60)
            continue
        start = time.time()
        try:
            usage = project_usage_bytes()
            atomic_json(
                ROOT / "var/run/disk-usage.json",
                {"time": time.time(), "bytes": usage, "scan_seconds": time.time() - start},
            )
            logging.info("Measured project usage: %.2f GiB", usage / 1024**3)
        except Exception:
            logging.exception("Disk usage scan failed")
        stop.wait(interval)


if __name__ == "__main__":
    run()
