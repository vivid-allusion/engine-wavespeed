"""WaveSpeed's one shape: a prediction you submit once, then poll until it ends."""

from __future__ import annotations

import mimetypes
import time
from collections.abc import Callable
from pathlib import Path

from .transport import Client, ProviderError

EmitFn = Callable[[str], None]

#: The ends that are not a success; any other status means the prediction is still going.
FAILED = ("failed", "cancelled", "timeout", "deleted")


def _data(record: dict) -> dict:
    data = record.get("data")
    return data if isinstance(data, dict) else {}


def submit(client: Client, model: str, body: dict, *,
           emit: EmitFn = lambda _msg: None, prefix: str = "") -> str:
    """Create a prediction and return its id.

    Sent exactly once, whatever the answer: a second submit is a second, separately charged prediction.
    """
    job_id = str(_data(client.request_json("POST", model, body)).get("id") or "")
    if not job_id:
        raise ProviderError(200, "WaveSpeed accepted the request but returned no prediction id")
    emit(f"{prefix} 🧾 Prediction {job_id} queued")
    return job_id


def await_job(client: Client, job_id: str, *, poll_interval: float, retry_base_delay: float,
              timeout: float, emit: EmitFn = lambda _msg: None, prefix: str = "") -> list[str]:
    """Poll until the prediction ends; return the urls of its outputs."""
    started = time.monotonic()
    last = ""
    failures = 0
    while True:
        if timeout and time.monotonic() - started > timeout:
            raise ProviderError(0, f"Prediction {job_id} did not finish within {timeout:.0f}s")
        try:
            record = _data(client.request_json("GET", f"predictions/{job_id}/result"))
        except ProviderError as exc:
            if exc.status != 429 and not 500 <= exc.status < 600:
                raise
            time.sleep(retry_base_delay * 2 ** min(failures, 5))
            failures += 1
            continue
        failures = 0
        status = str(record.get("status") or "")
        if status != last:
            last = status
            emit(f"{prefix} ⏳ Prediction {status}")
        if status == "completed":
            return [o for o in record.get("outputs") or [] if isinstance(o, str) and o.startswith("http")]
        if status in FAILED:
            detail = str(record.get("error") or "")
            raise ProviderError(200, f"Prediction {job_id} {status} — {detail}" if detail
                                else f"Prediction {job_id} {status}")
        if poll_interval:
            time.sleep(poll_interval)


def upload(client: Client, reference: str) -> str:
    """A web address passes as it is; a local file is uploaded and its download address returned."""
    if reference.startswith(("http://", "https://")):
        return reference
    path = Path(reference)
    data = path.read_bytes()
    ticket = _data(client.request_json("POST", "media/uploads", {
        "filename": path.name, "size": len(data),
        "content_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream"}))
    target = ticket.get("upload") or {}
    client.put(target["url"], target.get("headers") or {}, data)
    return str(ticket["download_url"])
