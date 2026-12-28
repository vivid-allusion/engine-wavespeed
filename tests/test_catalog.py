import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine_wavespeed import list_standby_profiles, metadata  # noqa: E402
from engine_wavespeed.catalog import load_catalog  # noqa: E402

MODELS = {
    "IMG": {"wavespeed-ai/z-image/turbo", "bytedance/seedream-v4.5", "bytedance/seedream-v4.5/edit"},
    "VID": {"bytedance/seedance-2.5/text-to-video", "bytedance/seedance-2.5/image-to-video"},
    "AUD": {"minimax/speech-2.6-turbo", "elevenlabs/music-v2.5"},
}


def test_the_seven_models_are_async_with_a_standby_profile_each():
    specs = {s.model: s for s in load_catalog().specs()}
    assert set(specs) == set().union(*MODELS.values())
    for category, models in MODELS.items():
        for model in models:
            assert specs[model].category == category and specs[model].label.endswith("(WaveSpeed)")
    assert len(list_standby_profiles()) == len(specs)


def test_speech_has_its_words_in_text_and_the_17_system_voices():
    spec = load_catalog().get("minimax/speech-2.6-turbo")
    assert spec.prompt_param == "text" and len(spec.params["voice_id"]["options"]) == 17


def test_identity():
    assert (metadata.PROVIDER_NAME, metadata.PLATFORM, metadata.API_KEY_ENV_VAR) == (
        "WaveSpeed", "wavespeed", "WAVESPEED_API_KEY")
