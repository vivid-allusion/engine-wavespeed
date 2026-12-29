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
    assert set().union(*MODELS.values()) <= set(specs)
    for category, models in MODELS.items():
        for model in models:
            assert specs[model].category == category and specs[model].label.endswith("(WaveSpeed)")
    assert len(list_standby_profiles()) == 25


def test_speech_has_its_words_in_text_and_the_17_system_voices():
    spec = load_catalog().get("minimax/speech-2.6-turbo")
    assert spec.prompt_param == "text" and len(spec.params["voice_id"]["options"]) == 17


def test_identity():
    assert (metadata.PROVIDER_NAME, metadata.PLATFORM, metadata.API_KEY_ENV_VAR) == (
        "WaveSpeed", "wavespeed", "WAVESPEED_API_KEY")


def test_the_nine_kling_o1_models_are_video_with_a_choice_of_5_or_10_seconds_for_text():
    specs = {s.model: s for s in load_catalog().specs()}
    o1 = {m for m in specs if m.startswith("kwaivgi/kling-video-o1")}
    assert len(o1) == 9
    assert all(specs[m].category == "VID" and specs[m].label.endswith("(WaveSpeed)") for m in o1)
    duration = specs["kwaivgi/kling-video-o1/text-to-video"].params["duration"]
    assert duration["type"] == "select" and [o["value"] for o in duration["options"]] == [5, 10]


def test_the_video_outpainter_and_fps_increaser_take_a_clip_and_their_own_settings():
    specs = {s.model: s for s in load_catalog().specs()}
    outpainter = specs["wavespeed-ai/video-outpainter"]
    assert set(outpainter.params) == {"aspect_ratio", "target_resolution", "seed"}
    assert outpainter.params["aspect_ratio"]["default"] == "auto"
    assert outpainter.params["target_resolution"]["default"] == "720p"
    assert "default" not in outpainter.params["seed"]
    assert not specs["wavespeed-ai/video-fps-increaser"].params


EFFECTS = ['glamour_photo_shoot',
    'box_of_joy',
    'first_toast_of_the_year',
    'my_santa_pic',
    'santa_gift',
    'steampunk_christmas',
    'snowglobe',
    'ornament_crash',
    'santa_express',
    'instant_christmas',
    'coronation_of_frost',
    'building_sweater',
    'spark_in_the_snow',
    'scarlet_and_snow',
    'bullet_time_lite',
    'jumping_ginger_joy',
    'pure_white_wings',
    'black_wings',
    'golden_wing',
    'pink_pink_wings',
    'venomous_spider',
    'throne_of_king',
    'luminous_elf',
    'woodland_elf',
    'guardian_spirit',
    'swish_swish',
    'snowboarding',
    'witch_transform',
    'vampire_transform',
    'pumpkin_head_transform',
    'demon_transform',
    'mummy_transform',
    'zombie_transform',
    'cute_pumpkin_transform',
    'halloween_escape',
    'running_man',
    '3d_cartoon_2',
    'surfsurf',
    'skateskate',
    'pet_dance',
    'pet_moto_rider',
    'swing_swing',
    'day_to_night',
    'palm_sized_figure_pro',
    'korean_baseball',
    'f1_live',
    'football_live',
    'tennis_trend',
    'red_card_sent_off',
    'air_dunk',
    'martial_meow',
    'magic_world_vlog',
    'spielberg_transition',
    'landmark_reveal',
    'bullet_time_360',
    'flash_ride',
    'magic_carpet_ride',
    'return_of_the_king',
    'dance_with_dragon',
    'bloodline_dance',
    'sassy_shake',
    'twist_shake',
    'get_rich_quick',
    'make_it_rain',
    'skyfall',
    'surprise_bouquet',
    'happy_birthday']


def test_kling_effects_takes_a_picture_and_one_of_67_effects():
    spec = load_catalog().get("kwaivgi/kling-effects")
    assert spec.category == "VID" and spec.prompt_never
    effect = spec.params["effect_scene"]
    assert [o["value"] for o in effect["options"]] == EFFECTS and effect["default"] == "glamour_photo_shoot"
