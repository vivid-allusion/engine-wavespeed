#!/usr/bin/env python3
"""Bring IMG-Models, VID-Models and AUD-Models in engine_wavespeed/endpoints up to WaveSpeed's own list of picture,
video and sound models.

    scripts/refresh_models.py [--from DIR]

DIR holds a copy of the public list (DIR/llms.txt and DIR/models/<id>/llms.txt); without it the live list at
https://wavespeed.ai is read. New models get a TOML, dropped ones lose theirs, and the choices, ranges and
defaults of the others follow WaveSpeed. A file whose content did not change is not written.
"""
import argparse
import json
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

SITE = "https://wavespeed.ai"
ENDPOINTS = Path(__file__).resolve().parent.parent / "engine_wavespeed" / "endpoints"
VIDEO_CATEGORIES = {
    "image-to-video", "text-to-video", "video-to-video", "reference-to-video", "digital-human", "video-extend",
    "motion-control", "upscale-video", "video-effects", "video-object-removal", "video-background-removal",
    "video-face-swap", "audio-to-video", "video-tools", "video-dubbing", "video-to-audio",
}
PICTURE_CATEGORIES = {
    "text-to-image", "image-to-image", "image-tools", "upscale-image", "image-effects", "image-background-removal",
    "image-object-removal", "image-face-swap",
}
SOUND_CATEGORIES = {
    "text-to-speech", "ai-music", "sound-effects", "speech-to-speech", "music-editing", "audio-to-audio", "audio-tools",
}
# WaveSpeed files these under video, but they send back sound.
SOUND_FROM_VIDEO = {
    "elevenlabs/dubbing", "elevenlabs/dubbing-v2", "elevenlabs/dubbing-v2.5", "bytedance/seed-audio-1.5/video-to-audio",
    "sonilo/v1/video-to-sfx",
}
# These send back masks, text or an upload id.
NOT_OFFERED = {"wavespeed-ai/sam3-video-rle", "wavespeed-ai/sam3-image-rle", "elevenlabs/forced-alignment",
               "mureka-ai/create-upload-id"}
MEDIA_NAME = re.compile(r"image|video|audio|mask|file|music|tool|scene|character|background|keyframes|midi")
# WaveSpeed requires a voice description and gives no default; this is the one its other voice-design models start with.
VOICE_DESCRIPTION = "A warm, calm middle-aged woman with a soft, steady voice"


def read(source, path):
    if source is None:
        try:
            with urllib.request.urlopen(f"{SITE}/{path}", timeout=60) as r:
                return r.read().decode("utf-8")
        except OSError as e:
            sys.exit(f"cannot read {SITE}/{path}: {e}")
    return (source / path).read_text(encoding="utf-8")


def literal(s):
    try:
        return json.loads(s)
    except ValueError:
        return s


def parse_page(text):
    model = re.search(r"\*\*Model ID\*\*: `([^`]+)`", text).group(1)
    category = (re.search(r"\*\*Category\*\*: (\S+)", text) or [None, None])[1]
    schema = text.split("### Input Schema", 1)[-1].split("**Required Parameters Example**", 1)[0]
    inputs = {}
    for block in re.split(r"\n(?=- \*\*`)", schema):
        head = re.match(r"- \*\*`([^`]+)`\*\* \(`([^`]+)`, _(required|optional)_\)", block)
        if not head:
            continue
        p = {"type": head.group(2), "required": head.group(3) == "required"}
        if m := re.search(r"^  - Default: `(.*)`\s*$", block, re.M):
            p["default"] = literal(m.group(1))
        if m := re.search(r"^  - Options: (.*)$", block, re.M):
            p["options"] = json.loads("[" + m.group(1) + "]")
        if m := re.search(r"^  - Range: `([^`]+)` to `([^`]+)`", block, re.M):
            p["min"], p["max"] = literal(m.group(1)), literal(m.group(2))
        if m := re.search(r"^  - Range: at least `([^`]+)`\s*$", block, re.M):
            p["min"] = literal(m.group(1))
        inputs[head.group(1)] = p
    return model, category, inputs


def read_list(source):
    """{"IMG", "VID" or "AUD": {model id: (index title, inputs)}} for every picture, video and sound model listed."""
    index = read(source, "docs/llms.txt" if source is None else "llms.txt")
    found = {"IMG": {}, "VID": {}, "AUD": {}}
    for title, path in re.findall(r"\[([^\]]*?)(?: API Documentation)?\]\(https://wavespeed\.ai/docs/docs-api/(.+?)\.md\)", index):
        try:
            model, category, inputs = parse_page(read(source, f"models/{path}/llms.txt"))
        except (FileNotFoundError, AttributeError):
            continue
        if model in NOT_OFFERED:
            continue
        if category in SOUND_CATEGORIES or model in SOUND_FROM_VIDEO:
            found["AUD"][model] = (title, inputs)
        elif category in VIDEO_CATEGORIES:
            found["VID"][model] = (title, inputs)
        elif category in PICTURE_CATEGORIES:
            found["IMG"][model] = (title, inputs)
    return found


# --- writing TOML in the catalogue's own layout

def q(v):
    return json.dumps(v, ensure_ascii=False)


def words(name):
    return name.replace("_", " ").title()


def render(d):
    out = [f'{k} = {q(d[k])}' for k in ("id", "label", "category", "platform", "endpoint", "description") if k in d]
    out += ["", "[general]"]
    out += [f"{k} = {q(v)}" for k, v in d["general"].items()]
    for name, p in d.get("params", {}).items():
        out += ["", f"[params.{name}]"]
        for k, v in p.items():
            if k == "options":
                out.append("options = [")
                out += [f"  {{ value = {q(o['value'])}, label = {q(o['label'])} }}," for o in v]
                out.append("]")
            else:
                out.append(f"{k} = {q(v)}")
    return "\n".join(out) + "\n"


def new_toml(category, model, title, inputs):
    slug = re.sub(r"[/.]", "-", model)
    media = [k for k, p in inputs.items() if MEDIA_NAME.search(k) and p["type"] in ("string", "array of string")
             and "options" not in p and "default" not in p]
    lists = [k for k in media if inputs[k]["type"] != "string"]
    sound = category == "AUD"
    # a sound model's main words are the ones it cannot do without: a script, a prompt or lyrics
    names = [k for k in (("text", "prompt", "lyrics") if sound else ("prompt",)) if k in inputs]
    main_words = next((k for k in names if inputs[k]["required"]), names[0] if names else None)
    g = {"kind": {"IMG": "image", "VID": "video", "AUD": "audio"}[category],
         "prompt": ("required" if inputs[main_words]["required"] else "optional") if main_words else "none"}
    if main_words and main_words != "prompt":
        g["prompt_param"] = main_words
    if single := [k for k in media if k not in lists]:
        g["image_url_param"] = single[0]
    if "last_image" in media and "image" in media:
        g["end_image_param"] = "last_image"
    if "duration" in inputs and category == "VID":
        g["duration_param_name"] = "duration"
    if media:
        g["slots"] = media
    if required := [k for k in media if inputs[k]["required"]]:
        g["required_slots"] = required
    if lists:
        g["media_lists"] = lists
    d = {"id": slug, "label": f"{title} (WaveSpeed)", "category": category, "platform": "wavespeed", "endpoint": model,
         "general": g, "params": {}}
    for k, s in inputs.items():
        if k == main_words or k in media:
            continue
        p = {"label": words(k)}
        opts = s.get("options")
        contiguous = opts and all(isinstance(o, int) for o in opts) and sorted(opts) == list(range(min(opts), max(opts) + 1))
        if opts and not contiguous:
            p["type"] = "select"
        else:
            p["type"] = {"string": "text", "array of string": "text", "integer": "integer", "number": "number",
                         "boolean": "boolean"}.get(s["type"], "text")
        if s["type"] == "array of string" and "options" not in s:
            p["list"] = True
        if "default" in s:
            p["default"] = s["default"]
        elif sound and s["required"] and opts:
            p["default"] = opts[0]
        elif sound and s["required"] and k == "voice_description":
            p["default"] = VOICE_DESCRIPTION
        if p["type"] == "select":
            p["options"] = [{"value": o, "label": str(o)} for o in opts]
        elif contiguous:
            p["min"], p["max"] = min(opts), max(opts)
        elif "min" in s:
            p.update((r, s[r]) for r in ("min", "max") if r in s)
        d["params"][k] = p
    return d


def update(d, inputs):
    """d with the choices, ranges and defaults WaveSpeed gives now; settings it no longer takes are removed."""
    for k in list(d.get("params", {})):
        s, p = inputs.get(k), d["params"][k]
        if s is None:
            del d["params"][k]
            continue
        opts = s.get("options")
        if opts and p.get("options"):
            # WaveSpeed's list has stray spaces round some values; they are not part of the choice
            now = [v.strip() if isinstance(v, str) else v for v in opts]
            old = {o["value"]: o for o in p["options"]}
            p["options"] = [o for o in p["options"] if o["value"] in now] + \
                [{"value": v, "label": str(v)} for v in now if v not in old]
        elif opts and "min" in p and all(isinstance(o, int) for o in opts):
            p["min"], p["max"] = min(opts), max(opts)
        if "min" in s and "min" in p:
            p.update((r, s[r]) for r in ("min", "max") if r in s)
        if "default" in s and "default" in p:
            p["default"] = s["default"]
    return d


def refresh(category, wanted):
    folder = ENDPOINTS / f"{category}-Models"
    have = {}
    for f in folder.glob("*.toml"):
        have[tomllib.loads(f.read_text(encoding="utf-8"))["endpoint"]] = f
    for model, f in sorted(have.items()):
        if model not in wanted:
            f.unlink()
            print("dropped", model)
            continue
        old = tomllib.loads(f.read_text(encoding="utf-8"))
        new = update(tomllib.loads(f.read_text(encoding="utf-8")), wanted[model][1])
        if new != old:
            f.write_text(render(new), encoding="utf-8")
            print("updated", model)
    for model, (title, inputs) in sorted(wanted.items()):
        if model in have:
            continue
        d = new_toml(category, model, title, inputs)
        (folder / f"{d['id']}.toml").write_text(render(d), encoding="utf-8")
        print("added", model)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="source", type=Path, help="a saved copy of WaveSpeed's list")
    for category, wanted in read_list(ap.parse_args().source).items():
        refresh(category, wanted)


if __name__ == "__main__":
    sys.exit(main())
