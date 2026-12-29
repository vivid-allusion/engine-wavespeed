# engine-wavespeed

> **Unofficial.** This is an independent, open-source client for WaveSpeedAI's documented API. WaveSpeedAI did not make it and does not endorse or sponsor it, and we are not affiliated with WaveSpeedAI. The engine is named after the service it connects to. WaveSpeedAI and the model names used here belong to their owners. You use WaveSpeedAI with your own account and your own key, under WaveSpeedAI's own terms.
>
> WaveSpeedAI's terms (dated 1 November 2026) say that you are responsible for complying with each model owner's own terms, and that WaveSpeedAI is not a party to those terms.

A WaveSpeedAI (https://wavespeed.ai) engine: image, video and audio models through one key, `WAVESPEED_API_KEY`.

1,090 models, one TOML each under `engine_wavespeed/endpoints/`, written from each model's page
(`https://wavespeed.ai/models/<id>/llms.txt`):

- pictures (`IMG-Models/`): 381;
- video (`VID-Models/`): 613;
- sound (`AUD-Models/`): 96.

A run submits once with `POST /{model_id}` (a submit is never resent, so a prediction is never charged twice), then
polls `GET /predictions/{id}/result` until `completed` and saves the files in `data.outputs`. `failed`, `cancelled`,
`timeout` and `deleted` end the take as an error; any other status, or a 429/5xx on the poll, keeps polling. A local
reference file is uploaded first (`POST /media/uploads`, then a `PUT` of its bytes without the key); a web address
passes as it is. The base URL is `https://api.wavespeed.ai/api/v3` unless a profile sets `base_url`.

MIT licence.
