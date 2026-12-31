#!/usr/bin/env python3
"""Bring engine_wavespeed/endpoints/VID-Models up to WaveSpeed's own list of video models.

    scripts/refresh_models.py [--from DIR]

DIR holds a copy of the public list (DIR/llms.txt and DIR/models/<id>/llms.txt); without it the live list at
https://wavespeed.ai is read. New video models get a TOML, dropped ones lose theirs, and the choices, ranges and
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
VID_DIR = Path(__file__).resolve().parent.parent / "engine_wavespeed" / "endpoints" / "VID-Models"
VIDEO_CATEGORIES = {
    "image-to-video", "text-to-video", "video-to-video", "reference-to-video", "digital-human", "video-extend",
    "motion-control", "upscale-video", "video-effects", "video-object-removal", "video-background-removal",
    "video-face-swap", "audio-to-video", "video-tools", "video-dubbing", "video-to-audio",
}
# These send back sound or masks, not a video; the sound ones live in AUD-Models.
NOT_OFFERED = {
    "elevenlabs/dubbing", "elevenlabs/dubbing-v2", "elevenlabs/dubbing-v2.5", "bytedance/seed-audio-1.5/video-to-audio",
    "sonilo/v1/video-to-sfx", "wavespeed-ai/sam3-video-rle",
}
MEDIA_NAME = re.compile(r"image|video|audio|mask|file|music|tool|scene|character|background|keyframes")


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
        inputs[head.group(1)] = p
    return model, category, inputs


def read_list(source):
    """{model id: (index title, inputs)} for every video model WaveSpeed lists."""
    index = read(source, "docs/llms.txt" if source is None else "llms.txt")
    found = {}
    for title, path in re.findall(r"\[([^\]]*?)(?: API Documentation)?\]\(https://wavespeed\.ai/docs/docs-api/(.+?)\.md\)", index):
        try:
            model, category, inputs = parse_page(read(source, f"models/{path}/llms.txt"))
        except (FileNotFoundError, AttributeError):
            continue
        if category in VIDEO_CATEGORIES and model not in NOT_OFFERED:
            found[model] = (title, inputs)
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


def new_toml(model, title, inputs):
    slug = re.sub(r"[/.]", "-", model)
    media = [k for k, p in inputs.items() if MEDIA_NAME.search(k) and p["type"] in ("string", "array of string")
             and "options" not in p]
    lists = [k for k in media if inputs[k]["type"] != "string"]
    prompt = inputs.get("prompt")
    g = {"kind": "video", "prompt": ("required" if prompt["required"] else "optional") if prompt else "none"}
    if single := [k for k in media if k not in lists]:
        g["image_url_param"] = single[0]
    if "last_image" in media and "image" in media:
        g["end_image_param"] = "last_image"
    if "duration" in inputs:
        g["duration_param_name"] = "duration"
    if media:
        g["slots"] = media
    if required := [k for k in media if inputs[k]["required"]]:
        g["required_slots"] = required
    if lists:
        g["media_lists"] = lists
    d = {"id": slug, "label": f"{title} (WaveSpeed)", "category": "VID", "platform": "wavespeed", "endpoint": model,
         "general": g, "params": {}}
    for k, s in inputs.items():
        if k == "prompt" or k in media:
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
        if p["type"] == "select":
            p["options"] = [{"value": o, "label": str(o)} for o in opts]
        elif contiguous:
            p["min"], p["max"] = min(opts), max(opts)
        elif "min" in s:
            p["min"], p["max"] = s["min"], s["max"]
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
            p["min"], p["max"] = s["min"], s["max"]
        if "default" in s and "default" in p:
            p["default"] = s["default"]
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="source", type=Path, help="a saved copy of WaveSpeed's list")
    wanted = read_list(ap.parse_args().source)
    have = {}
    for f in VID_DIR.glob("*.toml"):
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
        d = new_toml(model, title, inputs)
        (VID_DIR / f"{d['id']}.toml").write_text(render(d), encoding="utf-8")
        print("added", model)


if __name__ == "__main__":
    sys.exit(main())
