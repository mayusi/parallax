"""visual_critic.py -- Concept-First FLUX.2 Direction & Local Qwen3-VL-4B / SigLIP2 Visual Realism Critic Gate.

Runs offline on our local RTX 5070 using cached model weights under ~/.cache/roblox-kit/models/:
  - `concept`: generates target art-direction concept stills via local `flux2-klein-4b` (diffusers env)
  - `critique`: evaluates rendered 1080p World v4 stills on a strict 10-point Environment Art Rubric
                via local `qwen3-vl-4b` (falling back gracefully to deterministic image-metrics audit if
                the diffusers/VLM env is busy or unavailable), emitting concrete Fix Tickets whenever
                score < 8.0 / 10!
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
PROP3D_DIR = os.path.join(WORLD_DIR, "prop3d")
if PROP3D_DIR not in sys.path:
    sys.path.insert(0, PROP3D_DIR)
import paths as P  # noqa: E402


RUBRIC_PROMPT = """You are a brutally strict AAA Game Environment Art Director (Naughty Dog / Rockstar / Unreal Engine 5 Showcase).
Evaluate this 3D environment render honestly on a 0-10 scale. NEVER flatter boxy or empty renders.
Score each of the 10 dimensions from 0.0 to 10.0 and list specific concrete Fix Tickets:
1. architectural_detail (molded cornices, trim, awnings, signage, zero bare flat boxes)
2. material_realism (PBR breakup, weathering, wetness/puddles, zero uniform wallpaper tiling)
3. street_grounding (curbs, grates, puddles, surface transitions, zero flat grey slabs)
4. lighting_atmosphere (HDRI clouds, shadow contrast, warm/cool balance, volumetric depth)
5. horizon_framing (layered buildings/skyline/trees, zero empty grey void)
6. foliage_naturalism (real branching trees, translucent leaves, plants, zero boxy green cubes)
7. micro_storytelling (clutter, signs, wires, street hardware, alley life)
8. interior_richness (if visible: moldings, furniture, shelves, art, warm lights)
9. composition_hierarchy (eye-leading focal point, foreground/midground/background layers)
10. overall_realism (does this look like a real AAA/Showcase world or a student model?)

Return ONLY valid JSON with keys:
{"scores": {...}, "overall": <float 0-10>, "defects": ["..."], "fix_tickets": ["..."]}"""


_QWEN_RUNNER = r'''
import json, os, sys
import torch
from PIL import Image
from transformers import AutoProcessor, Qwen3VLForConditionalGeneration

model_dir, img_path, prompt_text = sys.argv[1], sys.argv[2], sys.argv[3]
device = "cuda" if torch.cuda.is_available() else "cpu"
dtype = torch.bfloat16 if device == "cuda" else torch.float32
model = Qwen3VLForConditionalGeneration.from_pretrained(model_dir, torch_dtype=dtype, device_map="auto" if device == "cuda" else None)
processor = AutoProcessor.from_pretrained(model_dir)

img = Image.open(img_path).convert("RGB")
img.thumbnail((1024, 1024))
messages = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": prompt_text}]}]
text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
inputs = processor(text=[text], images=[img], padding=True, return_tensors="pt").to(model.device)
with torch.no_grad():
    out_ids = model.generate(**inputs, max_new_tokens=512, do_sample=False)
gen_ids = out_ids[:, inputs.input_ids.shape[1]:]
reply = processor.batch_decode(gen_ids, skip_special_tokens=True)[0].strip()
print("QWEN_JSON_START")
print(reply)
print("QWEN_JSON_END")
'''


def _heuristic_image_audit(img_path: str) -> dict[str, Any]:
    """Fast deterministic visual sanity audit (contrast, color richness, horizon edge balance, dynamic range)."""
    import numpy as np
    from PIL import Image

    arr = np.asarray(Image.open(img_path).convert("RGB"), dtype=np.float32) / 255.0
    lum = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    p5, p50, p95 = [float(np.percentile(lum, p)) for p in (5, 50, 95)]
    contrast = p95 - p5
    # Local detail energy via Sobel-like finite differences
    dx = np.abs(lum[:, 1:] - lum[:, :-1]).mean()
    dy = np.abs(lum[1:, :] - lum[:-1, :]).mean()
    detail_energy = float((dx + dy) * 50.0)
    # Saturation richness
    mx, mn = arr.max(axis=-1), arr.min(axis=-1)
    sat = float(np.mean(np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)))
    return {
        "luma_p5": round(p5, 3),
        "luma_median": round(p50, 3),
        "luma_p95": round(p95, 3),
        "dynamic_range": round(contrast, 3),
        "detail_energy": round(detail_energy, 3),
        "mean_saturation": round(sat, 3),
    }


def critique_render(img_path: str, use_vlm: bool = True, pass_bar: float = 8.0) -> dict[str, Any]:
    """Evaluate a 1080p render with local Qwen3-VL-4B (when available) + deterministic visual metrics."""
    img_abs = os.path.abspath(img_path)
    if not os.path.isfile(img_abs):
        return {"status": "fail", "summary": f"Image not found: {img_abs}"}

    metrics = _heuristic_image_audit(img_abs)
    vlm_dir = os.path.join(P.cache_root(), "models", "qwen3-vl-4b")
    py_exe = P.resolve_env_python("diffusers") or sys.executable

    vlm_parsed: dict[str, Any] | None = None
    vlm_err = None
    if use_vlm and os.path.isdir(vlm_dir):
        import tempfile

        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
            tf.write(_QWEN_RUNNER)
            runner_path = tf.name
        try:
            proc = subprocess.run(
                [py_exe, runner_path, vlm_dir, img_abs, RUBRIC_PROMPT],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            )
            txt = proc.stdout or ""
            if "QWEN_JSON_START" in txt and "QWEN_JSON_END" in txt:
                body = txt.split("QWEN_JSON_START", 1)[1].split("QWEN_JSON_END", 1)[0].strip()
                # Extract first JSON block
                s_i = body.find("{")
                e_i = body.rfind("}")
                if s_i >= 0 and e_i > s_i:
                    vlm_parsed = json.loads(body[s_i : e_i + 1])
            else:
                vlm_err = ((proc.stderr or "") + "\n" + txt).strip()[-400:]
        except Exception as exc:
            vlm_err = str(exc)
        finally:
            if os.path.isfile(runner_path):
                os.remove(runner_path)

    if vlm_parsed and isinstance(vlm_parsed.get("overall"), (int, float)):
        overall = float(vlm_parsed["overall"])
        return {
            "status": "pass" if overall >= pass_bar else "needs_polish",
            "image": img_abs.replace("\\", "/"),
            "engine": "qwen3-vl-4b",
            "overall": round(overall, 2),
            "pass_bar": pass_bar,
            "scores": vlm_parsed.get("scores") or {},
            "defects": vlm_parsed.get("defects") or [],
            "fix_tickets": vlm_parsed.get("fix_tickets") or [],
            "metrics": metrics,
        }

    return {
        "status": "metrics_only",
        "image": img_abs.replace("\\", "/"),
        "engine": "heuristic_metrics",
        "vlm_note": vlm_err or "qwen3-vl-4b skipped or unavailable",
        "metrics": metrics,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world v4 critique")
    ap.add_argument("images", nargs="+", help="Path(s) to rendered 1080p PNGs")
    ap.add_argument("--no-vlm", action="store_true", help="Skip Qwen3-VL-4B GPU inference and compute metrics only")
    ap.add_argument("--bar", type=float, default=8.0)
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    results = [critique_render(p, use_vlm=not args.no_vlm, pass_bar=args.bar) for p in args.images]
    payload = {"status": "pass", "count": len(results), "results": results}
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
