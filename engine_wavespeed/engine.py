"""The Engine: WaveSpeed's image, video and audio predictions.

Every generation is a prediction you submit, poll and download; the result ends as a
list of assets, and everything downstream — naming, saving, error results — is
the same.

What it refuses to do: invent a media key, send an undeclared parameter, treat
an empty answer as a success, or keep spending after an error that will fail
every remaining file.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import errorlog, outputs, tasks, transport
from .catalog import Catalog, EndpointSpec, load_catalog
from .datatypes import EngineError, InputFile, OutputFile, ProgressEvent
from .payloads import build_input, check_timed_parts, compose_prompt

DEFAULT_POLL_INTERVAL = 2.0
DEFAULT_TASK_TIMEOUT = 3600.0


class Engine:
    PLATFORM: str = "wavespeed"
    PROVIDER_NAME: str = "WaveSpeed"
    PROVIDER_HOMEPAGE: str = "https://wavespeed.ai"
    API_KEY_ENV_VAR: str = "WAVESPEED_API_KEY"
    API_KEY_PATTERN: str = r".+"
    BASE_URL: str = transport.DEFAULT_BASE_URL

    def __init__(
        self,
        profile: dict,
        output_dir: str | Path,
        api_key: str | None = None,
        on_progress: Callable[[str], None] | None = None,
    ):
        self._profile = profile
        self._output_dir = Path(output_dir)
        self._api_key = api_key
        self._on_progress = on_progress
        self._prefix = profile.get("prompt_prefix", "")
        self._suffix = profile.get("prompt_suffix", "")
        self._base_url = str(profile.get("base_url") or profile.get("api_base_url") or self.BASE_URL)
        self._poll_interval = _non_negative_float(profile.get("poll_interval"), DEFAULT_POLL_INTERVAL)
        self._task_timeout = _non_negative_float(profile.get("timeout_seconds"), DEFAULT_TASK_TIMEOUT)
        self._concurrency = profile.get("concurrency", 1)
        self._catalog: Catalog = load_catalog()
        self._client_instance: transport.Client | None = None
        self._client_lock = threading.Lock()
        self._consecutive_retryable = 0
        self._counter_lock = threading.Lock()

    # ── entry point ───────────────────────────────────────────────────────

    def run(self, inputs: list[InputFile]) -> list[OutputFile]:
        self._validate_preflight()
        self._output_dir.mkdir(parents=True, exist_ok=True)
        if self._concurrency > 1 and len(inputs) > 1:
            from . import runner

            return runner.run_batch(self, inputs)
        return self._run_serial(inputs)

    def _run_serial(self, inputs: list[InputFile]) -> list[OutputFile]:
        results: list[OutputFile] = []
        stop = threading.Event()
        for index, item in enumerate(inputs):
            results.extend(self._run_one(index, len(inputs), item, stop))
            if stop.is_set():
                break
        return results

    # ── one input file ────────────────────────────────────────────────────

    def _run_one(
        self, index: int, total: int, item: InputFile, stop: threading.Event | None = None
    ) -> list[OutputFile]:
        spec = self._catalog.get(self._profile["endpoint"])
        params = dict(self._profile.get("parameters", {}))
        media_type = self._media_type(spec)

        stem = item.path.stem
        current = index + 1
        prefix = f"[{current}/{total}]"
        rel_dir = str(item.metadata.get("relative_dir", "") or "")
        dest_dir = self._output_dir / rel_dir if rel_dir else self._output_dir
        ext = outputs.default_extension(self._profile, media_type)
        expected = dest_dir / f"{outputs.output_name(stem, index, ext)}"

        delay = float(self._profile.get("delay_between_requests", 0.0))
        if index > 0 and delay > 0:
            time.sleep(delay)

        prompt = compose_prompt(self._profile, item)
        ctx = {"stage": "building the request", "generation_id": ""}

        def fail(message: str, error: BaseException | None = None, payload: dict | None = None) -> OutputFile:
            return self._error(
                item, expected, media_type, message, payload, dest_dir=dest_dir, stem=stem,
                index=index, current=current, total=total, error=error, **ctx)

        if spec.prompt_required and not prompt:
            self._emit(f"{prefix} Empty prompt after applying prefix/suffix", level="error")
            ctx["stage"] = "checking the prompt"
            return [fail("Empty prompt after applying prefix/suffix")]

        self._emit(f"{prefix} 📡 Calling {self.PROVIDER_NAME} ({spec.model})...")
        self._emit(f"{prefix} 📝 Markdown: {item.path.name}")

        api_payload: dict | None = None
        try:
            check_timed_parts(spec, params)
            item = self._uploaded(item)
            api_payload, warnings = build_input(self._profile, spec, params, prompt, item)
            for warning in warnings:
                self._emit(f"{prefix} ⚠️  {warning}", level="warning")

            assets = self._dispatch(api_payload, prefix, spec, ctx)
            self._emit(f"{prefix} 📦 Payload: {api_payload}")
            ctx["stage"] = "saving the output"
            saved = self._save_results(assets, media_type, stem, index, prefix, current, total, rel_dir)
            if not saved:
                return [fail(f"No output returned from {self.PROVIDER_NAME}", payload=api_payload)]
            self._reset_breaker()
            metadata = {"api_payload": api_payload}
            return [
                OutputFile(
                    source_path=item.path,
                    path=saved_path,
                    status="ok",
                    media_type=media_type,
                    metadata=dict(metadata),
                )
                for saved_path in saved
            ]

        except EngineError as exc:
            self._emit(f"{prefix} Error: {exc}", level="error", current=current,
                       total=total, api_payload=api_payload)
            return [fail(str(exc), exc, api_payload)]

        except Exception as exc:  # noqa: BLE001 - classified, then reported per file
            self._emit(f"{prefix} Error: {exc}", level="error", current=current,
                       total=total, api_payload=api_payload)
            output = fail(str(exc), exc, api_payload)
            if transport.is_batch_fatal(exc):
                self._emit(
                    f"{prefix} 🛑 Fatal provider error — aborting batch. "
                    f"Check the key, balance or spend cap. ({exc})",
                    level="error",
                )
                if stop is not None:
                    stop.set()
                return [output]
            if transport.is_retryable(exc):
                count = self._note_retryable()
                circuit_max = int(self._profile.get("circuit_breaker_max", 3))
                if count >= circuit_max:
                    self._emit(
                        f"{prefix} 🛑 Circuit breaker tripped after {count} "
                        f"consecutive temporary failures — aborting batch.",
                        level="error",
                    )
                    if stop is not None:
                        stop.set()
                    return [output]
            else:
                self._reset_breaker()
            return [output]

    # ── provider calls ────────────────────────────────────────────────────

    def _uploaded(self, item: InputFile) -> InputFile:
        """The item with every local reference file replaced by its uploaded address."""
        client = self._client()
        spec = self._catalog.get(self._profile["endpoint"])
        if spec.asset_slots and not any(item.references.get(k) for k in spec.asset_slots):
            raise EngineError(f"{spec.model} needs a picture in one of {', '.join(spec.asset_slots)}, "
                              f"but {item.path.name} provides none")

        def up(key: str, refs: list[str]) -> list:
            if key in spec.asset_slots:
                return [{"name": Path(urlparse(r).path if r.startswith("http") else r).stem[:30],
                         "image_uri": tasks.upload(client, r)} for r in refs]
            if not (spec.named_images and key == "images"):
                return [tasks.upload(client, r) for r in refs]
            # the name comes from the file as given: WaveSpeed's download address need not carry it
            return [{"image": tasks.upload(client, r),
                     "ref_name": re.sub(r"[^A-Za-z0-9_]+", "_", Path(urlparse(r).path if r.startswith("http") else r).stem)} for r in refs]

        return replace(
            item,
            reference_urls=up(spec.image_url_param, item.reference_urls),
            references={k: up(k, v) for k, v in item.references.items()})

    def _dispatch(self, payload: dict, prefix: str, spec: EndpointSpec,
                  ctx: dict) -> list[dict]:
        """Return the result's assets; ``ctx`` learns the stage and prediction id."""
        ctx["stage"] = "creating the prediction"
        client = self._client()
        job_id = tasks.submit(client, spec.model, payload, emit=self._emit, prefix=prefix)
        ctx.update(stage="waiting for the prediction", generation_id=job_id)
        urls = tasks.await_job(
            client,
            job_id,
            poll_interval=self._poll_interval,
            retry_base_delay=float(self._profile.get("retry_base_delay", 2.0)),
            timeout=self._task_timeout,
            emit=self._emit,
            prefix=prefix,
        )
        return [{"url": url} for url in urls]

    # ── outputs ───────────────────────────────────────────────────────────

    def _save_results(self, assets: list[dict], media_type: str, stem: str, index: int,
                      prefix: str, current: int, total: int, rel_dir: str) -> list[Path]:
        dest_dir = self._output_dir / rel_dir if rel_dir else self._output_dir

        def on_saved(dest: Path) -> None:
            self._emit(f"{prefix} 💾 Saved: {dest.name}", current=current,
                       total=total, saved_path=dest)

        return outputs.save_assets(
            self._client(), dest_dir, assets, media_type, stem, index,
            on_download=lambda: self._emit(f"{prefix} ⬇️  Downloading..."),
            on_saved=on_saved,
        )

    def _error(self, item: InputFile, expected: Path, media_type: str, message: str,
               api_payload: dict | None = None, *, dest_dir: Path, stem: str, index: int,
               current: int, total: int, stage: str, generation_id: str = "",
               error: BaseException | None = None) -> OutputFile:
        metadata = {"api_payload": api_payload} if api_payload else {}
        log = errorlog.write_error_log(
            dest_dir=dest_dir, stem=stem, index=index, item=item, current=current, total=total,
            profile=self._profile, api_key=self._resolve_api_key(), expected=expected, stage=stage,
            error_msg=message, payload=api_payload, error=error, generation_id=generation_id)
        if log:
            metadata["error_log"] = str(log)
        return OutputFile(source_path=item.path, status="error", error_msg=message,
                          media_type=media_type, expected_path=expected, metadata=metadata)

    # ── preflight ─────────────────────────────────────────────────────────

    def _validate_preflight(self) -> None:
        if not self._profile.get("endpoint"):
            raise EngineError("Missing or empty 'endpoint' in profile")
        if (isinstance(self._concurrency, bool) or not isinstance(self._concurrency, int)
                or self._concurrency < 1):
            raise EngineError(
                f"Invalid 'concurrency' in profile: {self._concurrency!r} — "
                "must be a whole number >= 1"
            )
        if not self._resolve_api_key():
            raise EngineError(f"{self.API_KEY_ENV_VAR} not set in environment or .env file")

    def _resolve_api_key(self) -> str:
        if self._api_key:
            return self._api_key
        return os.environ.get(self.API_KEY_ENV_VAR, "")

    def _client(self) -> transport.Client:
        with self._client_lock:
            if self._client_instance is None:
                timeout = _positive_float(self._profile.get("http_timeout"), transport.DEFAULT_TIMEOUT)
                self._client_instance = transport.Client(
                    api_key=self._resolve_api_key(), base_url=self._base_url, timeout=timeout
                )
            return self._client_instance

    # ── small state ───────────────────────────────────────────────────────

    def _media_type(self, spec: EndpointSpec | None = None) -> str:
        value = self._profile.get("media_type")
        if value:
            return str(value)
        if spec is not None:
            return {"image": "image", "video": "video", "text": "text", "audio": "audio"}.get(
                spec.kind, "image")
        return "image"

    def _note_retryable(self) -> int:
        with self._counter_lock:
            self._consecutive_retryable += 1
            return self._consecutive_retryable

    def _reset_breaker(self) -> None:
        with self._counter_lock:
            self._consecutive_retryable = 0

    def _emit(self, message: str, level: str = "info", current: int = 0, total: int = 0,
              saved_path: Path | None = None, api_payload: dict | None = None) -> None:
        if self._on_progress:
            self._on_progress(ProgressEvent(message=message, level=level, current=current,
                                            total=total, saved_path=saved_path,
                                            api_payload=api_payload))


def _positive_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _non_negative_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default
