import logging
import os
from logging import NullHandler
from pathlib import Path

from kognic.auth._sunset import SunsetHandler, default_sunset_handler

logging.getLogger(__name__).addHandler(NullHandler())

__all__ = ["SunsetHandler", "default_sunset_handler"]

try:
    from ._version import __version__
except ImportError:
    __version__ = "0.0.0"

DEFAULT_HOST = "https://auth.app.kognic.com"
DEFAULT_KOGNIC_PLATFORM = "app.kognic.com"
DEFAULT_TOKEN_ENDPOINT_RELPATH = "/v1/auth/oauth/token"

# Known Idempotent HTTP methods that can be retried safely.
RETRYABLE_METHODS = frozenset({"HEAD", "GET", "PUT", "DELETE", "OPTIONS", "TRACE"})

# Growth rate of the delay between retries
RETRY_BACKOFF_FACTOR = 0.5

RETRY_STATUS_CODES = (502, 503, 504)

# Attempts made after the initial request, for a total of four calls.
MAX_RETRIES = 3


def _retry_delay(retry_number: int) -> float:
    """Seconds to wait before the given 1-based retry: 0s, then 1s, then 2s.

    This is the schedule urllib3 applies to the sync client's status retries, so every retry of
    both clients is spaced the same way.
    """
    if retry_number <= 1:
        return 0.0
    return RETRY_BACKOFF_FACTOR * (2 ** (retry_number - 1))


DEFAULT_ENV_CONFIG_FILE_PATH = (
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "kognic" / "environments.json"
)

DEFAULT_CACHE_PATH = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kognic-auth" / "tokens.json"
