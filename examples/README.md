# Reference workflows (API format)

Validated conversions of official ComfyUI templates, ready to `run` once the
matching models are installed. Use them as wiring references for new workflows.
Replace model filenames (ckpt_name/unet_name/vae_name/clip_name) with ones from
`python comfy.py models`, and randomize the KSampler `seed`.

- **sd15_txt2img.json** (7 nodes) — SD1.5 txt2img: CheckpointLoaderSimple -> CLIP x2 -> KSampler -> VAEDecode -> SaveImage
- **sdxl_turbo_txt2img.json** (9 nodes) — SDXL-Turbo 1-step txt2img (SDTurboScheduler + KSamplerSelect/SamplerCustom)
- **flux_schnell_txt2img.json** (7 nodes) — Flux Schnell: UNETLoader + DualCLIPLoader + VAELoader, no negative (FluxGuidance)
- **sd35_txt2img.json** (7 nodes) — SD3.5 txt2img with TripleCLIPLoader
- **hidream_txt2img.json** (10 nodes) — HiDream i1 txt2img (quad CLIP)
- **wan_text_to_video.json** (11 nodes) — Wan 2.1 text-to-video
- **ltxv_text_to_video.json** (12 nodes) — LTX-Video text-to-video
