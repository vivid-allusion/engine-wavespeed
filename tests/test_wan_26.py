import tomllib
from pathlib import Path

DIR = Path(__file__).parent.parent / "engine_wavespeed" / "endpoints" / "VID-Models"
REQUIRED = {"text-to-video": [], "image-to-video": ["image"], "image-to-video-flash": ["image"],
            "image-to-video-pro": ["image"], "reference-to-video": ["reference_files"],
            "reference-to-video-flash": ["reference_files"], "video-extend": ["video"]}


def load(kind):
    return tomllib.loads((DIR / f"alibaba-wan-2-6-{kind}.toml").read_text())


def test_wan_26_models():
    for kind, required in REQUIRED.items():
        d = load(kind)
        assert d["endpoint"] == f"alibaba/wan-2.6/{kind}"
        assert d["category"] == "VID" and d["platform"] == "wavespeed"
        assert d["general"].get("required_slots", []) == required
        assert ("image_url_param" in d["general"]) == kind.startswith("image-to-video")
        assert ("media_lists" in d["general"]) == kind.startswith("reference-to-video")


def test_wan_26_flash_duration_is_a_range():
    p = load("image-to-video-flash")["params"]["duration"]
    assert (p["type"], p["min"], p["max"]) == ("integer", 2, 15)
