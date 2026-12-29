# engine-wavespeed

A WaveSpeedAI (https://wavespeed.ai) engine: image, video and audio models through one key, `WAVESPEED_API_KEY`.

481 models, one TOML each under `engine_wavespeed/endpoints/`, written from each model's page
(`https://wavespeed.ai/models/<id>/llms.txt`):

- pictures (`IMG-Models/`): `wavespeed-ai/z-image/turbo`, `bytedance/seedream-v4.5`, `bytedance/seedream-v4.5/edit`;
- video (`VID-Models/`): `bytedance/seedance-2.5/text-to-video`, `bytedance/seedance-2.5/image-to-video`;
- video, Kling O1 (`VID-Models/`): `kwaivgi/kling-video-o1/{text-to-video,image-to-video,reference-to-video,video-edit,video-edit-fast}`
  and `kwaivgi/kling-video-o1-std/{text-to-video,image-to-video,reference-to-video,video-edit}`;
- video, Wan 2.1 video-to-video (`VID-Models/`): `wavespeed-ai/wan-2.1/v2v-{480p,720p}` and each with `-ultra-fast`, `-lora`, `-lora-ultra-fast`;
- video, PixVerse (`VID-Models/`): `pixverse/pixverse-v6/{text-to-video,image-to-video,transition,extend}`,
  `pixverse/pixverse-v6-max/{text-to-video,image-to-video}` and `pixverse/pixverse-v5-{t2v,i2v,transition,effects}`, `pixverse/pixverse-v7/{text-to-video,image-to-video}`, and `pixverse/pixverse-{v6,v7}/reference-to-video`;
- video, Kling AI avatars and lipsync (`VID-Models/`): `kwaivgi/kling-v{1,2}-ai-avatar-{pro,standard}`, `kwaivgi/kling-lipsync/audio-to-video`;
- video, WaveSpeed swap (`VID-Models/`): `wavespeed-ai/video-{face,head,body}-swap`;
- video, Vidu (`VID-Models/`): `vidu/q2-pro/{image-to-video-fast,start-end-to-video-fast,video-extend}`, `vidu/q2-turbo/video-extend`, `vidu/q3-ad`;
- sound (`AUD-Models/`): `minimax/speech-2.6-turbo`, `elevenlabs/music-v2.5`.

A run submits once with `POST /{model_id}` (a submit is never resent, so a prediction is never charged twice), then
polls `GET /predictions/{id}/result` until `completed` and saves the files in `data.outputs`. `failed`, `cancelled`,
`timeout` and `deleted` end the take as an error; any other status, or a 429/5xx on the poll, keeps polling. A local
reference file is uploaded first (`POST /media/uploads`, then a `PUT` of its bytes without the key); a web address
passes as it is. The base URL is `https://api.wavespeed.ai/api/v3` unless a profile sets `base_url`.

MIT licence.
