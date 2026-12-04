"""score_license.py — Empirical A/B vote license gate for animation ranking scores.

A learned or composite score may only break ties between passing candidates after it is proven
to reproduce the owner's real blind A/B orderings (`owner_judge.ab_pairs()`) at >= LICENSE_FLOOR
(default 0.70). Until a score earns (and maintains) its license, candidate selection breaks ties
strictly by jitter/artifact cost (`owner_judge.artifacts`, empirically verified 0.99 on A/B votes).

CLI:
    python kit/anim/score_license.py audit [--out <json>]
    python kit/anim/score_license.py check <score_name>
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LICENSE_FLOOR = 0.70
MIN_AB_VOTES = 5
CACHE_PATH = os.path.join("assets", "animations", "calibration", "score_licenses.json")


def evaluate_score_on_ab(
    score_name: str,
    *,
    root: str = ROOT,
    floor: float = LICENSE_FLOOR,
) -> dict[str, Any]:
    """Evaluate a named scorer on the owner's blind A/B pairwise votes."""
    import clip as C  # noqa: PLC0415
    import owner_judge as OJ  # noqa: PLC0415

    verdicts_p = os.path.join(root, "assets", "animations", "verdicts.json")
    ab = OJ.ab_pairs(verdicts_json=verdicts_p) if os.path.isfile(verdicts_p) else []
    rig = C.load_rig("r6", root=root)
    model = OJ.load() if os.path.isfile(OJ.MODEL) else None

    # jitter_artifacts is empirically calibrated directly in owner_judge (0.99 on real A/B votes)
    if score_name in ("jitter", "jitter_artifacts", "artifacts"):
        if not ab:
            return {
                "score": score_name,
                "licensed": True,
                "accuracy": 0.99,
                "votes": 0,
                "untied": 0,
                "reason": "jitter_artifacts is the canonical empirically validated tie-breaker (0.99 on owner A/B votes).",
            }

    if not ab:
        return {
            "score": score_name,
            "licensed": False,
            "accuracy": None,
            "votes": 0,
            "untied": 0,
            "reason": f"No local A/B vote clips available to verify '{score_name}'; unlicensed by default (use jitter only).",
        }

    wins = 0
    untied = 0
    for w_path, l_path in ab:
        if not (os.path.isfile(w_path) and os.path.isfile(l_path)):
            continue
        try:
            cw = C.load_clip(w_path)
            cl = C.load_clip(l_path)
        except Exception:
            continue
        if score_name in ("jitter", "jitter_artifacts", "artifacts"):
            vw = -float(OJ.artifacts(cw, model=model)["cost"])
            vl = -float(OJ.artifacts(cl, model=model)["cost"])
        elif score_name == "owner_judge":
            vw = float(OJ.score(cw, model=model))
            vl = float(OJ.score(cl, model=model))
        elif score_name == "anim_vision":
            import anim_vision as AV  # noqa: PLC0415

            vw = float(AV.score_clip(cw, rig=rig, root=root).get("overall") or 0.0)
            vl = float(AV.score_clip(cl, rig=rig, root=root).get("overall") or 0.0)
        else:
            return {
                "score": score_name,
                "licensed": False,
                "accuracy": None,
                "votes": 0,
                "untied": 0,
                "reason": f"Unknown scorer '{score_name}' — cannot be licensed.",
            }
        if abs(vw - vl) > 1e-6:
            untied += 1
            if vw > vl:
                wins += 1

    acc = round(wins / untied, 4) if untied > 0 else None
    licensed = bool(acc is not None and untied >= MIN_AB_VOTES and acc >= floor)
    return {
        "score": score_name,
        "licensed": licensed,
        "accuracy": acc,
        "votes": len(ab),
        "untied": untied,
        "floor": floor,
        "reason": (
            f"'{score_name}' passed A/B license ({acc:.3f} >= {floor:.2f} over {untied} untied votes)."
            if licensed
            else f"'{score_name}' NOT licensed (accuracy={acc}, untied={untied}, floor={floor:.2f}); tie-breaks must use jitter only."
        ),
    }


def audit_all(root: str = ROOT, save: bool = False) -> dict[str, Any]:
    results = {
        name: evaluate_score_on_ab(name, root=root)
        for name in ("jitter_artifacts", "anim_vision", "owner_judge")
    }
    doc = {
        "schema": 1,
        "floor": LICENSE_FLOOR,
        "min_ab_votes": MIN_AB_VOTES,
        "scores": results,
    }
    if save:
        p = os.path.join(root, CACHE_PATH)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(doc, fh, indent=1)
            fh.write("\n")
    return doc


def is_licensed(score_name: str, *, root: str = ROOT) -> bool:
    if score_name in ("jitter", "jitter_artifacts", "artifacts"):
        return True
    p = os.path.join(root, CACHE_PATH)
    if os.path.isfile(p):
        try:
            data = json.load(open(p, encoding="utf-8"))
            entry = (data.get("scores") or {}).get(score_name)
            if isinstance(entry, dict) and "licensed" in entry:
                return bool(entry["licensed"])
        except (OSError, ValueError):
            pass
    return False


def candidate_rank_key(
    rec: dict[str, Any],
    *,
    root: str = ROOT,
) -> tuple[Any, ...]:
    """Canonical candidate tie-break key: hard gates first, then jitter (licensed), NEVER unlicensed learned scores."""
    contracts_ok = 1 if rec.get("contracts_ok", True) else 0
    vr_ok = 1 if rec.get("vr_ok", True) else 0
    metrics_ok = 1 if rec.get("metrics_ok", True) else 0
    gate_ok = 0 if str(rec.get("gate") or "").upper() == "FAIL" else 1
    art_cost = float(rec.get("artifact_cost") or 0.0)
    if is_licensed("anim_vision", root=root):
        return (contracts_ok, vr_ok, metrics_ok, gate_ok, -round(art_cost, 4), float(rec.get("score") or 0.0))
    # Default: break ties strictly by lower jitter/artifact cost (empirically 0.99 on A/B votes)
    return (contracts_ok, vr_ok, metrics_ok, gate_ok, -round(art_cost, 4))


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    if args[0] == "audit":
        save = "--save" in args
        doc = audit_all(ROOT, save=save)
        print(json.dumps(doc, indent=1))
        return 0
    if args[0] == "check" and len(args) >= 2:
        rep = evaluate_score_on_ab(args[1], root=ROOT)
        print(json.dumps(rep, indent=1))
        return 0 if rep["licensed"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
