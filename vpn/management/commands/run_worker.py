import logging
import signal
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from vpn.backend import get_backend
from vpn.worker import run_cycle

log = logging.getLogger("vpn.worker")


class Command(BaseCommand):
    help = "Counts traffic, applies expiry/traffic limits and syncs logins with strongSwan. Run as root."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="run one cycle and exit")
        parser.add_argument("--interval", type=int, default=settings.WORKER_INTERVAL)

    def handle(self, *args, **opts):
        backend = get_backend()
        if opts["once"]:
            state = run_cycle(backend)
            self.stdout.write("done in %s ms%s" % (state.cycle_ms, (" - error: " + state.last_error) if state.last_error else ""))
            return

        stop = {"now": False}

        def _stop(*_):
            stop["now"] = True

        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
        log.info("worker started, every %s s, backend=%s", opts["interval"], settings.VPN_BACKEND)
        while not stop["now"]:
            started = time.monotonic()
            try:
                run_cycle(backend)
            except Exception:  # keep running; the next cycle may work
                log.exception("cycle failed")
            remaining = opts["interval"] - (time.monotonic() - started)
            while remaining > 0 and not stop["now"]:
                time.sleep(min(1.0, remaining))
                remaining -= 1.0
        log.info("worker stopped")
