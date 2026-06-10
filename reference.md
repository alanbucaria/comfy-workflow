# ComfyUI workflow reference

## The API ("prompt") format

ComfyUI executes a **flat JSON map** of nodes. This is what `POST /prompt` accepts
and what the editor's **File → Export (API)** produces. It is NOT the same as the
UI graph format (which has top-level `nodes`/`links` arrays — that one is for the
editor only and `comfy.py run` will reject it).

```json
{
  "<node_id>": {
    "class_type": "<NodeClassName>",
    "inputs": {
      "<widget_input>": <literal value>,
      "<link_input>": ["<source_node_id>", <output_index>]
    }
  }
}
```

Rules:
- `node_id` is any unique string (people use "3", "4", ... but any string works).
- **Widget inputs** (numbers, strings, combo choices) are literal values.
- **Link inputs** are a 2-element array `["source_node_id", output_slot_index]`.
  The index is the position in the source node's `output` list (0-based).
- Every required input must be present. Validation runs server-side; `comfy.py run`
  surfaces the exact `node_errors`.
- A workflow only runs the subgraph feeding an **output node** (`output_node: true`,
  e.g. `SaveImage`, `PreviewImage`, `SaveAudio`, `VHS_VideoCombine`). Include at
  least one, or nothing executes.

## Discovering nodes (don't guess — query the live server)

There are ~770 nodes and the set depends on installed custom nodes. Always discover:

```bash
python comfy.py nodes <substr>          # find class_types by keyword
python comfy.py nodes --category        # browse everything grouped
python comfy.py schema KSampler VAEDecode CLIPTextEncode   # exact inputs/outputs
python comfy.py models                  # what checkpoints/vae/loras are installed
```

`schema` tells you each input's type, defaults, min/max, and combo choices, plus the
ordered output slots (so you know the index to wire). Combo inputs (sampler_name,
scheduler, ckpt_name, ...) must use one of the listed choices exactly.

## Canonical txt2img skeleton (SD1.5 / SDXL checkpoint)

Wire: CheckpointLoader → (CLIP encode ×2, EmptyLatent) → KSampler → VAEDecode → SaveImage.
A checkpoint loader has 3 outputs: `[0] MODEL, [1] CLIP, [2] VAE`.

```json
{
  "4": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "<from `models checkpoints`>"}},
  "5": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
  "6": {"class_type": "CLIPTextEncode", "inputs": {"text": "<positive prompt>", "clip": ["4", 1]}},
  "7": {"class_type": "CLIPTextEncode", "inputs": {"text": "<negative prompt>", "clip": ["4", 1]}},
  "3": {"class_type": "KSampler", "inputs": {
          "seed": 12345, "steps": 20, "cfg": 7.0,
          "sampler_name": "euler", "scheduler": "normal", "denoise": 1.0,
          "model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["5", 0]}},
  "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
  "9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0], "filename_prefix": "out"}}
}
```

## Common variations

- **img2img**: replace `EmptyLatentImage` with `LoadImage → VAEEncode` and set KSampler
  `denoise` to ~0.4–0.75. Upload the source first: `python comfy.py upload pic.png`,
  then use the printed name as `LoadImage.image`.
- **SDXL** uses the same skeleton; just pick an SDXL checkpoint and 1024×1024 latent.
- **Diffusion-model checkpoints** (Flux, SD3, Wan, Qwen, etc.) usually split the loaders:
  `UNETLoader` + `DualCLIPLoader`/`CLIPLoader` + `VAELoader`, often with model-specific
  guidance/sampler nodes. Discover with `nodes flux` / `nodes wan` and read schemas;
  the official template workflows in `ComfyUI/blueprints/*.json` (UI format) show the
  node wiring to mirror.
- **LoRA**: insert `LoraLoader` between checkpoint and sampler — it takes MODEL+CLIP in,
  emits MODEL+CLIP out; rewire both.
- **Upscale**: `UpscaleModelLoader` + `ImageUpscaleWithModel`, or a second low-denoise
  KSampler pass (hires fix).
- **API / cloud nodes** (no local weights needed): `nodes` then look in categories under
  `api node/...` (e.g. Nano Banana, Seedance). These call the Comfy API and need an
  account/key configured in the server.

## Running

```bash
python comfy.py run workflow.json -o out/           # queue, wait, download outputs
python comfy.py run workflow.json --validate-only   # check wiring without executing
```

`run` polls `/history/<prompt_id>` until done, then downloads every output file via
`/view` into the output dir. On validation failure it prints the per-node errors and
exits non-zero. Randomize `seed` between runs (ComfyUI caches identical graphs and
won't re-execute an unchanged prompt).

## UI-graph format and converting to API

The editor saves/exports a **UI graph**: top-level `nodes` (each with `type`,
`widgets_values`, `inputs`/`outputs` slots), `links` (`[id, src_node, src_slot,
dst_node, dst_slot, type]`), `groups`, and optionally `definitions.subgraphs`. This is
what the 450+ shipped templates and dragged-in PNGs use — NOT what `/prompt` runs.

`python comfy.py convert graph.json` turns it into API format by walking each node's
`input_order` from `/object_info`: connected slots become `[src, slot]` links; remaining
positions consume `widgets_values` in order. Two non-obvious rules it handles:
- an input with `control_after_generate: true` (e.g. KSampler `seed`) is followed by an
  extra `widgets_values` entry (the control mode like `"randomize"`) that must be skipped;
- combos are `["COMBO", {options:[...]}]` (V3 schema) or a legacy inline list — both are
  widgets that consume a value.

It **refuses** (instead of silently mis-mapping) when it can't be sure: subgraphs, UUID
node types, `Reroute` nodes, dynamic combos (`*DYNAMIC*` types like Nano Banana /
ElevenLabs / Kling provider nodes), or any leftover unmapped widget values. For those,
use ComfyUI's **File → Export (API)** — the frontend is the source of truth.

## Template library (learn from real workflows)

ComfyUI ships hundreds of official templates as UI graphs, split across pip packages
`comfyui_workflow_templates_media_{image,video,other,api}` (under their `templates/`
dirs). They're the best reference for wiring any model family. The `examples/` dir in
this skill contains a few already converted to validated API format (SD1.5, SDXL-Turbo,
Flux Schnell, SD3.5, HiDream, Wan, LTXV). Model-family notes learned from them:
- **SD1.5 / SDXL**: `CheckpointLoaderSimple` (MODEL/CLIP/VAE) → CLIP ×2 → `KSampler` →
  `VAEDecode`. SDXL-Turbo uses `SamplerCustom` + `SDTurboScheduler`, cfg≈1, 1 step.
- **Flux**: either an fp8 `CheckpointLoaderSimple` or split `UNETLoader` +
  `DualCLIPLoader` (clip_l + t5) + `VAELoader`; latent is `EmptySD3LatentImage`; cfg=1,
  guidance via `FluxGuidance`; the "negative" CLIPTextEncode is empty.
- **SD3.5**: `TripleCLIPLoader`; **HiDream**: quad CLIP loader.
- **Wan / LTXV / Hunyuan video**: model-specific latent + sampler nodes feeding a
  `VAEDecode` → `SaveVideo`/`VHS_VideoCombine`. Convert a template to see exact wiring.

## Server

Address is `$COMFY_HOST` (default `127.0.0.1:8188`). Start the server from the ComfyUI
dir with `python main.py`. Key endpoints used: `GET /object_info[/<class>]`,
`GET /system_stats`, `POST /prompt`, `GET /history/<id>`, `GET /view`, `POST /upload/image`.
```
