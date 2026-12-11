"""Small debug log layer: rotating file, last 200 lines in memory,
tracebacks kept, plain report for the Debug report button."""
import collections
import logging
import os
import platform
import traceback
from logging.handlers import RotatingFileHandler

RING = collections.deque(maxlen=200)
log = logging.getLogger("multitooth")


class _Ring(logging.Handler):
    def emit(self, record):
        RING.append(self.format(record))


def setup(config_dir):
    if log.handlers:
        return log
    folder = os.path.join(config_dir, "logs")
    os.makedirs(folder, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler = RotatingFileHandler(
        os.path.join(folder, "multitooth.log"),
        maxBytes=512 * 1024, backupCount=3)
    file_handler.setFormatter(fmt)
    ring = _Ring(); ring.setFormatter(fmt)
    log.addHandler(file_handler); log.addHandler(ring)
    log.setLevel(logging.INFO)
    return log


def note_error(exc):
    log.error("".join(traceback.format_exception(
        type(exc), exc, exc.__traceback__)))


def report():
    head = ["MultiTooth debug report",
            "System: " + platform.platform(),
            "Python: " + platform.python_version(), ""]
    return "\n".join(head + list(RING) or head + ["Nothing logged yet."])
