"""make_orchestrator.py — Sprint 5 (§4.1 `kit anim make`): Canonical universal animation pipeline.

Walks every stage of `kit/knowledge/routes.json` in order, runs multi-candidate tournament
selection (`--candidates`), neural/mocap/direct/mirror authoring (`--engine`, `--from-video`,
`--from-blend`), socket-locked stylization, beat-targeted `anim_vision` repair, 3-view visual
review, and SHA-256 provenance verification (`pipeline_guard.py`).

    python kit/anim/make_orchestrator.py <Name> "<brief>" [--dossier <move>] [--category combat|idle|idle_emote|locomotion|acrobatic]
        [--set <Set>] [--clip <clip.json>] [--from-blend <ref.blend>] [--from-video <vid_or_pt>]
        [--engine auto|hymotion|direct|motionbricks|traj-opt|hybrid] [--candidates 3] [--style aggressive]
        [--polish-rounds 2] [--reuse-clip] [--auto] [--skip-tool <tool> --why "<reason>"]
        [--dry-run] [--json] [--out <record.json>]
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
DEFAULT_ROUTES = os.path.join("kit", "knowledge", "routes.json")
MAKE_DIR = os.path.join(".verify", "make")
MAKE_CACHE_DIR = os.path.join(".verify", "make_cache")
PROTECTED_GATES = {"metrics", "proc_gates", "vision", "validate_r6", "guard"}


def _flag(argv, name, default=None):
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            return argv[i + 1]
    return default


def _multi_flag(argv, name):
    out = []
    i = 0
    while i < len(argv):
        if argv[i] == name and i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            out.append(argv[i + 1])
            i += 2
        else:
            i += 1
    return out


def _load_routes(routes_path=None, root=ROOT):
    p = routes_path or DEFAULT_ROUTES
    if not os.path.isabs(p):
        p = os.path.join(root, p)
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)["anim"]


def _stage_defaults(anim, stage):
    reg = anim.get("registry") or {}
    return sorted(k for k, meta in reg.items() if meta.get("stage") == stage and meta.get("default"))


def _run_py(cmd, root):
    proc = subprocess.run([sys.executable] + cmd, cwd=root, capture_output=True, text=True)
    tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip().splitlines()[-1:] or [""]
    return {"cmd": " ".join(cmd), "exit": proc.returncode, "tail": tail[0][:240]}


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _find_clip(name, explicit_clip, root):
    if explicit_clip:
        p = explicit_clip if os.path.isabs(explicit_clip) else os.path.join(root, explicit_clip)
        return p if os.path.isfile(p) else None
    for cand in (
        os.path.join(root, "build", "animations", f"{name}_R6.clip.json"),
        os.path.join(root, "build", "animations", f"{name}.r6.clip.json"),
        os.path.join(root, "build", "animations", f"{name}.clip.json"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def _resolve_eval_category(category, dossier_name=None, name="", brief=""):
    cat = str(category or "combat").strip().lower()
    dlow = str(dossier_name or "").strip().lower()
    if dlow == "dodgeroll" or cat in ("dodge_roll", "acrobatic"):
        return "acrobatic"
    if cat in ("idle", "idle_emote", "reaction") or "reaction" in dlow:
        return "idle_emote"
    if cat in ("combat", "locomotion", "acrobatic", "idle_emote"):
        return cat
    return "combat"


def _clear_localized_leg_clip(clip_data, rig):
    """Smooth localized lateral leg-clearance nudge ONLY on frames where legs self-clip > 0.08 st."""
    try:
        import anim_vision as AV  # noqa: PLC0415
        import clip as C  # noqa: PLC0415
        import numpy as np  # noqa: PLC0415

        W = C.world_frames(clip_data, rig)
        n = len(clip_data.get("times") or [])
        if n < 3 or "Right Leg" not in (clip_data.get("joints") or {}) or "Left Leg" not in (clip_data.get("joints") or {}):
            return
        ovs = np.array([AV._leg_self_clip_depth(rig, [w])[0] for w in W], dtype=float)
        if float(ovs.max()) <= 0.08:
            return
        need = np.maximum(0.0, ovs - 0.04) * 0.65
        k_w = np.exp(-0.5 * (np.arange(-4, 5) / 2.0) ** 2)
        k_w /= k_w.sum()
        pad = np.pad(need, 4, mode="edge")
        sm = np.convolve(pad, k_w, mode="valid")
        for i in range(n):
            d = float(sm[i])
            if d > 1e-4:
                clip_data["joints"]["Right Leg"]["frames"][i][4] = round(
                    float(clip_data["joints"]["Right Leg"]["frames"][i][4]) + d, 5
                )
                clip_data["joints"]["Left Leg"]["frames"][i][4] = round(
                    float(clip_data["joints"]["Left Leg"]["frames"][i][4]) - d, 5
                )
    except Exception:
        pass


def _vision_blocked(v_data, eval_cat):
    if v_data is None:
        return True
    v_flags = [str(f) for f in (v_data.get("flags") or [])]
    v_gate = str(v_data.get("gate") or "UNKNOWN").upper()
    pc_raw = (v_data.get("pose_craft") or {}).get("score")
    pose_craft_sc = float(100.0 if pc_raw is None else pc_raw)
    det_raw = (v_data.get("hygiene") or {}).get("max_detach_studs")
    max_det = float(0.0 if det_raw is None else det_raw)
    blockers = (
        "LEG_SELF_CLIP",
        "TORSO_LIMB_CLIP",
        "FOOT_SLIDE",
        "GROUND_PEN",
        "NO_GROUND_CONTACT",
        "FLOATING_RECOVERY",
        "HOVER_INVERSION",
        "FACING_DRIFT",
        "DEAD_TAIL",
        "UNGROUNDED_ENTRY",
        "UNGROUNDED_EXIT",
    )
    has_blocker = any(f.startswith(blockers) for f in v_flags)
    return (
        (v_gate == "FAIL")
        or has_blocker
        or (max_det > 1.05)
        or (eval_cat == "combat" and pose_craft_sc < 38.0 and v_gate != "PASS")
    )


def _infer_proc_air_kind(name, brief):
    """Resolve proc_air kind ('backflip'|'frontflip'|'fall'|'land'|'jump') using CamelCase/word-boundary tokens.

    Checks clip `name` tokens before `brief` tokens, ignores negated phrases (e.g. 'without falling', 'no fall'),
    and prevents substring false matches (e.g. 'island' != 'land').
    """
    def _toks(text):
        spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text or ""))
        spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
        return re.findall(r"[a-z]+", spaced.lower())

    name_toks = _toks(name)
    brief_toks = _toks(brief)
    all_text = f"{' '.join(name_toks)} {' '.join(brief_toks)}"
    if "backflip" in all_text or "back flip" in all_text:
        return "backflip"
    if (
        "frontflip" in all_text
        or "front flip" in all_text
        or "flip" in set(name_toks)
        or "flip" in set(brief_toks)
        or "somersault" in all_text
    ):
        return "frontflip"

    phase_map = {
        "land": "land",
        "landing": "land",
        "landed": "land",
        "touchdown": "land",
        "fall": "fall",
        "falling": "fall",
        "freefall": "fall",
        "jump": "jump",
        "jumping": "jump",
        "takeoff": "jump",
    }
    negators = {"no", "not", "without", "avoid", "never"}

    def _first_phase(toks):
        for i, tok in enumerate(toks):
            if tok in phase_map:
                if i > 0 and toks[i - 1] in negators:
                    continue
                return phase_map[tok]
        return None

    return _first_phase(name_toks) or _first_phase(brief_toks) or "jump"


def _strip_bracket_metadata(text):
    """Strip PromptX bracketed metadata tags like `[intent=aggressive; 3-hit combo]` before director parsing."""
    cleaned = re.sub(r"\[[^\]]*\]", " ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()


def _is_tumble_clip(clip_path):
    if not clip_path or not os.path.isfile(clip_path):
        return False
    try:
        with open(clip_path, encoding="utf-8") as fh:
            cl = json.load(fh)
        if bool((cl.get("source") or {}).get("full3d_tumble")):
            return True
        if str(cl.get("rig", "R6")).upper() == "R6":
            t_frames = ((cl.get("joints") or {}).get("Torso") or {}).get("frames") or []
            if t_frames:
                import math  # noqa: PLC0415
                import numpy as np  # noqa: PLC0415
                import clip as C  # noqa: PLC0415

                t_mats = [C.quat_mat(fr[:4]) for fr in t_frames]
                min_up_y = min(float(m[1, 1]) for m in t_mats)
                if min_up_y < -0.30:
                    return True
                if len(t_mats) >= 2:
                    pitches = np.unwrap([math.atan2(float(m[2, 1]), float(m[1, 1])) for m in t_mats])
                    pitch_span_deg = math.degrees(float(pitches.max() - pitches.min()))
                    if pitch_span_deg >= 150.0 and min_up_y < 0.10:
                        return True
    except Exception:
        return False
    return False


def _cleanup_temp_vision(name, root):
    for ext in (".vision.png", ".vision.json"):
        p = os.path.join(root, "build", "animations", f"{name}{ext}")
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass


def _remove_metrics_sidecar(clip_path):
    if not clip_path:
        return
    base = clip_path[:-len(".clip.json")] if str(clip_path).endswith(".clip.json") else os.path.splitext(clip_path)[0]
    for mpath in (base + ".metrics.json", str(clip_path) + ".metrics.json"):
        if os.path.isfile(mpath):
            try:
                os.remove(mpath)
            except OSError:
                pass


def _run_vision_score(clip_path, name, root, category=None):
    sheet_path = os.path.join(root, "build", "animations", f"{name}.vision.png")
    json_path = os.path.join(root, "build", "animations", f"{name}.vision.json")
    cmd = [sys.executable, "kit/anim/anim_vision.py", "score", clip_path, "--sheet", sheet_path, "--json", json_path]
    if category:
        cmd.extend(["--category", str(category)])
    proc = subprocess.run(
        cmd,
        cwd=root, capture_output=True, text=True,
    )
    data = None
    if os.path.isfile(json_path):
        try:
            with open(json_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = None
    if data is None and proc.stdout.strip():
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            data = None
    return proc.returncode, data, sheet_path


def _judge_clip_all(clip_path, root):
    """Run every quality/taste critic (`owner_judge`, `motion_critic`, `owner_faults`) on `clip_path`."""
    res = {
        "owner_score": None,
        "artifact_cost": 0.0,
        "artifacts": [],
        "top_gaps": [],
        "critic_score": None,
        "faults": [],
    }
    try:
        import clip as C  # noqa: PLC0415
        import motion_critic as MC  # noqa: PLC0415
        import owner_faults as OF  # noqa: PLC0415
        import owner_judge as OJ  # noqa: PLC0415

        c = C.load_clip(clip_path)
        res["owner_score"] = round(float(OJ.score(c)), 4)
        art_cost, art_list = OJ.artifacts(c)
        res["artifact_cost"] = round(float(art_cost), 4)
        res["artifacts"] = [str(a.get("measure")) for a in (art_list or [])]
        gaps_res = OJ.gaps(c)
        gaps_list = gaps_res if isinstance(gaps_res, list) else (gaps_res.get("gaps") or [])
        res["top_gaps"] = [g.get("says") for g in gaps_list[:3] if isinstance(g, dict)]
        mc_val = MC.score(c)
        res["critic_score"] = round(float(mc_val), 4) if mc_val is not None else None
        flts = OF.faults(c)
        res["faults"] = [str(f) for f in (flts or [])]
    except Exception as exc:
        res["error"] = str(exc)[:180]
    return res


def _search_loved_refs(query, root, limit=5):
    """Query owner-loved R6 library (`loved_lib.py`) matching keywords in `query`."""
    try:
        import loved_lib as LL  # noqa: PLC0415

        if not LL.available():
            return []
        stop = {"person", "cleanly", "ready", "ground", "stance", "combat", "tight", "fast", "with", "into", "then", "back"}
        toks = [t for t in str(query or "").lower().replace("_", " ").split() if len(t) >= 3 and t not in stop]
        if not toks:
            return []
        hits = []
        for lb in LL.labels():
            if str(lb.get("owner_verdict", "")).lower() != "love":
                continue
            hay = (str(lb.get("name", "")) + " " + str(lb.get("text", ""))).lower()
            score = sum(1 for t in toks if t in hay)
            if score > 0:
                hits.append((score, lb.get("id"), lb.get("name"), str(lb.get("text", ""))[:90]))
        hits.sort(key=lambda x: -x[0])
        return [{"id": h[1], "name": h[2], "text": h[3], "match": h[0]} for h in hits[:limit]]
    except Exception:
        return []


VALID_ENGINES = (
    "auto",
    "hymotion",
    "direct",
    "motionbricks",
    "loved_adapt",
    "traj-opt",
    "hybrid",
    "proc_blade",
    "proc_kick",
    "proc_react",
    "proc_air",
    "proc_strike",
    "sync_pair",
    "pose_author",
    "footsteps_first",
)


def _run_candidates_pool(items, worker_fn, *, parallel=False, max_workers=None):
    """Execute candidate build/evaluation workers sequentially or via ThreadPoolExecutor in deterministic order."""
    seq_items = list(items)
    if not parallel or len(seq_items) <= 1:
        return [worker_fn(it) for it in seq_items]
    import concurrent.futures as _cf  # noqa: PLC0415

    workers = max(1, min(len(seq_items), int(max_workers or min(4, os.cpu_count() or 2))))
    results = [None] * len(seq_items)
    with _cf.ThreadPoolExecutor(max_workers=workers) as pool:
        fut_map = {pool.submit(worker_fn, it): idx for idx, it in enumerate(seq_items)}
        for fut in _cf.as_completed(fut_map):
            results[fut_map[fut]] = fut.result()
    return results


def _parse_sfx_times(raw):
    """Parse --sfx-times (list of floats, JSON list string, or comma-separated floats)."""
    if raw is None:
        return []
    if isinstance(raw, (list, tuple)):
        return sorted(float(x) for x in raw if float(x) > 0.0)
    txt = str(raw).strip()
    if not txt:
        return []
    if txt.startswith("["):
        vals = json.loads(txt)
        return sorted(float(x) for x in vals if float(x) > 0.0)
    return sorted(float(tok.strip()) for tok in txt.split(",") if tok.strip() and float(tok.strip()) > 0.0)


def _parse_weapon_meta(raw, root=ROOT):
    """Parse --weapon-meta (dict, JSON file path, or inline JSON string) into a 3D weapon profile."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        meta = raw
    else:
        txt = str(raw).strip()
        if not txt:
            return None
        cand_p = txt if os.path.isabs(txt) else os.path.join(root, txt)
        if os.path.isfile(cand_p):
            with open(cand_p, encoding="utf-8") as fh:
                meta = json.load(fh)
        elif txt.startswith("{"):
            meta = json.loads(txt)
        else:
            raise FileNotFoundError(f"--weapon-meta file not found: {raw}")
    if not isinstance(meta, dict):
        raise ValueError("--weapon-meta must resolve to a JSON object")
    import production_tools as PT  # noqa: PLC0415

    return PT.weapon_profile_from_3d_meta(meta)


def _load_key_poses(raw, brief, root=ROOT):
    """Load key poses (or full pose_author spec dict) from JSON or derive balanced default key poses from brief."""
    if isinstance(raw, dict) and isinstance(raw.get("keys"), list) and len(raw["keys"]) >= 2:
        return raw
    if isinstance(raw, list) and len(raw) >= 2:
        return raw
    if isinstance(raw, str) and raw.strip():
        cand_p = raw.strip() if os.path.isabs(raw.strip()) else os.path.join(root, raw.strip())
        if not os.path.isfile(cand_p):
            raise FileNotFoundError(f"--key-poses file not found: {raw}")
        with open(cand_p, encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict) and isinstance(loaded.get("keys"), list) and len(loaded["keys"]) >= 2:
            return loaded
        if isinstance(loaded, list) and len(loaded) >= 2:
            return loaded
        raise ValueError(f"--key-poses must contain at least 2 key poses: {raw}")
    try:
        import action_director as AD  # noqa: PLC0415

        intent = AD.parse_intent(_strip_bracket_metadata(brief) or "combat slash")
        spec = AD.build_pose_spec(intent)
        if isinstance(spec.get("keys"), list) and len(spec["keys"]) >= 2:
            return spec["keys"]
    except Exception:
        pass
    return [
        {
            "t": 0.0,
            "body": {"pos": [0.0, -0.32, 0.0], "lean": 8.0, "turn": -15.0, "tilt": 0.0},
            "left_foot": {"at": [-0.56, 0.48], "lift": 0.0},
            "right_foot": {"at": [0.58, -0.48], "lift": 0.0},
        },
        {
            "t": 0.32,
            "body": {"pos": [0.0, -0.40, 0.12], "lean": 14.0, "turn": 28.0, "tilt": 0.0},
            "right_arm": {"swing": 92.0, "out": 24.0, "twist": -25.0},
            "left_arm": {"swing": 48.0, "out": 18.0, "twist": 22.0},
            "left_foot": {"at": [-0.56, 0.48], "lift": 0.0},
            "right_foot": {"at": [0.58, -0.48], "lift": 0.0},
        },
        {
            "t": 0.72,
            "body": {"pos": [0.0, -0.32, 0.0], "lean": 8.0, "turn": -10.0, "tilt": 0.0},
            "left_foot": {"at": [-0.56, 0.48], "lift": 0.0},
            "right_foot": {"at": [0.58, -0.48], "lift": 0.0},
        },
    ]


def _apply_verdict_feedback_route(route, payload, vf_edits):
    """Apply verdict_feedback edits for any of the 5 builders safely, returning (updated, applied_labels)."""
    if not vf_edits:
        return payload, []
    try:
        import verdict_feedback as VF  # noqa: PLC0415

        if hasattr(VF, "apply_edits_for_route"):
            return VF.apply_edits_for_route(route, payload, vf_edits)
        if route in ("direct", "action_director", "pose_spec"):
            return VF.apply_edits_to_pose_spec(payload, vf_edits)
        if route in ("proc_blade", "gesture", "gesture_synth", "fp_weapon"):
            return VF.apply_edits_to_gesture(payload, vf_edits)
    except Exception:
        pass
    return payload, []


def _compute_make_cache_hash(payload_dict):
    raw = json.dumps(payload_dict, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _load_make_cache(cache_hash, root):
    c_path = os.path.join(root, MAKE_CACHE_DIR, f"{cache_hash}.json")
    if not os.path.isfile(c_path):
        return None, c_path
    try:
        with open(c_path, encoding="utf-8") as fh:
            cached = json.load(fh)
        if not isinstance(cached, dict) or cached.get("status") != "pass":
            return None, c_path
        clip_rel = cached.get("clip")
        expected_sha = cached.get("clip_sha256")
        if not clip_rel or not expected_sha:
            return None, c_path
        clip_abs = clip_rel if os.path.isabs(clip_rel) else os.path.join(root, clip_rel)
        if not os.path.isfile(clip_abs) or _sha256_file(clip_abs) != expected_sha:
            return None, c_path
        return cached, c_path
    except (OSError, ValueError):
        return None, c_path


def _save_make_cache(cache_hash, rec, final_clip, root):
    if not final_clip or not os.path.isfile(final_clip):
        return None
    c_path = os.path.join(root, MAKE_CACHE_DIR, f"{cache_hash}.json")
    os.makedirs(os.path.dirname(c_path), exist_ok=True)
    entry = {
        "schema": 1,
        "cache_hash": cache_hash,
        "status": "pass",
        "piece": rec.get("piece"),
        "clip": os.path.relpath(final_clip, root).replace("\\", "/"),
        "clip_sha256": _sha256_file(final_clip),
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "provenance": rec.get("provenance"),
        "stages": rec.get("stages"),
        "budget_gate": rec.get("budget_gate"),
        "review_page": rec.get("review_page"),
        "owner_stop": rec.get("owner_stop"),
        "next_action": rec.get("next_action"),
    }
    with open(c_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(entry, fh, indent=1)
        fh.write("\n")
    return os.path.relpath(c_path, root).replace("\\", "/")


def _plain_failure_reason(records, warnings):
    for st in records:
        if st.get("status") == "failed":
            bits = []
            for r in st.get("ran") or []:
                if isinstance(r, dict) and r.get("exit") not in (None, 0):
                    cmd = r.get("command") or "step"
                    detail = r.get("tail") or r.get("reason") or r.get("summary") or r.get("detail") or ""
                    if not detail and r.get("failures"):
                        detail = "; ".join(str(x) for x in r["failures"][:2])
                    elif not detail and r.get("flags"):
                        detail = ", ".join(str(x) for x in r["flags"][:3])
                    bits.append(f"{cmd}: {detail}" if detail else f"{cmd} failed")
            if bits:
                return f"Stage '{st.get('stage')}' failed — " + " | ".join(bits[:3])
            return f"Stage '{st.get('stage')}' rejected the build."
    if warnings:
        return str(warnings[0])
    return "Animation build failed verification gates."


def compile_anim_brief(
    name,
    brief,
    *,
    dossier=None,
    category=None,
    engine="auto",
    intent=None,
    footwork=None,
    prompt=None,
    root=ROOT,
):
    """Upgrade 1: Pre-compile a plain-English animation brief through PromptX
    (`kit/prompt/templates/anim.json` + `kit/prompt/route.py` + `kit/prompt/compile.py`)
    into structured engine/intent/footwork/dossier/category/hit-count parameters + enriched prompt."""
    import re  # noqa: PLC0415

    def _split_tokens(text):
        spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text or ""))
        spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
        spaced = re.sub(r"([a-zA-Z])([0-9])", r"\1 \2", spaced)
        spaced = re.sub(r"([0-9])([a-zA-Z])", r"\1 \2", spaced)
        return re.findall(r"[a-z0-9]+", spaced.lower())

    name_toks = _split_tokens(name)
    brief_toks = _split_tokens(brief)
    all_toks = set(name_toks) | set(brief_toks)
    name_spaced = " ".join(name_toks)
    brief_spaced = " ".join(brief_toks)
    low = f"{name_spaced} {brief_spaced}".strip()
    anim_tpl = {}
    tpl_path = os.path.join(root, "kit", "prompt", "templates", "anim.json")
    if os.path.isfile(tpl_path):
        try:
            with open(tpl_path, encoding="utf-8") as fh:
                anim_tpl = json.load(fh)
        except (OSError, ValueError):
            anim_tpl = {}

    # Run PromptX route + compile for the anim lane
    promptx_meta = {"compiled": False, "template": "kit/prompt/templates/anim.json"}
    prompt_dir = os.path.join(root, "kit", "prompt")
    routed_weapons = []
    try:
        if prompt_dir not in sys.path:
            sys.path.insert(0, prompt_dir)
        import compile as px_compile  # noqa: PLC0415
        import route as px_route  # noqa: PLC0415

        routed = px_route.route_intent(str(brief), lane_hint="anim", piece=str(name))
        routed_anim = dict(routed, lanes=["anim"], lead="anim")
        packet = px_compile.compile_packet(routed_anim, target_model="codex")
        routed_weapons = list((routed.get("entities") or {}).get("weapons") or [])
        promptx_meta = {
            "compiled": True,
            "template": "kit/prompt/templates/anim.json",
            "profile": packet.get("profile"),
            "lanes": packet.get("lanes"),
            "token_count": packet.get("token_count"),
            "ambiguity_score": (packet.get("ambiguity") or {}).get("score"),
            "weapons": routed_weapons,
            "dsl": dict(anim_tpl.get("dsl") or {}),
        }
    except Exception as exc:
        promptx_meta["error"] = str(exc)[:160]

    # Resolve footwork from explicit arg or brief keywords
    resolved_footwork = footwork
    if not resolved_footwork:
        for fw_cand in ("cross_step", "passing", "sliding", "turning", "pivot", "lunge", "planted"):
            if fw_cand.replace("_", " ") in low or fw_cand in low:
                resolved_footwork = fw_cand
                break

    # Resolve hit count via structural_contracts (fall back to name_spaced for e.g. Katana2HitKesa / GreatswordCombo3)
    hit_count = 1
    try:
        import structural_contracts as SC  # noqa: PLC0415

        hit_count = int(SC.expected_hit_count(brief))
        if hit_count <= 1:
            name_hits = int(SC.expected_hit_count(name_spaced))
            if name_hits > 1:
                hit_count = name_hits
            else:
                m_combo = re.search(r"\bcombo\s+(\d+)\b", name_spaced)
                if m_combo:
                    hit_count = max(1, min(8, int(m_combo.group(1))))
    except Exception:
        hit_count = 1

    # Detect weapon & category hints using CamelCase/word-boundary tokens
    weapon = routed_weapons[0] if routed_weapons else None
    if not weapon:
        for w_tok in (
            "greatsword", "claymore", "odachi", "wakizashi", "longsword", "katana",
            "halberd", "spear", "scythe", "dagger", "axe", "sword", "fists", "fist",
        ):
            if w_tok in all_toks:
                weapon = w_tok
                break

    is_reaction = bool(all_toks & {"reaction", "flinch", "stagger", "hitreact", "knockback"}) or any(
        p in low for p in ("head hook", "hit react", "hit stagger")
    )
    is_pair = bool(all_toks & {"riposte", "parry", "finisher", "grab", "clash", "paired"}) or ("sync pair" in low)
    is_acro = bool(all_toks & {"backflip", "frontflip", "flip", "roll", "dodgeroll", "cartwheel", "tumble", "jump", "fall", "land", "somersault"})
    is_loco = bool(all_toks & {"sprint", "walk", "run", "jog", "locomotion", "strafe"})
    is_idle = bool(all_toks & {"idle", "emote", "wave", "salute", "taunt", "dance"})

    inferred_cat = None
    if is_reaction:
        inferred_cat = "reaction"
    elif is_acro:
        inferred_cat = "acrobatic"
    elif is_loco:
        inferred_cat = "locomotion"
    elif is_idle:
        inferred_cat = "idle_emote"
    else:
        inferred_cat = "combat"

    # Resolve intent from explicit arg or brief keywords (avoid locomotion "FastRun" colliding with combat "aggressive")
    resolved_intent = intent
    if not resolved_intent:
        strong_aggr = {"aggressive", "snappy", "brutal", "rapid", "fierce", "ferocious"}
        strong_calm = {"calm", "slow", "heavy", "deliberate", "measured", "graceful", "elegant"}
        if (all_toks & strong_aggr) or (inferred_cat == "combat" and "fast" in set(brief_toks)):
            resolved_intent = "aggressive"
        elif all_toks & strong_calm:
            resolved_intent = "calm"
        else:
            resolved_intent = str((anim_tpl.get("dsl") or {}).get("intent") or "proper")

    dossiers_dir = os.path.join(root, "assets", "animations", "dossiers")
    bladed_weapons = (
        "katana", "sword", "greatsword", "claymore", "odachi", "wakizashi",
        "longsword", "spear", "halberd", "axe", "dagger", "scythe",
    )

    # Suggest golden procedural engine BEFORE dossier matching so paired moves (e.g. ParryRiposte)
    # are never hijacked by sword_slash_set.
    name_low = str(name or "").strip().lower()
    brief_low = str(brief or "").strip().lower()
    is_sword_slash_set = (
        dossier == "sword_slash_set"
        or name_low.startswith("swordslash")
        or "sword_slash_set" in brief_low
        or "sword slash set" in low
    )
    suggested_engine = engine if engine != "auto" else "auto"
    if suggested_engine == "auto":
        if is_pair:
            suggested_engine = "sync_pair"
        elif is_reaction:
            suggested_engine = "proc_react"
        elif bool(all_toks & {"backflip", "frontflip", "jump", "fall", "land"}) and "roll" not in all_toks and "dodgeroll" not in all_toks:
            suggested_engine = "proc_air"
        elif bool(all_toks & {"roundhouse", "kick"}) and weapon is None:
            suggested_engine = "proc_kick"
        elif (
            "proc_strike" in low
            or "keyed strike" in low
            or (
                ("kesa" in all_toks or "furikaburi" in all_toks)
                and weapon in (None, "katana")
                and hit_count == 1
                and "combo" not in all_toks
                and not is_sword_slash_set
                and os.path.isfile(os.path.join(dossiers_dir, "katana_kesa.json"))
            )
        ):
            suggested_engine = "proc_strike"
        elif weapon in bladed_weapons or is_sword_slash_set:
            suggested_engine = "proc_blade"

    # Match existing dossier if none explicitly provided (aligned with suggested_engine)
    suggested_dossier = dossier
    if not suggested_dossier:
        if suggested_engine == "sync_pair":
            suggested_dossier = None
        elif suggested_engine == "proc_kick" and os.path.isfile(os.path.join(dossiers_dir, "roundhouse_kick.json")):
            suggested_dossier = "roundhouse_kick"
        elif suggested_engine == "proc_react" and os.path.isfile(os.path.join(dossiers_dir, "head_hook_reaction.json")):
            suggested_dossier = "head_hook_reaction"
        elif suggested_engine == "proc_strike" and os.path.isfile(os.path.join(dossiers_dir, "katana_kesa.json")):
            suggested_dossier = "katana_kesa"
        elif (
            suggested_engine == "proc_air"
            or bool(all_toks & {"backflip", "frontflip", "flip", "jump", "fall", "land"})
        ) and os.path.isfile(os.path.join(dossiers_dir, "acro_flips.json")):
            suggested_dossier = "acro_flips"
        elif bool(all_toks & {"dodge", "roll", "dodgeroll"}) and os.path.isfile(os.path.join(dossiers_dir, "dodgeroll.json")):
            suggested_dossier = "dodgeroll"
        elif (bool(all_toks & {"sprint"}) or "fast lean" in low) and os.path.isfile(os.path.join(dossiers_dir, "fast_lean_sprint.json")):
            suggested_dossier = "fast_lean_sprint"
        elif suggested_engine == "proc_blade" and (weapon in bladed_weapons or is_sword_slash_set):
            if os.path.isfile(os.path.join(dossiers_dir, "sword_slash_set.json")):
                suggested_dossier = "sword_slash_set"
        elif (
            bool(all_toks & {"boxing", "jab", "hook", "punch", "uppercut", "cross", "brawler", "muay", "thai"})
            and weapon in (None, "fists", "fist")
            and os.path.isfile(os.path.join(dossiers_dir, "boxing_set.json"))
        ):
            suggested_dossier = "boxing_set"
        elif inferred_cat == "idle_emote" and os.path.isfile(os.path.join(dossiers_dir, "idle_emote.json")):
            suggested_dossier = "idle_emote"

    # Enrich prompt using PromptX failure_lexicon + DSL cues
    lexicon = anim_tpl.get("failure_lexicon") or {}
    matched_lex = [f"{k}: {v}" for k, v in lexicon.items() if k in low]
    base_prompt = str(prompt or brief).strip()
    enrich_bits = []
    if resolved_intent:
        enrich_bits.append(f"intent={resolved_intent}")
    if resolved_footwork:
        enrich_bits.append(f"footwork={resolved_footwork}")
    if hit_count >= 2:
        enrich_bits.append(f"{hit_count}-hit combo")
    if weapon:
        enrich_bits.append(f"weapon={weapon}")
    if matched_lex:
        enrich_bits.append(matched_lex[0])
    enriched_prompt = f"{base_prompt} [{'; '.join(enrich_bits)}]" if enrich_bits else base_prompt

    return {
        "brief": brief,
        "enriched_prompt": enriched_prompt,
        "suggested_engine": suggested_engine,
        "intent": resolved_intent,
        "footwork": resolved_footwork,
        "inferred_category": inferred_cat,
        "suggested_dossier": suggested_dossier,
        "weapon": weapon,
        "hit_count": hit_count,
        "matched_lexicon": matched_lex,
        "packet": promptx_meta,
    }


def _default_pair_spec(name, brief, root=ROOT):
    """Build a valid R6 paired attacker+victim spec for `sync_pair.py` when no explicit --pair-spec is given."""
    low = f"{name} {brief}".lower()
    kind = next((k for k in ("finisher", "riposte", "parry", "grab", "clash") if k in low), "riposte")
    # Build two clean procedural clips (or soft-IK specs) on a shared 1.0s timeline
    import action_director as AD  # noqa: PLC0415

    att_clip = AD.direct_move({"prompt": brief or f"{kind} attacker strike", "style": "aggressive"})["clip"]
    vic_clip = AD.direct_move({"prompt": "combat hit stagger recovery", "style": "heavy"})["clip"]
    hit_t = next((float(e["t"]) for e in (att_clip.get("events") or []) if str(e.get("name", "")).lower() in ("hit", "impact")), 0.35)
    return {
        "name": name,
        "kind": kind,
        "fps": 60,
        "spacing": 3.4,
        "duration": max(float(att_clip.get("duration", 0.9)), float(vic_clip.get("duration", 0.9))),
        "commit_t": round(max(0.05, hit_t - 0.12), 4),
        "attacker": att_clip,
        "victim": vic_clip,
        "sync_contacts": [
            {
                "label": "Hit",
                "t": round(hit_t, 4),
                "attacker_part": "RightHand",
                "victim_part": "Torso",
                "max_dist": 4.5,
                "snap_to_peak": True,
            }
        ],
    }


def run_make(
    name,
    brief,
    dossier=None,
    category=None,
    set_name=None,
    clip_path=None,
    auto_author=False,
    skip_tools=(),
    why=None,
    dry_run=False,
    routes_path=None,
    out_path=None,
    root=ROOT,
    from_blend=None,
    from_video=None,
    prompt=None,
    reuse_clip=False,
    polish_rounds=2,
    style="aggressive",
    engine="auto",
    candidates=None,
    allow_unsafe_skip=False,
    intent=None,
    footwork=None,
    strict_contracts=False,
    render_sheet=True,
    vlm_mode="auto",
    change=None,
    apply_feel=False,
    moveset_spec=None,
    pair_spec=None,
    build_gallery=False,
    clean_clip=False,
    auto_clean_recovery=True,
    anime_timing=False,
    hitstop_frames=3,
    sfx_times=None,
    weapon_meta=None,
    key_poses=None,
    footsteps_steps=None,
    footsteps_stride=None,
    footsteps_mode=None,
    resume=False,
    no_cache=False,
    parallel_candidates=False,
    max_workers=None,
    legs=None,
    expressive=None,
):
    if not name or not str(name).strip():
        raise ValueError("make requires an animation <Name>")
    if not brief or not str(brief).strip():
        raise ValueError("make requires a <brief> describing the animation")
    if skip_tools and (not why or not str(why).strip()):
        raise ValueError("--skip-tool requires a non-empty --why \"<reason>\"")
    if clip_path is not None and str(clip_path).strip():
        if not _find_clip(name, str(clip_path).strip(), root):
            raise FileNotFoundError(f"explicit --clip path not found: {clip_path}")
    if legs is not None:
        legs = str(legs).strip().lower()
        if legs not in ("fk", "ik"):
            raise ValueError(f"unknown legs mode {legs!r}; expected fk|ik")

    eng_norm = str(engine or "auto").strip().lower()
    eng_aliases = {
        "traj_opt": "traj-opt",
        "fp_weapon": "proc_blade",
        "kick": "proc_kick",
        "react": "proc_react",
        "air": "proc_air",
        "strike": "proc_strike",
        "pair": "sync_pair",
        "pose-author": "pose_author",
        "pose_first": "pose_author",
        "footsteps-first": "footsteps_first",
        "footsteps": "footsteps_first",
        "loved_r6_adapt": "loved_adapt",
        "loved-adapt": "loved_adapt",
        "loved": "loved_adapt",
    }
    eng_norm = eng_aliases.get(eng_norm, eng_norm)
    if eng_norm not in VALID_ENGINES:
        raise ValueError(f"unknown engine {engine!r}; expected {'|'.join(VALID_ENGINES)}")
    engine = eng_norm
    if intent is not None:
        intent = str(intent).strip().lower()
        if intent not in ("calm", "proper", "aggressive"):
            raise ValueError(f"unknown intent {intent!r}; expected calm|proper|aggressive")

    # Upgrade 1: Pre-compile brief via PromptX (logs structured spec in .verify/make/<Name>.json)
    promptx_spec = compile_anim_brief(
        name,
        brief,
        dossier=dossier,
        category=category,
        engine=engine,
        intent=intent,
        footwork=footwork,
        prompt=prompt,
        root=root,
    )
    eff_intent = intent or promptx_spec.get("intent")
    eff_footwork = footwork or promptx_spec.get("footwork")
    if category is None:
        category = promptx_spec.get("inferred_category") or "combat"

    anim = _load_routes(routes_path, root)
    stages = list(anim.get("stages") or [])
    if not stages:
        return {
            "schema": 1,
            "status": "fail",
            "piece": name,
            "brief": brief,
            "stages": [],
            "warnings": ["empty stage list in routes registry"],
            "summary": f"anim make {name}: empty stage list in registry — nothing built",
            "next_action": "restore anim.stages in kit/knowledge/routes.json and run lune run kit anim route-card check",
        }
    import time as _time  # noqa: PLC0415

    t_make_start = _time.perf_counter()
    stage_timings: dict[str, float] = {}
    skipped_set = {s.strip() for s in skip_tools if s and s.strip()}
    if not allow_unsafe_skip and (skipped_set & PROTECTED_GATES):
        bad = sorted(skipped_set & PROTECTED_GATES)
        raise ValueError(f"--skip-tool cannot bypass core quality/provenance gates {bad} without --allow-unsafe-skip")

    dossier_name = dossier or promptx_spec.get("suggested_dossier") or name.lower()
    eval_cat = _resolve_eval_category(category, dossier_name=dossier_name, name=name, brief=brief)
    eng_used = engine
    records = []
    owner_stop = None
    next_action = f'lune run kit anim play {name} then lune run kit verdict anim {name} <0-10> "<his words>"'
    tools_executed = ["promptx"]
    final_clip = _find_clip(name, str(clip_path).strip(), root) if (clip_path and str(clip_path).strip()) else None
    pair_victim_clip = None
    vision_rep = None
    tournament_info = None
    contracts_rep = None
    vlm_rep = None
    moveset_rep = None
    export_rep = None
    feel_info = None
    budget_gate_rep = None
    clean_clip_rep = None
    clean_clip_unrecovered = False
    collide_obb_rep = None
    collide_bar_rep = None
    prod_tools_rep = {}
    verdict_fb_rep = None
    review_page_rel = None
    failure_page_rel = None
    rev_gif_abs = None
    rev_strip_abs = None
    prev_strip_abs = None
    pose_sheet_rel = None
    rounds_run = 0
    dm_pass = None
    dm_summary = None
    warnings = []
    cand_n = int(candidates) if candidates is not None else (1 if (clip_path or reuse_clip or from_blend or from_video or auto_author) else 3)
    cand_n = max(1, cand_n)

    parsed_sfx_times = _parse_sfx_times(sfx_times)
    parsed_weapon_profile = _parse_weapon_meta(weapon_meta, root=root) if weapon_meta is not None else None
    if parsed_weapon_profile:
        prod_tools_rep["weapon_profile"] = parsed_weapon_profile
        tools_executed.append("production_tools.weapon_profile")

    # Pre-fetch verdict feedback edits for piece/family so cache hash invalidates automatically on new critiques
    vf_data = {"faults": [], "edits": {}, "matched_critiques": []}
    try:
        import verdict_feedback as VF_PRE  # noqa: PLC0415

        vf_data = VF_PRE.edits_for_piece(name, root=root)
    except Exception:
        pass
    vf_edits = dict(vf_data.get("edits") or {})

    # Content-hashed resumable stage cache (.verify/make_cache/<hash>.json)
    d_file_for_hash = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
    cache_payload = {
        "schema": 1,
        "name": name,
        "brief": brief,
        "dossier": dossier_name,
        "dossier_sha": _sha256_file(d_file_for_hash) if os.path.isfile(d_file_for_hash) else None,
        "category": category,
        "eval_cat": eval_cat,
        "engine": engine,
        "style": style,
        "intent": eff_intent,
        "footwork": eff_footwork,
        "candidates": cand_n,
        "polish_rounds": int(polish_rounds),
        "strict_contracts": bool(strict_contracts),
        "render_sheet": bool(render_sheet),
        "vlm_mode": vlm_mode,
        "apply_feel": bool(apply_feel),
        "clean_clip": bool(clean_clip),
        "auto_clean_recovery": bool(auto_clean_recovery),
        "anime_timing": bool(anime_timing),
        "hitstop_frames": int(hitstop_frames),
        "sfx_times": parsed_sfx_times,
        "weapon_profile": parsed_weapon_profile,
        "key_poses": key_poses if not isinstance(key_poses, str) else (_sha256_file(key_poses) if os.path.isfile(key_poses) else key_poses),
        "footsteps_steps": footsteps_steps,
        "footsteps_stride": footsteps_stride,
        "footsteps_mode": footsteps_mode,
        "legs": legs,
        "expressive": bool(expressive),
        "skip_tools": sorted(skipped_set),
        "moveset_spec": moveset_spec,
        "pair_spec": pair_spec,
        "clip_sha": _sha256_file(final_clip) if (final_clip and os.path.isfile(final_clip)) else None,
        "from_blend_sha": _sha256_file(from_blend) if (from_blend and os.path.isfile(from_blend)) else from_blend,
        "from_video_sha": _sha256_file(from_video) if (from_video and os.path.isfile(from_video)) else from_video,
        "verdict_edits": vf_edits,
        "seed_env": os.environ.get("PARALLAX_SEED"),
    }
    cache_hash = _compute_make_cache_hash(cache_payload)
    cache_info = {"hit": False, "hash": cache_hash, "disabled": bool(no_cache)}

    if resume and not no_cache and not dry_run:
        cached, cached_path = _load_make_cache(cache_hash, root)
        if cached is not None:
            elapsed_s = round(_time.perf_counter() - t_make_start, 3)
            target = out_path or os.path.join(MAKE_DIR, f"{name}.json")
            abs_target = target if os.path.isabs(target) else os.path.join(root, target)
            os.makedirs(os.path.dirname(abs_target), exist_ok=True)
            rec = {
                "schema": 1,
                "status": "pass",
                "piece": name,
                "brief": brief,
                "dossier": dossier_name,
                "category": category,
                "dry_run": False,
                "elapsed_s": elapsed_s,
                "stage_timings": {"cache_resume": elapsed_s},
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
                "promptx": promptx_spec,
                "skipped_tools": [{"tool": s, "why": why} for s in sorted(skipped_set)],
                "owner_stop": cached.get("owner_stop"),
                "provenance": cached.get("provenance"),
                "budget_gate": cached.get("budget_gate"),
                "review_page": cached.get("review_page"),
                "cache": {
                    "hit": True,
                    "hash": cache_hash,
                    "path": os.path.relpath(cached_path, root).replace("\\", "/"),
                    "created_at": cached.get("created_at"),
                },
                "stages": cached.get("stages") or [],
                "warnings": [],
                "summary": f"anim make {name}: resumed from content-hashed cache ({cache_hash[:12]})",
                "next_action": cached.get("next_action") or next_action,
            }
            with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(rec, fh, indent=1)
                fh.write("\n")
            rec["record"] = os.path.relpath(abs_target, root).replace("\\", "/")
            return rec

    for st in stages:
        t_st_start = _time.perf_counter()
        defaults = _stage_defaults(anim, st)
        active = [cmd for cmd in defaults if cmd not in skipped_set]
        st_skipped = [cmd for cmd in defaults if cmd in skipped_set]
        entry = {
            "stage": st,
            "default_commands": defaults,
            "ran": [],
            "skipped": [{"command": c, "why": why} for c in st_skipped],
            "status": "planned" if dry_run else "ok",
        }
        if dry_run:
            entry["ran"] = [{"command": c, "mode": "dry_run"} for c in active]
            records.append(entry)
            continue

        # Live execution of every stage
        if st == "dossier" and "dossier" in active:
            if "find" in active:
                loved_hits = _search_loved_refs(f"{name} {brief}", root)
                entry["ran"].append({"command": "find", "loved_matches": len(loved_hits), "top": loved_hits[:3]})
                tools_executed.append("loved_lib")
            d_path = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
            is_builtin_no_dossier = (
                not dossier
                and (
                    bool(pair_spec)
                    or engine in ("sync_pair", "pose_author", "footsteps_first", "loved_adapt", "motionbricks")
                    or promptx_spec.get("suggested_engine") == "sync_pair"
                )
            )
            if not os.path.isfile(d_path):
                if is_builtin_no_dossier:
                    b_mode = f"{engine}_builtin" if engine in ("pose_author", "footsteps_first", "loved_adapt", "motionbricks") else "sync_pair_builtin"
                    entry["ran"].append({"command": "dossier", "mode": b_mode, "exit": 0})
                else:
                    entry["ran"].append({"command": "dossier", "target": d_path.replace("\\", "/"), "exit": 1})
                    entry["status"] = "owner_stop"
                    owner_stop = "dossier"
                    next_action = f"lune run kit anim dossier new {dossier_name} --category {category}"
                    records.append(entry)
                    break
            else:
                res = _run_py(["kit/anim/proc_dossier.py", "check", dossier_name], root)
                entry["ran"].append({"command": "dossier", **res})
                tools_executed.append("proc_dossier")
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f"lune run kit anim dossier check {dossier_name}"
                    records.append(entry)
                    break

        elif st == "design" and "design" in active:
            if set_name:
                s_path = os.path.join(root, "assets", "animations", "design", f"{set_name}.state.json")
                approved = False
                if os.path.isfile(s_path):
                    try:
                        with open(s_path, encoding="utf-8") as fh:
                            approved = json.load(fh).get("status") == "approved"
                    except (OSError, ValueError):
                        approved = False
                entry["ran"].append({"command": "design", "target": s_path.replace("\\", "/"), "approved": approved})
                if not approved:
                    entry["status"] = "owner_stop"
                    owner_stop = "design"
                    next_action = f'lune run kit anim design {set_name} --approve "<the owner words>" --by owner'
                    records.append(entry)
                    break
            else:
                entry["status"] = "not_needed_single"

        elif st == "blocking" and "block" in active:
            b_path = os.path.join(root, "assets", "animations", "blocking", f"{name}.state.json")
            approved = False
            if os.path.isfile(b_path):
                try:
                    with open(b_path, encoding="utf-8") as fh:
                        approved = json.load(fh).get("status") == "approved"
                except (OSError, ValueError):
                    approved = False
            entry["ran"].append({"command": "block", "target": b_path.replace("\\", "/"), "approved": approved})
            if not approved:
                entry["status"] = "owner_stop"
                owner_stop = "blocking"
                next_action = f'lune run kit anim block {name} --sheet  (then --approve "<the owner words>" --by owner)'
                records.append(entry)
                break

        elif st == "author":
            target_out = os.path.join(root, "build", "animations", f"{name}.clip.json")
            eng = engine
            act_prompt = prompt or promptx_spec.get("enriched_prompt") or brief
            director_prompt = _strip_bracket_metadata(act_prompt) or _strip_bracket_metadata(brief) or str(brief)
            eng_used = eng
            built_clip = _find_clip(name, str(clip_path).strip(), root) if ((clip_path and str(clip_path).strip()) or reuse_clip) else None
            dossier_obj = None
            try:
                d_file = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
                if os.path.isfile(d_file):
                    with open(d_file, encoding="utf-8") as _dfh:
                        dossier_obj = json.load(_dfh)
            except Exception:
                dossier_obj = None
            d_builder = str(((dossier_obj or {}).get("build") or {}).get("builder") or "").strip().lower()
            d_tool = str(((dossier_obj or {}).get("build") or {}).get("tool") or "").strip().lower()

            # Upgrade 7a: Enforce verdict_actions.py rejection memory before authoring a new clip
            if not built_clip:
                try:
                    import verdict_actions as VA  # noqa: PLC0415

                    planned_route = eng
                    if planned_route == "auto":
                        if pair_spec:
                            planned_route = "sync_pair"
                        elif d_builder == "fp_weapon":
                            planned_route = "proc_blade"
                        elif d_builder in ("proc_kick", "proc_react", "sync_pair"):
                            planned_route = d_builder
                        elif d_builder == "strike":
                            planned_route = "proc_strike"
                        elif d_tool.startswith("proc_air") or (isinstance(dossier_obj, dict) and (dossier_obj.get("build") or {}).get("flips")):
                            planned_route = "proc_air"
                        else:
                            planned_route = promptx_spec.get("suggested_engine") or "direct"
                    va_settings = {"footwork": eff_footwork, "intent": eff_intent, "taste": False}
                    va_path = os.path.join(root, VA.REJECTED_PATH)
                    fw_cands = [eff_footwork]
                    if eff_footwork is None:
                        if isinstance(dossier_obj, dict) and (dossier_obj.get("build") or {}).get("footwork"):
                            fw_cands.append(str((dossier_obj.get("build") or {}).get("footwork")))
                        if planned_route == "proc_blade":
                            fw_cands.append("planted")
                            try:
                                import gesture_synth as GS_VA  # noqa: PLC0415

                                gs_fw = GS_VA.spec_from_brief(
                                    brief,
                                    name=name,
                                    weapon=promptx_spec.get("weapon"),
                                    hits=promptx_spec.get("hit_count"),
                                    footwork=None,
                                ).get("footwork")
                                if gs_fw:
                                    fw_cands.append(str(gs_fw))
                            except Exception:
                                pass
                    intent_cands = [eff_intent]
                    if intent is None and eff_intent is not None:
                        intent_cands.append(None)
                    va_blocked, va_why = False, None
                    seen_pairs = set()
                    for fw_c in fw_cands:
                        for in_c in intent_cands:
                            pair_key = (fw_c, in_c)
                            if pair_key in seen_pairs:
                                continue
                            seen_pairs.add(pair_key)
                            va_blocked, va_why = VA.check_blocked(
                                planned_route,
                                {**va_settings, "footwork": fw_c, "intent": in_c},
                                change=change,
                                path=va_path,
                            )
                            if va_blocked:
                                break
                        if va_blocked:
                            break
                    tools_executed.append("verdict_actions")
                    entry["ran"].append({
                        "command": "verdict_actions",
                        "exit": 1 if va_blocked else 0,
                        "route": planned_route,
                        "blocked": va_blocked,
                        **({"reason": va_why} if va_why else {}),
                    })
                    if va_blocked:
                        entry["status"] = "failed"
                        next_action = f're-run with --change "<what is structurally different>" or change route/intent/footwork ({va_why})'
                        records.append(entry)
                        break
                except Exception as exc:
                    warnings.append(f"verdict_actions check skipped: {exc}")

            if built_clip:
                entry["ran"].append({"command": "author", "reused_clip": os.path.relpath(built_clip, root).replace("\\", "/")})
                tools_executed.append("author(reused_explicit)")
                try:
                    with open(built_clip, encoding="utf-8") as fh:
                        _src_re = json.load(fh).get("source") or {}
                        eng_used = str(_src_re.get("engine") or _src_re.get("kind") or engine or "direct")
                except (OSError, ValueError):
                    eng_used = engine or "direct"
            elif from_video:
                res = _run_py(["kit/anim/video_mocap.py", from_video, "--out", target_out, "--lifter", "auto", "--name", name], root)
                entry["ran"].append({"command": "mocap", **res})
                tools_executed.append("mocap")
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f'lune run kit anim mocap "{from_video}" --out {target_out} --lifter auto'
                    records.append(entry)
                    break
                built_clip = target_out
            elif from_blend:
                res = _run_py(["kit/anim/blend_mirror.py", from_blend, "--name", name, "--out", target_out, "--enhance"], root)
                entry["ran"].append({"command": "mirror", **res})
                tools_executed.append("mirror")
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f'lune run kit anim mirror "{from_blend}" --out {target_out} --enhance'
                    records.append(entry)
                    break
                built_clip = target_out
            elif auto_author and "candidates" in active:
                res = _run_py(["kit/anim/autoloop.py", name, "--dossier", dossier_name], root)
                entry["ran"].append({"command": "auto", **res})
                tools_executed.append("auto")
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f"lune run kit anim auto {name} --dossier {dossier_name}"
                    records.append(entry)
                    break
                built_clip = _find_clip(name, clip_path, root)
            else:
                import structural_contracts as SC  # noqa: PLC0415

                px_eng = str(promptx_spec.get("suggested_engine") or "auto").lower()
                # Explicit dossier builder/tool always takes precedence over PromptX keyword guess
                if d_builder == "fp_weapon":
                    explicit_d_eng = "proc_blade"
                elif d_builder == "proc_kick":
                    explicit_d_eng = "proc_kick"
                elif d_builder == "proc_react":
                    explicit_d_eng = "proc_react"
                elif d_builder == "strike":
                    explicit_d_eng = "proc_strike"
                elif d_builder == "sync_pair":
                    explicit_d_eng = "sync_pair"
                elif d_tool.startswith("proc_air") or bool(((dossier_obj or {}).get("build") or {}).get("flips")):
                    explicit_d_eng = "proc_air"
                else:
                    explicit_d_eng = None

                # Section 4 Engine — pose_author.py (pose-first key-pose authoring + exact keyframe preservation)
                if (not built_clip) and (not pair_spec) and eng == "pose_author":
                    try:
                        import pose_author as PA_ENG  # noqa: PLC0415

                        kp_raw = _load_key_poses(key_poses, director_prompt, root=root)
                        kp_meta = kp_raw if isinstance(kp_raw, dict) else {}
                        kp_count = len(kp_meta.get("keys") or []) if isinstance(kp_raw, dict) else len(kp_raw)
                        pa_world_contacts = kp_meta.get("world_contacts")
                        pa_legs = legs or str(kp_meta.get("legs") or "").strip().lower() or (
                            "fk" if (eval_cat == "acrobatic" or bool(pa_world_contacts)) else "ik"
                        )
                        pa_expressive = bool(expressive) if expressive is not None else bool(kp_meta.get("expressive", False))
                        pa_use_traj_opt = bool(clean_clip) and (not bool(pa_world_contacts))
                        pa_clip, pa_info = PA_ENG.author_from_key_poses(
                            kp_raw,
                            name=name,
                            category=eval_cat,
                            clean=True,
                            preserve_exact=True,
                            use_traj_opt=pa_use_traj_opt,
                            legs=pa_legs,
                            expressive=pa_expressive,
                            world_contacts=pa_world_contacts,
                            root=root,
                        )
                        pa_clip["name"] = name
                        if kp_meta.get("preview_bar") is not None and "preview_bar" not in pa_clip:
                            pa_clip["preview_bar"] = kp_meta["preview_bar"]
                        if kp_meta.get("bar_stage") is not None and "bar_stage" not in pa_clip:
                            pa_clip["bar_stage"] = kp_meta["bar_stage"]
                        pa_clip["source"] = {
                            **(pa_clip.get("source") or {}),
                            "engine": "pose_author",
                            "category": eval_cat,
                            "legs": pa_legs,
                            "expressive": pa_expressive,
                            **({"bar_stage": kp_meta["bar_stage"]} if kp_meta.get("bar_stage") is not None else {}),
                            **({"preview_bar": kp_meta["preview_bar"]} if kp_meta.get("preview_bar") is not None else {}),
                        }
                        if pa_info.get("optimizer_used") and "r6_traj_opt" not in tools_executed:
                            tools_executed.append("r6_traj_opt")
                        os.makedirs(os.path.dirname(target_out), exist_ok=True)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(pa_clip, fh, indent=1)
                            fh.write("\n")
                        eng_used = "pose_author"
                        tournament_info = {
                            "engine": "pose_author",
                            "count": 1,
                            "winner_idx": 0,
                            "key_poses": kp_count,
                            "legs": pa_legs,
                            "expressive": pa_expressive,
                        }
                        entry["ran"].append({
                            "command": "pose_author",
                            "exit": 0,
                            "key_poses": kp_count,
                            "legs": pa_legs,
                            "expressive": pa_expressive,
                            "clean_info": pa_info,
                        })
                        tools_executed.append("pose_author")
                        built_clip = target_out
                    except Exception as exc:
                        entry["ran"].append({"command": "pose_author", "exit": 1, "tail": str(exc)[:220]})
                        entry["status"] = "failed"
                        next_action = f"check --key-poses JSON for {name}"
                        records.append(entry)
                        break

                # Phase 3 Engine — loved_r6_adapt.py (315 native loved R6 clips with real 60fps slides & whips)
                if (not built_clip) and (not pair_spec) and eng == "loved_adapt":
                    try:
                        import loved_r6_adapt as LRA  # noqa: PLC0415

                        lra_cat = eval_cat if eval_cat in ("combat", "locomotion", "acrobatic", "idle_emote") else None
                        lra_clip = LRA.adapt_loved_clip(
                            director_prompt or brief,
                            name=name,
                            style=str(eff_intent or style or "proper"),
                            category=lra_cat,
                            root=root,
                        )
                        lra_clip["name"] = name
                        lra_clip["source"] = {
                            **(lra_clip.get("source") or {}),
                            "engine": "loved_r6_adapt",
                            "category": eval_cat,
                        }
                        os.makedirs(os.path.dirname(target_out), exist_ok=True)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(lra_clip, fh, indent=1)
                            fh.write("\n")
                        eng_used = "loved_r6_adapt"
                        adapted_from = (lra_clip.get("source") or {}).get("adapted_from")
                        tournament_info = {
                            "engine": "loved_r6_adapt",
                            "count": 1,
                            "winner_idx": 0,
                            "adapted_from": adapted_from,
                        }
                        entry["ran"].append({
                            "command": "loved_r6_adapt",
                            "exit": 0,
                            "adapted_from": adapted_from,
                        })
                        tools_executed.append("loved_r6_adapt")
                        built_clip = target_out
                    except Exception as exc:
                        entry["ran"].append({"command": "loved_r6_adapt", "exit": 1, "tail": str(exc)[:220]})
                        entry["status"] = "failed"
                        next_action = f'python kit/anim/loved_r6_adapt.py "{director_prompt}" --name {name}'
                        records.append(entry)
                        break

                # Section 4 Engine — footsteps_first.py (support-polygon-first martial & locomotion planner)
                if (not built_clip) and (not pair_spec) and eng == "footsteps_first":
                    try:
                        import footsteps_first as FF_ENG  # noqa: PLC0415

                        inferred_ff = FF_ENG.infer_footsteps_params(brief)
                        ff_steps = int(footsteps_steps) if footsteps_steps is not None else int(inferred_ff["n_steps"])
                        ff_stride = float(footsteps_stride) if footsteps_stride is not None else float(inferred_ff["stride"])
                        ff_mode = str(footsteps_mode or inferred_ff["mode"])
                        ff_clip, ff_info = FF_ENG.synthesize_footsteps_clip(
                            n_steps=ff_steps,
                            stride=ff_stride,
                            mode=ff_mode,
                            name=name,
                            root=root,
                        )
                        ff_clip["name"] = name
                        ff_clip["source"] = {
                            **(ff_clip.get("source") or {}),
                            "engine": "footsteps_first",
                            "mode": ff_mode,
                            "n_steps": ff_steps,
                            "stride": ff_stride,
                            "category": eval_cat,
                        }
                        os.makedirs(os.path.dirname(target_out), exist_ok=True)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(ff_clip, fh, indent=1)
                            fh.write("\n")
                        eng_used = "footsteps_first"
                        tournament_info = {
                            "engine": "footsteps_first",
                            "count": 1,
                            "winner_idx": 0,
                            "mode": ff_mode,
                            "n_steps": ff_steps,
                            "balanced": bool((ff_info.get("balance") or {}).get("balanced")),
                        }
                        entry["ran"].append({
                            "command": "footsteps_first",
                            "exit": 0,
                            "mode": ff_mode,
                            "n_steps": ff_steps,
                            "stride": ff_stride,
                            "balance": ff_info.get("balance"),
                        })
                        tools_executed.append("footsteps_first")
                        built_clip = target_out
                    except Exception as exc:
                        entry["ran"].append({"command": "footsteps_first", "exit": 1, "tail": str(exc)[:220]})
                        entry["status"] = "failed"
                        next_action = f"python kit/anim/footsteps_first.py demo --out build/animations/{name}.clip.json"
                        records.append(entry)
                        break

                # Upgrade 2 + 3: Route weapon moves to proc_blade.py (dossier gesture OR parametric gesture_synth.py)
                want_proc_blade = (not built_clip) and (not pair_spec) and (
                    eng == "proc_blade"
                    or (
                        eng == "auto"
                        and (
                            explicit_d_eng == "proc_blade"
                            or (explicit_d_eng is None and px_eng == "proc_blade" and eval_cat == "combat")
                        )
                    )
                )
                if want_proc_blade:
                    try:
                        import gesture_synth as GS  # noqa: PLC0415
                        import proc_blade as PB  # noqa: PLC0415

                        pb_intent = eff_intent or (style if style in ("calm", "proper", "aggressive") else "proper")
                        compiled_gesture = None
                        pb_dossier = dossier_obj
                        use_static_gesture = False
                        static_g = None
                        if (
                            parsed_weapon_profile is None
                            and not parsed_sfx_times
                            and isinstance(pb_dossier, dict)
                            and str((pb_dossier.get("build") or {}).get("builder") or "").lower() == "fp_weapon"
                        ):
                            px_wep = str(promptx_spec.get("weapon") or "").strip().lower() or None
                            d_sw_kind = str(((pb_dossier.get("build") or {}).get("sword") or {}).get("kind") or "katana").strip().lower()
                            req_hits = int(promptx_spec.get("hit_count") or 1)
                            brief_lc = str(brief or "").lower()
                            req_one_hand = any(p in brief_lc for p in ("one hand", "one-hand", "1h", "single hand", "single-hand"))
                            wep_compat = px_wep in (None, "katana", "sword", d_sw_kind)
                            if wep_compat:
                                try:
                                    prev_cwd = os.getcwd()
                                    try:
                                        os.chdir(root)
                                        static_g = PB.gesture_for(pb_dossier, name)
                                    finally:
                                        os.chdir(prev_cwd)
                                    st_beats = [
                                        b for b in (static_g.get("beats") or [])
                                        if b.get("phase") == "strike" and b.get("seg") != "through"
                                    ]
                                    if not st_beats:
                                        st_beats = [b for b in (static_g.get("beats") or []) if b.get("phase") == "strike"]
                                    static_hits = len(st_beats)
                                    hand_compat = not (req_one_hand and bool(static_g.get("two_hand")))
                                    if static_hits == req_hits and hand_compat:
                                        use_static_gesture = True
                                except BaseException:
                                    use_static_gesture = False
                        if use_static_gesture and vf_edits and isinstance(static_g, dict):
                            compiled_gesture, _g_applied = _apply_verdict_feedback_route("proc_blade", static_g, vf_edits)
                            if _g_applied:
                                verdict_fb_rep = {"route": "proc_blade", "faults": vf_data.get("faults") or [], "applied": _g_applied}
                                tools_executed.append("verdict_feedback")
                        elif not use_static_gesture:
                            wep_arg = (parsed_weapon_profile.get("weapon") if parsed_weapon_profile else None) or promptx_spec.get("weapon")
                            gs_spec = GS.spec_from_brief(
                                brief,
                                name=name,
                                weapon=wep_arg,
                                hits=promptx_spec.get("hit_count"),
                                footwork=eff_footwork,
                            )
                            compiled_gesture = GS.compile_gesture(gs_spec)
                            if parsed_weapon_profile:
                                compiled_gesture["weapon_profile"] = {
                                    **(compiled_gesture.get("weapon_profile") or {}),
                                    **parsed_weapon_profile,
                                }
                                compiled_gesture["two_hand"] = bool(parsed_weapon_profile.get("two_hand", compiled_gesture.get("two_hand", True)))
                            if parsed_sfx_times:
                                import production_tools as PT_SFX  # noqa: PLC0415

                                compiled_gesture = PT_SFX.align_beats_to_sfx(compiled_gesture, parsed_sfx_times)
                                prod_tools_rep["sfx_times"] = parsed_sfx_times
                                prod_tools_rep["sfx_mode"] = "gesture_beats"
                                tools_executed.append("production_tools.sfx_align")
                            # Apply past owner verdict critiques as numeric gesture edits before building
                            if vf_edits:
                                compiled_gesture, _g_applied = _apply_verdict_feedback_route("proc_blade", compiled_gesture, vf_edits)
                                if _g_applied:
                                    verdict_fb_rep = {"route": "proc_blade", "faults": vf_data.get("faults") or [], "applied": _g_applied}
                                    tools_executed.append("verdict_feedback")
                            # Override stale dossier sword dimensions (e.g. katana 4.8) with compiled weapon profile (e.g. greatsword 6.4)
                            pb_dossier = GS.dossier_stub_for_weapon(compiled_gesture["weapon_profile"], name=dossier_name)

                        effort_grid = [
                            {"time": 0.0, "weight": 0.2, "space": 0.15, "flow": 0.1},
                            {"time": 0.35, "weight": 0.35, "space": 0.25, "flow": 0.15},
                            {"time": -0.2, "weight": 0.5, "space": 0.35, "flow": 0.2},
                        ]
                        pb_cands = []
                        pb_paths = []
                        n_pb = max(1, cand_n)

                        def _eval_pb_cand(k):
                            c_path = target_out if n_pb == 1 else f"{target_out}.cand{k}.json"
                            s_k = effort_grid[k % len(effort_grid)]
                            pb_clip, _ = PB.build(
                                pb_dossier,
                                s_k,
                                name,
                                intent=pb_intent,
                                footwork=eff_footwork,
                                gesture_override=compiled_gesture,
                            )
                            pb_clip["name"] = name
                            pb_clip["source"] = {
                                **(pb_clip.get("source") or {}),
                                "engine": "proc_blade",
                                "approach": "parametric_gesture_synth" if compiled_gesture is not None else "golden_proc_blade",
                                "intent": pb_intent,
                                "footwork": eff_footwork or (pb_clip.get("source") or {}).get("footwork"),
                                "category": eval_cat,
                                **({"weapon_profile_3d": parsed_weapon_profile} if parsed_weapon_profile else {}),
                            }
                            os.makedirs(os.path.dirname(c_path), exist_ok=True)
                            with open(c_path, "w", encoding="utf-8", newline="\n") as fh:
                                json.dump(pb_clip, fh, indent=1)
                                fh.write("\n")
                            d_chk = dossier_name if (isinstance(dossier_obj, dict) and compiled_gesture is None) else None
                            sc_res = SC.evaluate_contracts(
                                c_path,
                                brief=brief,
                                dossier=d_chk,
                                category=eval_cat,
                                root=root,
                                allow_dossier_duration_warn=(SC.expected_hit_count(brief) >= 2),
                            )
                            m_ok = _run_py(["kit/anim/metrics.py", c_path], root)["exit"] == 0
                            _, cv_data, _ = _run_vision_score(c_path, f"{name}_pbc{k}", root, category=eval_cat)
                            _cleanup_temp_vision(f"{name}_pbc{k}", root)
                            j_all = _judge_clip_all(c_path, root)
                            return {
                                "idx": k,
                                "intent": pb_intent,
                                "contracts_ok": bool(sc_res.get("pass")),
                                "metrics_ok": bool(m_ok),
                                "jitter": float(j_all.get("artifact_cost") or 0.0),
                                "score": float((cv_data or {}).get("overall") or 0.0),
                                "gate": str((cv_data or {}).get("gate") or "WARN").upper(),
                                "path": c_path,
                            }

                        prev_cwd = os.getcwd()
                        try:
                            os.chdir(root)
                            pb_cands = _run_candidates_pool(
                                range(n_pb),
                                _eval_pb_cand,
                                parallel=parallel_candidates,
                                max_workers=max_workers,
                            )
                            pb_paths = [r["path"] for r in pb_cands if r]
                        finally:
                            os.chdir(prev_cwd)

                        if pb_cands:
                            import score_license as SL_PB  # noqa: PLC0415

                            winner = max(
                                pb_cands,
                                key=lambda r: SL_PB.candidate_rank_key({**r, "artifact_cost": r["jitter"]}, root=root),
                            )
                            if winner["path"] != target_out:
                                shutil.move(winner["path"], target_out)
                            for p in pb_paths:
                                _remove_metrics_sidecar(p)
                                if p != target_out and os.path.isfile(p):
                                    os.remove(p)
                            eng_used = "proc_blade"
                            tournament_info = {
                                "engine": "proc_blade",
                                "intent": pb_intent,
                                "gesture_synth": compiled_gesture is not None,
                                "parallel": bool(parallel_candidates and n_pb > 1),
                                "count": len(pb_cands),
                                "winner_idx": winner["idx"],
                                "winner_score": winner["score"],
                                "scores": [
                                    {"idx": r["idx"], "contracts_ok": r["contracts_ok"], "jitter": r["jitter"], "score": r["score"], "gate": r["gate"]}
                                    for r in pb_cands
                                ],
                            }
                            entry["ran"].append({"command": "proc_blade", "exit": 0, "intent": pb_intent, "gesture_synth": compiled_gesture is not None, "tournament": tournament_info})
                            tools_executed.append("proc_blade")
                            if compiled_gesture is not None:
                                tools_executed.append("gesture_synth")
                            built_clip = target_out
                    except Exception as exc:
                        if eng == "proc_blade":
                            entry["ran"].append({"command": "proc_blade", "exit": 1, "tail": str(exc)[:220]})
                            entry["status"] = "failed"
                            next_action = f"check gesture_synth or dossier for {name}"
                            records.append(entry)
                            break

                # Upgrade 2: Engine 1 — proc_kick.py (auto-routed via dossier builder == proc_kick or kick brief)
                want_proc_kick = (not built_clip) and (not pair_spec) and (
                    eng == "proc_kick"
                    or (eng == "auto" and (explicit_d_eng == "proc_kick" or (explicit_d_eng is None and px_eng == "proc_kick")))
                )
                if want_proc_kick:
                    try:
                        import clip as C_K  # noqa: PLC0415
                        import proc_kick as PK  # noqa: PLC0415
                        import smpl_retarget as SR_K  # noqa: PLC0415

                        kick_d = dossier_obj
                        if not (isinstance(kick_d, dict) and str((kick_d.get("build") or {}).get("builder") or "").lower() == "proc_kick"):
                            rk_path = os.path.join(root, "assets", "animations", "dossiers", "roundhouse_kick.json")
                            if os.path.isfile(rk_path):
                                with open(rk_path, encoding="utf-8") as fh:
                                    kick_d = json.load(fh)
                        if not isinstance(kick_d, dict):
                            raise FileNotFoundError("no proc_kick dossier available (expected roundhouse_kick.json)")
                        if vf_edits:
                            kick_d, _k_applied = _apply_verdict_feedback_route("proc_kick", kick_d, vf_edits)
                            if _k_applied:
                                verdict_fb_rep = {"route": "proc_kick", "faults": vf_data.get("faults") or [], "applied": _k_applied}
                                tools_executed.append("verdict_feedback")
                        rig_k = C_K.load_rig("R6", root=root)
                        personas = [None] + list(((kick_d.get("acting") or {}).get("personas") or {}).keys())
                        n_pk = max(1, min(cand_n, len(personas)))

                        def _eval_pk_cand(k):
                            c_path = target_out if n_pk == 1 else f"{target_out}.cand{k}.json"
                            pk_clip, _ = PK.build(kick_d, persona=personas[k], name=name)
                            SR_K.clamp_r6_arm_sockets(pk_clip, rig_k, 0.25)
                            _clear_localized_leg_clip(pk_clip, rig_k)
                            pk_clip["name"] = name
                            pk_clip["source"] = {**(pk_clip.get("source") or {}), "engine": "proc_kick", "persona": personas[k], "category": eval_cat}
                            os.makedirs(os.path.dirname(c_path), exist_ok=True)
                            with open(c_path, "w", encoding="utf-8", newline="\n") as fh:
                                json.dump(pk_clip, fh, indent=1)
                                fh.write("\n")
                            d_chk = kick_d.get("name") if isinstance(kick_d, dict) else None
                            sc_res = SC.evaluate_contracts(c_path, brief=brief, dossier=d_chk, category=eval_cat, root=root)
                            m_ok = _run_py(["kit/anim/metrics.py", c_path], root)["exit"] == 0
                            vr_ok = _run_py(["kit/anim/validate_r6.py", c_path, "--category", eval_cat], root)["exit"] == 0
                            _, cv_data, _ = _run_vision_score(c_path, f"{name}_pkc{k}", root, category=eval_cat)
                            _cleanup_temp_vision(f"{name}_pkc{k}", root)
                            j_all = _judge_clip_all(c_path, root)
                            return {
                                "idx": k, "persona": personas[k],
                                "contracts_ok": bool(sc_res.get("pass")),
                                "metrics_ok": m_ok,
                                "vr_ok": vr_ok,
                                "artifact_cost": float(j_all.get("artifact_cost") or 0.0),
                                "score": float((cv_data or {}).get("overall") or 0.0),
                                "gate": str((cv_data or {}).get("gate") or "WARN").upper(),
                                "path": c_path,
                            }

                        prev_cwd = os.getcwd()
                        try:
                            os.chdir(root)
                            pk_cands = _run_candidates_pool(
                                range(n_pk),
                                _eval_pk_cand,
                                parallel=parallel_candidates,
                                max_workers=max_workers,
                            )
                            pk_paths = [r["path"] for r in pk_cands if r]
                        finally:
                            os.chdir(prev_cwd)
                        if pk_cands:
                            import score_license as SL_PK  # noqa: PLC0415

                            winner = max(
                                pk_cands,
                                key=lambda r: SL_PK.candidate_rank_key(r, root=root),
                            )
                            if winner["path"] != target_out:
                                shutil.move(winner["path"], target_out)
                            for p in pk_paths:
                                _remove_metrics_sidecar(p)
                                if p != target_out and os.path.isfile(p):
                                    os.remove(p)
                            eng_used = "proc_kick"
                            tournament_info = {
                                "engine": "proc_kick",
                                "parallel": bool(parallel_candidates and n_pk > 1),
                                "count": len(pk_cands),
                                "winner_idx": winner["idx"],
                                "winner_score": winner["score"],
                            }
                            entry["ran"].append({"command": "proc_kick", "exit": 0, "tournament": tournament_info})
                            tools_executed.append("proc_kick")
                            built_clip = target_out
                    except Exception as exc:
                        if eng == "proc_kick":
                            entry["ran"].append({"command": "proc_kick", "exit": 1, "tail": str(exc)[:220]})
                            entry["status"] = "failed"
                            records.append(entry)
                            break

                # Upgrade 2: Engine 2 — proc_react.py (MuJoCo physical hit reactions)
                want_proc_react = (not built_clip) and (not pair_spec) and (
                    eng == "proc_react"
                    or (eng == "auto" and (explicit_d_eng == "proc_react" or (explicit_d_eng is None and px_eng == "proc_react")))
                )
                if want_proc_react:
                    try:
                        import clip as C_R  # noqa: PLC0415
                        import proc_react as PR  # noqa: PLC0415

                        react_d = dossier_obj
                        if not (isinstance(react_d, dict) and str((react_d.get("build") or {}).get("builder") or "").lower() == "proc_react"):
                            rr_path = os.path.join(root, "assets", "animations", "dossiers", "head_hook_reaction.json")
                            if os.path.isfile(rr_path):
                                with open(rr_path, encoding="utf-8") as fh:
                                    react_d = json.load(fh)
                        if not isinstance(react_d, dict):
                            raise FileNotFoundError("no proc_react dossier available (expected head_hook_reaction.json)")
                        if vf_edits:
                            react_d, _r_applied = _apply_verdict_feedback_route("proc_react", react_d, vf_edits)
                            if _r_applied:
                                verdict_fb_rep = {"route": "proc_react", "faults": vf_data.get("faults") or [], "applied": _r_applied}
                                tools_executed.append("verdict_feedback")
                        base_nm = str((react_d.get("build") or {}).get("base") or "BrawlerIdle")
                        base_clip_p = os.path.join(root, "build", "animations", f"{base_nm}.clip.json")
                        if not os.path.isfile(base_clip_p):
                            import action_director as AD  # noqa: PLC0415

                            os.makedirs(os.path.dirname(base_clip_p), exist_ok=True)
                            idle_c = AD.direct_move({"prompt": "combat guard idle breathing", "style": "proper"})["clip"]
                            with open(base_clip_p, "w", encoding="utf-8", newline="\n") as fh:
                                json.dump(idle_c, fh, indent=1)
                        rig_r = C_R.load_rig("R6", root=root)
                        hit_grid = [
                            {"speed": 11.0, "dur": 0.14, "spin": 2.0},
                            {"speed": 12.0, "dur": 0.14, "spin": 2.0},
                            None,
                        ]
                        pr_cands = []
                        pr_paths = []
                        n_try = max(1, min(len(hit_grid), max(cand_n, 2)))

                        def _eval_pr_cand(k):
                            c_path = target_out if n_try == 1 else f"{target_out}.cand{k}.json"
                            hk = hit_grid[k]
                            if isinstance(hk, dict) and vf_edits:
                                hk, _ = _apply_verdict_feedback_route("proc_react", hk, vf_edits)
                            pr_clip, _ = PR.build(react_d, hit=hk, name=name)
                            _clear_localized_leg_clip(pr_clip, rig_r)
                            pr_clip["name"] = name
                            pr_clip["source"] = {**(pr_clip.get("source") or {}), "engine": "proc_react", "category": eval_cat}
                            os.makedirs(os.path.dirname(c_path), exist_ok=True)
                            with open(c_path, "w", encoding="utf-8", newline="\n") as fh:
                                json.dump(pr_clip, fh, indent=1)
                                fh.write("\n")
                            d_chk = react_d.get("name") if isinstance(react_d, dict) else None
                            sc_res = SC.evaluate_contracts(c_path, brief=brief, dossier=d_chk, category=eval_cat, root=root)
                            m_ok = _run_py(["kit/anim/metrics.py", c_path], root)["exit"] == 0
                            vr_ok = _run_py(["kit/anim/validate_r6.py", c_path, "--category", eval_cat], root)["exit"] == 0
                            _, cv_data, _ = _run_vision_score(c_path, f"{name}_prc{k}", root, category=eval_cat)
                            _cleanup_temp_vision(f"{name}_prc{k}", root)
                            j_all = _judge_clip_all(c_path, root)
                            return {
                                "idx": k,
                                "contracts_ok": bool(sc_res.get("pass")),
                                "metrics_ok": m_ok,
                                "vr_ok": vr_ok,
                                "artifact_cost": float(j_all.get("artifact_cost") or 0.0),
                                "score": float((cv_data or {}).get("overall") or 0.0),
                                "gate": str((cv_data or {}).get("gate") or "WARN").upper(),
                                "path": c_path,
                            }

                        prev_cwd = os.getcwd()
                        try:
                            os.chdir(root)
                            if parallel_candidates and n_try > 1:
                                pr_cands = _run_candidates_pool(
                                    range(n_try),
                                    _eval_pr_cand,
                                    parallel=True,
                                    max_workers=max_workers,
                                )
                                pr_paths = [r["path"] for r in pr_cands if r]
                            else:
                                for k in range(n_try):
                                    rec_k = _eval_pr_cand(k)
                                    pr_cands.append(rec_k)
                                    pr_paths.append(rec_k["path"])
                                    if rec_k["contracts_ok"] and rec_k["metrics_ok"] and rec_k["vr_ok"] and rec_k["gate"] != "FAIL":
                                        break
                        finally:
                            os.chdir(prev_cwd)
                        if pr_cands:
                            import score_license as SL_PR  # noqa: PLC0415

                            winner = max(
                                pr_cands,
                                key=lambda r: SL_PR.candidate_rank_key(r, root=root),
                            )
                            if winner["path"] != target_out:
                                shutil.move(winner["path"], target_out)
                            for p in pr_paths:
                                _remove_metrics_sidecar(p)
                                if p != target_out and os.path.isfile(p):
                                    os.remove(p)
                            eng_used = "proc_react"
                            tournament_info = {
                                "engine": "proc_react",
                                "parallel": bool(parallel_candidates and n_try > 1),
                                "count": len(pr_cands),
                                "winner_idx": winner["idx"],
                                "winner_score": winner["score"],
                            }
                            entry["ran"].append({"command": "proc_react", "exit": 0, "tournament": tournament_info})
                            tools_executed.append("proc_react")
                            built_clip = target_out
                    except Exception as exc:
                        if eng == "proc_react":
                            entry["ran"].append({"command": "proc_react", "exit": 1, "tail": str(exc)[:220]})
                            entry["status"] = "failed"
                            records.append(entry)
                            break

                # Upgrade 2: Engine 3 — proc_air.py (backflip, frontflip, jump, fall, land)
                want_proc_air = (not built_clip) and (not pair_spec) and (
                    eng == "proc_air"
                    or (eng == "auto" and (explicit_d_eng == "proc_air" or (explicit_d_eng is None and px_eng == "proc_air")))
                )
                if want_proc_air:
                    try:
                        import proc_air as PA  # noqa: PLC0415

                        air_kind = _infer_proc_air_kind(name, brief)
                        prev_cwd = os.getcwd()
                        try:
                            os.chdir(root)
                            pa_clip = PA.build_air(air_kind, name=name)
                        finally:
                            os.chdir(prev_cwd)
                        eval_cat = "acrobatic"
                        category = "acrobatic"
                        pa_clip["name"] = name
                        pa_clip["source"] = {**(pa_clip.get("source") or {}), "engine": "proc_air", "air_kind": air_kind, "category": eval_cat}
                        os.makedirs(os.path.dirname(target_out), exist_ok=True)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(pa_clip, fh, indent=1)
                            fh.write("\n")
                        eng_used = "proc_air"
                        tournament_info = {"engine": "proc_air", "air_kind": air_kind, "count": 1, "winner_idx": 0}
                        entry["ran"].append({"command": "proc_air", "exit": 0, "air_kind": air_kind})
                        tools_executed.append("proc_air")
                        built_clip = target_out
                    except Exception as exc:
                        if eng == "proc_air":
                            entry["ran"].append({"command": "proc_air", "exit": 1, "tail": str(exc)[:220]})
                            entry["status"] = "failed"
                            records.append(entry)
                            break

                # Upgrade 2: Engine 4 — proc_strike.py (keyed weapon strike move files + Laban efforts)
                want_proc_strike = (not built_clip) and (not pair_spec) and (
                    eng == "proc_strike"
                    or (eng == "auto" and (explicit_d_eng == "proc_strike" or (explicit_d_eng is None and px_eng == "proc_strike")))
                )
                if want_proc_strike:
                    try:
                        import proc_strike as PS  # noqa: PLC0415

                        strike_d = dossier_obj
                        if not (isinstance(strike_d, dict) and str((strike_d.get("build") or {}).get("builder") or "").lower() == "strike"):
                            kk_path = os.path.join(root, "assets", "animations", "dossiers", "katana_kesa.json")
                            if os.path.isfile(kk_path):
                                with open(kk_path, encoding="utf-8") as fh:
                                    strike_d = json.load(fh)
                        if not isinstance(strike_d, dict):
                            raise FileNotFoundError(f"proc_strike requires a strike dossier (got {dossier_name!r})")
                        effort_grid = [
                            {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0, "variant": 0},
                            {"time": 0.15, "weight": 0.15, "space": 0.1, "flow": 0.1, "variant": 0},
                        ]
                        n_ps = max(1, cand_n)
                        if vf_edits:
                            _, _s_applied = _apply_verdict_feedback_route("proc_strike", dict(effort_grid[0]), vf_edits)
                            if _s_applied:
                                verdict_fb_rep = {"route": "proc_strike", "faults": vf_data.get("faults") or [], "applied": _s_applied}
                                tools_executed.append("verdict_feedback")
                        prev_cwd = os.getcwd()
                        try:
                            os.chdir(root)
                            nv = max(1, PS.variant_count(strike_d, name))
                            import inspect as _insp  # noqa: PLC0415

                            _ps_has_ve = "verdict_edits" in _insp.signature(PS.build).parameters

                            def _eval_ps_cand(k):
                                c_path = target_out if n_ps == 1 else f"{target_out}.cand{k}.json"
                                s_k = dict(effort_grid[k % len(effort_grid)], variant=k % nv)
                                if vf_edits:
                                    s_k, _ = _apply_verdict_feedback_route("proc_strike", s_k, vf_edits)
                                if _ps_has_ve and vf_edits:
                                    ps_clip, _ = PS.build(strike_d, s_k, name, verdict_edits=vf_edits)
                                else:
                                    ps_clip, _ = PS.build(strike_d, s_k, name)
                                # Ensure Hit events carry striker 'by' field for validate_r6
                                has_sw = isinstance(ps_clip.get("sword"), dict)
                                for ev in ps_clip.get("events") or []:
                                    if isinstance(ev, dict) and str(ev.get("name", "")).lower() in ("hit", "impact", "strike") and not ev.get("by"):
                                        ev["by"] = "Blade" if has_sw else "Right Arm"
                                ps_clip["name"] = name
                                ps_clip["source"] = {**(ps_clip.get("source") or {}), "engine": "proc_strike", "category": eval_cat}
                                os.makedirs(os.path.dirname(c_path), exist_ok=True)
                                with open(c_path, "w", encoding="utf-8", newline="\n") as fh:
                                    json.dump(ps_clip, fh, indent=1)
                                    fh.write("\n")
                                d_chk = strike_d.get("name") if isinstance(strike_d, dict) else None
                                sc_res = SC.evaluate_contracts(c_path, brief=brief, dossier=d_chk, category=eval_cat, root=root)
                                m_ok = _run_py(["kit/anim/metrics.py", c_path], root)["exit"] == 0
                                vr_ok = _run_py(["kit/anim/validate_r6.py", c_path, "--category", eval_cat], root)["exit"] == 0
                                _, cv_data, _ = _run_vision_score(c_path, f"{name}_psc{k}", root, category=eval_cat)
                                _cleanup_temp_vision(f"{name}_psc{k}", root)
                                j_all = _judge_clip_all(c_path, root)
                                return {
                                    "idx": k,
                                    "contracts_ok": bool(sc_res.get("pass")),
                                    "metrics_ok": m_ok,
                                    "vr_ok": vr_ok,
                                    "artifact_cost": float(j_all.get("artifact_cost") or 0.0),
                                    "score": float((cv_data or {}).get("overall") or 0.0),
                                    "path": c_path,
                                }

                            ps_cands = _run_candidates_pool(
                                range(n_ps),
                                _eval_ps_cand,
                                parallel=parallel_candidates,
                                max_workers=max_workers,
                            )
                            ps_paths = [r["path"] for r in ps_cands if r]
                        finally:
                            os.chdir(prev_cwd)
                        if ps_cands:
                            import score_license as SL_PS  # noqa: PLC0415

                            winner = max(
                                ps_cands,
                                key=lambda r: SL_PS.candidate_rank_key(r, root=root),
                            )
                            if winner["path"] != target_out:
                                shutil.move(winner["path"], target_out)
                            for p in ps_paths:
                                _remove_metrics_sidecar(p)
                                if p != target_out and os.path.isfile(p):
                                    os.remove(p)
                            eng_used = "proc_strike"
                            tournament_info = {
                                "engine": "proc_strike",
                                "parallel": bool(parallel_candidates and n_ps > 1),
                                "count": len(ps_cands),
                                "winner_idx": winner["idx"],
                                "winner_score": winner["score"],
                            }
                            entry["ran"].append({"command": "proc_strike", "exit": 0, "tournament": tournament_info})
                            tools_executed.append("proc_strike")
                            built_clip = target_out
                    except Exception as exc:
                        if eng == "proc_strike":
                            entry["ran"].append({"command": "proc_strike", "exit": 1, "tail": str(exc)[:220]})
                            entry["status"] = "failed"
                            records.append(entry)
                            break

                # Upgrade 2: Engine 5 — sync_pair.py (shared-timeline attacker + victim paired moves)
                want_sync_pair = (not built_clip) and (
                    eng == "sync_pair"
                    or bool(pair_spec)
                    or (eng == "auto" and (explicit_d_eng == "sync_pair" or (explicit_d_eng is None and px_eng == "sync_pair")))
                )
                if want_sync_pair:
                    try:
                        import sync_pair as SP_PAIR  # noqa: PLC0415

                        if pair_spec:
                            sp_abs = pair_spec if os.path.isabs(pair_spec) else os.path.join(root, pair_spec)
                            with open(sp_abs, encoding="utf-8") as fh:
                                p_spec_obj = json.load(fh)
                        else:
                            p_spec_obj = _default_pair_spec(name, brief, root=root)
                        bundle = SP_PAIR.build_pair(p_spec_obj, use_blender=False, root=root)
                        ver = SP_PAIR.verify_pair(bundle, root=root)
                        pair_dir = os.path.join(root, "build", "animations")
                        os.makedirs(pair_dir, exist_ok=True)
                        pair_manifest_p = os.path.join(pair_dir, f"{name}.pair.json")
                        att_p = os.path.join(pair_dir, f"{name}.attacker.clip.json")
                        vic_p = os.path.join(pair_dir, f"{name}.victim.clip.json")
                        att_clip = dict(bundle["attacker_clip"])
                        att_clip["name"] = name
                        att_clip["source"] = {
                            **(att_clip.get("source") or {}),
                            "engine": "sync_pair",
                            "pair_kind": bundle.get("kind"),
                            "pair_manifest": os.path.relpath(pair_manifest_p, root).replace("\\", "/"),
                            "category": eval_cat,
                        }
                        with open(pair_manifest_p, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(bundle, fh, indent=1)
                        with open(att_p, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(att_clip, fh, indent=1)
                        with open(vic_p, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(bundle["victim_clip"], fh, indent=1)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(att_clip, fh, indent=1)
                            fh.write("\n")
                        # Gate victim clip through metrics + validate_r6 alongside sync_pair.verify_pair()
                        vic_m_ok = _run_py(["kit/anim/metrics.py", vic_p], root)["exit"] == 0
                        vic_vr_ok = _run_py(["kit/anim/validate_r6.py", vic_p, "--category", eval_cat], root)["exit"] == 0
                        _remove_metrics_sidecar(vic_p)
                        pair_ok = (ver.get("status") == "pass") and vic_m_ok and vic_vr_ok
                        eng_used = "sync_pair"
                        tournament_info = {
                            "engine": "sync_pair",
                            "kind": bundle.get("kind"),
                            "verify_status": ver.get("status"),
                            "victim_metrics_ok": vic_m_ok,
                            "victim_validate_r6_ok": vic_vr_ok,
                            "count": 1,
                            "winner_idx": 0,
                        }
                        entry["ran"].append({
                            "command": "sync_pair",
                            "exit": 0 if pair_ok else 1,
                            "pair_manifest": os.path.relpath(pair_manifest_p, root).replace("\\", "/"),
                            "victim_clip": os.path.relpath(vic_p, root).replace("\\", "/"),
                            "victim_metrics_ok": vic_m_ok,
                            "victim_validate_r6_ok": vic_vr_ok,
                            "verify": ver,
                        })
                        tools_executed.append("sync_pair")
                        if not pair_ok:
                            entry["status"] = "failed"
                            next_action = f"fix sync_pair contact/victim clip gate failures for {name}"
                            records.append(entry)
                            break
                        pair_victim_clip = vic_p
                        built_clip = target_out
                    except Exception as exc:
                        if eng == "sync_pair" or pair_spec:
                            entry["ran"].append({"command": "sync_pair", "exit": 1, "tail": str(exc)[:220]})
                            entry["status"] = "failed"
                            records.append(entry)
                            break

                # Idea 10b (Scaffold-Only Neural Policy): never auto-route armed combat briefs to weaponless HY-Motion
                req_weapon_auto = (eval_cat == "combat") and SC.brief_requires_weapon(act_prompt, dossier_obj)
                use_hymotion = (not built_clip) and (eng == "hymotion")
                is_acro = any(w in f"{name} {act_prompt}".lower() for w in ("roll", "flip", "cartwheel", "tumble", "dive")) or eval_cat == "acrobatic"
                if (not built_clip) and eng in ("auto", "hybrid") and os.environ.get("PARALLAX_DISABLE_HYMOTION") != "1":
                    if not (eng == "auto" and req_weapon_auto):
                        try:
                            import hymotion_bridge as HB  # noqa: PLC0415

                            h_env = HB.check_environment()
                            is_std_loco = eval_cat == "locomotion" and any(
                                w in f"{name} {act_prompt}".lower() for w in ("walk", "run", "sprint", "jog")
                            )
                            if h_env.get("ready") and (
                                eng == "hybrid"
                                or os.environ.get("PARALLAX_ENABLE_HYMOTION_AUTO") == "1"
                                or (eval_cat == "locomotion" and not is_std_loco)
                                or is_acro
                            ):
                                use_hymotion = True
                        except Exception:
                            use_hymotion = False

                if use_hymotion:
                    import secrets as _secrets  # noqa: PLC0415
                    import score_license as SL  # noqa: PLC0415

                    # Pass clean plain-English prompt to HY-Motion diffusion (never bracketed PromptX metadata)
                    hy_prompt = str(prompt or brief).strip()
                    base_seed = int(os.environ.get("PARALLAX_SEED") or (_secrets.randbelow(2**31 - 100) + 1))

                    def _eval_hy_cand(k):
                        c_path = target_out if cand_n == 1 else f"{target_out}.cand{k}.json"
                        seed_k = base_seed + k
                        h_cmd = ["kit/anim/hymotion_bridge.py", "generate", hy_prompt, "--out", c_path, "--seed", str(seed_k), "--category", eval_cat]
                        if eval_cat in ("combat", "locomotion"):
                            h_cmd.extend(["--preset", "locomotion" if eval_cat == "locomotion" else "action"])
                        else:
                            h_cmd.append("--no-stylize")
                        if any(tok in f"{name} {act_prompt}".lower() for tok in ("dodge", "roll", "dash", "evade")):
                            h_cmd.extend(["--duration", "1.6"])
                        h_res = _run_py(h_cmd, root)
                        if h_res["exit"] == 0 and os.path.isfile(c_path):
                            _, cv_data, _ = _run_vision_score(c_path, f"{name}_cand{k}", root, category=eval_cat)
                            _cleanup_temp_vision(f"{name}_cand{k}", root)
                            cm_res = _run_py(["kit/anim/metrics.py", c_path], root)
                            vr_res = _run_py(["kit/anim/validate_r6.py", c_path, "--category", eval_cat], root)
                            j_all = _judge_clip_all(c_path, root)
                            sc = float((cv_data or {}).get("overall") or 0.0)
                            gt = str((cv_data or {}).get("gate") or "WARN").upper()
                            oj_sc = float(j_all.get("owner_score") or 0.0)
                            mc_sc = float(j_all.get("critic_score") or 0.0)
                            art_c = float(j_all.get("artifact_cost") or 0.0)
                            return {
                                "idx": k, "seed": seed_k, "score": sc, "gate": gt,
                                "oj_score": oj_sc, "mc_score": mc_sc, "artifact_cost": art_c,
                                "metrics_ok": cm_res["exit"] == 0,
                                "vr_ok": vr_res["exit"] == 0,
                                "path": c_path,
                            }
                        return None

                    raw_hy = _run_candidates_pool(
                        range(cand_n),
                        _eval_hy_cand,
                        parallel=parallel_candidates,
                        max_workers=max_workers,
                    )
                    cand_records = [r for r in raw_hy if r is not None]
                    cand_paths = [r["path"] for r in cand_records]
                    if cand_records:
                        winner = max(cand_records, key=lambda r: SL.candidate_rank_key(r, root=root))
                        if winner["path"] != target_out:
                            shutil.move(winner["path"], target_out)
                        for p in cand_paths:
                            _remove_metrics_sidecar(p)
                            if p != target_out and os.path.isfile(p):
                                os.remove(p)
                        tournament_info = {
                            "engine": "hymotion",
                            "parallel": bool(parallel_candidates and cand_n > 1),
                            "base_seed": base_seed,
                            "count": len(cand_records),
                            "winner_idx": winner["idx"],
                            "winner_seed": winner["seed"],
                            "winner_score": winner["score"],
                            "tie_break": "licensed_anim_vision" if SL.is_licensed("anim_vision", root=root) else "jitter_only",
                            "scores": [
                                {"idx": r["idx"], "seed": r["seed"], "score": r["score"], "gate": r["gate"], "oj": r["oj_score"], "mc": r["mc_score"], "art": r["artifact_cost"]}
                                for r in cand_records
                            ],
                        }
                        eng_used = "hymotion"
                        entry["ran"].append({"command": "hymotion", "exit": 0, "tournament": tournament_info})
                        tools_executed.append("hymotion")
                        built_clip = target_out
                    elif eng == "hymotion":
                        entry["ran"].append({"command": "hymotion", "exit": 1, "tail": "HY-Motion blocked by vet gate, generation failed, or encoders missing"})
                        entry["status"] = "failed"
                        next_action = "lune run kit anim doctor"
                        records.append(entry)
                        break

                if not built_clip and eng == "motionbricks":
                    try:
                        import motionbricks_bridge as MB  # noqa: PLC0415

                        # Build two real R6 anchor clips and synthesize dense ONNX in-betweening
                        # via motionbricks_bridge.inbetween_r6_clips (NEVER silently fall back to CPU sinusoidal idle!)
                        clip_a = None
                        clip_b = None
                        anchor_source = "loved_r6_adapt"
                        try:
                            import loved_r6_adapt as LRA_MB  # noqa: PLC0415

                            mb_hits = LRA_MB.retrieve_loved_clips(
                                director_prompt or brief,
                                category=eval_cat if eval_cat in ("combat", "locomotion", "acrobatic", "idle_emote") else None,
                                top_k=2,
                                root=root,
                            )
                            if mb_hits:
                                clip_a = LRA_MB.adapt_loved_clip(
                                    director_prompt or brief,
                                    name=f"{name}_A",
                                    clip_id=mb_hits[0]["id"],
                                    root=root,
                                )
                                second_id = mb_hits[1]["id"] if len(mb_hits) >= 2 else mb_hits[0]["id"]
                                clip_b = LRA_MB.adapt_loved_clip(
                                    director_prompt or brief,
                                    name=f"{name}_B",
                                    clip_id=second_id,
                                    mirror=(len(mb_hits) < 2),
                                    root=root,
                                )
                        except Exception:
                            clip_a = None
                            clip_b = None

                        if clip_a is None or clip_b is None:
                            import action_director as AD_MB  # noqa: PLC0415

                            anchor_source = "action_director"
                            int_mb = AD_MB.parse_intent({"prompt": director_prompt, "style": style, "name": name})
                            if int_mb.get("unsupported"):
                                raise ValueError(f"MotionBricks needs valid anchor clips for {director_prompt!r}")
                            clip_a = AD_MB.direct_move({"prompt": director_prompt, "style": style, "name": f"{name}_A"}, rig="R6", r6_backend="cpu", root=root)["clip"]
                            clip_b = AD_MB.direct_move({"prompt": director_prompt, "style": "proper", "name": f"{name}_B"}, rig="R6", r6_backend="cpu", root=root)["clip"]

                        mb_clip = MB.inbetween_r6_clips(
                            clip_a,
                            clip_b,
                            n_frames=24,
                            name=name,
                            fps=60,
                            backend="cpu",
                            root=root,
                        )
                        mb_src = mb_clip.get("source") if isinstance(mb_clip.get("source"), dict) else {}
                        mb_onnx_used = bool(mb_src.get("onnx_used"))
                        mb_tier = str(mb_src.get("quality_tier") or ("tier2_local_neural" if mb_onnx_used else "tier0_offline_fallback"))
                        if not mb_onnx_used:
                            warnings.append(f"motionbricks ONNX model unavailable; fell back to {mb_tier}")
                        mb_clip["name"] = name
                        mb_clip["source"] = {
                            **mb_src,
                            "engine": "motionbricks_onnx" if mb_onnx_used else "motionbricks",
                            "category": eval_cat,
                            "anchor_source": anchor_source,
                        }
                        os.makedirs(os.path.dirname(target_out), exist_ok=True)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(mb_clip, fh, indent=1)
                            fh.write("\n")
                        eng_used = "motionbricks_onnx" if mb_onnx_used else "motionbricks"
                        tournament_info = {
                            "engine": eng_used,
                            "count": 1,
                            "winner_idx": 0,
                            "onnx_used": mb_onnx_used,
                            "quality_tier": mb_tier,
                            "anchor_source": anchor_source,
                        }
                        entry["ran"].append({
                            "command": "motionbricks",
                            "exit": 0,
                            "onnx_used": mb_onnx_used,
                            "quality_tier": mb_tier,
                            "anchor_source": anchor_source,
                        })
                        tools_executed.append("motionbricks")
                        built_clip = target_out
                    except Exception as exc:
                        entry["ran"].append({"command": "motionbricks", "exit": 1, "tail": str(exc)[:180]})
                        entry["status"] = "failed"
                        next_action = "python kit/anim/motionbricks_bridge.py check"
                        records.append(entry)
                        break

                if not built_clip and "direct" in active and eng in ("auto", "direct", "traj-opt", "hybrid"):
                    # Check whether action_director actually supports this prompt instead of silently falling back to diagonal_kesa
                    _direct_unsupported: list[str] = []
                    try:
                        import action_director as AD_CHK  # noqa: PLC0415

                        _chk_intent = AD_CHK.parse_intent({"prompt": director_prompt, "style": style, "name": name})
                        _direct_unsupported = list(_chk_intent.get("unsupported") or [])
                    except Exception:
                        _direct_unsupported = []

                    if _direct_unsupported:
                        # On auto mode, try high-confidence loved_r6_adapt retrieval before failing unsupported
                        _lra_matched = False
                        if eng == "auto":
                            try:
                                import loved_r6_adapt as LRA_FB  # noqa: PLC0415

                                _lra_cat = eval_cat if eval_cat in ("combat", "locomotion", "acrobatic", "idle_emote") else None
                                _lra_hits = LRA_FB.retrieve_loved_clips(
                                    director_prompt or brief,
                                    category=_lra_cat,
                                    top_k=3,
                                    min_score=0.72,
                                    root=root,
                                )
                                if _lra_hits:
                                    _lra_clip = LRA_FB.adapt_loved_clip(
                                        director_prompt or brief,
                                        name=name,
                                        style=str(eff_intent or style or "proper"),
                                        clip_id=_lra_hits[0]["id"],
                                        root=root,
                                    )
                                    _lra_clip["name"] = name
                                    _lra_clip["source"] = {
                                        **(_lra_clip.get("source") or {}),
                                        "engine": "loved_r6_adapt",
                                        "category": eval_cat,
                                    }
                                    os.makedirs(os.path.dirname(target_out), exist_ok=True)
                                    with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                                        json.dump(_lra_clip, fh, indent=1)
                                        fh.write("\n")
                                    eng_used = "loved_r6_adapt"
                                    tournament_info = {
                                        "engine": "loved_r6_adapt",
                                        "count": 1,
                                        "winner_idx": 0,
                                        "adapted_from": (_lra_clip.get("source") or {}).get("adapted_from"),
                                        "retrieval_score": _lra_hits[0].get("score"),
                                    }
                                    entry["ran"].append({
                                        "command": "loved_r6_adapt",
                                        "exit": 0,
                                        "adapted_from": (_lra_clip.get("source") or {}).get("adapted_from"),
                                        "retrieval_score": _lra_hits[0].get("score"),
                                    })
                                    tools_executed.append("loved_r6_adapt")
                                    built_clip = target_out
                                    _lra_matched = True
                            except Exception:
                                _lra_matched = False

                        if not _lra_matched:
                            _unsup_msg = "; ".join(_direct_unsupported[:2])
                            entry["status"] = "unsupported"
                            entry["ran"].append({
                                "command": "direct",
                                "exit": 1,
                                "unsupported": _direct_unsupported,
                                "tail": f"unsupported prompt: {_unsup_msg}",
                            })
                            next_action = (
                                f"Prompt {director_prompt!r} is unsupported by built-in templates ({_unsup_msg}). "
                                f"Use --from-video <reference.mp4>, --engine pose_author --key-poses <poses.json>, "
                                f"or --engine loved_adapt to adapt a native loved R6 clip."
                            )
                            records.append(entry)
                            break

                if not built_clip and "direct" in active and eng in ("auto", "direct", "traj-opt", "hybrid"):
                    style_pool = [style] + [s for s in ("snappy", "heavy", "aggressive") if s != style]
                    if vf_edits:
                        try:
                            import action_director as AD_VF  # noqa: PLC0415

                            _d_intent = AD_VF.parse_intent({"prompt": director_prompt, "style": style, "name": name})
                            if _d_intent.get("category") != "locomotion":
                                _d_spec0 = AD_VF.build_pose_spec(_d_intent)
                                _, _d_app = _apply_verdict_feedback_route("direct", _d_spec0, vf_edits)
                                if _d_app:
                                    verdict_fb_rep = {"route": "direct", "faults": vf_data.get("faults") or [], "applied": _d_app}
                                    tools_executed.append("verdict_feedback")
                        except Exception:
                            pass

                    def _eval_direct_cand(k):
                        c_path = target_out if cand_n == 1 else f"{target_out}.cand{k}.json"
                        st_k = style_pool[k % len(style_pool)]
                        built_ok = False
                        if vf_edits:
                            try:
                                import action_director as AD_RUN  # noqa: PLC0415

                                spec_in = {"prompt": director_prompt, "rig": "R6", "style": st_k, "name": name}
                                d_int = AD_RUN.parse_intent(spec_in)
                                pose_ov = None
                                if d_int.get("category") != "locomotion":
                                    pose_ov, _ = _apply_verdict_feedback_route("direct", AD_RUN.build_pose_spec(d_int), vf_edits)
                                d_out = AD_RUN.direct_move(spec_in, pose_spec_override=pose_ov, rig="R6", root=root)
                                if d_out.get("clip"):
                                    os.makedirs(os.path.dirname(c_path), exist_ok=True)
                                    with open(c_path, "w", encoding="utf-8", newline="\n") as _dfh:
                                        json.dump(d_out["clip"], _dfh, indent=1)
                                    built_ok = d_out.get("status") == "pass"
                            except Exception:
                                built_ok = False
                        if not built_ok:
                            d_res = _run_py(["kit/anim/action_director.py", director_prompt, "--out", c_path, "--style", st_k], root)
                            built_ok = (d_res["exit"] == 0) and os.path.isfile(c_path)
                        if built_ok and os.path.isfile(c_path):
                            if cand_n == 1:
                                return {"idx": k, "style": st_k, "score": 100.0, "gate": "PASS", "metrics_ok": True, "vr_ok": True, "path": c_path}
                            _, cv_data, _ = _run_vision_score(c_path, f"{name}_cand{k}", root, category=eval_cat)
                            _cleanup_temp_vision(f"{name}_cand{k}", root)
                            cm_res = _run_py(["kit/anim/metrics.py", c_path], root)
                            vr_res = _run_py(["kit/anim/validate_r6.py", c_path, "--category", eval_cat], root)
                            j_all = _judge_clip_all(c_path, root)
                            sc = float((cv_data or {}).get("overall") or 0.0)
                            gt = str((cv_data or {}).get("gate") or "WARN").upper()
                            return {
                                "idx": k, "style": st_k, "score": sc, "gate": gt,
                                "artifact_cost": float(j_all.get("artifact_cost") or 0.0),
                                "metrics_ok": cm_res["exit"] == 0, "vr_ok": vr_res["exit"] == 0, "path": c_path,
                            }
                        return None

                    raw_dir = _run_candidates_pool(
                        range(cand_n),
                        _eval_direct_cand,
                        parallel=parallel_candidates,
                        max_workers=max_workers,
                    )
                    cand_records = [r for r in raw_dir if r is not None]
                    cand_paths = [r["path"] for r in cand_records]
                    if not cand_records and eng == "direct":
                        entry["status"] = "failed"
                        entry["ran"].append({"command": "direct", "exit": 1})
                        next_action = f'lune run kit anim direct "{act_prompt}" --out build/animations/{name}.clip.json'
                        records.append(entry)
                        break
                    if cand_records:
                        import score_license as SL_DIR  # noqa: PLC0415

                        winner = max(cand_records, key=lambda r: SL_DIR.candidate_rank_key(r, root=root))
                        if winner["path"] != target_out:
                            shutil.move(winner["path"], target_out)
                        for p in cand_paths:
                            _remove_metrics_sidecar(p)
                            if p != target_out and os.path.isfile(p):
                                os.remove(p)
                        if len(cand_records) > 1:
                            tournament_info = {
                                "engine": "direct",
                                "parallel": bool(parallel_candidates and cand_n > 1),
                                "count": len(cand_records),
                                "winner_idx": winner["idx"],
                                "winner_style": winner["style"],
                                "winner_score": winner["score"],
                                "scores": [{"idx": r["idx"], "style": r["style"], "score": r["score"], "gate": r["gate"]} for r in cand_records],
                            }
                        eng_used = "direct"
                        entry["ran"].append({"command": "direct", "exit": 0, **({"tournament": tournament_info} if tournament_info else {})})
                        tools_executed.append("direct")
                        built_clip = target_out

            # Trajectory optimization refinement: required for traj-opt, optional/seed-upgrade for hybrid,
            # and automatic hybrid rescue when HY-Motion on auto fails quality/validation gates.
            should_traj_opt = eng in ("traj-opt", "hybrid")
            if eng == "auto" and eng_used == "hymotion" and built_clip:
                _, hy_v, _ = _run_vision_score(built_clip, f"{name}_hy_chk", root, category=eval_cat)
                _cleanup_temp_vision(f"{name}_hy_chk", root)
                hy_vr = _run_py(["kit/anim/validate_r6.py", built_clip, "--category", eval_cat], root)
                if (hy_v or {}).get("gate") == "FAIL" or hy_vr["exit"] != 0:
                    should_traj_opt = True

            if should_traj_opt:
                try:
                    import anim_vision as AV  # noqa: PLC0415
                    import clip as C  # noqa: PLC0415
                    import r6_traj_opt as RTO  # noqa: PLC0415
                    import validate_r6 as VR  # noqa: PLC0415

                    rig_r6 = C.load_rig("R6", root=root)
                    seed_c = C.load_clip(built_clip) if (built_clip and os.path.isfile(built_clip)) else None
                    cache_dir = os.path.join(root, "build", "prototypes", "smpl_cache")
                    cache_map = {
                        "acrobatic": os.path.join(cache_dir, "dodge_roll.npz"),
                        "idle_emote": os.path.join(cache_dir, "idle_emote.npz"),
                        "locomotion": os.path.join(cache_dir, "locomotion.npz"),
                    }
                    smpl_seed = None
                    if eng == "traj-opt":
                        if from_video and str(from_video).lower().endswith(".npz") and os.path.isfile(from_video):
                            smpl_seed = from_video
                        elif not clip_path and not reuse_clip:
                            if eval_cat == "acrobatic" and any(w in f"{name} {act_prompt}".lower() for w in ("dodge", "roll", "tumble")) and os.path.isfile(cache_map["acrobatic"]):
                                smpl_seed = cache_map["acrobatic"]
                            elif eval_cat == "idle_emote" and os.path.isfile(cache_map["idle_emote"]):
                                smpl_seed = cache_map["idle_emote"]
                            elif eval_cat == "locomotion" and seed_c is None and os.path.isfile(cache_map["locomotion"]):
                                smpl_seed = cache_map["locomotion"]
                    if smpl_seed:
                        opt_c = RTO.optimize_from_smpl(smpl_seed, category=eval_cat, name=name, root=root)
                        if "r6_traj_opt" not in tools_executed:
                            tools_executed.append("r6_traj_opt")
                    elif seed_c is not None:
                        # Preserve human dynamics on HY-Motion/SMPL seeds (50 Adam + 40 L-BFGS matches DodgeRoll hybrid)
                        is_hy_seed = eng_used == "hymotion" or str((seed_c.get("source") or {}).get("engine") or "").startswith("hy-motion")
                        if is_hy_seed:
                            opt_c = RTO.optimize_clip(seed_c, category=eval_cat, name=name, stage1_steps=50, stage2_steps=40, root=root)
                            import motion_critic as MC_HY  # noqa: PLC0415

                            if float(MC_HY.score(opt_c, rig=rig_r6)) < 0.50:
                                opt_lite = RTO.optimize_clip(seed_c, category=eval_cat, name=name, stage1_steps=25, stage2_steps=20, root=root)
                                if float(MC_HY.score(opt_lite, rig=rig_r6)) > float(MC_HY.score(opt_c, rig=rig_r6)):
                                    opt_c = opt_lite
                        else:
                            opt_c = RTO.optimize_clip(seed_c, category=eval_cat, name=name, root=root)
                        if "r6_traj_opt" not in tools_executed:
                            tools_executed.append("r6_traj_opt")
                    else:
                        opt_c = None

                    if opt_c is not None:
                        av_opt = AV.score_clip(opt_c, rig=rig_r6, category=eval_cat, root=root)
                        vr_opt = VR.validate_clip(opt_c, rig=rig_r6, category=eval_cat, root=root)
                        use_opt = True
                        av_seed = None
                        if seed_c is not None and eng in ("hybrid", "auto"):
                            import motion_critic as MC_CMP  # noqa: PLC0415
                            import structural_contracts as SC  # noqa: PLC0415

                            av_seed = AV.score_clip(seed_c, rig=rig_r6, category=eval_cat, root=root)
                            vr_seed = VR.validate_clip(seed_c, rig=rig_r6, category=eval_cat, root=root)
                            mc_opt = float(MC_CMP.score(opt_c, rig=rig_r6))
                            mc_seed = float(MC_CMP.score(seed_c, rig=rig_r6))
                            opt_tmp = target_out + ".opt_cmp.json"
                            seed_tmp = target_out + ".seed_cmp.json"
                            with open(opt_tmp, "w", encoding="utf-8") as _fh:
                                json.dump(opt_c, _fh)
                            with open(seed_tmp, "w", encoding="utf-8") as _fh:
                                json.dump(seed_c, _fh)
                            d_chk = dossier_name if (os.path.isfile(os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")) and "dossier" not in skipped_set) else None
                            sc_opt = SC.evaluate_contracts(opt_tmp, brief=brief, dossier=d_chk, category=eval_cat, root=root)
                            sc_seed = SC.evaluate_contracts(seed_tmp, brief=brief, dossier=d_chk, category=eval_cat, root=root)
                            for _tp in (opt_tmp, seed_tmp):
                                if os.path.isfile(_tp):
                                    os.remove(_tp)
                            opt_key = (
                                1 if vr_opt.get("pass") else 0,
                                0 if _vision_blocked(av_opt, eval_cat) else 1,
                                1 if mc_opt >= 0.50 else 0,
                                1 if sc_opt.get("pass") else 0,
                                -float((sc_opt.get("checks") or {}).get("jitter_cost") or 0.0),
                                float(av_opt.get("overall") or 0.0),
                            )
                            seed_key = (
                                1 if vr_seed.get("pass") else 0,
                                0 if _vision_blocked(av_seed, eval_cat) else 1,
                                1 if mc_seed >= 0.50 else 0,
                                1 if sc_seed.get("pass") else 0,
                                -float((sc_seed.get("checks") or {}).get("jitter_cost") or 0.0),
                                float(av_seed.get("overall") or 0.0),
                            )
                            use_opt = opt_key >= seed_key
                        chosen_c = opt_c if use_opt else seed_c
                        seed_src = dict(seed_c.get("source") or {}) if seed_c is not None else {}
                        seed_eng = str(seed_src.get("engine") or eng_used or "direct")
                        if not use_opt and seed_eng == "direct":
                            final_eng = "direct"
                            final_app = str(seed_src.get("approach") or "approach_b")
                            tools_executed = [t for t in tools_executed if t not in ("hymotion", "hybrid", "traj-opt")]
                        elif not use_opt:
                            final_eng = seed_eng
                            final_app = str(seed_src.get("approach") or "hybrid")
                        else:
                            final_eng = "traj-opt" if eng == "traj-opt" else ("hybrid" if (eng == "hybrid" or eng_used == "hymotion") else eng_used)
                            final_app = "approach_c" if eng == "traj-opt" else "hybrid"
                        chosen_c["source"] = {**(chosen_c.get("source") or {}), "engine": final_eng, "approach": final_app, "category": eval_cat}
                        os.makedirs(os.path.dirname(target_out), exist_ok=True)
                        with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
                            json.dump(chosen_c, fh, indent=1)
                            fh.write("\n")
                        built_clip = target_out
                        eng_used = final_eng
                        if final_eng not in tools_executed:
                            tools_executed.append(final_eng)
                        kept_score = float((av_opt if use_opt else av_seed).get("overall") or 0.0) if (av_seed is not None) else float(av_opt.get("overall") or 0.0)
                        if tournament_info is not None or final_eng != "direct":
                            tournament_info = {
                                **(tournament_info or {}),
                                "engine": final_eng,
                                "count": (tournament_info or {}).get("count", cand_n),
                                "winner_idx": (tournament_info or {}).get("winner_idx", 0),
                                "winner_score": kept_score,
                            }
                        entry["ran"].append({"command": final_eng, "exit": 0, "kept_opt": use_opt, "score": kept_score})
                    elif eng == "traj-opt":
                        entry["status"] = "failed"
                        entry["ran"].append({"command": "traj-opt", "exit": 1, "tail": "No seed or SMPL motion available for traj-opt"})
                        records.append(entry)
                        break
                except Exception as exc:
                    if eng == "traj-opt":
                        entry["status"] = "failed"
                        entry["ran"].append({"command": "traj-opt", "exit": 1, "tail": str(exc)[:180]})
                        records.append(entry)
                        break

            # Fallback guard on 'auto'/'hybrid': if HY-Motion / neural / traj-opt rescue still fails quality/validation gates,
            # synthesize a direct Approach B candidate and keep whichever scores cleaner and passes gates.
            # Never overwrite golden procedural engines (proc_blade, proc_kick, proc_react, proc_air, proc_strike, sync_pair).
            if (
                eng in ("auto", "hybrid")
                and built_clip
                and eng_used in ("hymotion", "hybrid", "traj-opt", "motionbricks")
                and "direct" in active
                and not clip_path
                and not reuse_clip
                and not from_blend
                and not from_video
            ):
                try:
                    import anim_vision as AV  # noqa: PLC0415
                    import clip as C  # noqa: PLC0415
                    import validate_r6 as VR  # noqa: PLC0415

                    cur_c = C.load_clip(built_clip)
                    rig_chk = C.load_rig(cur_c.get("rig", "R6"), root=root)
                    cur_av = AV.score_clip(cur_c, rig=rig_chk, category=eval_cat, root=root)
                    cur_vr = VR.validate_clip(cur_c, rig=rig_chk, category=eval_cat, root=root)
                    if _vision_blocked(cur_av, eval_cat) or not cur_vr.get("pass"):
                        import score_license as SL  # noqa: PLC0415

                        fb_path = built_clip + ".direct_fb.json"
                        fb_res = _run_py(["kit/anim/action_director.py", director_prompt, "--out", fb_path, "--style", style], root)
                        if fb_res["exit"] == 0 and os.path.isfile(fb_path):
                            fb_c = C.load_clip(fb_path)
                            fb_av = AV.score_clip(fb_c, rig=rig_chk, category=eval_cat, root=root)
                            fb_vr = VR.validate_clip(fb_c, rig=rig_chk, category=eval_cat, root=root)
                            cur_j = _judge_clip_all(built_clip, root)
                            fb_j = _judge_clip_all(fb_path, root)
                            cur_gate = "FAIL" if _vision_blocked(cur_av, eval_cat) else str(cur_av.get("gate") or "WARN").upper()
                            fb_gate = "FAIL" if _vision_blocked(fb_av, eval_cat) else str(fb_av.get("gate") or "WARN").upper()
                            cur_key = SL.candidate_rank_key({
                                "gate": cur_gate,
                                "vr_ok": bool(cur_vr.get("pass")),
                                "artifact_cost": float(cur_j.get("artifact_cost") or 0.0),
                                "score": float(cur_av.get("overall") or 0.0),
                            }, root=root)
                            fb_key = SL.candidate_rank_key({
                                "gate": fb_gate,
                                "vr_ok": bool(fb_vr.get("pass")),
                                "artifact_cost": float(fb_j.get("artifact_cost") or 0.0),
                                "score": float(fb_av.get("overall") or 0.0),
                            }, root=root)
                            if fb_key > cur_key:
                                fb_c["source"] = {**(fb_c.get("source") or {}), "engine": "direct", "approach": "approach_b", "category": eval_cat}
                                with open(built_clip, "w", encoding="utf-8", newline="\n") as fh:
                                    json.dump(fb_c, fh, indent=1)
                                    fh.write("\n")
                                os.remove(fb_path)
                                eng_used = "direct"
                                tools_executed = [t for t in tools_executed if t not in ("hymotion", "hybrid", "traj-opt")]
                                if "direct" not in tools_executed:
                                    tools_executed.append("direct")
                                if tournament_info is not None:
                                    tournament_info = {**tournament_info, "engine": "direct", "winner_score": float(fb_av.get("overall") or 0.0)}
                                entry["ran"].append({"command": "direct_fallback", "exit": 0, "score": fb_av.get("overall"), "gate": fb_av.get("gate")})
                            else:
                                os.remove(fb_path)
                        elif os.path.isfile(fb_path):
                            os.remove(fb_path)
                except Exception:
                    pass

            if not built_clip and "candidates" in active:
                res = _run_py(["kit/anim/proc_candidates.py", name, "--dossier", dossier_name, "--n", str(max(cand_n, 6))], root)
                entry["ran"].append({"command": "candidates", **res})
                tools_executed.append("candidates")
                if res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f"lune run kit anim candidates {name} --dossier {dossier_name}"
                    records.append(entry)
                    break
                built_clip = _find_clip(name, clip_path, root)

            # Compare & apply stylize craft pass for generated/mocap clips (skip upright stylizer on 360-deg tumble clips, native r6_loco_synth, or golden weapon engines)
            is_tumble_clip = _is_tumble_clip(built_clip)
            is_native_loco = False
            is_golden_weapon = False
            if built_clip and os.path.isfile(built_clip):
                try:
                    with open(built_clip, encoding="utf-8") as fh:
                        _src_k = (json.load(fh).get("source") or {}).get("kind")
                        is_native_loco = _src_k == "r6_loco_synth"
                        is_golden_weapon = _src_k in ("proc_blade", "proc_strike", "sync_pair")
                except (OSError, ValueError):
                    pass
            if (
                built_clip
                and "stylize" in active
                and not from_blend
                and not clip_path
                and not is_tumble_clip
                and not is_native_loco
                and not is_golden_weapon
                and eval_cat in ("combat", "locomotion")
                and eng_used not in ("traj-opt", "proc_blade", "proc_strike", "sync_pair")
            ):
                styled_tmp = built_clip + ".styled.tmp.json"
                st_cmd = ["kit/anim/stylize_r6.py", built_clip, "--out", styled_tmp, "--rig", "R6"]
                if eval_cat == "locomotion":
                    st_cmd += ["--preset", "locomotion", "--tighten-splay"]
                else:
                    st_cmd += ["--preset", "action"]
                st_res = _run_py(st_cmd, root)
                tools_executed.append("stylize")
                kept_styled = False
                if st_res["exit"] == 0 and os.path.isfile(styled_tmp):
                    _, v_base, _ = _run_vision_score(built_clip, f"{name}_prestyle", root, category=eval_cat)
                    _, v_sty, _ = _run_vision_score(styled_tmp, f"{name}_poststyle", root, category=eval_cat)
                    _cleanup_temp_vision(f"{name}_prestyle", root)
                    _cleanup_temp_vision(f"{name}_poststyle", root)
                    b_score = float((v_base or {}).get("overall") or 0.0)
                    s_score = float((v_sty or {}).get("overall") or 0.0)
                    b_flags = set((v_base or {}).get("flags") or [])
                    s_flags = set((v_sty or {}).get("flags") or [])
                    bad_prefixes = (
                        "LEG_SELF_CLIP", "TORSO_LIMB_CLIP", "GROUND_PEN",
                        "FOOT_SLIDE", "SOCKET_DETACH", "ARM_SPLAY", "WINDUP_VELOCITY_SPIKE",
                    )
                    introduced_bad = any(f.startswith(bad_prefixes) for f in (s_flags - b_flags))
                    old_m_ok = _run_py(["kit/anim/metrics.py", built_clip], root)["exit"] == 0
                    new_m_ok = _run_py(["kit/anim/metrics.py", styled_tmp], root)["exit"] == 0
                    vr_base_ok = _run_py(["kit/anim/validate_r6.py", built_clip, "--category", eval_cat], root)["exit"] == 0
                    vr_new_ok = _run_py(["kit/anim/validate_r6.py", styled_tmp, "--category", eval_cat], root)["exit"] == 0
                    ih_base_ok = _run_py(["kit/anim/in_hand.py", built_clip], root)["exit"] == 0
                    ih_new_ok = _run_py(["kit/anim/in_hand.py", styled_tmp], root)["exit"] == 0
                    sc_base_ok = _run_py(["kit/anim/structural_contracts.py", built_clip, "--category", eval_cat], root)["exit"] == 0
                    sc_new_ok = _run_py(["kit/anim/structural_contracts.py", styled_tmp, "--category", eval_cat], root)["exit"] == 0
                    mc_base = _judge_clip_all(built_clip, root).get("critic_score")
                    mc_new = _judge_clip_all(styled_tmp, root).get("critic_score")
                    mc_ok = not (mc_base is not None and float(mc_base) >= 0.50 and (mc_new is None or float(mc_new) < 0.50))
                    if (
                        s_score > b_score
                        and not introduced_bad
                        and (v_sty or {}).get("gate") != "FAIL"
                        and (new_m_ok or not old_m_ok)
                        and (vr_new_ok or not vr_base_ok)
                        and (ih_new_ok or not ih_base_ok)
                        and (sc_new_ok or not sc_base_ok)
                        and mc_ok
                    ):
                        shutil.move(styled_tmp, built_clip)
                        kept_styled = True
                    elif os.path.isfile(styled_tmp):
                        os.remove(styled_tmp)
                    _remove_metrics_sidecar(styled_tmp)
                entry["ran"].append({"command": "stylize", "exit": st_res["exit"], "kept": kept_styled})

            # Upgrade 7b: Contract-gated `--feel` craft pass (kept ONLY when structural_contracts, metrics, and in_hand stay green)
            if apply_feel and built_clip and os.path.isfile(built_clip):
                try:
                    import clip as C_MOD  # noqa: PLC0415
                    import feel as FEEL_MOD  # noqa: PLC0415
                    import structural_contracts as SC_MOD  # noqa: PLC0415

                    src_c = C_MOD.load_clip(built_clip)
                    rig_f = C_MOD.load_rig(src_c.get("rig", "R6"), root=root)
                    feel_tmp = built_clip + ".feel.tmp.json"
                    feel_spec = {
                        "name": name,
                        "hits": "auto",
                        "anticipation": 1.25,
                        "snap": 0.65,
                        "hitstop": 2,
                        "overshoot": 0.14,
                        "settle": 3,
                        "recovery": 1.12,
                        "lag": {"Head": 1},
                    }
                    f_clip, f_meta = FEEL_MOD.apply(src_c, feel_spec, rig_f)
                    f_clip["source"] = {**(src_c.get("source") or {}), "feel_applied": True, "feel_meta": f_meta}
                    with open(feel_tmp, "w", encoding="utf-8", newline="\n") as fh:
                        json.dump(f_clip, fh, indent=1)
                        fh.write("\n")

                    old_m_ok = _run_py(["kit/anim/metrics.py", built_clip], root)["exit"] == 0
                    new_m_ok = _run_py(["kit/anim/metrics.py", feel_tmp], root)["exit"] == 0
                    old_vr_ok = _run_py(["kit/anim/validate_r6.py", built_clip, "--category", eval_cat], root)["exit"] == 0
                    new_vr_ok = _run_py(["kit/anim/validate_r6.py", feel_tmp, "--category", eval_cat], root)["exit"] == 0
                    has_sw = isinstance(f_clip.get("sword"), dict)
                    ih_ok = (not has_sw) or (_run_py(["kit/anim/in_hand.py", feel_tmp], root)["exit"] == 0)
                    d_chk = dossier_name if (isinstance(dossier_obj, dict) and "dossier" not in skipped_set) else None
                    sc_base = SC_MOD.evaluate_contracts(built_clip, brief=brief, dossier=d_chk, category=eval_cat, root=root, allow_dossier_duration_warn=(SC_MOD.expected_hit_count(brief) >= 2))
                    sc_feel = SC_MOD.evaluate_contracts(feel_tmp, brief=brief, dossier=d_chk, category=eval_cat, root=root, allow_dossier_duration_warn=(SC_MOD.expected_hit_count(brief) >= 2))
                    sc_ok = bool(sc_feel.get("pass")) or (not bool(sc_base.get("pass")) and len(sc_feel.get("failures") or []) <= len(sc_base.get("failures") or []))
                    kept_feel = bool((new_m_ok or not old_m_ok) and (new_vr_ok or not old_vr_ok) and ih_ok and sc_ok)
                    if kept_feel:
                        shutil.move(feel_tmp, built_clip)
                    elif os.path.isfile(feel_tmp):
                        os.remove(feel_tmp)
                    _remove_metrics_sidecar(feel_tmp)
                    feel_info = {"kept": kept_feel, "metrics_ok": new_m_ok, "validate_r6_ok": new_vr_ok, "in_hand_ok": ih_ok, "contracts_ok": sc_ok, "meta": f_meta}
                    entry["ran"].append({"command": "feel", "exit": 0, **feel_info})
                    tools_executed.append("feel")
                except Exception as exc:
                    feel_info = {"kept": False, "error": str(exc)[:180]}
                    warnings.append(f"feel pass skipped: {exc}")

            # Section 4 Production Tools post-authoring passes: --sfx-times (for non-gesture clips) and --anime
            if built_clip and os.path.isfile(built_clip):
                if parsed_sfx_times and prod_tools_rep.get("sfx_mode") != "gesture_beats":
                    try:
                        import clip as C_PT  # noqa: PLC0415
                        import production_tools as PT_CLIP  # noqa: PLC0415

                        c_sfx = PT_CLIP.align_clip_events_to_sfx(C_PT.load_clip(built_clip), parsed_sfx_times)
                        with open(built_clip, "w", encoding="utf-8", newline="\n") as _fh:
                            json.dump(c_sfx, _fh, indent=1)
                            _fh.write("\n")
                        prod_tools_rep["sfx_times"] = parsed_sfx_times
                        prod_tools_rep["sfx_mode"] = "clip_events"
                        entry["ran"].append({"command": "sfx_align", "exit": 0, "sfx_times": parsed_sfx_times})
                        tools_executed.append("production_tools.sfx_align")
                    except Exception as exc:
                        warnings.append(f"sfx_align skipped: {exc}")

                if anime_timing:
                    try:
                        import clip as C_AN  # noqa: PLC0415
                        import production_tools as PT_AN  # noqa: PLC0415

                        c_an = PT_AN.apply_anime_timing(
                            C_AN.load_clip(built_clip),
                            on_twos=True,
                            hitstop_frames=int(hitstop_frames),
                            smear_frames=1,
                        )
                        with open(built_clip, "w", encoding="utf-8", newline="\n") as _fh:
                            json.dump(c_an, _fh, indent=1)
                            _fh.write("\n")
                        prod_tools_rep["anime_timing"] = (c_an.get("source") or {}).get("anime_timing")
                        entry["ran"].append({"command": "anime_timing", "exit": 0, "hitstop_frames": int(hitstop_frames)})
                        tools_executed.append("production_tools.anime_timing")
                    except Exception as exc:
                        warnings.append(f"anime_timing skipped: {exc}")

                # Section 4 Universal Cleaner (`pose_author.clean_clip`): explicit `--clean` OR automatic
                # recovery pass when a grounded clip fails balance or floor/contact validation gates.
                if not clip_path and not is_tumble_clip and (clean_clip or (auto_clean_recovery and eval_cat != "acrobatic")):
                    try:
                        import clip as C_CL  # noqa: PLC0415
                        import motion_core as MC_CL  # noqa: PLC0415
                        import pose_author as PA_CL  # noqa: PLC0415
                        import validate_r6 as VR_CL  # noqa: PLC0415

                        c_pre = C_CL.load_clip(built_clip)
                        rig_cl = C_CL.load_rig(c_pre.get("rig", "R6"), root=root)
                        bal_pre = MC_CL.clip_balance_report(c_pre, rig_cl)
                        vr_pre = VR_CL.validate_clip(c_pre, rig_cl, root=root, category=eval_cat)
                        pre_probs = [str(p) for p in (vr_pre.get("problems") or [])]
                        contact_or_bal_fail = (not bool(bal_pre.get("balanced"))) or any(
                            any(k in p.lower() for k in ("floor", "ground", "pen", "sole", "contact", "balance", "skate", "slide"))
                            for p in pre_probs
                        )
                        if clean_clip or contact_or_bal_fail:
                            mode_lbl = "explicit" if clean_clip else "auto_recovery"
                            pre_src = c_pre.get("source") if isinstance(c_pre.get("source"), dict) else {}
                            has_wc = bool(pre_src.get("world_contacts") or c_pre.get("preview_bar") or pre_src.get("bar_stage"))
                            use_opt_cl = bool(clean_clip) and (not has_wc)
                            c_cleaned, cl_info = PA_CL.clean_clip(
                                c_pre,
                                category=eval_cat,
                                use_traj_opt=use_opt_cl,
                                root=root,
                            )
                            if cl_info.get("optimizer_used") and "r6_traj_opt" not in tools_executed:
                                tools_executed.append("r6_traj_opt")
                            improved_or_kept = (
                                (clean_clip and cl_info["after_problems"] <= cl_info["before_problems"])
                                or (cl_info["after_problems"] < cl_info["before_problems"])
                                or (
                                    bool((cl_info.get("after_balance") or {}).get("balanced"))
                                    and not bool((cl_info.get("before_balance") or {}).get("balanced"))
                                )
                            )
                            if improved_or_kept:
                                with open(built_clip, "w", encoding="utf-8", newline="\n") as _fh:
                                    json.dump(c_cleaned, _fh, indent=1)
                                    _fh.write("\n")
                            clean_passed = bool(cl_info.get("pass", True))
                            clean_unrecovered = (not clean_passed) and (
                                (not improved_or_kept) or int(cl_info.get("after_problems") or 0) > 0
                            )
                            if not clean_passed:
                                warnings.append(
                                    f"pose_author.clean_clip returned pass=False (after_problems={cl_info.get('after_problems')}, kept={improved_or_kept})"
                                )
                            if clean_unrecovered and clean_clip:
                                clean_clip_unrecovered = True
                            clean_clip_rep = {
                                "mode": mode_lbl,
                                "kept": bool(improved_or_kept),
                                "unrecovered": bool(clean_unrecovered),
                                **cl_info,
                            }
                            entry["ran"].append({
                                "command": "pose_author_clean",
                                "exit": 0 if clean_passed else 1,
                                **clean_clip_rep,
                            })
                            tools_executed.append("pose_author.clean_clip")
                    except Exception as exc:
                        warnings.append(f"pose_author.clean_clip skipped: {exc}")

            # Stamp canonical route/intent/footwork on newly authored clips so verdict_actions repeat-blocking
            # matches make_orchestrator's settings_sig across every engine (direct, proc_kick, proc_strike, etc.).
            if built_clip and os.path.isfile(built_clip) and not (clip_path or reuse_clip):
                try:
                    with open(built_clip, encoding="utf-8") as _sfh:
                        _auth_clip = json.load(_sfh)
                    if isinstance(_auth_clip, dict):
                        _src = dict(_auth_clip.get("source") or {}) if isinstance(_auth_clip.get("source"), dict) else {}
                        if not _src.get("engine"):
                            _src["engine"] = eng_used
                        if eff_intent is not None and not _src.get("intent"):
                            _src["intent"] = eff_intent
                        if eff_footwork is not None and not _src.get("footwork"):
                            _src["footwork"] = eff_footwork
                        if parsed_weapon_profile and "weapon_profile_3d" not in _src:
                            _src["weapon_profile_3d"] = parsed_weapon_profile
                        _auth_clip["source"] = _src
                        with open(built_clip, "w", encoding="utf-8", newline="\n") as _sfh:
                            json.dump(_auth_clip, _sfh, indent=1)
                            _sfh.write("\n")
                except (OSError, ValueError):
                    pass

            final_clip = built_clip

        elif st == "gates" and "<build>" in active:
            built_clip = final_clip or _find_clip(name, clip_path, root)
            if not built_clip:
                entry["status"] = "failed"
                entry["ran"].append({"command": "gates", "exit": 1, "detail": f"no built clip for {name}"})
                next_action = f"lune run kit anim {name}"
                records.append(entry)
                break
            final_clip = built_clip

            # Mandatory vision score + beat-targeted closed-loop repair before finalizing gates
            v_rc, v_data, v_sheet = _run_vision_score(built_clip, name, root, category=eval_cat) if "vision" in active else (0, None, None)
            is_tumble_clip = _is_tumble_clip(built_clip)
            if "vision" in active and not clip_path and not is_tumble_clip and eng_used != "proc_blade" and int(polish_rounds) > 0 and v_data:
                for r_idx in range(1, int(polish_rounds) + 1):
                    v_flags = [str(f) for f in (v_data.get("flags") or [])]
                    has_splay_fault = any(f.startswith("ARM_SPLAY") for f in v_flags)
                    has_socket_fault = any(f.startswith("SOCKET_DETACH") for f in v_flags)
                    has_motion_fault = any(f.startswith(("FOOT_SLIDE", "GROUND_PEN", "POP_FAULT", "F0_VELOCITY_SPIKE")) for f in v_flags)
                    needs_fix = (
                        v_data.get("gate") == "FAIL"
                        or has_splay_fault
                        or (has_socket_fault and float(((v_data.get("hygiene") or {}).get("max_detach_studs") or 0.0)) > 0.75)
                        or has_motion_fault
                        or (eval_cat == "combat" and float((v_data.get("pose_craft") or {}).get("score") or 100.0) < 60.0)
                    )
                    if not needs_fix:
                        break
                    rounds_run += 1
                    rep_tmp = built_clip + f".r{r_idx}.tmp.json"
                    if has_splay_fault:
                        pol_preset = "locomotion" if eval_cat == "locomotion" else "snappy"
                        rep_res = _run_py(
                            ["kit/anim/stylize_r6.py", built_clip, "--out", rep_tmp, "--preset", pol_preset, "--tighten-splay", "--rig", "R6"],
                            root,
                        )
                        rep_kind = "splay_tighten"
                    elif has_socket_fault:
                        rep_res = _run_py(
                            [
                                "-c",
                                "import sys, json; sys.path.insert(0, 'kit/anim'); import clip as C, smpl_retarget as SR; "
                                f"c = C.load_clip({built_clip!r}); r = C.load_rig('R6', root={root!r}); "
                                "SR.clamp_r6_arm_sockets(c, r, 0.24); SR.clamp_r6_leg_sockets(c, r, 0.40); "
                                f"json.dump(c, open({rep_tmp!r}, 'w'), indent=1)",
                            ],
                            root,
                        )
                        rep_kind = "socket_clamp"
                    elif eval_cat == "combat":
                        rep_res = _run_py(["kit/anim/combat_polish.py", built_clip, "--out", rep_tmp, "--weight", "medium"], root)
                        rep_kind = "combat_polish"
                        if "combat_polish" not in tools_executed:
                            tools_executed.append("combat_polish")
                    else:
                        rep_res = _run_py(
                            [
                                "-c",
                                "import sys, json; sys.path.insert(0, 'kit/anim'); import clip as C, r6_traj_opt as RTO; "
                                f"c = C.load_clip({built_clip!r}); "
                                f"opt = RTO.optimize_clip(c, category={eval_cat!r}, name={name!r}, max_iters=40, root={root!r}); "
                                f"json.dump(opt, open({rep_tmp!r}, 'w'), indent=1)",
                            ],
                            root,
                        )
                        rep_kind = "traj_opt"
                        if "r6_traj_opt" not in tools_executed:
                            tools_executed.append("r6_traj_opt")
                    if rep_res["exit"] == 0 and os.path.isfile(rep_tmp):
                        old_m_ok = _run_py(["kit/anim/metrics.py", built_clip], root)["exit"] == 0
                        new_m_ok = _run_py(["kit/anim/metrics.py", rep_tmp], root)["exit"] == 0
                        _, v_new, _ = _run_vision_score(rep_tmp, f"{name}_r{r_idx}", root, category=eval_cat)
                        _cleanup_temp_vision(f"{name}_r{r_idx}", root)
                        new_sc = float((v_new or {}).get("overall") or 0.0)
                        old_sc = float((v_data or {}).get("overall") or 0.0)
                        old_flags = set((v_data or {}).get("flags") or [])
                        new_flags = set((v_new or {}).get("flags") or [])
                        bad_rep = ("LEG_SELF_CLIP", "TORSO_LIMB_CLIP", "GROUND_PEN", "FOOT_SLIDE")
                        intro_bad = any(f.startswith(bad_rep) for f in (new_flags - old_flags))
                        if v_new and not intro_bad and (new_m_ok or not old_m_ok) and new_sc >= old_sc and (v_new.get("gate") != "FAIL" or v_data.get("gate") == "FAIL"):
                            shutil.move(rep_tmp, built_clip)
                            v_data = v_new
                        elif os.path.isfile(rep_tmp):
                            os.remove(rep_tmp)
                        _remove_metrics_sidecar(rep_tmp)
                    entry["ran"].append({
                        "command": f"polish_round_{r_idx}",
                        "repair": rep_kind,
                        "exit": rep_res["exit"],
                        "overall": v_data.get("overall"),
                        "gate": v_data.get("gate"),
                    })

            m_res = _run_py(["kit/anim/metrics.py", built_clip], root)
            entry["ran"].append({"command": "metrics", **m_res})
            tools_executed.append("metrics")
            vr_fail = False
            if "validate_r6" not in skipped_set:
                vr_res = _run_py(["kit/anim/validate_r6.py", built_clip, "--category", eval_cat], root)
                entry["ran"].append({"command": "validate_r6", **vr_res})
                tools_executed.append("validate_r6")
                vr_fail = vr_res["exit"] != 0
            pg_cat = (
                "combat"
                if (str(category or "").strip().lower() == "reaction" or eng_used == "proc_react")
                else ("idle" if eval_cat == "idle_emote" else eval_cat)
            )
            pg_proc = subprocess.run(
                [sys.executable, "kit/anim/proc_gates.py", "check", built_clip, "--category", pg_cat],
                cwd=root, capture_output=True, text=True,
            )
            tools_executed.append("proc_gates")
            pg_pass = pg_proc.returncode == 0
            pg_summary = ""
            if pg_proc.stdout.strip():
                try:
                    pg_data = json.loads(pg_proc.stdout)
                    pg_pass = bool(pg_data.get("pass", True))
                    bad_g = [k for k, v in pg_data.items() if isinstance(v, dict) and not v.get("pass", True)]
                    pg_summary = f"failed: {bad_g}" if bad_g else "pass"
                except ValueError:
                    pg_summary = pg_proc.stdout.strip()[:120]
            entry["ran"].append({
                "command": "proc_gates",
                "cmd": f"kit/anim/proc_gates.py check {built_clip} --category {pg_cat}",
                "exit": 0 if pg_pass else 1,
                "tail": pg_summary,
            })

            vision_fail = False
            if "vision" in active:
                v_rc, v_data, v_sheet = _run_vision_score(built_clip, name, root, category=eval_cat)
                vision_rep = v_data
                tools_executed.append("vision")
                v_flags = [str(f) for f in ((v_data or {}).get("flags") or [])]
                v_gate = str((v_data or {}).get("gate") or "UNKNOWN").upper()
                v_overall = (v_data or {}).get("overall")
                vision_fail = _vision_blocked(v_data, eval_cat)
                entry["ran"].append({
                    "command": "vision",
                    "exit": 1 if vision_fail else 0,
                    "overall": v_overall,
                    "gate": v_gate,
                    "flags": v_flags,
                    "sheet": os.path.relpath(v_sheet, root).replace("\\", "/") if v_sheet else None,
                })

            # Force all owner taste/human critics (`owner_judge`, `motion_critic`, `owner_faults`)
            judge_all = _judge_clip_all(built_clip, root)
            if judge_all.get("owner_score") is not None:
                tools_executed.extend(["owner_judge", "motion_critic", "owner_faults"])
                entry["ran"].append({
                    "command": "owner_judge",
                    "exit": 0,
                    "score": judge_all["owner_score"],
                    "artifact_cost": judge_all["artifact_cost"],
                    "artifacts": judge_all["artifacts"],
                    "top_gaps": judge_all["top_gaps"],
                })
                entry["ran"].append({
                    "command": "motion_critic",
                    "exit": 0,
                    "p_human": judge_all["critic_score"],
                })
                entry["ran"].append({
                    "command": "owner_faults",
                    "exit": 0,
                    "faults": judge_all["faults"],
                })
            d_json = os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")
            dm_crash = False
            if os.path.isfile(d_json) and "dossier" not in skipped_set:
                dm_cmd = ["kit/anim/proc_dossier.py", "measure", dossier_name, built_clip]
                dm_proc = subprocess.run([sys.executable] + dm_cmd, cwd=root, capture_output=True, text=True)
                dm_lines = ((dm_proc.stdout or "") + "\n" + (dm_proc.stderr or "")).strip().splitlines()
                dm_last = dm_lines[-1] if dm_lines else ""
                dm_res = {"cmd": " ".join(dm_cmd), "exit": dm_proc.returncode, "tail": dm_last[:240]}
                dm_pass = (dm_proc.returncode == 0)
                dm_summary = dm_last[:240]
                if dm_proc.returncode != 0:
                    try:
                        dm_tail = json.loads(dm_last.strip())
                        dm_crash = not (isinstance(dm_tail, dict) and dm_tail.get("schema") == 1)
                        if isinstance(dm_tail, dict) and dm_tail.get("summary"):
                            dm_summary = f"{dm_tail.get('summary')}: {dm_tail.get('next_action', '')}"[:240]
                    except ValueError:
                        dm_crash = True
                    dm_res["warning"] = f"dossier_measure failed: {dm_summary}"
                    warnings.append(dm_res["warning"])
                entry["ran"].append({"command": "dossier_measure", **dm_res})
                tools_executed.append("dossier_measure")

            has_sword = False
            try:
                with open(built_clip, encoding="utf-8") as fh:
                    has_sword = isinstance(json.load(fh).get("sword"), dict)
            except (OSError, ValueError):
                pass
            ih_fail = False
            if has_sword:
                ih_res = _run_py(["kit/anim/in_hand.py", built_clip], root)
                entry["ran"].append({"command": "in_hand", **ih_res})
                tools_executed.append("in_hand")
                ih_fail = ih_res["exit"] != 0

            # Idea 2: Hard structural contracts (missing sword, multi-hit peak mismatch, jitter, OBB detach, dossier)
            contracts_fail = False
            try:
                import structural_contracts as SC  # noqa: PLC0415

                contracts_rep = SC.evaluate_contracts(
                    built_clip,
                    brief=brief,
                    dossier=dossier_name if (os.path.isfile(d_json) and "dossier" not in skipped_set) else None,
                    category=eval_cat,
                    root=root,
                    allow_dossier_duration_warn=(SC.expected_hit_count(brief) >= 2),
                )
                hard_contract_prefixes = (
                    "MISSING_SWORD_TRACK",
                    "IN_HAND_FAIL",
                    "BLADE_BODY_CLIP",
                    "HIT_COUNT_MISMATCH",
                    "JITTER_ARTIFACT_COST",
                    "VISIBLE_OBB_DETACH",
                    "R6_VOCAB_",
                )
                hard_fails = [f for f in contracts_rep.get("failures", []) if f.startswith(hard_contract_prefixes)]
                if strict_contracts:
                    contracts_fail = not bool(contracts_rep.get("pass"))
                else:
                    contracts_fail = len(hard_fails) > 0
                entry["ran"].append({
                    "command": "structural_contracts",
                    "exit": 0 if not contracts_fail else 1,
                    "pass": contracts_rep.get("pass"),
                    "failures": contracts_rep.get("failures") or [],
                    "r6_vocab_pass": ((contracts_rep.get("checks") or {}).get("r6_vocab") or {}).get("pass"),
                    "summary": contracts_rep.get("summary"),
                })
                tools_executed.append("structural_contracts")
                if "r6_vocab" in (contracts_rep.get("checks") or {}):
                    tools_executed.append("r6_vocab")
            except Exception as exc:
                warnings.append(f"structural_contracts skipped: {exc}")

            # Upgrade 5: Moveset & Combo-Chain Continuity Gate (`--moveset`)
            moveset_fail = False
            if moveset_spec:
                try:
                    import moveset as MS_MOD  # noqa: PLC0415

                    ms_chains = None
                    ms_guard = None
                    ms_name = set_name or f"{name}Set"
                    ms_max_seam = 15.0
                    ms_clips = None
                    ms_abs = moveset_spec if os.path.isabs(moveset_spec) else os.path.join(root, moveset_spec)
                    if os.path.isfile(ms_abs) and ms_abs.lower().endswith(".json"):
                        with open(ms_abs, encoding="utf-8") as fh:
                            ms_cfg = json.load(fh)
                        ms_name = str(ms_cfg.get("name") or ms_name)
                        ms_clips = ms_cfg.get("clips") or {}
                        ms_chains = ms_cfg.get("chains")
                        ms_guard = ms_cfg.get("guard_clip")
                        ms_max_seam = float(ms_cfg.get("max_seam_deg", 15.0))
                        if name not in ms_clips and built_clip:
                            ms_clips[name] = built_clip
                    else:
                        parts = [p.strip() for p in str(moveset_spec).split(",") if p.strip()]
                        if built_clip and built_clip not in parts:
                            parts.append(built_clip)
                        ms_clips = parts

                    ms_sheet = os.path.join(os.path.dirname(built_clip), f"{ms_name}.moveset.png")
                    moveset_rep = MS_MOD.validate_clip_moveset(
                        ms_name,
                        ms_clips,
                        chains=ms_chains,
                        guard_clip=ms_guard,
                        out_sheet=ms_sheet,
                        max_seam_deg=ms_max_seam,
                        root=root,
                    )
                    moveset_fail = not bool(moveset_rep.get("pass"))
                    entry["ran"].append({
                        "command": "moveset_continuity",
                        "exit": 0 if not moveset_fail else 1,
                        "pass": moveset_rep.get("pass"),
                        "worst_seam_deg": moveset_rep.get("worst_seam_deg"),
                        "max_seam_deg": moveset_rep.get("max_seam_deg"),
                        "sheet": moveset_rep.get("sheet"),
                        "failures": moveset_rep.get("failures") or [],
                    })
                    tools_executed.append("moveset")
                except Exception as exc:
                    moveset_fail = True
                    warnings.append(f"moveset_continuity error: {exc}")

            # Section 4: Performance Budget Gate & error-bounded key reduction audit
            budget_fail = False
            if "budget_gate" not in skipped_set:
                try:
                    import budget_gate as BG_MOD  # noqa: PLC0415

                    budget_gate_rep = BG_MOD.check_budget(built_clip)
                    budget_fail = not bool(budget_gate_rep.get("pass"))
                    entry["ran"].append({
                        "command": "budget_gate",
                        "exit": 0 if not budget_fail else 1,
                        "pass": budget_gate_rep.get("pass"),
                        "metrics": budget_gate_rep.get("metrics"),
                        "key_reduction": budget_gate_rep.get("key_reduction"),
                        "problems": budget_gate_rep.get("problems") or [],
                        "summary": budget_gate_rep.get("summary"),
                    })
                    tools_executed.append("budget_gate")
                except Exception as exc:
                    warnings.append(f"budget_gate skipped: {exc}")

            # Phase 4: Full 3D OBB torso-vs-limb + prop/bar collision gate (`collide.py`)
            collide_fail = False
            if "collide" not in skipped_set:
                try:
                    import clip as C_COL  # noqa: PLC0415
                    import collide as COL_MOD  # noqa: PLC0415

                    c_col = C_COL.load_clip(built_clip)
                    if str(c_col.get("rig", "")).upper() == "R6":
                        rig_col = C_COL.load_rig("R6", root=root)
                        collide_obb_rep = COL_MOD.check_torso_limb_obb(c_col, rig=rig_col)
                        collide_bar_rep = COL_MOD.check_prop_bar_contact(c_col, rig=rig_col)
                        bar_fail = bool(collide_bar_rep.get("has_bar")) and (not bool(collide_bar_rep.get("passed")))
                        obb_hard_fail = (
                            (bool(strict_contracts) and not bool(collide_obb_rep.get("passed")))
                            or ((not is_tumble_clip) and float(collide_obb_rep.get("worst_depth") or 0.0) > 1.35)
                        )
                        if not bool(collide_obb_rep.get("passed")):
                            warnings.append(
                                f"collide_obb: {collide_obb_rep.get('worst_limb')} overlaps Torso by "
                                f"{float(collide_obb_rep.get('worst_depth') or 0.0):.3f} st (> {collide_obb_rep.get('max_depth_limit')})"
                            )
                        if bar_fail:
                            warnings.append(
                                f"collide_bar FAILED: {'; '.join(collide_bar_rep.get('violations') or [])}"
                            )
                        collide_fail = bool(bar_fail or obb_hard_fail)
                        entry["ran"].append({
                            "command": "collide_obb",
                            "exit": 1 if obb_hard_fail else 0,
                            "passed": collide_obb_rep.get("passed"),
                            "worst_depth": collide_obb_rep.get("worst_depth"),
                            "worst_limb": collide_obb_rep.get("worst_limb"),
                            "violations": collide_obb_rep.get("violations") or [],
                        })
                        tools_executed.append("collide_obb")
                        entry["ran"].append({
                            "command": "collide_bar",
                            "exit": 1 if bar_fail else 0,
                            "has_bar": collide_bar_rep.get("has_bar"),
                            "passed": collide_bar_rep.get("passed"),
                            "min_body_clearance": collide_bar_rep.get("min_body_clearance"),
                            "max_hand_bar_err": collide_bar_rep.get("max_hand_bar_err"),
                            "violations": collide_bar_rep.get("violations") or [],
                        })
                        tools_executed.append("collide_bar")
                except Exception as exc:
                    warnings.append(f"collide_obb/bar check skipped: {exc}")

            # Idea 1: For golden weapon procedural moves (`proc_blade`, `proc_strike`) passing structural contracts +
            # in_hand + validate_r6, do not let anim_vision heuristic WARN/LOW_LINE_OF_ACTION override hard structural passes.
            effective_vision_fail = vision_fail
            if eng_used in ("proc_blade", "proc_strike") and not contracts_fail and not ih_fail and not vr_fail:
                v_flags_set = {str(f).split("(")[0] for f in ((vision_rep or {}).get("flags") or [])}
                if (vision_rep or {}).get("gate") != "FAIL" and not (v_flags_set & {"NO_GROUND_CONTACT", "FROZEN_POSE", "SOCKET_DETACH"}):
                    effective_vision_fail = False

            # If clean_clip returned pass=False and was unrecovered (and validate_r6 also did not recover), do not silently pass
            clean_gate_fail = bool(clean_clip_unrecovered and vr_fail)
            if (
                m_res["exit"] != 0
                or not pg_pass
                or vr_fail
                or ih_fail
                or effective_vision_fail
                or dm_crash
                or contracts_fail
                or moveset_fail
                or budget_fail
                or collide_fail
                or clean_gate_fail
            ):
                entry["status"] = "failed"
                next_action = f"lune run kit anim sheet {name}"
                records.append(entry)
                break

        elif st == "picks" and active:
            built_clip = final_clip or _find_clip(name, clip_path, root)
            sheet_png_abs = None
            if built_clip and "look" in active and "look" not in skipped_set:
                rev_gif = os.path.join(root, "build", "animations", f"{name}.review.gif")
                rev_strip = os.path.join(root, "build", "animations", f"{name}.review_strip.png")
                rev_prev_strip = os.path.join(root, "build", "animations", f"{name}.review_strip.prev.png")
                if os.path.isfile(rev_strip):
                    try:
                        shutil.copy2(rev_strip, rev_prev_strip)
                        prev_strip_abs = rev_prev_strip
                    except OSError:
                        pass
                vr_res = _run_py(["kit/anim/visual_review.py", built_clip, "--gif", rev_gif, "--strip", rev_strip, "--flat"], root)
                if os.path.isfile(rev_gif):
                    rev_gif_abs = rev_gif
                if os.path.isfile(rev_strip):
                    rev_strip_abs = rev_strip
                entry["ran"].append({"command": "visual_review", **vr_res, "gif": os.path.relpath(rev_gif, root).replace("\\", "/"), "strip": os.path.relpath(rev_strip, root).replace("\\", "/")})
                tools_executed.append("visual_review")
                if vr_res["exit"] != 0:
                    entry["status"] = "failed"
                    next_action = f"python kit/anim/visual_review.py {built_clip} --gif {rev_gif} --strip {rev_strip}"
                    records.append(entry)
                    break
                # Idea 3: Also render canonical `pose_sheet.png` (sword + blade arc + CoM + support polygon + reference column)
                if render_sheet and "sheet" not in skipped_set:
                    try:
                        import visual_review as VR_MOD  # noqa: PLC0415

                        sh_dir = os.path.join(root, "build", "animations", f"{name}.sheet")
                        d_arg = dossier_name if os.path.isfile(os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")) else None
                        sh_res = VR_MOD.render_pose_sheet(name, built_clip, sh_dir, dossier=d_arg, root=root)
                        if sh_res.get("status") == "pass" and os.path.isfile(sh_res.get("sheet", "")):
                            sheet_png_abs = sh_res["sheet"]
                            pose_sheet_rel = os.path.relpath(sheet_png_abs, root).replace("\\", "/")
                            entry["ran"].append({"command": "pose_sheet", "exit": 0, "sheet": pose_sheet_rel})
                            tools_executed.append("pose_sheet")
                        else:
                            warnings.append(f"pose_sheet skipped: {sh_res.get('summary', '')[:160]}")
                    except Exception as exc:
                        warnings.append(f"pose_sheet skipped: {exc}")

                # Idea 2: Run multimodal VLM critic (or offline structural + sheet audit) on rendered pose_sheet / strip
                target_img = sheet_png_abs if (sheet_png_abs and os.path.isfile(sheet_png_abs)) else rev_strip
                try:
                    import vlm_critic as VC  # noqa: PLC0415

                    vlm_out = os.path.join(root, ".verify", "make", f"{name}.vlm.json")
                    vlm_rep = VC.evaluate_visual_sheet(
                        target_img,
                        brief=brief,
                        clip_path=built_clip,
                        category=eval_cat,
                        dossier=dossier_name if os.path.isfile(os.path.join(root, "assets", "animations", "dossiers", f"{dossier_name}.json")) else None,
                        mode=vlm_mode,
                        root=root,
                    )
                    os.makedirs(os.path.dirname(vlm_out), exist_ok=True)
                    with open(vlm_out, "w", encoding="utf-8", newline="\n") as fh:
                        json.dump(vlm_rep, fh, indent=1)
                        fh.write("\n")
                    px_defects = list(((vlm_rep.get("pixel_audit") or {}).get("defects") or []))
                    sheet_defects = [
                        d for d in (vlm_rep.get("defects") or [])
                        if str(d).startswith(("PIXEL_", "MISSING_OR_EMPTY_SHEET", "LOW_RES_SHEET", "BLANK_OR_FLAT_SHEET", "CORRUPT_SHEET"))
                    ]
                    offline_pixel_fail = bool(px_defects or sheet_defects)
                    vlm_rejected = bool(vlm_rep.get("vlm_called")) and str(vlm_rep.get("vlm_status") or "").lower() == "fail"
                    vlm_hard_fail = vlm_rejected or offline_pixel_fail
                    entry["ran"].append({
                        "command": "vlm_critic",
                        "exit": 0 if not vlm_hard_fail else 1,
                        "status": vlm_rep.get("status"),
                        "vlm_status": vlm_rep.get("vlm_status"),
                        "vlm_called": vlm_rep.get("vlm_called"),
                        "pass": vlm_rep.get("pass"),
                        "needs_owner_eye": vlm_rep.get("needs_owner_eye"),
                        "pixel_defects": px_defects,
                        "defects": vlm_rep.get("defects") or [],
                        "report": os.path.relpath(vlm_out, root).replace("\\", "/"),
                    })
                    tools_executed.append("vlm_critic")
                    if vlm_hard_fail or (vlm_mode == "strict-vlm" and not vlm_rep.get("pass")):
                        entry["status"] = "failed"
                        next_action = f"inspect {pose_sheet_rel or rev_strip} and fix VLM/pixel defects"
                        records.append(entry)
                        break
                except Exception as exc:
                    warnings.append(f"vlm_critic skipped: {exc}")
            elif built_clip and "sheet" in active:
                sh_res = _run_py(["kit/anim/pose_sheet.py", "plan", name, "--clip", built_clip], root)
                entry["ran"].append({"command": "sheet", **sh_res})
            else:
                entry["ran"].append({"command": "picks", "note": f"lune run kit anim picks {name} or sheet {name}"})

        elif st == "studio" and active:
            built_clip = final_clip or _find_clip(name, clip_path, root)
            if built_clip and os.path.isfile(built_clip) and "export" not in skipped_set:
                try:
                    import export_clip as EC  # noqa: PLC0415

                    exp_dir = os.path.join(os.path.dirname(os.path.abspath(built_clip)), "export")
                    export_rep = EC.export_studio_bundle(built_clip, exp_dir, name=name, category=eval_cat, root=root)
                    if pair_victim_clip and os.path.isfile(pair_victim_clip):
                        vic_exp = EC.export_studio_bundle(
                            pair_victim_clip,
                            exp_dir,
                            name=f"{name}_victim",
                            category="idle_emote",
                            root=root,
                        )
                        export_rep["victim_export"] = vic_exp
                        if not vic_exp.get("pass"):
                            export_rep["pass"] = False
                            export_rep["status"] = "fail"
                    entry["ran"].append({
                        "command": "export",
                        "exit": 0 if export_rep.get("pass") else 1,
                        "glb": export_rep.get("glb"),
                        "rbxmx": export_rep.get("rbxmx"),
                        "markers_json": export_rep.get("markers_json"),
                        "markers_count": (export_rep.get("marker_validation") or {}).get("count", 0),
                        **({"victim_export": export_rep["victim_export"]} if "victim_export" in export_rep else {}),
                    })
                    tools_executed.append("export_clip")
                    if not export_rep.get("pass"):
                        entry["status"] = "failed"
                        next_action = f"fix event markers in {built_clip} and re-run export_clip.py"
                        records.append(entry)
                        break
                except Exception as exc:
                    entry["ran"].append({"command": "export", "exit": 1, "tail": str(exc)[:200]})
                    entry["status"] = "failed"
                    next_action = f"lune run kit anim export {name}"
                    stage_timings[st] = round(_time.perf_counter() - t_st_start, 3)
                    entry["duration_s"] = stage_timings[st]
                    records.append(entry)
                    break
            entry["ran"].append({"command": "play", "note": f"lune run kit anim play {name} --rig R6"})

        elif st == "verdict":
            owner_stop = "verdict"
            entry["status"] = "owner_stop"
            entry["ran"].append({"command": "verdict", "note": f'lune run kit verdict anim {name} <0-10> "<his words>"'})
            next_action = f'lune run kit verdict anim {name} <0-10> "<his words>"'

        stage_timings[st] = round(_time.perf_counter() - t_st_start, 3)
        entry["duration_s"] = stage_timings[st]
        records.append(entry)

    visual_review_skipped = bool(
        ("look" in skipped_set)
        or ("visual_review" in skipped_set)
        or ((not dry_run) and ("visual_review" not in tools_executed))
    )
    needs_owner_eye = bool(
        visual_review_skipped
        or (
            isinstance(vlm_rep, dict)
            and (
                bool(vlm_rep.get("needs_owner_eye"))
                or str(vlm_rep.get("status") or "").lower() == "uncertain"
                or str(vlm_rep.get("vlm_status") or "").lower() == "uncertain"
            )
        )
    )

    provenance = None
    judge_summary = None
    if not dry_run and final_clip and os.path.isfile(final_clip):
        judge_summary = _judge_clip_all(final_clip, root)
        provenance = {
            "clip": os.path.relpath(final_clip, root).replace("\\", "/"),
            "clip_sha256": _sha256_file(final_clip),
            "engine": eng_used,
            "vision_overall": (vision_rep or {}).get("overall"),
            "vision_gate": (vision_rep or {}).get("gate"),
            "vision_flags": (vision_rep or {}).get("flags") or [],
            "owner_judge_score": judge_summary.get("owner_score"),
            "owner_judge_artifact_cost": judge_summary.get("artifact_cost"),
            "motion_critic_score": judge_summary.get("critic_score"),
            "owner_faults": judge_summary.get("faults") or [],
            "dossier_measure_pass": dm_pass,
            "dossier_measure_summary": dm_summary,
            "structural_contracts_pass": (contracts_rep or {}).get("pass"),
            "structural_contracts_failures": (contracts_rep or {}).get("failures") or [],
            "r6_vocab_pass": ((contracts_rep or {}).get("checks") or {}).get("r6_vocab", {}).get("pass") if isinstance(contracts_rep, dict) else None,
            "pose_sheet": pose_sheet_rel,
            "visual_review_skipped": visual_review_skipped,
            "needs_owner_eye": needs_owner_eye,
            "vlm_critic_status": (vlm_rep or {}).get("status"),
            "vlm_critic_pass": (vlm_rep or {}).get("pass"),
            "vlm_critic_called": (vlm_rep or {}).get("vlm_called"),
            "vlm_pixel_defects": list((((vlm_rep or {}).get("pixel_audit") or {}).get("defects") or [])) if isinstance(vlm_rep, dict) else [],
            "rounds_run": rounds_run,
            "tools_executed": tools_executed,
            **({"collide_obb": collide_obb_rep} if collide_obb_rep else {}),
            **({"collide_bar": collide_bar_rep} if collide_bar_rep else {}),
            **({"feel": feel_info} if feel_info else {}),
            **({"budget_gate": budget_gate_rep} if budget_gate_rep else {}),
            **({"clean_clip": clean_clip_rep} if clean_clip_rep else {}),
            **({"production_tools": prod_tools_rep} if prod_tools_rep else {}),
            **({"verdict_feedback": verdict_fb_rep} if verdict_fb_rep else {}),
            **({"moveset": moveset_rep} if moveset_rep else {}),
            **({"export": export_rep} if export_rep else {}),
            **({"tournament": tournament_info} if tournament_info else {}),
        }

    early_owner_stop = any(r["status"] == "owner_stop" and r.get("stage") != "verdict" for r in records)
    if any(r["status"] == "unsupported" for r in records):
        init_status = "unsupported"
    elif any(r["status"] == "failed" for r in records):
        init_status = "fail"
    elif early_owner_stop:
        init_status = "owner_stop"
    else:
        init_status = "pass"

    elapsed_s = round(_time.perf_counter() - t_make_start, 3)
    if elapsed_s > 600.0:
        warnings.append(f"make elapsed {elapsed_s:.1f}s exceeded 10-minute warning budget")
    rec = {
        "schema": 1,
        "status": init_status,
        "piece": name,
        "brief": brief,
        "dossier": dossier_name,
        "category": category,
        "dry_run": dry_run,
        "visual_review_skipped": visual_review_skipped,
        "needs_owner_eye": needs_owner_eye,
        "elapsed_s": elapsed_s,
        "stage_timings": stage_timings,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
        "promptx": promptx_spec,
        "skipped_tools": [{"tool": s, "why": why} for s in sorted(skipped_set)],
        "owner_stop": owner_stop,
        "provenance": provenance,
        "budget_gate": budget_gate_rep,
        "cache": cache_info,
        "stages": records,
        "warnings": warnings,
        "summary": f"anim make {name}: {len(records)}/{len(stages)} stage(s)" + (f", paused at {owner_stop}" if owner_stop else " planned"),
        "next_action": next_action,
    }

    target = out_path or os.path.join(MAKE_DIR, f"{name}.json")
    abs_target = target if os.path.isabs(target) else os.path.join(root, target)
    os.makedirs(os.path.dirname(abs_target), exist_ok=True)
    with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=1)
        fh.write("\n")

    # Run hard provenance guard verification if not failed/dry-run and guard is active
    gates_defaults = _stage_defaults(anim, "gates")
    if (
        not dry_run
        and rec["status"] not in ("fail", "unsupported")
        and provenance is not None
        and "guard" in gates_defaults
        and "guard" not in skipped_set
    ):
        import pipeline_guard as PG  # noqa: PLC0415
        g_rep = PG.check_provenance(name, clip_path=final_clip, make_path=abs_target, root=root)
        guard_entry = {
            "command": "guard",
            "exit": 0 if g_rep["status"] == "pass" else 1,
            "tail": g_rep["summary"],
        }
        found_gates = False
        for st_rec in records:
            if st_rec.get("stage") == "gates":
                found_gates = True
                st_rec["ran"].append(guard_entry)
                if g_rep["status"] != "pass":
                    st_rec["status"] = "failed"
                break
        if not found_gates:
            rec["guard"] = guard_entry
        if g_rep["status"] != "pass":
            rec["status"] = "fail"
        with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(rec, fh, indent=1)
            fh.write("\n")

    # Section 4: Auto-generate standalone HTML review page on pass, or plain-words failure page on fail
    if not dry_run:
        try:
            import move_review_page as MRP  # noqa: PLC0415

            if rec["status"] == "pass":
                rev_html_abs = os.path.join(root, "build", "animations", f"{name}.review.html")
                strip_for_page = rev_strip_abs or (
                    os.path.join(root, "build", "animations", f"{name}.review_strip.png")
                    if os.path.isfile(os.path.join(root, "build", "animations", f"{name}.review_strip.png"))
                    else (
                        os.path.join(root, "build", "animations", f"{name}.vision.png")
                        if os.path.isfile(os.path.join(root, "build", "animations", f"{name}.vision.png"))
                        else None
                    )
                )
                gif_for_page = rev_gif_abs or (
                    os.path.join(root, "build", "animations", f"{name}.review.gif")
                    if os.path.isfile(os.path.join(root, "build", "animations", f"{name}.review.gif"))
                    else None
                )
                mrp_res = MRP.build_review_page(
                    name,
                    clip_path=final_clip,
                    gif_path=gif_for_page,
                    strip_path=strip_for_page,
                    prior_strip_path=prev_strip_abs,
                    out_html=rev_html_abs,
                    root=root,
                )
                review_page_rel = os.path.relpath(rev_html_abs, root).replace("\\", "/")
                rec["review_page"] = review_page_rel
                if isinstance(provenance, dict):
                    provenance["review_page"] = review_page_rel
                    if mrp_res.get("diff_strip"):
                        provenance["diff_strip"] = os.path.relpath(mrp_res["diff_strip"], root).replace("\\", "/")
                tools_executed.append("move_review_page")
            elif rec["status"] == "fail":
                fail_html_abs = os.path.join(root, "build", "animations", f"{name}.failure.html")
                fail_pic = next(
                    (
                        p
                        for p in (
                            os.path.join(root, pose_sheet_rel) if pose_sheet_rel else None,
                            rev_strip_abs,
                            os.path.join(root, "build", "animations", f"{name}.vision.png"),
                        )
                        if p and os.path.isfile(p)
                    ),
                    None,
                )
                MRP.build_failure_page(
                    name,
                    _plain_failure_reason(records, warnings),
                    picture_path=fail_pic,
                    next_action=next_action,
                    out_html=fail_html_abs,
                )
                failure_page_rel = os.path.relpath(fail_html_abs, root).replace("\\", "/")
                rec["failure_page"] = failure_page_rel
                tools_executed.append("move_review_page.failure")
            with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(rec, fh, indent=1)
                fh.write("\n")
        except Exception as exc:
            warnings.append(f"move_review_page skipped: {exc}")

    # Persist content-hashed resumable stage cache on successful live builds
    if not dry_run and not no_cache and rec["status"] == "pass" and final_clip and os.path.isfile(final_clip):
        try:
            saved_cache_rel = _save_make_cache(cache_hash, rec, final_clip, root)
            if saved_cache_rel:
                rec["cache"] = {"hit": False, "saved": True, "hash": cache_hash, "path": saved_cache_rel}
                with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
                    json.dump(rec, fh, indent=1)
                    fh.write("\n")
        except Exception as exc:
            warnings.append(f"make cache save skipped: {exc}")

    if build_gallery and not dry_run:
        try:
            import anim_gallery as AG  # noqa: PLC0415

            gal_html = os.path.join(root, "build", "animations", "review_board.html")
            rec["gallery"] = AG.build_review_board(gal_html, root=root)
            with open(abs_target, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(rec, fh, indent=1)
                fh.write("\n")
        except Exception as exc:
            warnings.append(f"gallery build skipped: {exc}")

    rec["record"] = os.path.relpath(abs_target, root).replace("\\", "/")
    return rec


def main(argv):
    if "--help" in argv or "-h" in argv:
        print(__doc__)
        return 0
    pos = []
    i = 0
    flags_with_val = {
        "--dossier", "--category", "--set", "--clip", "--skip-tool", "--why",
        "--out", "--routes", "--from-blend", "--from-video", "--prompt",
        "--style", "--engine", "--candidates", "--polish-rounds",
        "--intent", "--footwork", "--vlm-mode", "--change", "--moveset", "--pair-spec",
        "--hitstop-frames", "--sfx-times", "--weapon-meta", "--key-poses",
        "--steps", "--stride", "--footsteps-mode", "--max-workers", "--legs",
    }
    while i < len(argv):
        if argv[i] in flags_with_val:
            i += 2
        elif argv[i].startswith("--"):
            i += 1
        else:
            pos.append(argv[i])
            i += 1
    if len(pos) < 2:
        print(json.dumps({
            "schema": 1,
            "status": "fail",
            "summary": 'anim make: needs <Name> "<brief>"',
            "next_action": 'lune run kit anim make KatanaSlash "clean overhead katana cut" --dry-run',
        }))
        return 2
    try:
        cand_flag = _flag(argv, "--candidates")
        steps_flag = _flag(argv, "--steps")
        stride_flag = _flag(argv, "--stride")
        mw_flag = _flag(argv, "--max-workers")
        rep = run_make(
            name=pos[0],
            brief=pos[1],
            dossier=_flag(argv, "--dossier"),
            category=_flag(argv, "--category"),
            set_name=_flag(argv, "--set"),
            clip_path=_flag(argv, "--clip"),
            auto_author="--auto" in argv,
            skip_tools=_multi_flag(argv, "--skip-tool"),
            why=_flag(argv, "--why"),
            dry_run="--dry-run" in argv,
            routes_path=_flag(argv, "--routes"),
            out_path=_flag(argv, "--out"),
            from_blend=_flag(argv, "--from-blend"),
            from_video=_flag(argv, "--from-video"),
            prompt=_flag(argv, "--prompt"),
            reuse_clip="--reuse-clip" in argv,
            polish_rounds=int(_flag(argv, "--polish-rounds", "2")),
            style=_flag(argv, "--style", "aggressive"),
            engine=_flag(argv, "--engine", "auto"),
            candidates=int(cand_flag) if cand_flag is not None else None,
            allow_unsafe_skip="--allow-unsafe-skip" in argv,
            intent=_flag(argv, "--intent"),
            footwork=_flag(argv, "--footwork"),
            strict_contracts="--strict-contracts" in argv,
            render_sheet="--no-sheet" not in argv,
            vlm_mode=_flag(argv, "--vlm-mode", "auto"),
            change=_flag(argv, "--change"),
            apply_feel="--feel" in argv,
            moveset_spec=_flag(argv, "--moveset"),
            pair_spec=_flag(argv, "--pair-spec"),
            build_gallery="--gallery" in argv,
            clean_clip="--clean" in argv,
            auto_clean_recovery="--no-auto-clean" not in argv,
            anime_timing="--anime" in argv,
            hitstop_frames=int(_flag(argv, "--hitstop-frames", "3")),
            sfx_times=_flag(argv, "--sfx-times"),
            weapon_meta=_flag(argv, "--weapon-meta"),
            key_poses=_flag(argv, "--key-poses"),
            footsteps_steps=int(steps_flag) if steps_flag is not None else None,
            footsteps_stride=float(stride_flag) if stride_flag is not None else None,
            footsteps_mode=_flag(argv, "--footsteps-mode"),
            resume="--resume" in argv,
            no_cache="--no-cache" in argv,
            parallel_candidates="--parallel-candidates" in argv,
            max_workers=int(mw_flag) if mw_flag is not None else None,
            legs=_flag(argv, "--legs"),
            expressive=(True if "--expressive" in argv else (False if "--no-expressive" in argv else None)),
        )
    except (ValueError, FileNotFoundError) as e:
        print(json.dumps({"schema": 1, "status": "fail", "summary": f"anim make: {e}", "next_action": 'lune run kit anim make <Name> "<brief>"'}))
        return 2
    print(json.dumps(rep, indent=1))
    return 0 if rep["status"] == "pass" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
