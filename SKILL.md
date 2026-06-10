---
name: comfy-workflow
description: Author and run ComfyUI workflows. Build a valid API-format prompt JSON (txt2img, img2img, upscale, LoRA, video, etc.), discover available nodes/models from the live server, validate it, queue it to a running ComfyUI server, and download the output images/video/audio. Use whenever the user wants to create, run, debug, or generate something with a ComfyUI workflow / node graph.
---

# ComfyUI workflow

Build and execute ComfyUI workflows end-to-end against a running server. All work goes
through `comfy.py` (stdlib-only Python, no installs) in this skill directory.

## Workflow (follow in order)

1. **Check the server.** `python comfy.py stats`. If unreachable, tell the user to run
   `python main.py` in their ComfyUI dir, or set `$COMFY_HOST` (default `127.0.0.1:8188`).

2. **See what's installed.** `python comfy.py models` lists available checkpoints, VAEs,
   LoRAs, etc. **Never assume a model name** — use one the server reports. If none are
   installed, say so and either point the user to put weights in `ComfyUI/models/...` or
   use API/cloud nodes (`python comfy.py nodes` and look under `api node/...`).

3. **Discover the nodes you need.** Don't guess class names or inputs:
   - `python comfy.py nodes <keyword>` — find node class_types (e.g. `nodes flux`).
   - `python comfy.py schema <Node> [<Node> ...]` — exact inputs, defaults, combo
     choices, and the ordered output slots you wire to.

4. **Write the workflow JSON** in **API format** — a flat map of
   `{"id": {"class_type": ..., "inputs": {...}}}` where link inputs are
   `["source_id", output_index]`. Include an output node (e.g. `SaveImage`). See
   `reference.md` for the format, the canonical txt2img skeleton, and common variations
   (img2img, LoRA, upscale, SDXL, Flux/Wan/Qwen, API nodes). Save it to a file.

   **Start from a known-good example when possible.** `examples/` holds validated
   API-format reference workflows (SD1.5, SDXL-Turbo, Flux, SD3.5, HiDream, Wan/LTXV
   video) — copy the closest one and adjust prompts/models/dims. They show exactly how
   each model family wires its loaders and sampler.

   **Converting an existing UI workflow:** if the user hands you a workflow they exported
   from the canvas (a `nodes`/`links` graph) or points at a template, run
   `python comfy.py convert graph.json` → it emits API format and validates. It converts
   classic local-generation graphs reliably and **refuses (rather than silently
   mis-maps)** workflows with subgraphs, reroutes, or V3 dynamic-combo nodes (Nano Banana,
   ElevenLabs, etc.) — for those, have the user use ComfyUI's **File → Export (API)**.

5. **Validate, then run.**
   - `python comfy.py run wf.json --validate-only` — check wiring; prints per-node errors.
   - `python comfy.py run wf.json -o out/` — queue, wait, and download outputs; prints the
     saved file paths. Read the errors literally and fix the named node/input.

6. **Show the result.** Report the saved output path(s). Randomize `seed` on re-runs
   (ComfyUI skips re-executing an identical graph).

## Inputs / images

To use a source image (img2img, inpaint, controlnet): `python comfy.py upload pic.png`
prints the name to reference as `LoadImage`'s `image` input.

## Key facts

- **API format ≠ UI graph format.** The editor's `nodes`/`links` JSON is for the canvas;
  `run` rejects it. Use **File → Export (API)** in ComfyUI, or build the flat map directly.
- A workflow only executes the subgraph feeding an output node — always include one.
- Checkpoint loaders output `[0] MODEL, [1] CLIP, [2] VAE`. Match the output index when wiring.
- Combo inputs (sampler_name, scheduler, ckpt_name, ...) must exactly match a listed choice
  from `schema`/`models`.
- **450+ official template workflows** ship with ComfyUI (UI format) — a goldmine of
  correct wiring for every model family. Find them via the installed package:
  `python3 -c "import glob,importlib.util as u; print('\n'.join(glob.glob(__import__('os').path.dirname(u.find_spec('comfyui_workflow_templates_media_image').origin)+'/templates/*.json')))"`
  or the `comfyui_workflow_templates_media_{image,video,other,api}` packages. Pick the
  template matching the user's goal, `convert` it (or mirror its graph), swap in installed
  models. `ComfyUI/blueprints/*.json` is another local set.
- **V3 / dynamic nodes & subgraphs**: newer API-provider nodes use dynamic combos whose
  widget layout isn't in `/object_info`, and recent templates use subgraphs (UUID node
  types). `convert` refuses these on purpose — use **File → Export (API)** from the UI.

See `reference.md` for full details and copy-paste skeletons; see `examples/` for runnable
reference workflows.
