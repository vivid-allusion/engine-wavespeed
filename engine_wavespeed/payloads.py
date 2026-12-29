"""Request-body construction — pure functions, no I/O.

Split out of ``engine.py`` so the mapping from (profile, catalogue entry, input
file) to a provider request is testable on its own.

The rules, all of them learned from a provider rejecting a payload:

* a profile parameter the endpoint does not declare is dropped **with a visible
  warning** — the provider's per-field message is easy to miss in a batch;
* an unset value (``""``, nothing, an empty list) is omitted, never sent: an
  empty ``negative_prompt`` is a different request from no negative prompt;
* media goes to the key the catalogue declares, and a model that declares no
  media input **refuses** media loudly rather than guessing a key;
* a key that accepts one URL and is handed two refuses loudly rather than
  dropping one.
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from .catalog import NON_PAYLOAD_KEYS, EndpointSpec
from .datatypes import EngineError, InputFile

_TRUE = {"true", "yes", "1", "on"}
_FALSE = {"false", "no", "0", "off"}


_DUBBING = "bytedance/seed-audio-1.5/video-dubbing"
_PART = re.compile(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*:\s*(.+)")


def compose_prompt(profile: dict, item: InputFile) -> str:
    """``prompt_prefix`` + the file's prompt + ``prompt_suffix``, trimmed."""
    prefix = profile.get("prompt_prefix", "") or ""
    suffix = profile.get("prompt_suffix", "") or ""
    return f"{prefix}{item.prompt}{suffix}".strip()


def primary_key(profile: dict, spec: EndpointSpec) -> str:
    """Primary media key: the profile's, then the catalogue's, then a default."""
    for value in (profile.get("image_url_param"), spec.image_url_param):
        if value:
            return str(value)
    return "image_url"


def declared_media_key(profile: dict, spec: EndpointSpec) -> str:
    """The media key the catalogue declares — empty when the model takes none.

    Deliberately separate from :func:`primary_key`: the profile may carry a
    default the model does not accept, and "does this model take media at all"
    must be answered by the catalogue, not by a fallback.
    """
    return str(profile.get("image_url_param") or spec.image_url_param or "")


def check_timed_parts(spec: EndpointSpec, params: dict) -> None:
    """Refuse bad timed parts before anything (the clip upload included) is sent."""
    for key, param in spec.params.items():
        if isinstance(param, dict) and param.get("timed_parts"):
            _parse_timed_parts(key, str(params.get(key) or ""))
    if spec.model == _DUBBING and isinstance(params.get("glossaries"), str):
        _parse_glossaries(params["glossaries"])


def build_input(
    profile: dict,
    spec: EndpointSpec,
    params: dict,
    prompt: str,
    item: InputFile,
) -> tuple[dict, list[str]]:
    """Build the provider's request body for one input file.

    Returns the body and any advisory warnings. Raises ``EngineError`` only for
    a request that cannot be made honestly (media where the model takes none,
    two URLs where one is allowed).
    """
    warnings: list[str] = []
    payload: dict[str, Any] = {}

    for key, value in params.items():
        if key in NON_PAYLOAD_KEYS or key == spec.prompt_param:
            continue
        if is_unset(value):
            continue
        if spec.known and not spec.declares(key):
            warnings.append(
                f"{spec.model} does not declare '{key}' — dropped "
                f"(the provider would reject it)"
            )
            continue
        encoded = encode_param(key, value, spec)
        if key == "glossaries" and spec.model == _DUBBING and not encoded:
            continue  # text of only separators means no glossaries, not []
        payload[key] = encoded

    if spec.prompt_param in spec.params:
        prompt = str(params.get(spec.prompt_param) or "")  # a picked prompt (a style name), never the file's words

    if prompt and not spec.prompt_never:
        payload[spec.prompt_param] = prompt

    if spec.model == "minimax/voice-design":
        # WaveSpeed refuses a repeated id; letter first, letters and digits, 8+.
        payload["custom_voice_id"] = f"voice{uuid.uuid4().int}"

    _add_media(payload, profile, spec, item)
    _add_duration(payload, profile, spec, item, warnings)
    if payload.get("videos") and spec.duration_with_videos is not None:
        payload[spec.duration_param_name] = spec.duration_with_videos
    return payload, warnings


def is_unset(value: Any) -> bool:
    """True for a value that means "not set" rather than a real input."""
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    if isinstance(value, (list, dict, tuple)) and not value:
        return True
    return False


def encode_param(key: str, value: Any, spec: EndpointSpec) -> Any:
    """Coerce one scalar parameter to the type its catalogue entry declares."""
    if spec.is_list_param(key) and isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(spec.params.get(key), dict) and spec.params[key].get("timed_parts"):
        return _parse_timed_parts(key, str(value))
    if key == "glossaries" and spec.model == _DUBBING and isinstance(value, str):
        return _parse_glossaries(value)
    param_type = spec.param_type(key)
    if param_type == "integer":
        return _to_int(value)
    if param_type == "number":
        return _to_float(value)
    if param_type == "boolean":
        return _to_bool(value)
    if param_type == "text" and not isinstance(value, str):
        return str(value)
    return value


def _parse_timed_parts(key: str, text: str) -> list[dict]:
    """Read "start-end: words" lines into the {start, end, prompt} list WaveSpeed takes."""
    parts: list[dict] = []
    for line in filter(None, (ln.strip() for ln in text.splitlines())):
        found = _PART.fullmatch(line)
        if not found:
            raise EngineError(f"Segments '{key}': cannot read the line {line!r}; write start-end: words")
        start, end = (float(n) if "." in n else int(n) for n in found.group(1, 2))
        words = found.group(3).strip()
        if parts and start != parts[-1]["end"]:
            raise EngineError(f"Segments '{key}': the part at {start} must start where the one before ends ({parts[-1]['end']})")
        if not parts and start != 0:
            raise EngineError(f"Segments '{key}': the first part must start at 0, not {start}")
        if end <= start:
            raise EngineError(f"Segments '{key}': the part {start}-{end} must end after it starts")
        if len(words) > 200:
            raise EngineError(f"Segments '{key}': the words of the part at {start} are over 200 characters")
        parts.append({"start": start, "end": end, "prompt": words})
    if not parts:
        raise EngineError(f"Segments '{key}' need at least one timed part")
    if len(parts) > 30:
        raise EngineError(f"Segments '{key}': {len(parts)} parts; at most 30")
    return parts


def _parse_glossaries(text: str) -> list[dict]:
    """Read "term = translation" pieces (one per line or split by ";") into {source, target} pairs."""
    pairs: list[dict] = []
    for piece in filter(None, (p.strip() for p in re.split(r"[;\n]", text))):
        source, eq, target = piece.partition("=")
        if not eq or not source.strip() or not target.strip():
            raise EngineError(f"Glossaries: cannot read {piece!r}; write term = translation")
        pairs.append({"source": source.strip(), "target": target.strip()})
    if len(pairs) > 100:
        raise EngineError(f"Glossaries: {len(pairs)} pairs; at most 100")
    return pairs


def _add_media(payload: dict, profile: dict, spec: EndpointSpec, item: InputFile) -> None:
    declared = declared_media_key(profile, spec)
    if item.reference_urls:
        if spec.known and not declared:
            raise EngineError(
                f"{spec.model} takes no media input, but {item.path.name} carries "
                f"{len(item.reference_urls)} URL(s) — use a model that edits, "
                f"animates or continues them, or move them to that model's profile."
            )
        key = declared or primary_key(profile, spec)
        urls = item.reference_urls
        if spec.end_image_param and len(urls) == 2:
            payload[spec.end_image_param] = urls[1]
            urls = urls[:1]
        payload[key] = shape_media(key, urls, spec)

    for slot, urls in (item.references or {}).items():
        if urls and slot not in spec.asset_slots:
            payload[slot] = shape_media(slot, urls, spec)

    if spec.asset_slots:
        assets = [{**a, "type": slot} for slot in spec.asset_slots for a in item.references.get(slot) or ()]
        payload["assets"] = [{"id": f"{i:02d}", **a} for i, a in enumerate(assets, 1)]
    if spec.script_name_max:
        payload["name"] = item.path.stem[:spec.script_name_max]

    if spec.any_of_slots and not any(payload.get(slot) for slot in spec.any_of_slots):
        raise EngineError(
            f"{spec.model} needs one of {', '.join(spec.any_of_slots)}, but {item.path.name} "
            f"provides none"
        )

    for slot in spec.required_slots:
        if not payload.get(slot):
            raise EngineError(
                f"{spec.model} requires the '{slot}' input, but {item.path.name} "
                f"does not provide it"
            )


def _add_duration(
    payload: dict, profile: dict, spec: EndpointSpec, item: InputFile, warnings: list[str]
) -> None:
    duration = item.metadata.get("duration")
    if duration is None:
        return
    key = str(profile.get("duration_param_name") or spec.duration_param_name or "duration_seconds")
    if spec.known and not spec.declares(key):
        warnings.append(
            f"{spec.model} takes no '{key}' input — the output keeps the source length"
        )
        return
    payload[key] = encode_param(key, duration, spec)


def shape_media(key: str, urls: list[str], spec: EndpointSpec) -> str | list[str]:
    """Shape URLs for one media key.

    Array keys take the whole list. A single-URL key takes one and refuses to
    silently drop the rest — the provider can only accept one, so the media
    must never be discarded quietly.
    """
    if not urls:
        return []
    if spec.array_media(key):
        return list(urls)
    if len(urls) > 1:
        raise EngineError(
            f"Param '{key}' accepts a single media URL but {len(urls)} were "
            f"provided — fix the markdown: {urls}"
        )
    return urls[0]


def _to_int(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return value


def _to_float(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return value


def _to_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    token = str(value).strip().lower()
    if token in _TRUE:
        return True
    if token in _FALSE:
        return False
    return value
