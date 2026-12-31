import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine_wavespeed import Engine, InputFile  # noqa: E402
from engine_wavespeed.transport import DEFAULT_BASE_URL  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\nimage"
KEY = "ws-test-key"


class StandIn:
    """A stand-in WaveSpeed on 127.0.0.1: records every request, scripts the poll answers."""

    def __init__(self):
        self.seen = []
        self.polls = [("processing", 200), ("completed", 200)]
        self.submit_status = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, code, obj=None, raw=b""):
                data = json.dumps(obj).encode() if obj is not None else raw
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def handle_any(self, method):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.seen.append((method, self.path, dict(self.headers), body))
                host = f"http://127.0.0.1:{outer.server.server_port}"
                if method == "GET" and self.path.startswith("/files/"):
                    return self.reply(200, raw=PNG)
                if method == "GET":
                    status, code = outer.polls.pop(0) if len(outer.polls) > 1 else outer.polls[0]
                    if code != 200:
                        return self.reply(code, {"message": "busy"})
                    data = {"id": "p1", "status": status, "outputs": [f"{host}/files/out.png"],
                            "error": "flagged" if status == "failed" else ""}
                    return self.reply(200, {"code": 200, "data": data})
                if method == "PUT":
                    return self.reply(200)
                if self.path == "/media/uploads":
                    return self.reply(200, {"data": {
                        "download_url": "https://cdn.invalid/up.png",
                        "upload": {"url": f"{host}/put/1", "headers": {"Content-Type": "image/png"}}}})
                if outer.submit_status != 200:
                    return self.reply(outer.submit_status, {"message": "down"})
                self.reply(200, {"data": {"id": "p1", "status": "created"}})

            do_GET = lambda self: self.handle_any("GET")  # noqa: E731
            do_POST = lambda self: self.handle_any("POST")  # noqa: E731
            do_PUT = lambda self: self.handle_any("PUT")  # noqa: E731

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def calls(self, method):
        return [c for c in self.seen if c[0] == method]


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    stand_in = StandIn()
    yield stand_in
    stand_in.server.shutdown()


def run(server, tmp_path, model="wavespeed-ai/z-image/turbo", refs=(), key=KEY, params=None):
    profile = {"endpoint": model, "base_url": server.url, "poll_interval": 0, "retry_base_delay": 0,
               "parameters": {"output_format": "png", **(params or {})}}
    item = InputFile(path=tmp_path / "s.md", prompt="a fox", reference_urls=[str(r) for r in refs])
    return Engine(profile, tmp_path / "out", api_key=key).run([item])


def test_base_url():
    assert Engine.BASE_URL == DEFAULT_BASE_URL == "https://api.wavespeed.ai/api/v3"


def test_a_prompt_is_submitted_once_polled_until_completed_and_saved(server, tmp_path):
    out = run(server, tmp_path)
    assert out[0].status == "ok" and out[0].path.read_bytes() == PNG
    (_, path, headers, body), = server.calls("POST")
    assert path == "/wavespeed-ai/z-image/turbo" and headers["Authorization"] == f"Bearer {KEY}"
    assert json.loads(body) == {"output_format": "png", "prompt": "a fox"}
    polls = server.calls("GET")
    assert [c[1] for c in polls[:2]] == ["/predictions/p1/result"] * 2


@pytest.mark.parametrize("status", ["failed", "cancelled", "timeout", "deleted"])
def test_an_ended_prediction_is_an_error_naming_the_status(server, tmp_path, status):
    server.polls = [("processing", 200), (status, 200)]
    out = run(server, tmp_path)
    assert out[0].status == "error" and status in out[0].error_msg
    assert len(server.calls("POST")) == 1


def test_a_server_error_on_the_submit_is_never_resent(server, tmp_path):
    server.submit_status = 500
    out = run(server, tmp_path)
    assert out[0].status == "error" and len(server.calls("POST")) == 1


def test_a_429_a_503_and_an_unknown_status_on_the_poll_keep_polling(server, tmp_path):
    server.polls = [("", 429), ("", 503), ("queued", 200), ("completed", 200)]
    assert run(server, tmp_path)[0].status == "ok"
    assert len(server.calls("POST")) == 1


def test_a_local_picture_is_uploaded_without_the_key_a_web_address_is_not(server, tmp_path):
    still = tmp_path / "still.png"
    still.write_bytes(PNG)
    web = "https://pictures.invalid/end.png"
    out = run(server, tmp_path, "bytedance/seedance-2.5/image-to-video", [still, web])
    assert out[0].status == "ok"
    (_, _, ticket_headers, ticket), = server.calls("POST")[:1]
    assert json.loads(ticket) == {"filename": "still.png", "size": len(PNG), "content_type": "image/png"}
    (_, path, headers, body), = server.calls("PUT")
    assert path == "/put/1" and body == PNG and "Authorization" not in headers
    assert headers["Content-Type"] == "image/png"
    sent = json.loads(server.calls("POST")[1][3])
    assert sent["image"] == "https://cdn.invalid/up.png" and sent["last_image"] == web


def test_without_the_key_the_run_names_it_and_sends_nothing(server, tmp_path, monkeypatch):
    monkeypatch.delenv("WAVESPEED_API_KEY", raising=False)
    with pytest.raises(Exception, match="WAVESPEED_API_KEY"):
        run(server, tmp_path, key=None)
    assert server.seen == []


def test_kling_o3_pro_image_to_video_sends_the_first_and_last_frame(server, tmp_path):
    still = tmp_path / "still.png"
    still.write_bytes(PNG)
    end = "https://pictures.invalid/end.png"
    out = run(server, tmp_path, "kwaivgi/kling-video-o3-pro/image-to-video", [still, end])
    assert out[0].status == "ok"
    sent = json.loads(server.calls("POST")[1][3])
    assert sent["image"] == "https://cdn.invalid/up.png" and sent["last_image"] == end
    assert sent["prompt"] == "a fox"


def test_ditto_sends_the_picked_style_as_the_prompt_and_a_plain_clip_as_its_video(server, tmp_path):
    from engine_wavespeed.catalog import load_catalog
    from engine_wavespeed.payloads import build_input

    spec = load_catalog().get("wavespeed-ai/wan-2.1/ditto")
    item = InputFile(path=tmp_path / "a.md", prompt="free words", reference_urls=["https://x.invalid/c.mp4"])
    body, _ = build_input({}, spec, {"prompt": "Ghibli", "resolution": "480p"}, "free words", item)
    assert body == {"prompt": "Ghibli", "resolution": "480p", "video": "https://x.invalid/c.mp4"}


def test_pixverse_reference_names_the_pictures_and_v6_sends_duration_0_with_clips(server, tmp_path):
    pic = tmp_path / "lumen bottle.jpg"
    pic.write_bytes(PNG)
    clip = "https://x.invalid/c.mp4"
    out = run(server, tmp_path, "pixverse/pixverse-v6/reference-to-video", [pic])
    assert out[0].status == "ok"
    sent = json.loads(server.calls("POST")[1][3])
    assert sent["images"] == [{"image": "https://cdn.invalid/up.png", "ref_name": "lumen_bottle"}]
    from engine_wavespeed.catalog import load_catalog
    from engine_wavespeed.payloads import build_input

    item = InputFile(path=tmp_path / "a.md", prompt="p", references={"videos": [clip]})
    body, _ = build_input({}, load_catalog().get("pixverse/pixverse-v6/reference-to-video"), {"duration": 5}, "p", item)
    assert body["duration"] == 0 and body["videos"] == [clip]
    with pytest.raises(Exception, match="needs one of"):
        build_input({}, load_catalog().get("pixverse/pixverse-v7/reference-to-video"), {}, "p", InputFile(path=tmp_path / "a.md", prompt="p"))


def test_kling_effects_sends_the_uploaded_picture_and_the_effect_only(server, tmp_path):
    still = tmp_path / "still.png"
    still.write_bytes(PNG)
    out = run(server, tmp_path, "kwaivgi/kling-effects", [still],
               params={"effect_scene": "glamour_photo_shoot"})
    assert out[0].status == "ok"
    assert json.loads(server.calls("POST")[1][3]) == {
        "image": "https://cdn.invalid/up.png", "effect_scene": "glamour_photo_shoot"}


def test_kling_effects_without_a_picture_sends_nothing(server, tmp_path):
    out = run(server, tmp_path, "kwaivgi/kling-effects")
    assert out[0].status == "error" and server.seen == []


@pytest.mark.parametrize("head, ext", [
    (b"\x30\x26\xb2\x75\x8e\x66\xcf\x11", ".wma"),
    (b"\x00\x00\x00\x1cftypM4A \x00\x00\x02\x00", ".m4a"),
    (b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00", ".mp4"),
])
def test_wma_and_m4a_sound_keep_their_own_extension(head, ext):
    from engine_wavespeed.outputs import sniff_extension

    assert sniff_extension(head, "audio") == ext
