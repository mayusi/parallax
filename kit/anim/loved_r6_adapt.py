"""loved_r6_adapt.py — Retrieval & curve-preserving adaptation over the 315+ native loved R6 clips.

Instead of synthesizing sparse 8-key-pose approximations from scratch, this module indexes the
owner-loved native Roblox R6 library (``assets/animations/library/owner_picks.json`` +
``_artifacts/r6data/labels.jsonl`` + ``_artifacts/r6lib/clips/*.clip.json``) and adapts matched
60fps clips cleanly — preserving real Moon Animator limb slides, crisp holds, and whip curves.

Python API:
    retrieve_loved_clips(prompt, category=None, top_k=5, root=ROOT)
    adapt_loved_clip(prompt, name, style="proper", mirror=False, tempo=1.0, root=ROOT)

CLI (single-line JSON):
    python kit/anim/loved_r6_adapt.py index [--category <cat>]
    python kit/anim/loved_r6_adapt.py retrieve "<prompt>" [--category <cat>] [--top-k 5]
    python kit/anim/loved_r6_adapt.py adapt "<prompt>" --name <Name> [--style proper] [--mirror] [--tempo 1.0] --out <clip.json>
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import sys
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import derive as D  # noqa: E402
import loved_lib as LL  # noqa: E402

JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")

STYLE_PRESETS: dict[str, dict[str, float]] = {
    "proper": {"tempo": 1.0, "amp": 1.0},
    "snappy": {"tempo": 1.15, "amp": 1.06},
    "aggressive": {"tempo": 1.12, "amp": 1.12},
    "heavy": {"tempo": 0.85, "amp": 1.08},
    "athletic": {"tempo": 1.08, "amp": 1.05},
    "subtle": {"tempo": 0.95, "amp": 0.82},
    "calm": {"tempo": 0.90, "amp": 0.85},
    "heroic": {"tempo": 1.04, "amp": 1.08},
}

KIND_TO_CATEGORY: dict[str, str] = {
    "attack": "combat",
    "m1/combo": "combat",
    "ability": "combat",
    "defence": "combat",
    "dash": "locomotion",
    "run": "locomotion",
    "walk": "locomotion",
    "jump": "acrobatic",
    "idle": "idle",
    "dance": "emote",
    "reaction": "reaction",
    "other": "other",
}

GROUP_TO_CATEGORY: dict[str, str] = {
    "combat": "combat",
    "locomotion": "locomotion",
    "idle": "idle",
    "dance_emote": "emote",
    "other": "other",
}

SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    ("punch", "jab", "cross", "hook", "boxing", "brawl", "fist", "combo", "m1", "combat", "strike", "muay", "thai", "uppercut"),
    ("slash", "sword", "katana", "blade", "cut", "cleave", "swing", "greatsword", "claymore", "kesa"),
    ("kick", "roundhouse", "stomp", "knee", "slam", "downslam", "uptilt"),
    ("block", "parry", "guard", "defence", "defense", "shield"),
    ("dash", "dodge", "roll", "slide", "evade", "step"),
    ("run", "sprint", "jog", "chase"),
    ("walk", "stride", "stroll", "march"),
    ("climb", "hang", "ledge", "wallrun", "wall", "vault", "parkour", "pull", "bar"),
    ("jump", "leap", "flip", "air", "fall", "land", "swim"),
    ("idle", "stance", "ready", "breathe", "stand", "aim"),
    ("dance", "emote", "taunt", "wave", "shuffle", "cheer", "celebrate"),
    ("hit", "hurt", "damage", "knocked", "knockback", "stagger", "reaction", "victim"),
    ("spin", "whirl", "tornado", "skill", "ability", "charge", "finisher", "heavy"),
)

_SYNONYM_MAP: dict[str, set[str]] = {}
for _grp in SYNONYM_GROUPS:
    _gset = set(_grp)
    for _tok in _grp:
        _SYNONYM_MAP.setdefault(_tok, set()).update(_gset)

_INDEX_CACHE: dict[tuple[str, bool, bool], list[dict[str, Any]]] = {}


def _resolve_root(root: str | None) -> str:
    base = os.path.abspath(root or ROOT)
    picks_rel = os.path.join("assets", "animations", "library", "owner_picks.json")
    if os.path.isfile(os.path.join(base, picks_rel)):
        return base
    return ROOT


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    # Split camelCase and punctuation into lowercase tokens
    split = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(text))
    return [t for t in re.findall(r"[a-z0-9]+", split.lower()) if len(t) >= 2 or t in ("a", "d", "s", "w")]


def _expand_tokens(tokens: list[str]) -> set[str]:
    out = set(tokens)
    for t in tokens:
        if t in _SYNONYM_MAP:
            out.update(_SYNONYM_MAP[t])
    return out


def _normalize_category(cat: str | None) -> str | None:
    if not cat:
        return None
    c = str(cat).strip().lower()
    aliases = {
        "m1": "combat",
        "m1/combo": "combat",
        "attack": "combat",
        "fight": "combat",
        "melee": "combat",
        "weapon": "combat",
        "loco": "locomotion",
        "movement": "locomotion",
        "run": "locomotion",
        "walk": "locomotion",
        "dash": "locomotion",
        "dance": "emote",
        "dance_emote": "emote",
        "acro": "acrobatic",
        "parkour": "acrobatic",
        "calisthenics": "acrobatic",
        "exercise": "acrobatic",
        "jump": "acrobatic",
        "react": "reaction",
    }
    return aliases.get(c, c)


def load_loved_index(
    root: str = ROOT,
    *,
    include_laggy: bool = False,
    game_only: bool = False,
) -> list[dict[str, Any]]:
    """Index all owner-loved native R6 clips available on disk."""
    base = _resolve_root(root)
    cache_key = (base, bool(include_laggy), bool(game_only))
    if cache_key in _INDEX_CACHE:
        return _INDEX_CACHE[cache_key]

    picks_path = os.path.join(base, "assets", "animations", "library", "owner_picks.json")
    clips_dir = os.path.join(base, "_artifacts", "r6lib", "clips")
    if not os.path.isfile(clips_dir) and not os.path.isdir(clips_dir):
        clips_dir = os.path.join(ROOT, "_artifacts", "r6lib", "clips")

    labels_by_id: dict[str, dict[str, Any]] = {}
    labels_path = os.path.join(base, "_artifacts", "r6data", "labels.jsonl")
    if not os.path.isfile(labels_path):
        labels_path = LL.LABELS
    if os.path.isfile(labels_path):
        with open(labels_path, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                try:
                    rec = json.loads(s)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("augmentation") is None and rec.get("id"):
                    labels_by_id[str(rec["id"])] = rec

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    if os.path.isfile(picks_path):
        with open(picks_path, encoding="utf-8") as fh:
            picks = json.load(fh).get("picks", [])
        for r in picks:
            if not isinstance(r, dict) or r.get("verdict") != "love":
                continue
            if not include_laggy and bool(r.get("laggy")):
                continue
            cid = str(r.get("id") or "")
            if not cid or cid in seen:
                continue
            clip_path = os.path.join(clips_dir, f"{cid}.clip.json")
            if not os.path.isfile(clip_path):
                continue
            lab = labels_by_id.get(cid, {})
            licence = str(lab.get("licence") or ("game" if r.get("source") == "Creator Store" else "reference"))
            if game_only and licence != "game":
                continue
            kind = str(r.get("kind") or lab.get("kind") or "other")
            group = str(lab.get("group") or "")
            category = KIND_TO_CATEGORY.get(kind) or GROUP_TO_CATEGORY.get(group) or "other"
            name = str(r.get("name") or cid)
            pack = str(r.get("pack") or lab.get("pack") or "")
            tags = list(lab.get("tags") or [])
            text = str(lab.get("text") or "")
            name_tokens = _tokenize(name)
            meta_tokens = _tokenize(" ".join([kind, category, group, pack, " ".join(tags), text]))
            rows.append(
                {
                    "id": cid,
                    "name": name,
                    "kind": kind,
                    "category": category,
                    "group": group or category,
                    "pack": pack,
                    "creator": str(r.get("creator") or lab.get("creator") or ""),
                    "source": str(r.get("source") or lab.get("source") or ""),
                    "licence": licence,
                    "duration": float(r.get("duration") or 0.0),
                    "keyframes": int(r.get("keyframes") or 0),
                    "keys_per_s": float(r.get("keys_per_s") or 0.0),
                    "loop": bool(lab.get("loop", kind in ("idle", "walk", "run"))),
                    "tags": tags,
                    "text": text,
                    "clip_path": clip_path,
                    "_name_tokens": set(name_tokens),
                    "_meta_tokens": set(meta_tokens),
                    "_name_lower": name.lower(),
                }
            )
            seen.add(cid)

    _INDEX_CACHE[cache_key] = rows
    return rows


def retrieve_loved_clips(
    prompt: str,
    category: str | None = None,
    top_k: int = 5,
    root: str = ROOT,
    *,
    min_score: float = 0.0,
    game_only: bool = False,
) -> list[dict[str, Any]]:
    """Retrieve and rank matching loved native R6 clips for a natural-language prompt."""
    index = load_loved_index(root=root, game_only=game_only)
    if not index:
        return []

    q_str = str(prompt or "").strip().lower()
    q_tokens = _tokenize(q_str)
    q_set = set(q_tokens)
    q_expanded = _expand_tokens(q_tokens)
    cat_norm = _normalize_category(category)

    # Infer a soft category hint from prompt when none provided
    inferred_cat = cat_norm
    if inferred_cat is None and q_expanded:
        if q_expanded & {"punch", "jab", "cross", "hook", "slash", "sword", "katana", "kick", "combat", "m1", "combo", "block", "strike", "muay"}:
            inferred_cat = "combat"
        elif q_expanded & {"run", "sprint", "walk", "dash", "dodge", "roll", "slide"}:
            inferred_cat = "locomotion"
        elif q_expanded & {"idle", "stance", "ready"}:
            inferred_cat = "idle"
        elif q_expanded & {"dance", "emote", "shuffle", "wave"}:
            inferred_cat = "emote"
        elif q_expanded & {"climb", "hang", "ledge", "jump", "flip", "wallrun", "swim"}:
            inferred_cat = "acrobatic"
        elif q_expanded & {"knocked", "damage", "hurt", "reaction", "victim"}:
            inferred_cat = "reaction"

    scored: list[tuple[float, str, dict[str, Any]]] = []
    for rec in index:
        name_toks = rec["_name_tokens"]
        meta_toks = rec["_meta_tokens"]
        all_toks = name_toks | meta_toks
        all_exp = _expand_tokens(list(all_toks))

        score = 0.0
        if q_str and q_str in rec["_name_lower"]:
            score += 0.45
        if q_set:
            exact_name = len(q_set & name_toks) / max(len(q_set), 1)
            exact_all = len(q_set & all_toks) / max(len(q_set), 1)
            syn_all = len(q_expanded & all_exp) / max(len(q_expanded), 1)
            score += 0.42 * exact_name + 0.28 * exact_all + 0.22 * syn_all
        else:
            score += 0.20

        # Category alignment
        rec_cat = rec["category"]
        if cat_norm is not None:
            if rec_cat == cat_norm or rec["group"] == cat_norm:
                score += 0.22
            elif cat_norm == "acrobatic" and rec_cat in ("locomotion", "combat") and (all_toks & {"jump", "climb", "hang", "roll", "flip", "wallrun", "dash", "slide", "slam"}):
                score += 0.14
            else:
                score -= 0.18
        elif inferred_cat is not None:
            if rec_cat == inferred_cat or rec["group"] == inferred_cat:
                score += 0.12

        # Prefer clean game-licensed, dense 60fps clips over generic auto-saves or reactions when not asked
        if rec["licence"] == "game":
            score += 0.06
        if rec["keys_per_s"] >= 30.0:
            score += 0.04
        if rec["_name_lower"] in ("automatic save", "keyframesequence", "imported animation clip"):
            score -= 0.12
        if "victim" in all_toks and not (q_set & {"victim", "hit", "hurt", "damage", "knocked", "reaction"}):
            score -= 0.15

        clamped = round(max(0.0, min(1.0, score)), 4)
        if clamped >= min_score:
            pub = {k: v for k, v in rec.items() if not k.startswith("_")}
            pub["score"] = clamped
            scored.append((clamped, rec["id"], pub))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[: max(1, int(top_k))]]


def _ensure_r6_60fps(clip: dict[str, Any]) -> dict[str, Any]:
    """Ensure dense 60fps curves and all 6 canonical R6 joints while preserving real limb slides."""
    out = copy.deepcopy(clip)
    out["rig"] = "R6"
    times = out.get("times") or []
    fps = float(out.get("fps") or 30.0)
    if len(times) >= 2 and abs(fps - 60.0) > 0.5:
        D.op_retime(out, duration=float(times[-1]), fps=60)
    else:
        out["fps"] = 60
        if times:
            out["duration"] = float(times[-1])
    n = len(out.get("times") or [])
    joints = out.setdefault("joints", {})
    rest_frame = [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]
    for j in JOINTS:
        if j not in joints or len(joints[j].get("frames") or []) != n:
            joints[j] = {"frames": [list(rest_frame) for _ in range(n)]}
    return out


def _apply_stance_blend(
    clip: dict[str, Any],
    *,
    blend_in_frames: int = 5,
    blend_out_frames: int = 7,
    stance_weight: float = 0.25,
) -> dict[str, Any]:
    """Smoothly blend start/end edges toward clean grounded stance (or close loop seamlessly)."""
    n = len(clip.get("times") or [])
    if n < 8:
        return clip
    loop = bool(clip.get("loop"))
    if loop:
        seam = min(6, max(2, n // 6))
        for j in JOINTS:
            F = D.frames_of(clip, j)
            target = F[0]
            out = F.copy()
            for k in range(seam):
                idx = n - seam + k
                u = (k + 1) / float(seam)
                w = u * u * (3.0 - 2.0 * u)
                out[idx, :4] = C.slerp(F[idx, :4], target[:4], w)
                out[idx, 4:7] = F[idx, 4:7] * (1.0 - w) + target[4:7] * w
            out[-1] = target
            D.set_frames(clip, j, out)
        return clip

    sw = float(np.clip(stance_weight, 0.0, 1.0))
    if sw <= 1e-4 or n < blend_in_frames + blend_out_frames + 6:
        return clip

    neutral_q = np.array([0.0, 0.0, 0.0, 1.0], dtype=float)
    neutral_p = np.zeros(3, dtype=float)
    for j in JOINTS:
        F = D.frames_of(clip, j)
        out = F.copy()
        if blend_in_frames > 0:
            for i in range(blend_in_frames):
                u = i / float(blend_in_frames)
                w = sw * (1.0 - u * u * (3.0 - 2.0 * u))
                out[i, :4] = C.slerp(F[i, :4], neutral_q, w)
                out[i, 4:7] = F[i, 4:7] * (1.0 - w) + neutral_p * w
        if blend_out_frames > 0:
            for k in range(blend_out_frames):
                idx = n - blend_out_frames + k
                u = (k + 1) / float(blend_out_frames)
                w = sw * (u * u * (3.0 - 2.0 * u))
                out[idx, :4] = C.slerp(F[idx, :4], neutral_q, w)
                out[idx, 4:7] = F[idx, 4:7] * (1.0 - w) + neutral_p * w
        D.set_frames(clip, j, out)
    return clip


def adapt_loved_clip(
    prompt: str,
    name: str,
    style: str = "proper",
    mirror: bool = False,
    tempo: float = 1.0,
    category: str | None = None,
    clip_id: str | None = None,
    blend_in_frames: int = 5,
    blend_out_frames: int = 7,
    stance_weight: float = 0.25,
    root: str = ROOT,
) -> dict[str, Any]:
    """Retrieve and cleanly adapt a loved native 60fps R6 clip for ``prompt``."""
    base = _resolve_root(root)
    chosen: dict[str, Any] | None = None
    if clip_id:
        for rec in load_loved_index(root=base, include_laggy=True):
            if rec["id"] == clip_id:
                chosen = {k: v for k, v in rec.items() if not k.startswith("_")}
                chosen["score"] = 1.0
                break
        if chosen is None:
            raise LookupError(f"Loved clip id {clip_id!r} not found in native R6 library")
    else:
        matches = retrieve_loved_clips(prompt, category=category, top_k=5, root=base)
        if not matches:
            raise LookupError(f"No native loved R6 clips available for prompt {prompt!r}")
        chosen = matches[0]

    with open(chosen["clip_path"], encoding="utf-8") as fh:
        raw = json.load(fh)

    clip = _ensure_r6_60fps(raw)
    preset = STYLE_PRESETS.get(str(style or "proper").strip().lower(), STYLE_PRESETS["proper"])
    eff_tempo = max(0.35, min(2.5, float(tempo) * float(preset["tempo"])))
    eff_amp = float(preset["amp"])

    if abs(eff_tempo - 1.0) > 1e-3 and float(clip.get("duration") or 0.0) > 0.05:
        new_dur = max(0.15, float(clip["times"][-1]) / eff_tempo)
        D.op_retime(clip, duration=new_dur, fps=60)
        # Scale events to match new duration
        if isinstance(clip.get("events"), list):
            for ev in clip["events"]:
                if isinstance(ev, dict) and "t" in ev:
                    ev["t"] = round(float(ev["t"]) / eff_tempo, 4)

    if abs(eff_amp - 1.0) > 1e-3:
        D.op_amplify(clip, list(JOINTS), eff_amp)

    if mirror:
        D.op_mirror(clip)

    _apply_stance_blend(
        clip,
        blend_in_frames=int(blend_in_frames),
        blend_out_frames=int(blend_out_frames),
        stance_weight=float(stance_weight),
    )

    clip["schema"] = 1
    clip["name"] = str(name)
    clip["rig"] = "R6"
    clip["fps"] = 60
    clip["duration"] = float(clip["times"][-1]) if clip.get("times") else 0.0
    clip["priority"] = clip.get("priority") or ("Movement" if chosen["category"] == "locomotion" else "Action")
    clip["source"] = {
        "kind": "loved_r6_adapt",
        "engine": "loved_r6_adapt",
        "quality_tier": "tier1_loved_r6",
        "adapted_from": {
            "id": chosen["id"],
            "name": chosen["name"],
            "kind": chosen["kind"],
            "category": chosen["category"],
            "pack": chosen.get("pack", ""),
            "creator": chosen.get("creator", ""),
            "licence": chosen.get("licence", "game"),
            "retrieval_score": float(chosen.get("score", 1.0)),
        },
        "prompt": str(prompt),
        "style": str(style),
        "mirror": bool(mirror),
        "tempo": round(eff_tempo, 4),
    }
    return clip


def _flag(argv: list[str], name: str, default: Any = None) -> Any:
    if name in argv:
        idx = argv.index(name)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return default


def _emit(payload: dict[str, Any]) -> int:
    print(json.dumps(payload, separators=(",", ":")))
    return 0 if payload.get("status") == "pass" else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        return _emit({
            "schema": 1,
            "status": "fail",
            "summary": "usage: loved_r6_adapt.py index | retrieve <prompt> | adapt <prompt> --name <Name> --out <clip.json>",
        })
    cmd = args[0].lower()
    cat = _flag(args, "--category")
    root = _flag(args, "--root", ROOT)

    try:
        if cmd == "index":
            items = load_loved_index(root=root)
            cat_n = _normalize_category(cat)
            if cat_n:
                items = [r for r in items if r["category"] == cat_n]
            cats: dict[str, int] = {}
            for r in items:
                cats[r["category"]] = cats.get(r["category"], 0) + 1
            return _emit({
                "schema": 1,
                "status": "pass",
                "count": len(items),
                "categories": cats,
                "summary": f"indexed {len(items)} native loved R6 clips",
            })

        if cmd == "retrieve":
            if len(args) < 2:
                return _emit({"schema": 1, "status": "fail", "summary": "retrieve requires <prompt>"})
            prompt = args[1]
            top_k = int(_flag(args, "--top-k", 5))
            hits = retrieve_loved_clips(prompt, category=cat, top_k=top_k, root=root)
            return _emit({
                "schema": 1,
                "status": "pass" if hits else "warn",
                "prompt": prompt,
                "count": len(hits),
                "matches": [
                    {
                        "id": h["id"],
                        "name": h["name"],
                        "category": h["category"],
                        "kind": h["kind"],
                        "score": h["score"],
                        "duration": h["duration"],
                        "licence": h["licence"],
                    }
                    for h in hits
                ],
                "summary": f"retrieved {len(hits)} loved R6 clips for {prompt!r}",
            })

        if cmd == "adapt":
            if len(args) < 2:
                return _emit({"schema": 1, "status": "fail", "summary": "adapt requires <prompt>"})
            prompt = args[1]
            out_path = _flag(args, "--out")
            name = _flag(args, "--name") or (
                os.path.splitext(os.path.basename(out_path))[0].split(".")[0] if out_path else "LovedAdapt"
            )
            style = _flag(args, "--style", "proper")
            mirror = "--mirror" in args
            tempo = float(_flag(args, "--tempo", 1.0))
            clip_id = _flag(args, "--clip-id")
            clip = adapt_loved_clip(
                prompt,
                name=name,
                style=style,
                mirror=mirror,
                tempo=tempo,
                category=cat,
                clip_id=clip_id,
                root=root,
            )
            if out_path:
                os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
                with open(out_path, "w", encoding="utf-8") as fh:
                    json.dump(clip, fh, indent=1)
            return _emit({
                "schema": 1,
                "status": "pass",
                "name": clip["name"],
                "out": out_path,
                "fps": clip["fps"],
                "frames": len(clip["times"]),
                "duration": round(float(clip["duration"]), 4),
                "adapted_from": clip["source"]["adapted_from"],
                "summary": f"adapted {clip['source']['adapted_from']['id']} ({clip['source']['adapted_from']['name']}) -> {clip['name']}",
            })

        return _emit({"schema": 1, "status": "fail", "summary": f"unknown command {cmd!r}"})
    except Exception as exc:
        return _emit({"schema": 1, "status": "fail", "summary": f"{type(exc).__name__}: {exc}"})


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
