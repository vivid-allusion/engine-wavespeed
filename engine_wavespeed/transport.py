"""HTTP transport: one JSON client, one downloader, one error vocabulary.

Every wire call the Engine makes goes through this module, so retry hints, the
provider's error envelope and error classification live in one place.

Uses certifi's CA list instead of the system store: a fresh Windows lacks roots
that certifi has, and plain urllib would fail with CERTIFICATE_VERIFY_FAILED.
"""

from __future__ import annotations

import functools
import json
import ssl
import urllib.error
import urllib.request

DEFAULT_BASE_URL = "https://api.wavespeed.ai/api/v3"
DEFAULT_TIMEOUT = 600.0
DOWNLOAD_TIMEOUT = 300.0
USER_AGENT = "engine-wavespeed/0.1"

_MAX_ERROR_CHARS = 600


@functools.cache
def _ssl_context() -> ssl.SSLContext:
    import certifi

    return ssl.create_default_context(cafile=certifi.where())


def _open(request: urllib.request.Request, timeout: float):
    context = _ssl_context() if request.full_url.startswith("https:") else None
    return urllib.request.urlopen(request, timeout=timeout, context=context)

#: HTTP statuses and provider codes where every remaining input fails the same
#: way: the key is bad, the balance is short, a cap is reached, or the account
#: is not allowed to run models at all.
FATAL_STATUSES = frozenset({401, 402, 403})
FATAL_TOKENS = (
    "insufficient",
    "payment",
    "billing",
    "balance",
    "quota",
    "unauthorized",
    "forbidden",
    "not allowed",
)

#: Transient: waiting and trying again is the documented advice.
RETRYABLE_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})
RETRYABLE_TOKENS = ("rate limit", "ratelimit", "throttl", "too many", "high demand",
                    "temporarily unavailable", "timeout", "timed out")


class ProviderError(RuntimeError):
    """A failed provider call.

    Attributes:
        status: HTTP status, or 0 when the request never completed.
        payload: the decoded error envelope, when there was one.
        code: the provider's own error code, when the body carries one.
    """

    def __init__(self, status: int, message: str, payload: dict | None = None):
        super().__init__(message)
        self.status = status
        self.payload = payload or {}

    @property
    def code(self):
        return self.payload.get("code")


def error_message(payload: dict) -> str:
    """Human message out of the provider's error envelope, best effort."""
    if not isinstance(payload, dict):
        return ""
    for key in ("msg", "message", "detail", "error_description"):
        if payload.get(key):
            return str(payload[key])
    error = payload.get("error")
    if isinstance(error, dict):
        for key in ("message", "detail", "title", "code"):
            if error.get(key):
                return str(error[key])
    if isinstance(error, str) and error:
        return error
    return ""


def classify_error(exc: Exception) -> str:
    """``"fatal"``, ``"retryable"`` or ``"other"``.

    Fatal means the whole batch will fail the same way; retryable means waiting
    helps; other means this one input was wrong and the next may succeed.
    """
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    if status in FATAL_STATUSES:
        return "fatal"
    text = str(exc).lower()
    if any(token in text for token in FATAL_TOKENS):
        return "fatal"
    if status in RETRYABLE_STATUSES:
        return "retryable"
    if any(token in text for token in RETRYABLE_TOKENS):
        return "retryable"
    return "other"


def is_batch_fatal(exc: Exception) -> bool:
    return classify_error(exc) == "fatal"


def is_retryable(exc: Exception) -> bool:
    return classify_error(exc) == "retryable"


class Client:
    """Minimal JSON client. One instance per batch."""

    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL,
                 timeout: float = DEFAULT_TIMEOUT):
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }

    def request_json(self, method: str, path: str, payload: dict | None = None) -> dict:
        url = f"{self.base_url}/{path.lstrip('/')}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, headers=self._headers, method=method.upper())
        return self._send(request)

    def put(self, url: str, headers: dict[str, str], data: bytes) -> None:
        """Send a file to an upload ticket's url, with the ticket's headers and without the API key."""
        request = urllib.request.Request(url, data=data, headers=headers, method="PUT")
        try:
            with _open(request, self.timeout):
                pass
        except urllib.error.HTTPError as exc:
            raise ProviderError(exc.code, f"Upload failed ({exc.code})") from None
        except urllib.error.URLError as exc:
            raise ProviderError(0, f"Upload failed: {exc.reason}") from None

    def _send(self, request) -> dict:
        try:
            with _open(request, self.timeout) as response:
                body = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from None
        except urllib.error.URLError as exc:
            raise ProviderError(0, f"Connection to {self.base_url} failed: {exc.reason}") from None
        if not body.strip():
            return {}
        try:
            decoded = json.loads(body)
        except ValueError:
            raise ProviderError(200, f"Unreadable response body: {body[:_MAX_ERROR_CHARS]}") from None
        return decoded if isinstance(decoded, dict) else {"data": decoded}

    def download(self, url: str) -> bytes:
        """Fetch a result file.

        No API key is sent: result URLs are their own grants, and providers
        reject a download that attaches one.
        """
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with _open(request, DOWNLOAD_TIMEOUT) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            raise ProviderError(exc.code, f"Download failed ({exc.code}) for {url}") from None
        except urllib.error.URLError as exc:
            raise ProviderError(0, f"Download failed for {url}: {exc.reason}") from None

    def _http_error(self, exc: urllib.error.HTTPError) -> ProviderError:
        raw = exc.read().decode("utf-8", "replace") if exc.fp else ""
        try:
            payload = json.loads(raw)
            payload = payload if isinstance(payload, dict) else {}
        except ValueError:
            payload = {}
        message = error_message(payload) or raw.strip()[:_MAX_ERROR_CHARS] or exc.reason
        return ProviderError(exc.code, str(message), payload)
