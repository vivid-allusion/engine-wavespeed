"""What the conformance suite needs from WaveSpeed: its prediction envelopes, faked."""

from __future__ import annotations

from engine_conformance import Behaviours, Call, Connector, Provider


class WaveSpeedConnector(Connector):
    package = "engine_wavespeed"

    #: Every model takes a prompt, so there is no prompt_optional or prompt_none entry.
    entries = {
        "text_to_image": "IMG-Models/seedream-v4-5.toml",
        "image_to_video": "VID-Models/seedance-2-5-image-to-video.toml",
    }

    provider_modules = ()
    supports_polling = True

    def install(self, monkeypatch, behaviours: Behaviours) -> Provider:
        provider = Provider()
        state = {"submit": list(behaviours.submit_errors), "polls": 0}

        class FakeClient:
            def request_json(self, method, path, payload=None):
                if method == "POST":
                    provider.calls.append(Call(kind="submit", payload={**payload, "model": path}, path=path))
                    if behaviours.submit_error is not None:
                        raise behaviours.submit_error
                    if state["submit"]:
                        raise state["submit"].pop(0)
                    return {"data": {"id": "job-1", "status": "created"}}

                provider.calls.append(Call(kind="poll", path=path))
                if behaviours.poll_error is not None:
                    raise behaviours.poll_error
                statuses = behaviours.poll_statuses
                status = statuses[min(state["polls"], len(statuses) - 1)]
                state["polls"] += 1
                status = {"running": "processing", "succeeded": "completed"}.get(status, status)
                return {"data": {"id": "job-1", "status": status, "outputs": list(behaviours.result_urls)}}

            def download(self, url):
                provider.downloads.append(url)
                provider.calls.append(Call(kind="download", url=url))
                if behaviours.download_error is not None:
                    raise behaviours.download_error
                return behaviours.result_bytes

        fake = FakeClient()
        monkeypatch.setattr(self.engine_class(), "_client", lambda _self: fake)
        return provider
