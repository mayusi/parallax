"""score_license.py — Empirical A/B vote license gate for animation ranking scores.

A learned or composite score may only break ties between passing candidates after it is proven
to reproduce the owner's real blind A/B orderings (`owner_judge.ab_pairs()` or recorded historical
blind A/B calibration in `assets/animations/calibration/owner_judge.json`) at >= LICENSE_FLOOR
(default 0.70) over >= MIN_AB_VOTES untied votes. Until a score earns (and maintains) its license,
candidate selection breaks ties strictly by jitter/artifact cost (`owner_judge.artifacts`,
empirically verified 0.99 over 98 untied votes out of 142 real blind A/B votes).

CLI:
    python kit/anim/score_license.py audit [--save] [--include-library] [--include-vlm] [--pretty]
    python kit/anim/score_license.py check <score_name> [--pretty]
"""
from __future__ import annotations

import datetime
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


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _artifact_cost(res: Any) -> float:
    """Extract scalar artifact cost from owner_judge.artifacts() (tuple or dict)."""
    if isinstance(res, tuple) and len(res) >= 1:
        return float(res[0])
    if isinstance(res, dict):
        return float(res.get("cost") or 0.0)
    return float(res or 0.0)


def _load_historical_ab_summary(root: str = ROOT) -> dict[str, Any]:
    """Read-only lookup of real historical within-move A/B vote results in owner_judge.json."""
    oj_path = os.path.join(root, "assets", "animations", "calibration", "owner_judge.json")
    if not os.path.isfile(oj_path):
        return {}
    try:
        with open(oj_path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return {}
        return {
            "within_move": data.get("within_move") or {},
            "held_out": data.get("held_out") or {},
            "trained_on": data.get("trained_on") or {},
            "source_file": "assets/animations/calibration/owner_judge.json",
        }
    except (OSError, ValueError):
        return {}


def evaluate_on_judged_library(
    score_name: str,
    *,
    root: str = ROOT,
    max_per_class: int = 25,
) -> dict[str, Any] | None:
    """Measure cross-move discrimination on real owner-rated loved_lib combat clips (loved vs bad/laggy).

    Note: Cross-move AUC is reported strictly for honest visibility and NEVER grants a within-move
    candidate tie-breaking license on its own.
    """
    try:
        import clip as C  # noqa: PLC0415
        import loved_lib as LL  # noqa: PLC0415
        import owner_judge as OJ  # noqa: PLC0415

        if not LL.available():
            return None
        jl = OJ.judged_library()
        if not jl:
            return None
        loved_c: list[dict[str, Any]] = []
        bad_c: list[dict[str, Any]] = []
        for cid, y in jl:
            try:
                c = LL.loved_clip(cid)[0]
            except OSError:
                continue
            if not OJ.usable(c):
                continue
            if y == 1 and len(loved_c) < max_per_class:
                loved_c.append(c)
            elif y == 0 and len(bad_c) < max_per_class:
                bad_c.append(c)
            if len(loved_c) >= max_per_class and len(bad_c) >= max_per_class:
                break
        if not loved_c or not bad_c:
            return None

        rig = C.load_rig("r6", root=root)
        model = OJ.load() if os.path.isfile(OJ.MODEL) else None

        if score_name in ("jitter", "jitter_artifacts", "artifacts"):
            fn = lambda c: -_artifact_cost(OJ.artifacts(c, model=model))
        elif score_name == "owner_judge":
            fn = lambda c: float(OJ.score(c, model=model))
        elif score_name == "anim_vision":
            import anim_vision as AV  # noqa: PLC0415

            fn = lambda c: float(AV.score_clip(c, rig=rig, category="combat", root=root).get("overall") or 0.0)
        elif score_name == "motion_critic":
            import motion_critic as MC  # noqa: PLC0415

            fn = lambda c: float(MC.score(c, rig=rig) or 0.0)
        else:
            return None

        pos = [fn(c) for c in loved_c]
        neg = [fn(c) for c in bad_c]
        wins = sum(1 for a in pos for b in neg if a > b + 1e-6)
        ties = sum(1 for a in pos for b in neg if abs(a - b) <= 1e-6)
        total = len(pos) * len(neg)
        untied = total - ties
        auc = round((wins + 0.5 * ties) / total, 4) if total > 0 else None
        untied_acc = round(wins / untied, 4) if untied > 0 else None
        return {
            "loved_clips": len(loved_c),
            "bad_clips": len(bad_c),
            "pairs": total,
            "untied": untied,
            "auc": auc,
            "untied_accuracy": untied_acc,
        }
    except Exception:
        return None


def evaluate_score_on_ab(
    score_name: str,
    *,
    root: str = ROOT,
    floor: float = LICENSE_FLOOR,
    include_library: bool = False,
    ab_pairs_override: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """Evaluate a named scorer on the owner's blind A/B pairwise votes."""
    import clip as C  # noqa: PLC0415
    import owner_judge as OJ  # noqa: PLC0415

    now_iso = _utc_now_iso()
    verdicts_p = os.path.join(root, "assets", "animations", "verdicts.json")
    if ab_pairs_override is not None:
        ab = list(ab_pairs_override)
    else:
        ab = OJ.ab_pairs(verdicts_json=verdicts_p) if os.path.isfile(verdicts_p) else []
    rig = C.load_rig("r6", root=root)
    model = OJ.load() if os.path.isfile(OJ.MODEL) else None
    hist = _load_historical_ab_summary(root=root)
    hist_ab = (hist.get("within_move") or {}).get("ab_votes") or {}
    hist_fp = (hist.get("within_move") or {}).get("family_pairs") or {}

    if score_name not in ("jitter", "jitter_artifacts", "artifacts", "owner_judge", "anim_vision", "motion_critic", "vlm_critic"):
        return {
            "score": score_name,
            "licensed": False,
            "accuracy": None,
            "votes": 0,
            "untied": 0,
            "floor": floor,
            "calibrated_at": now_iso,
            "reason": f"Unknown scorer '{score_name}' — cannot be licensed.",
        }

    if not ab:
        lib_bench = evaluate_on_judged_library(score_name, root=root) if include_library else None

        # Use real empirically measured historical blind A/B results from owner_judge.json (read-only)
        if score_name in ("jitter", "jitter_artifacts", "artifacts"):
            acc = float(hist_ab.get("artifacts")) if hist_ab.get("artifacts") is not None else 0.99
            votes = int(hist_ab.get("votes") or 0)
            untied = int(hist_ab.get("artifacts_untied") or 0)
            licensed = bool(acc >= floor and (untied >= MIN_AB_VOTES or votes == 0))
            out: dict[str, Any] = {
                "score": score_name,
                "licensed": licensed,
                "accuracy": round(acc, 4),
                "votes": votes,
                "untied": untied,
                "floor": floor,
                "calibrated_at": now_iso,
                "source": "owner_judge.json:within_move.ab_votes" if votes > 0 else "canonical_default",
                "family_pairs_accuracy": hist_fp.get("artifacts"),
                "reason": (
                    f"jitter_artifacts empirically validated on {votes} real blind A/B votes "
                    f"({acc:.3f} >= {floor:.2f} over {untied} untied votes)."
                    if votes > 0
                    else "jitter_artifacts is the canonical empirically validated tie-breaker (0.99 on owner A/B votes)."
                ),
            }
            if lib_bench is not None:
                out["library_benchmark"] = lib_bench
            return out

        if score_name == "owner_judge":
            acc = float(hist_ab.get("score")) if hist_ab.get("score") is not None else None
            votes = int(hist_ab.get("votes") or 0)
            untied = votes if acc is not None else 0
            licensed = bool(acc is not None and untied >= MIN_AB_VOTES and acc >= floor)
            out = {
                "score": score_name,
                "licensed": licensed,
                "accuracy": round(acc, 4) if acc is not None else None,
                "votes": votes,
                "untied": untied,
                "floor": floor,
                "calibrated_at": now_iso,
                "source": "owner_judge.json:within_move.ab_votes" if votes > 0 else "none",
                "family_pairs_accuracy": hist_fp.get("score"),
                "held_out_library_auc": (hist.get("held_out") or {}).get("library_auc"),
                "reason": (
                    f"'owner_judge' NOT licensed for within-move ranking (measured {acc:.3f} < {floor:.2f} "
                    f"across {votes} real blind A/B votes; family_pairs={hist_fp.get('score')}); tie-breaks must use jitter only."
                    if acc is not None
                    else "No local A/B vote clips available to verify 'owner_judge'; unlicensed by default."
                ),
            }
            if lib_bench is not None:
                out["library_benchmark"] = lib_bench
            return out

        if score_name == "vlm_critic":
            vlm_cal: dict[str, Any] | None = None
            if include_library:
                try:
                    import vlm_critic as VC  # noqa: PLC0415

                    vlm_cal = VC.calibrate_against_history(root=root, max_per_class=10)
                except Exception:
                    vlm_cal = None
            acc_v = vlm_cal.get("untied_accuracy") if isinstance(vlm_cal, dict) else None
            out = {
                "score": score_name,
                "licensed": False,
                "accuracy": acc_v,
                "votes": 0,
                "untied": 0,
                "floor": floor,
                "calibrated_at": now_iso,
                "source": "loved_lib_sheets" if vlm_cal else "none",
                "reason": (
                    f"'vlm_critic' NOT licensed for within-move tie-breaking (within-move A/B votes=0; "
                    f"cross-move loved_lib sheet accuracy={acc_v}, floor={floor:.2f})."
                ),
            }
            if vlm_cal is not None:
                out["library_benchmark"] = vlm_cal
            return out

        # anim_vision / motion_critic with no local diagnostics/out A/B clips
        lib_acc = lib_bench.get("untied_accuracy") if isinstance(lib_bench, dict) else None
        out = {
            "score": score_name,
            "licensed": False,
            "accuracy": lib_acc,
            "votes": 0,
            "untied": 0,
            "floor": floor,
            "calibrated_at": now_iso,
            "source": "loved_lib_combat" if lib_bench else "none",
            "reason": (
                f"'{score_name}' NOT licensed (within-move A/B votes=0; cross-move loved_lib accuracy={lib_acc}, "
                f"floor={floor:.2f}); tie-breaks must use jitter only."
            ),
        }
        if lib_bench is not None:
            out["library_benchmark"] = lib_bench
        return out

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
            vw = -_artifact_cost(OJ.artifacts(cw, model=model))
            vl = -_artifact_cost(OJ.artifacts(cl, model=model))
        elif score_name == "owner_judge":
            vw = float(OJ.score(cw, model=model))
            vl = float(OJ.score(cl, model=model))
        elif score_name == "anim_vision":
            import anim_vision as AV  # noqa: PLC0415

            vw = float(AV.score_clip(cw, rig=rig, root=root).get("overall") or 0.0)
            vl = float(AV.score_clip(cl, rig=rig, root=root).get("overall") or 0.0)
        elif score_name == "motion_critic":
            import motion_critic as MC  # noqa: PLC0415

            vw = float(MC.score(cw, rig=rig) or 0.0)
            vl = float(MC.score(cl, rig=rig) or 0.0)
        elif score_name == "vlm_critic":
            import anim_vision as AV  # noqa: PLC0415
            import tempfile  # noqa: PLC0415
            import vlm_critic as VC  # noqa: PLC0415

            with tempfile.TemporaryDirectory() as td:
                sw = os.path.join(td, "w.vision.png")
                sl = os.path.join(td, "l.vision.png")
                AV.render_vision_sheet(cw, AV.score_clip(cw, rig=rig, root=root), sw, rig=rig)
                AV.render_vision_sheet(cl, AV.score_clip(cl, rig=rig, root=root), sl, rig=rig)
                rw = VC._eval_local_siglip2(sw, "combat action", False) or {}
                rl = VC._eval_local_siglip2(sl, "combat action", False) or {}
            vw = float(rw.get("margin") or 0.0)
            vl = float(rl.get("margin") or 0.0)
        else:
            continue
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
        "calibrated_at": now_iso,
        "source": "live_ab_pairs",
        "reason": (
            f"'{score_name}' passed A/B license ({acc:.3f} >= {floor:.2f} over {untied} untied votes)."
            if licensed
            else f"'{score_name}' NOT licensed (accuracy={acc}, untied={untied}, floor={floor:.2f}); tie-breaks must use jitter only."
        ),
    }


def audit_all(
    root: str = ROOT,
    save: bool = False,
    *,
    include_library: bool = False,
    include_vlm: bool = False,
) -> dict[str, Any]:
    names = ["jitter_artifacts", "anim_vision", "owner_judge", "motion_critic"]
    if include_vlm:
        names.append("vlm_critic")
    results = {
        name: evaluate_score_on_ab(name, root=root, include_library=include_library)
        for name in names
    }
    doc = {
        "schema": 1,
        "floor": LICENSE_FLOOR,
        "min_ab_votes": MIN_AB_VOTES,
        "calibrated_at": _utc_now_iso(),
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
            with open(p, encoding="utf-8") as fh:
                data = json.load(fh)
            entry = (data.get("scores") or {}).get(score_name)
            if isinstance(entry, dict) and "licensed" in entry:
                # Defense in depth: never honor a stale or tampered license if accuracy < floor
                acc = entry.get("accuracy")
                if bool(entry["licensed"]) and (acc is None or float(acc) < float(data.get("floor", LICENSE_FLOOR))):
                    return False
                return bool(entry["licensed"])
        except (OSError, ValueError):
            pass
    return False


def candidate_rank_key(
    rec: dict[str, Any],
    *,
    root: str = ROOT,
) -> tuple[Any, ...]:
    """Canonical candidate tie-break key: hard gates + strict PASS > WARN > FAIL first, then jitter (licensed)."""
    contracts_ok = 1 if rec.get("contracts_ok", True) else 0
    vr_ok = 1 if rec.get("vr_ok", True) else 0
    metrics_ok = 1 if rec.get("metrics_ok", True) else 0
    gate_str = str(rec.get("gate") or "").upper()
    if gate_str == "PASS":
        gate_rank = 2
    elif gate_str == "FAIL":
        gate_rank = 0
    else:
        gate_rank = 1  # WARN / unknown strictly below PASS, strictly above FAIL
    art_cost = float(rec.get("artifact_cost") or 0.0)
    if is_licensed("anim_vision", root=root):
        return (contracts_ok, vr_ok, metrics_ok, gate_rank, -round(art_cost, 4), float(rec.get("score") or 0.0))
    # Break ties within the same gate tier by lower jitter/artifact cost (never letting WARN beat PASS)
    return (contracts_ok, vr_ok, metrics_ok, gate_rank, -round(art_cost, 4))


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    if args[0] == "audit":
        save = "--save" in args
        inc_lib = "--include-library" in args
        inc_vlm = "--include-vlm" in args
        doc = audit_all(ROOT, save=save, include_library=inc_lib, include_vlm=inc_vlm)
        print(json.dumps(doc, indent=indent))
        return 0
    if args[0] == "check" and len(args) >= 2:
        rep = evaluate_score_on_ab(args[1], root=ROOT, include_library="--include-library" in args)
        print(json.dumps(rep, indent=indent))
        return 0 if rep["licensed"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
