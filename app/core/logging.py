import os
import logging
import sys
from once import once

log_level = os.getenv("LOG_LEVEL", "INFO").upper()
print(log_level)


@once
def setup_logging():
    logging.basicConfig(
        level=getattr(logging, log_level, logging.INFO),
        format="%(levelname)s | %(asctime)s | %(name)s | %(filename)s:%(lineno)d | %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


class LoggerAdapter(logging.LoggerAdapter):
    def __init__(self, prefix, logger=None, extra=None, stacklevel=0):
        super().__init__(logger, extra)
        self.prefix = prefix
        self.default_stacklevel = stacklevel

    def process(self, msg, kwargs):
        kwargs.setdefault("stacklevel", self.default_stacklevel + 1)
        return f"[{self.prefix}] {msg}", kwargs
