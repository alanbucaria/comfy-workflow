#!/usr/bin/env python3
"""
comfy.py — stdlib-only CLI for authoring and running ComfyUI API-format workflows.

No third-party dependencies (urllib + json only). Talks to a running ComfyUI
server over HTTP. Server address comes from $COMFY_HOST (default 127.0.0.1:8188).

Subcommands:
  stats                      Check the server is up; print version + device info.
  nodes [SUBSTR]             List node class_types, optionally filtered by substring
                             (case-insensitive). Add --category to group by category.
  schema NODE [NODE ...]     Print the input/output schema for one or more node classes,
                             condensed to what you need to wire a workflow.
  models [TYPE]              List installed model files (checkpoints, vae, loras, ...).
                             TYPE filters to one kind (e.g. "checkpoints").
  upload PATH [--name NAME]  Upload an image to the server's input/ dir for use as a
                             LoadImage input. Prints the name to reference.
  run WORKFLOW.json [-o DIR] Queue a workflow, wait for completion, download any output
                             images/videos/audio to DIR (default ./comfy_out), print paths.
                             Use --validate-only to check the prompt without running.

Examples:
  python comfy.py stats
  python comfy.py nodes ksampler
  python comfy.py schema KSampler CheckpointLoaderSimple
  python comfy.py models checkpoints
  python comfy.py run my_workflow.json -o out/
"""
import argparse
import json
import os
import sys
import time
import uuid
import urllib.request
import urllib.parse
import urllib.error

HOST = os.environ.get("COMFY_HOST", "127.0.0.1:8188")
BASE = f"http://{HOST}"


def _get(path):
    with urllib.request.urlopen(BASE + path, timeout=30) as r:
        return json.loads(r.read())


def _post(path, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"error": body}


def _die(msg, code=1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def _require_server():
    try:
        return _get("/system_stats")
    except Exception as e:
        _die(f"ERROR: cannot reach ComfyUI at {BASE} ({e}).\n"
             f"Start it with `python main.py` in the ComfyUI dir, or set $COMFY_HOST.")


def cmd_stats(args):
    s = _require_server()
    sysinfo = s.get("system", {})
    print(f"server:  {BASE}  (reachable)")
    print(f"version: {sysinfo.get('comfyui_version')}")
    print(f"os:      {sysinfo.get('os')}  python {sysinfo.get('python_version','?')[:7]}")
    for d in s.get("devices", []):
        free = d.get("vram_free", 0) / 1e9
        total = d.get("vram_total", 0) / 1e9
        print(f"device:  {d.get('name')}  vram {free:.1f}/{total:.1f} GB free")


def cmd_nodes(args):
    info = _get("/object_info")
    items = []
    for name, meta in info.items():
        if args.substr and args.substr.lower() not in name.lower():
            continue
        items.append((name, meta.get("category", ""), meta.get("display_name", name)))
    items.sort(key=lambda x: (x[1], x[0]))
    if args.category:
        cur = None
        for name, cat, disp in items:
            if cat != cur:
                cur = cat
                print(f"\n## {cat or '(uncategorized)'}")
            print(f"  {name}")
    else:
        for name, cat, disp in items:
            print(f"{name:40s} {cat}")
    print(f"\n{len(items)} nodes" + (f" matching '{args.substr}'" if args.substr else ""), file=sys.stderr)


def _fmt_input(spec):
    """spec is [type, opts] or [type]. type may be a list (enum/combo)."""
    if not isinstance(spec, list) or not spec:
        return str(spec)
    t = spec[0]
    opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
    if isinstance(t, list):  # combo/enum -> show first few choices
        shown = t[:8]
        more = "" if len(t) <= 8 else f", ... (+{len(t)-8})"
        tdesc = "COMBO[" + ", ".join(map(str, shown)) + more + "]"
    else:
        tdesc = t
    extra = []
    for k in ("default", "min", "max"):
        if k in opts:
            extra.append(f"{k}={opts[k]}")
    if extra:
        tdesc += "  (" + ", ".join(extra) + ")"
    return tdesc


def cmd_schema(args):
    for name in args.nodes:
        try:
            d = _get("/object_info/" + urllib.parse.quote(name))
        except urllib.error.HTTPError:
            print(f"!! {name}: not found", file=sys.stderr)
            continue
        meta = d.get(name)
        if not meta:
            print(f"!! {name}: not found", file=sys.stderr)
            continue
        print(f"\n=== {name} ===  ({meta.get('category','')})")
        if meta.get("description"):
            print(f"  {meta['description']}")
        inp = meta.get("input", {})
        for section in ("required", "optional"):
            sec = inp.get(section, {})
            if sec:
                print(f"  inputs ({section}):")
                for k, spec in sec.items():
                    print(f"    {k:20s} {_fmt_input(spec)}")
        outs = meta.get("output_name") or meta.get("output", [])
        otypes = meta.get("output", [])
        print("  outputs:")
        for i, oname in enumerate(outs):
            ot = otypes[i] if i < len(otypes) else "?"
            print(f"    [{i}] {oname}  ({ot})")
        if meta.get("output_node"):
            print("  * output_node (terminal: saves/returns results)")


# model-bearing loader inputs to probe, by node -> input field
_MODEL_LOADERS = {
    "checkpoints": ("CheckpointLoaderSimple", "ckpt_name"),
    "diffusion_models": ("UNETLoader", "unet_name"),
    "vae": ("VAELoader", "vae_name"),
    "loras": ("LoraLoader", "lora_name"),
    "clip": ("CLIPLoader", "clip_name"),
    "controlnet": ("ControlNetLoader", "control_net_name"),
    "upscale_models": ("UpscaleModelLoader", "model_name"),
}


def cmd_models(args):
    info = _get("/object_info")
    any_found = False
    for kind, (node, field) in _MODEL_LOADERS.items():
        if args.type and args.type != kind:
            continue
        meta = info.get(node)
        if not meta:
            continue
        spec = meta.get("input", {}).get("required", {}).get(field)
        choices = spec[0] if spec and isinstance(spec[0], list) else []
        print(f"{kind}: {len(choices)}")
        for c in choices:
            print(f"  {c}")
            any_found = True
    if not any_found:
        print("\n(no model files installed — put weights under ComfyUI/models/<type>/ "
              "or use API nodes for cloud models)", file=sys.stderr)


def cmd_upload(args):
    path = args.path
    if not os.path.isfile(path):
        _die(f"no such file: {path}")
    name = args.name or os.path.basename(path)
    # multipart/form-data, hand-rolled to stay stdlib-only
    boundary = "----comfy" + uuid.uuid4().hex
    with open(path, "rb") as f:
        filedata = f.read()
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += f'Content-Disposition: form-data; name="image"; filename="{name}"\r\n'.encode()
    body += b"Content-Type: application/octet-stream\r\n\r\n"
    body += filedata + b"\r\n"
    body += f"--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="overwrite"\r\n\r\ntrue\r\n'
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(BASE + "/upload/image", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        resp = json.loads(r.read())
    ref = resp.get("name", name)
    if resp.get("subfolder"):
        ref = resp["subfolder"] + "/" + ref
    print(f"uploaded -> use this as LoadImage 'image': {ref}")


_UI_ONLY = {"Note", "MarkdownNote"}
_PRIMITIVE = {"PrimitiveNode", "PrimitiveString", "PrimitiveStringMultiline",
              "PrimitiveInt", "PrimitiveFloat", "PrimitiveBoolean", "PrimitiveCombo"}


def ui_to_api(graph, object_info):
    """Convert a ComfyUI UI-graph (nodes/links) to API prompt format.

    Handles the common flat-graph case: positional widgets_values mapped to named
    inputs via each node's input_order, skipping connected link-slots and consuming
    one extra widgets_values entry after any input with control_after_generate.
    Inlines Primitive* nodes into their consumers. Bails on subgraphs/reroutes.
    """
    if graph.get("definitions", {}).get("subgraphs"):
        raise ValueError("workflow contains subgraphs; convert via the UI "
                         "(File -> Export (API)) instead.")
    nodes = {n["id"]: n for n in graph.get("nodes", [])}
    links = {l[0]: l for l in graph.get("links", [])}  # id -> [id,src,srcslot,dst,dstslot,type]

    for n in nodes.values():
        t = n["type"]
        if len(t) == 36 and t.count("-") == 4:
            raise ValueError("workflow references subgraph node types; convert via "
                             "the UI (File -> Export (API)) instead.")
        if t in ("Reroute", "RerouteNode", "Reroute (rgthree)"):
            raise ValueError("workflow uses Reroute nodes; convert via the UI "
                             "(File -> Export (API)) instead.")

    def resolve(node_id, slot):
        """Follow primitives so a primitive feeding a widget becomes a literal."""
        n = nodes.get(node_id)
        if n and n["type"] in _PRIMITIVE:
            wv = n.get("widgets_values") or [None]
            return ("LITERAL", wv[0])
        return ("LINK", [str(node_id), slot])

    prompt = {}
    for nid, n in nodes.items():
        t = n["type"]
        if t in _UI_ONLY or t in _PRIMITIVE:
            continue
        if n.get("mode") in (2, 4):  # muted / bypassed
            continue
        meta = object_info.get(t)
        if not meta:
            continue  # unknown (custom) node not loaded on this server; skip
        # which inputs arrive via links
        linked = {}
        for slot in n.get("inputs", []):
            lk = slot.get("link")
            name = slot.get("name", "")
            # dynamic/nested input slots (e.g. "model.images.image_1") signal a V3
            # dynamic-combo node whose widget layout can't be recovered from schema.
            if "." in name:
                raise ValueError(
                    f"node {nid} ({t}) uses dynamic inputs; positional widget mapping "
                    f"is unreliable. Use the UI's File -> Export (API) for this workflow.")
            if lk is not None and lk in links:
                src = links[lk]
                linked[name] = (src[1], src[2])  # src_node, src_slot
        inp = meta.get("input", {})
        # bail on dynamic combos — they expand into widgets not described by the schema
        for sec in ("required", "optional"):
            for nm, sp in inp.get(sec, {}).items():
                if isinstance(sp[0], str) and "DYNAMIC" in sp[0]:
                    raise ValueError(
                        f"node {nid} ({t}) has a dynamic combo input '{nm}'; widget "
                        f"layout is not recoverable. Use File -> Export (API) instead.")
        order = (meta.get("input_order", {}).get("required", [])
                 + meta.get("input_order", {}).get("optional", []))
        req = inp.get("required", {})
        opt = inp.get("optional", {})
        wv = list(n.get("widgets_values") or [])
        wi = 0
        node_inputs = {}
        for name in order:
            if name in linked:
                src_node, src_slot = linked[name]
                kind, val = resolve(src_node, src_slot)
                node_inputs[name] = val if kind == "LITERAL" else val
                continue
            spec = req.get(name) or opt.get(name)
            if not spec:
                continue
            # A widget input carries a value in widgets_values. It's either a known
            # scalar type, a "COMBO" (V3 schema), or a legacy inline list of choices.
            # Anything else (MODEL, CLIP, IMAGE, ...) is a link slot with no widget value.
            is_widget = isinstance(spec[0], list) or spec[0] in (
                "INT", "FLOAT", "STRING", "BOOLEAN", "COMBO")
            if not is_widget:
                continue
            if wi < len(wv):
                node_inputs[name] = wv[wi]
                wi += 1
                opts = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
                if opts.get("control_after_generate") and wi < len(wv):
                    wi += 1  # discard the control widget value
        # If widget values are left over, the node has hidden/dynamic widgets the
        # schema didn't describe -> our positional mapping past this point is unsafe.
        if wi < len(wv):
            raise ValueError(
                f"node {nid} ({t}): {len(wv) - wi} unmapped widget value(s); layout "
                f"not recoverable from schema. Use File -> Export (API) for this workflow.")
        prompt[str(nid)] = {"class_type": t, "inputs": node_inputs}
    return prompt


def cmd_convert(args):
    with open(args.workflow) as f:
        graph = json.load(f)
    if "nodes" not in graph:
        _die("input is already API format (no 'nodes' array).")
    object_info = _get("/object_info")
    prompt = ui_to_api(graph, object_info)
    out = args.out or (os.path.splitext(args.workflow)[0] + ".api.json")
    with open(out, "w") as f:
        json.dump(prompt, f, indent=2)
    print(f"wrote {out}  ({len(prompt)} nodes)")
    if not args.no_validate:
        status, resp = _post("/prompt", {"prompt": prompt, "client_id": "comfy-skill-convert",
                                         "extra_data": {}})
        if status == 200:
            print("validation: OK")
        else:
            ne = resp.get("node_errors", {})
            only_models = ne and all(
                all("not in" in e.get("message", "") for e in v.get("errors", []))
                for v in ne.values())
            tag = "structure OK (only missing model files)" if only_models else "ERRORS"
            print(f"validation: {tag}")
            for nid, v in ne.items():
                for e in v.get("errors", []):
                    print(f"  node {nid} ({v.get('class_type')}): "
                          f"{e.get('message')}: {e.get('details')}")


def _load_prompt(path):
    with open(path) as f:
        wf = json.load(f)
    # accept either bare API prompt {id:{...}} or {"prompt": {...}}
    if "prompt" in wf and isinstance(wf["prompt"], dict):
        wf = wf["prompt"]
    # reject UI graph format with a helpful message
    if "nodes" in wf and "links" in wf:
        _die("This looks like a UI graph (has 'nodes'/'links'), not API format.\n"
             "In ComfyUI use File -> Export (API) to get the API prompt format, "
             "or build the flat {id:{class_type,inputs}} map directly. See reference.md.")
    return wf


def _validate(prompt):
    status, resp = _post("/prompt", {"prompt": prompt, "client_id": "comfy-skill",
                                     "extra_data": {"validate_only": True}})
    return status, resp


def cmd_run(args):
    _require_server()
    prompt = _load_prompt(args.workflow)
    client_id = uuid.uuid4().hex

    status, resp = _post("/prompt", {"prompt": prompt, "client_id": client_id})
    if status != 200:
        node_errors = resp.get("node_errors", {})
        print("PROMPT REJECTED (validation failed):", file=sys.stderr)
        err = resp.get("error")
        if err:
            msg = err.get("message", err) if isinstance(err, dict) else err
            print(f"  {msg}", file=sys.stderr)
        for nid, ne in node_errors.items():
            ct = ne.get("class_type", "?")
            print(f"  node {nid} ({ct}):", file=sys.stderr)
            for e in ne.get("errors", []):
                print(f"    - {e.get('message')}: {e.get('details')}", file=sys.stderr)
        sys.exit(2)

    if args.validate_only:
        print("OK: prompt is valid.")
        return

    prompt_id = resp["prompt_id"]
    print(f"queued prompt_id={prompt_id}; waiting...", file=sys.stderr)

    # poll history until this prompt has finished
    deadline = time.time() + args.timeout
    record = None
    while time.time() < deadline:
        hist = _get("/history/" + prompt_id)
        if prompt_id in hist:
            record = hist[prompt_id]
            st = record.get("status", {})
            if st.get("completed") or st.get("status_str") in ("success", "error"):
                break
            if record.get("outputs"):
                break
        time.sleep(1.0)
    else:
        _die(f"TIMEOUT after {args.timeout}s waiting for prompt {prompt_id}", code=3)

    st = record.get("status", {})
    if st.get("status_str") == "error":
        print("EXECUTION ERROR:", file=sys.stderr)
        for m in st.get("messages", []):
            print(f"  {m}", file=sys.stderr)
        sys.exit(4)

    outdir = args.out
    os.makedirs(outdir, exist_ok=True)
    saved = []
    for node_id, out in record.get("outputs", {}).items():
        for key in ("images", "gifs", "videos", "audio"):
            for item in out.get(key, []):
                fn = item.get("filename")
                if not fn:
                    continue
                q = urllib.parse.urlencode({"filename": fn,
                                            "subfolder": item.get("subfolder", ""),
                                            "type": item.get("type", "output")})
                with urllib.request.urlopen(BASE + "/view?" + q, timeout=60) as r:
                    data = r.read()
                dest = os.path.join(outdir, fn)
                with open(dest, "wb") as f:
                    f.write(data)
                saved.append(dest)
    if saved:
        print(f"done. {len(saved)} file(s):")
        for p in saved:
            print(f"  {p}")
    else:
        print("done, but no output files were produced. "
              "Make sure the workflow has an output node (e.g. SaveImage).", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description="ComfyUI workflow author/run helper")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("stats", help="check server is up")
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("nodes", help="list node class_types")
    sp.add_argument("substr", nargs="?", help="filter substring (case-insensitive)")
    sp.add_argument("--category", action="store_true", help="group by category")
    sp.set_defaults(func=cmd_nodes)

    sp = sub.add_parser("schema", help="show node input/output schema")
    sp.add_argument("nodes", nargs="+")
    sp.set_defaults(func=cmd_schema)

    sp = sub.add_parser("models", help="list installed model files")
    sp.add_argument("type", nargs="?", help="checkpoints|vae|loras|...")
    sp.set_defaults(func=cmd_models)

    sp = sub.add_parser("convert", help="convert a UI-graph workflow to API format")
    sp.add_argument("workflow", help="path to UI-graph workflow JSON (nodes/links)")
    sp.add_argument("-o", "--out", help="output path (default <name>.api.json)")
    sp.add_argument("--no-validate", action="store_true")
    sp.set_defaults(func=cmd_convert)

    sp = sub.add_parser("upload", help="upload an input image")
    sp.add_argument("path")
    sp.add_argument("--name")
    sp.set_defaults(func=cmd_upload)

    sp = sub.add_parser("run", help="queue a workflow and fetch outputs")
    sp.add_argument("workflow", help="path to API-format workflow JSON")
    sp.add_argument("-o", "--out", default="comfy_out", help="output dir")
    sp.add_argument("--timeout", type=int, default=600, help="seconds to wait")
    sp.add_argument("--validate-only", action="store_true")
    sp.set_defaults(func=cmd_run)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
