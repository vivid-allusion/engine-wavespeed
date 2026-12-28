import tomllib
from pathlib import Path

DIR = Path(__file__).parent.parent / "engine_wavespeed" / "endpoints" / "VID-Models"
KINDS = ["text-to-video", "image-to-video", "reference-to-video", "video-edit",
         "video-extend", "motion-control", "talking-avatar"]
REQUIRED = {"image-to-video": ["image"], "video-edit": ["video"], "video-extend": ["video"],
            "motion-control": ["video"], "talking-avatar": ["image", "audio"]}
RESOLUTIONS = {
    "bytedance/seedance-2.6": ["720p", "1080p", "4k"],
    "bytedance/seedance-2.6-flash": ["480p", "720p", "1080p"],
}


def load(model, kind):
    found = [tomllib.loads(f.read_text()) for f in DIR.glob("*.toml")
             if f'endpoint = "{model}/{kind}"' in f.read_text()]
    assert len(found) == 1
    return found[0]


def test_seedance_26_models():
    for model, resolutions in RESOLUTIONS.items():
        for kind in KINDS:
            d = load(model, kind)
            assert d["category"] == "VID" and d["platform"] == "wavespeed"
            assert d["general"].get("required_slots", []) == REQUIRED.get(kind, [])
            options = [o["value"] for o in d["params"]["resolution"]["options"]]
            if kind == "talking-avatar":
                assert options == (["720p"] if model == "bytedance/seedance-2.6" else ["480p", "720p"])
            elif kind == "motion-control" and model == "bytedance/seedance-2.6":
                assert options == ["720p", "1080p"]
            else:
                assert options == resolutions


def test_seedance_26_image_to_video_first_frame():
    for model in RESOLUTIONS:
        g = load(model, "image-to-video")["general"]
        assert g["slots"] == ["image"]
        assert g["image_url_param"] == "image" and g["end_image_param"] == "last_image"
