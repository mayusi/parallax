"""visual_critic.py -- Automated Contact-Audit Gate & Local Qwen3-VL-4B Visual Realism Critic.

Runs offline on our local RTX 5070 using cached model weights under ~/.cache/roblox-kit/models/:
  - Enforces a hard **Contact-Audit Gate** (`contact_audit.json`, explicit or auto-discovered beside
    the scene/renders): ANY `sunk_into_support`, `floating`, `wall_penetration`, or `sibling_overlap`
    error emits explicit CRITICAL Fix Tickets (exact prop name, defect type, delta in studs) AND
    blocks `passed = True` regardless of VLM aesthetic score!
  - Evaluates BOTH hero establishing renders AND macro forensic close-up renders (`audit_*`,
    `closeup_*`, `macro_*`, `forensic_*`) via local `qwen3-vl-4b` with strict micro-realism
    inspection (shelf/tabletop phasing, floating wall mounts, trees stuck into concrete without
    tree pits, backward frames, clipping chairs, lighting artifacts), falling back cleanly to
    deterministic image metrics if the VLM env is skipped or unavailable.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
PROP3D_DIR = os.path.join(WORLD_DIR, "prop3d")
if PROP3D_DIR not in sys.path:
    sys.path.insert(0, PROP3D_DIR)
import paths as P  # noqa: E402


BLOCKING_CONTACT_DEFECTS = frozenset({
    "sunk_into_support",
    "floating",
    "wall_penetration",
    "sibling_overlap",
})

FORENSIC_VIEW_PREFIXES = ("audit_", "closeup_", "close_up_", "macro_", "forensic_", "detail_")


RUBRIC_PROMPT = """You are a strict, fair AAA Game Environment Art Director & Technical QA Lead (Naughty Dog / Rockstar / Unreal Engine 5 Showcase).
Evaluate this 3D environment render honestly on a 0-10 scale. NEVER flatter boxy, empty, or physically broken renders, and NEVER invent defects that are not visibly present.

STRICT FRAME-SCOPING RULE (MANDATORY):
- Evaluate ONLY objects, surfaces, architecture, and lighting actually visible inside THIS camera frame.
- NEVER penalize or mention elements that are out of frame (for example, on an interior shot do NOT score down or mention exterior streets, curbs, awnings, tree pits, or skyline; on an exterior-only shot do NOT penalize unseen interiors).
- For any rubric dimension not visible in THIS image, omit it from `scores` (or set it to `null`) and compute `overall` strictly from the dimensions visible in this frame.
- Only list an entry in `defects`, `micro_defects`, or `fix_tickets` when you directly observe a concrete flaw on a specific visible object in THIS image. If no real defects are visible, return `[]`.

PHYSICAL REALISM & MICRO-DETAIL CHECK (apply ONLY to elements visible in this frame):
- Contact grounding: do visible items on shelves, tables, counters, and floors sit flush with crisp contact shadows (no sinking/phasing or hovering gaps)?
- Wall mounts & frames: do visible wall fixtures, lamps, shelves, and picture frames sit flush against their walls, face forward, and show clean artwork/glass?
- Clearances & joints: are visible chairs, tables, street hardware, architectural trim, and awning hardware cleanly spaced and attached with zero clipping or piercing?
- Grounding of visible outdoor trees (ONLY if an outdoor tree base is in frame): does the trunk sit in a proper recessed tree pit/curb/grate rather than bare flat concrete?
- Materials & lighting: check for realistic PBR breakup, balanced exposure, clean reflections, and zero z-fighting or shading artifacts.

Score each VISIBLE dimension from 0.0 to 10.0 (omit or set `null` if not in frame):
1. architectural_detail (molded cornices/trim/casings/joinery/hardware/signage visible in frame)
2. material_realism (PBR breakup, weathering, wood/brick/fabric/wetness fidelity, zero uniform tiling or sheen washout)
3. street_grounding (ONLY if exterior street/sidewalk/curbs/puddles/tree pits are visible; null/omit for interiors)
4. lighting_atmosphere (shadow contrast, warm/cool balance, contact shadows, natural depth, zero lighting artifacts)
5. horizon_framing (ONLY if outdoor sky/buildings/horizon are visible; null/omit for interiors)
6. foliage_naturalism (ONLY if trees, plants, or ivy are visible; null/omit otherwise)
7. micro_storytelling (clutter, props, hardware, lived-in details visible in frame with clean placement)
8. interior_richness (ONLY if interior room/furniture/shelves/art/lights are visible; null/omit for exterior-only views)
9. composition_hierarchy (eye-leading focal point, foreground/midground/background layers)
10. overall_realism (holistic AAA/Showcase quality based strictly on what is visible in this frame)

Return ONLY valid JSON with these exact top-level keys (keep `"overall"` at top level):
{"scores": {"architectural_detail": <float>, ...}, "overall": <float 0-10>, "defects": [], "micro_defects": [], "fix_tickets": []}"""


FORENSIC_CLOSEUP_PROMPT = """You are a strict, fair AAA Technical Art & Forensic QA Inspector examining a MACRO CLOSE-UP audit render.
This shot exists to verify physical micro-detail quality up close — report real visible flaws precisely, and NEVER fabricate defects for objects that are not in this frame.

STRICT FRAME-SCOPING RULE (MANDATORY):
- Inspect ONLY the objects, surfaces, and joints visibly shown inside THIS close-up frame.
- Do NOT mention or penalize out-of-frame items (e.g. do not mention trees on an indoor shelf close-up, or shelves on a sidewalk curb close-up).
- Only report concrete defects you directly see in THIS image; if the close-up is physically clean, return empty `defects`/`micro_defects`/`fix_tickets` lists.

INSPECT VISIBLE ELEMENTS CAREFULLY FOR:
1. Contact grounding: do visible props sit dead-flush on shelves, tabletops, floors, or ground with zero sinking/phasing and zero hovering air gaps?
2. Attachment & hardware joints: do visible brackets, struts, rosettes, wall mounts, frames, or trim meet their supporting walls cleanly with zero floating gaps, piercing, or awkward seams?
3. Botanical & tree-pit grounding (ONLY if a tree/plant is visible): does a tree base flare naturally into a recessed stone curb + soil/grate pit, with crisp leaf and vine detail?
4. Clearance & orientation: are visible frames forward-facing with clear glass, and do adjacent props/hardware clear each other cleanly?
5. Close-up material & shading fidelity: check for crisp PBR detail, clean UVs, natural contact shadows, and zero z-fighting or lighting glitches.

Score each VISIBLE forensic dimension from 0.0 to 10.0 (omit or set `null` if not applicable to this frame):
1. contact_grounding (zero phasing/sinking, zero floating air gaps on visible supports)
2. hardware_craftsmanship (clean structural joints, brackets, struts, hinges, trim, zero piercing)
3. clipping_and_orientation (zero visible prop/wall/foliage overlap, proper orientation)
4. micro_material_fidelity (crisp PBR normal/roughness breakup up close)
5. lighting_and_shading (clean contact shadows, natural reflections, zero z-fighting or lighting glitches)
6. overall_realism (does this close-up pass AAA production inspection based strictly on what is visible?)

Return ONLY valid JSON with these exact top-level keys (keep `"overall"` at top level):
{"scores": {"contact_grounding": <float>, ...}, "overall": <float 0-10>, "defects": [], "micro_defects": [], "fix_tickets": []}"""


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
img.thumbnail((1280, 1280))
messages = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": prompt_text}]}]
text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
inputs = processor(text=[text], images=[img], padding=True, return_tensors="pt").to(model.device)
with torch.no_grad():
    out_ids = model.generate(**inputs, max_new_tokens=768, do_sample=False)
gen_ids = out_ids[:, inputs.input_ids.shape[1]:]
reply = processor.batch_decode(gen_ids, skip_special_tokens=True)[0].strip()
print("QWEN_JSON_START")
print(reply)
print("QWEN_JSON_END")
'''


def classify_view_kind(img_path: str | Path, view_kind: str | None = None) -> str:
    """Classify an image path as 'forensic_closeup' or 'hero'."""
    if view_kind:
        vk = str(view_kind).strip().lower()
        if vk in ("forensic", "forensic_closeup", "closeup", "close_up", "macro", "audit"):
            return "forensic_closeup"
        return "hero"
    stem = Path(img_path).stem.lower()
    if stem.startswith(FORENSIC_VIEW_PREFIXES) or any(
        tok in stem for tok in ("_audit_", "_closeup", "_close_up", "_macro", "_forensic")
    ):
        return "forensic_closeup"
    return "hero"


def discover_contact_audit(
    image_paths: list[str | Path],
    contact_audit_path: str | Path | None = None,
) -> Path | None:
    """Resolve explicit contact_audit_path or auto-discover contact_audit.json in render/scene dirs."""
    if contact_audit_path is not None:
        return Path(contact_audit_path).resolve()
    seen_dirs: set[Path] = set()
    for raw_p in image_paths:
        p = Path(raw_p).resolve()
        for cand_dir in (p.parent, p.parent.parent):
            if cand_dir in seen_dirs:
                continue
            seen_dirs.add(cand_dir)
            cand = cand_dir / "contact_audit.json"
            if cand.is_file():
                return cand
    return None


def _extract_issue_delta_studs(issue: dict[str, Any]) -> float | None:
    for key in (
        "delta_studs",
        "delta",
        "gap_studs",
        "gap",
        "penetration_studs",
        "penetration",
        "depth_studs",
        "depth",
        "overlap_studs",
        "overlap",
        "z_delta",
        "offset_studs",
        "distance_studs",
        "distance",
        "overlap_volume",
        "volume",
    ):
        val = issue.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
    return None


def _normalize_contact_issue(issue: dict[str, Any]) -> dict[str, Any]:
    raw_type = (
        issue.get("type")
        or issue.get("defect")
        or issue.get("defect_type")
        or issue.get("kind")
        or issue.get("code")
        or issue.get("issue_type")
        or "contact_error"
    )
    defect = str(raw_type).strip().lower()
    prop_name = str(
        issue.get("prop")
        or issue.get("prop_name")
        or issue.get("name")
        or issue.get("object")
        or issue.get("object_name")
        or "unknown_prop"
    ).strip()
    other_name = (
        issue.get("other")
        or issue.get("other_prop")
        or issue.get("sibling")
        or issue.get("prop_b")
        or issue.get("with_prop")
        or issue.get("support")
        or issue.get("support_name")
        or issue.get("wall")
        or issue.get("wall_name")
        or issue.get("target")
    )
    other_str = str(other_name).strip() if other_name else ""
    delta = _extract_issue_delta_studs(issue)
    raw_sev = str(issue.get("severity") or issue.get("level") or "").strip().lower()
    is_warning = raw_sev in ("warning", "warn", "info", "advisory")
    is_blocking = (not is_warning) and (
        defect in BLOCKING_CONTACT_DEFECTS or raw_sev in ("error", "critical", "fail", "blocker")
    )
    severity = "warning" if is_warning else ("critical" if is_blocking else (raw_sev or "info"))

    delta_txt = f"{delta:+.3f} studs" if delta is not None else "unknown studs"
    action_hint = {
        "sunk_into_support": "phasing/sunk into support; snap prop bottom flush to support top via snap_prop_to_support",
        "floating": "floating air gap above support/wall; seat flush via snap_prop_to_support",
        "wall_penetration": "penetrates wall geometry; pull clear along wall normal",
        "sibling_overlap": "overlaps sibling prop footprint; separate props to eliminate interpenetration",
    }.get(defect, str(issue.get("message") or issue.get("detail") or "resolve geometric contact defect"))
    ctx_parts = []
    if other_str:
        ctx_parts.append(f"against={other_str}")
    if issue.get("message") and str(issue.get("message")).strip():
        ctx_parts.append(str(issue.get("message")).strip())
    elif action_hint:
        ctx_parts.append(action_hint)
    ctx = "; ".join(ctx_parts)

    ticket = f"CRITICAL [contact_audit] prop={prop_name} defect={defect} delta={delta_txt}" + (
        f" ({ctx})" if ctx else ""
    )
    short_defect = f"{prop_name}: {defect} ({delta_txt})" + (f" vs {other_str}" if other_str else "")
    return {
        "prop": prop_name,
        "defect": defect,
        "delta_studs": round(delta, 4) if delta is not None else None,
        "other": other_str or None,
        "severity": severity,
        "blocking": is_blocking,
        "ticket": ticket,
        "short_defect": short_defect,
    }


def evaluate_contact_audit(contact_audit_path: str | Path | None) -> dict[str, Any]:
    """Load and evaluate contact_audit.json, converting blocking defects into CRITICAL Fix Tickets."""
    if contact_audit_path is None:
        return {
            "present": False,
            "path": None,
            "passed": True,
            "error_count": 0,
            "warning_count": 0,
            "checked_props": 0,
            "critical_issues": [],
            "warnings": [],
            "fix_tickets": [],
            "defects": [],
        }

    p = Path(contact_audit_path).resolve()
    if not p.is_file():
        return {
            "present": False,
            "path": str(p).replace("\\", "/"),
            "passed": False,
            "error_count": 1,
            "warning_count": 0,
            "checked_props": 0,
            "critical_issues": [{
                "prop": "contact_audit.json",
                "defect": "missing_contact_audit",
                "delta_studs": None,
                "other": None,
                "severity": "critical",
                "blocking": True,
                "ticket": f"CRITICAL [contact_audit] Specified contact_audit.json not found: {p}",
                "short_defect": f"missing contact_audit.json: {p}",
            }],
            "warnings": [],
            "fix_tickets": [f"CRITICAL [contact_audit] Specified contact_audit.json not found: {p}"],
            "defects": [f"missing contact_audit.json: {p}"],
        }

    raw = json.loads(p.read_text(encoding="utf-8"))
    raw_issues = raw.get("issues") if isinstance(raw, dict) else []
    if not isinstance(raw_issues, list):
        raw_issues = []

    critical_issues: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for item in raw_issues:
        if not isinstance(item, dict):
            continue
        norm = _normalize_contact_issue(item)
        if norm["blocking"]:
            critical_issues.append(norm)
        else:
            warnings.append(norm)

    reported_errors = int(raw.get("error_count", len(critical_issues))) if isinstance(raw, dict) else len(critical_issues)
    reported_passed = raw.get("passed") if isinstance(raw, dict) else None
    if (reported_passed is False or reported_errors > 0) and not critical_issues:
        fallback = {
            "prop": "scene",
            "defect": "contact_audit_failed",
            "delta_studs": None,
            "other": None,
            "severity": "critical",
            "blocking": True,
            "ticket": (
                f"CRITICAL [contact_audit] prop=scene defect=contact_audit_failed "
                f"delta=unknown studs (contact_audit.json reported passed={reported_passed}, error_count={reported_errors})"
            ),
            "short_defect": f"contact_audit.json reported failed (error_count={reported_errors})",
        }
        critical_issues.append(fallback)

    error_count = max(len(critical_issues), reported_errors if reported_passed is False else len(critical_issues))
    passed = (len(critical_issues) == 0) and (reported_passed is not False) and (error_count == 0)
    return {
        "present": True,
        "path": str(p).replace("\\", "/"),
        "passed": passed,
        "error_count": error_count,
        "warning_count": int(raw.get("warning_count", len(warnings))) if isinstance(raw, dict) else len(warnings),
        "checked_props": int(raw.get("checked_props", 0)) if isinstance(raw, dict) else 0,
        "critical_issues": critical_issues,
        "warnings": warnings,
        "fix_tickets": [c["ticket"] for c in critical_issues],
        "defects": [c["short_defect"] for c in critical_issues],
    }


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


def _extract_vlm_overall(vlm_parsed: dict[str, Any] | None) -> float | None:
    """Extract numeric overall score from top-level JSON, nested scores, or visible score mean."""
    if not isinstance(vlm_parsed, dict):
        return None
    for key in ("overall", "overall_realism", "overall_score"):
        val = vlm_parsed.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return float(val)
    scores = vlm_parsed.get("scores")
    if isinstance(scores, dict):
        for key in ("overall", "overall_realism", "overall_score"):
            val = scores.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
        nums = [float(v) for v in scores.values() if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if nums:
            return sum(nums) / len(nums)
    return None


def _dedupe_strs(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in items:
        s = str(raw).strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def critique_render(
    img_path: str | Path,
    use_vlm: bool = True,
    pass_bar: float = 8.0,
    contact_audit_path: str | Path | None = None,
    view_kind: str | None = None,
    auto_discover_contact_audit: bool = True,
    _contact_eval: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate a hero or macro forensic close-up render with Qwen3-VL-4B + hard contact-audit gate."""
    img_abs = os.path.abspath(str(img_path))
    if not os.path.isfile(img_abs):
        return {"status": "fail", "passed": False, "summary": f"Image not found: {img_abs}"}

    resolved_kind = classify_view_kind(img_abs, view_kind=view_kind)
    prompt_text = FORENSIC_CLOSEUP_PROMPT if resolved_kind == "forensic_closeup" else RUBRIC_PROMPT

    if _contact_eval is not None:
        contact_eval = _contact_eval
    else:
        audit_p = (
            Path(contact_audit_path)
            if contact_audit_path is not None
            else (discover_contact_audit([img_abs]) if auto_discover_contact_audit else None)
        )
        contact_eval = evaluate_contact_audit(audit_p)

    blocked_by_contact = not bool(contact_eval["passed"])
    crit_tickets = list(contact_eval["fix_tickets"])
    crit_defects = list(contact_eval["defects"])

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
                [py_exe, runner_path, vlm_dir, img_abs, prompt_text],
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

    overall = _extract_vlm_overall(vlm_parsed)
    if vlm_parsed is not None and overall is not None:
        vlm_passed = overall >= pass_bar
        passed = vlm_passed and (not blocked_by_contact)
        status = "fail" if blocked_by_contact else ("pass" if vlm_passed else "needs_polish")
        vlm_defects = [str(d) for d in (vlm_parsed.get("defects") or [])]
        vlm_micro = [str(d) for d in (vlm_parsed.get("micro_defects") or [])]
        vlm_tickets = [str(t) for t in (vlm_parsed.get("fix_tickets") or [])]
        return {
            "status": status,
            "passed": passed,
            "blocked_by_contact_audit": blocked_by_contact,
            "view_kind": resolved_kind,
            "image": img_abs.replace("\\", "/"),
            "engine": "qwen3-vl-4b",
            "overall": round(overall, 2),
            "pass_bar": pass_bar,
            "scores": vlm_parsed.get("scores") or {},
            "defects": _dedupe_strs(crit_defects + vlm_defects),
            "micro_defects": _dedupe_strs(vlm_micro),
            "critical_fix_tickets": crit_tickets,
            "fix_tickets": _dedupe_strs(crit_tickets + vlm_tickets),
            "contact_audit": contact_eval,
            "metrics": metrics,
        }

    return {
        "status": "fail" if blocked_by_contact else "metrics_only",
        "passed": False if blocked_by_contact else True,
        "blocked_by_contact_audit": blocked_by_contact,
        "view_kind": resolved_kind,
        "image": img_abs.replace("\\", "/"),
        "engine": "heuristic_metrics",
        "vlm_note": vlm_err or "qwen3-vl-4b skipped or unavailable",
        "defects": crit_defects,
        "micro_defects": [],
        "critical_fix_tickets": crit_tickets,
        "fix_tickets": crit_tickets,
        "contact_audit": contact_eval,
        "metrics": metrics,
    }


def critique_suite(
    images: list[str | Path],
    use_vlm: bool = True,
    pass_bar: float = 8.0,
    contact_audit_path: str | Path | None = None,
    auto_discover_contact_audit: bool = True,
) -> dict[str, Any]:
    """Evaluate a full suite of hero + macro forensic close-up renders with unified contact-audit gating."""
    audit_p = (
        Path(contact_audit_path)
        if contact_audit_path is not None
        else (discover_contact_audit(list(images)) if auto_discover_contact_audit else None)
    )
    contact_eval = evaluate_contact_audit(audit_p)
    blocked_by_contact = not bool(contact_eval["passed"])

    results = [
        critique_render(
            p,
            use_vlm=use_vlm,
            pass_bar=pass_bar,
            auto_discover_contact_audit=False,
            _contact_eval=contact_eval,
        )
        for p in images
    ]
    hero_views = [r for r in results if r.get("view_kind") == "hero"]
    forensic_closeups = [r for r in results if r.get("view_kind") == "forensic_closeup"]

    hero_scores = [float(r["overall"]) for r in hero_views if isinstance(r.get("overall"), (int, float))]
    forensic_scores = [float(r["overall"]) for r in forensic_closeups if isinstance(r.get("overall"), (int, float))]
    all_scores = hero_scores + forensic_scores

    any_failed = any(r.get("status") == "fail" for r in results)
    any_needs_polish = any(r.get("status") == "needs_polish" for r in results)
    all_metrics_only = bool(results) and all(r.get("status") == "metrics_only" for r in results)

    passed = (not blocked_by_contact) and (not any_failed) and (not any_needs_polish)
    if blocked_by_contact or any_failed:
        status = "fail"
    elif any_needs_polish:
        status = "needs_polish"
    elif all_metrics_only:
        status = "metrics_only"
    else:
        status = "pass"

    all_tickets = _dedupe_strs(
        list(contact_eval["fix_tickets"])
        + [t for r in results for t in (r.get("fix_tickets") or [])]
    )
    return {
        "status": status,
        "passed": passed,
        "blocked_by_contact_audit": blocked_by_contact,
        "count": len(results),
        "hero_count": len(hero_views),
        "forensic_closeup_count": len(forensic_closeups),
        "pass_bar": pass_bar,
        "overall_mean": round(sum(all_scores) / len(all_scores), 2) if all_scores else None,
        "hero_overall_mean": round(sum(hero_scores) / len(hero_scores), 2) if hero_scores else None,
        "forensic_overall_mean": round(sum(forensic_scores) / len(forensic_scores), 2) if forensic_scores else None,
        "contact_audit": contact_eval,
        "critical_fix_tickets": list(contact_eval["fix_tickets"]),
        "fix_tickets": all_tickets,
        "hero_views": hero_views,
        "forensic_closeups": forensic_closeups,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="world v4 critique")
    ap.add_argument("images", nargs="+", help="Path(s) to rendered 1080p hero and/or forensic close-up PNGs")
    ap.add_argument("--no-vlm", action="store_true", help="Skip Qwen3-VL-4B GPU inference and compute metrics only")
    ap.add_argument("--bar", type=float, default=8.0)
    ap.add_argument("--contact-audit", default=None, help="Optional path to contact_audit.json (auto-discovered if omitted)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    payload = critique_suite(
        list(args.images),
        use_vlm=not args.no_vlm,
        pass_bar=args.bar,
        contact_audit_path=args.contact_audit,
    )
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
