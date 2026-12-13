"""hymotion_bridge.py — Tencent HY-Motion 1.0 Lite (0.46B Flow-Matching DiT) bridge for Parallax.

Enables arbitrary natural-language Text-to-3D Human Motion on an RTX 5070 (12 GB VRAM)
by running `HY-Motion-1.0-Lite` with `--disable_duration_est --disable_rewrite` (skipping
the heavy LLM prompt rewriter) and retargeting SMPL-22/SMPL-H output cleanly onto
`assets/rigs/R6_IK.blend` (or R15) via `smpl_retarget.py` + `stylize_r6.py`.

CLI:
    python kit/anim/hymotion_bridge.py check
    python kit/anim/hymotion_bridge.py setup [--cache-dir <dir>] [--skip-weights]
    python kit/anim/hymotion_bridge.py generate "<prompt>" --out <clip.json>
        [--duration 2.5] [--seed 42] [--rig R6|R15] [--preset action|anime|heavy|snappy|locomotion]
        [--no-stylize]
"""

from __future__ import annotations

import copy
import glob
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import smpl_retarget as SR  # noqa: E402
import stylize_r6 as ST  # noqa: E402


def _rig_root(root: str | None, rig_name: str = "R6") -> str:
    base = root or ROOT
    return base if os.path.isfile(C.rig_path(rig_name, base)) else ROOT


def expand_motion_prompt(prompt: str, category: str = "combat") -> str:
    """Expand a concise motion brief into a 3-phase CLIP-friendly motion description (<=77 tokens)."""
    raw = " ".join(str(prompt or "").split()).strip()
    if not raw or len(raw.split()) >= 22:
        return raw
    low = raw.lower()
    cat_low = str(category or "combat").strip().lower()
    if any(w in low for w in ("roll", "tumble", "dodge")):
        return (
            f"Starting upright facing forward with arms close to the body, a person executes {raw}, "
            "tucking knees and chin tightly over one shoulder onto the ground, then rises smoothly back "
            "into a balanced forward-facing stance."
        )
    if any(w in low for w in ("flip", "somersault", "vault")):
        return (
            f"From an upright forward-facing stance with arms controlled, a person performs {raw}, "
            "driving through a clean compact aerial rotation with legs aligned and landing squarely back upright."
        )
    if any(w in low for w in ("sprint", "run", "walk", "jog")) or cat_low == "locomotion":
        return (
            f"A person moves cleanly forward in a continuous cycle performing {raw}, "
            "keeping torso aligned, arms swinging compactly along the sides, and clear rhythmic foot strikes."
        )
    if any(w in low for w in ("idle", "emote", "wave", "taunt", "stance")) or cat_low in ("idle_emote", "idle", "emote"):
        return (
            f"Standing balanced upright and facing forward with feet planted, a person performs {raw}, "
            "moving torso and head expressively while arms stay controlled and returning smoothly to neutral."
        )
    return (
        f"Starting from a poised forward-facing combat stance, a person executes {raw} "
        "with coordinated torso rotation and grounded footwork, then recovers smoothly back into guard."
    )

HYMOTION_REPO_URL = "https://github.com/Tencent-Hunyuan/HY-Motion-1.0.git"
HYMOTION_HF_REPO = "tencent/HY-Motion-1.0"
DEFAULT_MAX_DURATION_S = 4.5


def default_cache_dir() -> str:
    return os.environ.get("PARALLAX_HYMOTION_DIR") or os.path.join(
        os.path.expanduser("~"), ".cache", "parallax", "hymotion"
    )


def _gpu_info() -> dict[str, Any]:
    try:
        import torch  # noqa: PLC0415

        avail = bool(torch.cuda.is_available())
        if not avail:
            return {"cuda": False, "device": None, "vram_total_mb": 0}
        props = torch.cuda.get_device_properties(0)
        return {
            "cuda": True,
            "device": torch.cuda.get_device_name(0),
            "vram_total_mb": int(round(props.total_memory / (1024 * 1024))),
        }
    except Exception:
        return {"cuda": False, "device": None, "vram_total_mb": 0}


def _find_lite_ckpt(cache_dir: str) -> str | None:
    repo_dir = os.path.join(cache_dir, "HY-Motion-1.0")
    candidates = [
        os.path.join(cache_dir, "HY-Motion-1.0-Lite"),
        os.path.join(repo_dir, "ckpts", "tencent", "HY-Motion-1.0-Lite"),
        os.path.join(repo_dir, "ckpts", "HY-Motion-1.0-Lite"),
    ]
    for base in candidates:
        if os.path.isdir(base):
            for pat in ("*.safetensors", "*.pt", "*.pth", "*.ckpt", "*.bin"):
                hits = glob.glob(os.path.join(base, "**", pat), recursive=True)
                if hits:
                    return base
    return None


def check_environment(cache_dir: str | None = None) -> dict[str, Any]:
    """Inspect local CUDA, HY-Motion-1.0 repo clone, and Lite weights readiness."""
    cdir = os.path.abspath(cache_dir or default_cache_dir())
    repo_dir = os.path.join(cdir, "HY-Motion-1.0")
    infer_py = os.path.join(repo_dir, "local_infer.py")
    ckpt_dir = _find_lite_ckpt(cdir)
    gpu = _gpu_info()
    hf_ok = importlib.util.find_spec("huggingface_hub") is not None
    git_ok = shutil.which("git") is not None

    ready = bool(gpu.get("cuda") and os.path.isfile(infer_py) and ckpt_dir)
    return {
        "schema": 1,
        "engine": "hy-motion-1.0-lite",
        "cache_dir": cdir,
        "repo_dir": repo_dir,
        "repo_present": os.path.isfile(infer_py),
        "weights_dir": ckpt_dir,
        "weights_present": bool(ckpt_dir),
        "gpu": gpu,
        "huggingface_hub": hf_ok,
        "git": git_ok,
        "ready": ready,
        "setup_cmd": "python kit/anim/hymotion_bridge.py setup",
    }


def setup_hymotion(
    cache_dir: str | None = None,
    download_weights: bool = True,
    install_deps: bool = True,
) -> dict[str, Any]:
    """Clone HY-Motion-1.0 and download HY-Motion-1.0-Lite (~1.84 GB) checkpoints cleanly."""
    cdir = os.path.abspath(cache_dir or default_cache_dir())
    os.makedirs(cdir, exist_ok=True)
    repo_dir = os.path.join(cdir, "HY-Motion-1.0")
    steps: list[dict[str, Any]] = []

    if not os.path.isfile(os.path.join(repo_dir, "local_infer.py")):
        if not shutil.which("git"):
            return {"schema": 1, "status": "fail", "reason": "git not found on PATH", "steps": steps}
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", HYMOTION_REPO_URL, repo_dir],
            capture_output=True,
            text=True,
        )
        steps.append({"step": "git_clone", "exit": proc.returncode, "tail": (proc.stdout + proc.stderr).strip()[-300:]})
        if proc.returncode != 0:
            return {"schema": 1, "status": "fail", "reason": "git clone failed", "steps": steps}

    if download_weights:
        try:
            from huggingface_hub import snapshot_download  # noqa: PLC0415

            ckpt_target = os.path.join(repo_dir, "ckpts", "tencent", "HY-Motion-1.0-Lite")
            os.makedirs(ckpt_target, exist_ok=True)
            snapshot_download(
                repo_id=HYMOTION_HF_REPO,
                allow_patterns=["HY-Motion-1.0-Lite/*", "HY-Motion-1.0-Lite/**/*"],
                local_dir=os.path.join(repo_dir, "ckpts", "tencent"),
            )
            steps.append({"step": "hf_download", "exit": 0, "target": ckpt_target})
        except Exception as exc:
            steps.append({"step": "hf_download", "exit": 1, "error": str(exc)})
            return {"schema": 1, "status": "fail", "reason": f"HuggingFace download failed: {exc}", "steps": steps}

    if install_deps:
        # Install non-torch helper libs needed by HY-Motion if missing, without touching torch/cu128
        req_pkgs = []
        for mod, pkg in (
            ("einops", "einops"),
            ("omegaconf", "omegaconf"),
            ("diffusers", "diffusers"),
            ("transformers", "transformers"),
            ("safetensors", "safetensors"),
        ):
            if importlib.util.find_spec(mod) is None:
                req_pkgs.append(pkg)
        if req_pkgs:
            pip_proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--no-deps", *req_pkgs],
                capture_output=True,
                text=True,
            )
            steps.append({"step": "pip_helpers", "pkgs": req_pkgs, "exit": pip_proc.returncode, "tail": (pip_proc.stdout + pip_proc.stderr).strip()[-240:]})

    env = check_environment(cdir)
    return {"schema": 1, "status": "pass" if env["ready"] else "warn", "env": env, "steps": steps}


def _find_generated_motion_file(out_dir: str) -> str | None:
    for ext in ("*.npz", "*.pt", "*.json"):
        hits = sorted(glob.glob(os.path.join(out_dir, "**", ext), recursive=True))
        if hits:
            return hits[0]
    return None


def chain_with_motionbricks(
    clip_a: dict[str, Any],
    clip_b: dict[str, Any],
    transition_frames: int = 8,
    rig: str = "R6",
    root: str = ROOT,
) -> dict[str, Any]:
    """Blend two R6/R15 clips smoothly with grounded velocity continuity and loop/clip metadata."""
    out = copy.deepcopy(clip_a)
    fps = float(clip_a.get("fps") or 30.0)
    joints_a = clip_a.get("joints") or {}
    joints_b = clip_b.get("joints") or {}
    na = len(clip_a.get("times") or [])
    nb = len(clip_b.get("times") or [])
    if na < 2 or nb < 2:
        return out

    ov = max(2, min(int(transition_frames), na - 1, nb - 1))
    all_j = sorted(set(joints_a.keys()) & set(joints_b.keys()))
    merged_joints: dict[str, dict[str, Any]] = {}

    for jn in all_j:
        fa = joints_a[jn]["frames"]
        fb = joints_b[jn]["frames"]
        seq = list(fa[: na - ov])
        for k in range(ov):
            u = (k + 1) / float(ov + 1)
            s = u * u * (3.0 - 2.0 * u)
            pa = fa[na - ov + k]
            pb = fb[k]
            q = C.slerp(pa[:4], pb[:4], s)
            p = [round(float(pa[d]) * (1.0 - s) + float(pb[d]) * s, 5) for d in range(4, 7)]
            seq.append([round(float(v), 6) for v in q] + p)
        seq.extend(fb[ov:])
        merged_joints[jn] = {"frames": seq}

    n_total = len(next(iter(merged_joints.values()))["frames"])
    times = [round(i / fps, 6) for i in range(n_total)]
    out["joints"] = merged_joints
    out["times"] = times
    out["duration"] = times[-1]
    out["loop"] = False

    # Preserve root displacement seamlessly from end of clip_a into clip_b
    ra = clip_a.get("root")
    rb = clip_b.get("root")
    if isinstance(ra, list) and len(ra) == na and isinstance(rb, list) and len(rb) == nb:
        root_seq = list(ra[: na - ov])
        end_pos = np.asarray(ra[na - 1][4:7], dtype=float)
        b_start = np.asarray(rb[0][4:7], dtype=float)
        for k in range(ov):
            u = (k + 1) / float(ov + 1)
            s = u * u * (3.0 - 2.0 * u)
            pa = ra[na - ov + k]
            pb_off = end_pos + (np.asarray(rb[k][4:7], dtype=float) - b_start)
            q = C.slerp(pa[:4], rb[k][:4], s)
            p = [round(float(pa[4 + d]) * (1.0 - s) + float(pb_off[d]) * s, 5) for d in range(3)]
            root_seq.append([round(float(v), 6) for v in q] + p)
        for k in range(ov, nb):
            p_off = end_pos + (np.asarray(rb[k][4:7], dtype=float) - b_start)
            root_seq.append(list(rb[k][:4]) + [round(float(v), 5) for v in p_off])
        out["root"] = root_seq

    if str(rig).upper() == "R6":
        SR.clamp_r6_arm_sockets(out, C.load_rig("R6", root=_rig_root(root, "R6")), max_detach=0.26)
    out["source"] = {**(out.get("source") or {}), "chained_with_motionbricks": True, "transition_frames": ov}
    return out


def generate_motion(
    prompt: str,
    out_clip: str,
    duration_s: float = 2.5,
    seed: int | None = None,
    rig: str = "R6",
    preset: str | None = "snappy",
    stylize: bool = True,
    tighten_splay: bool = True,
    cache_dir: str | None = None,
    root: str = ROOT,
    category: str | None = None,
    loop: bool | None = None,
    allow_research: bool | None = None,
) -> dict[str, Any]:
    """Generate a clip from natural-language text via HY-Motion 1.0 Lite -> SMPL retarget -> R6 stylize."""
    import secrets  # noqa: PLC0415
    import vet_gate as VG  # noqa: PLC0415

    vg = VG.check_engine_vetted("hymotion", allow_research=allow_research, root=root)
    if not vg["allowed"]:
        return {
            "schema": 1,
            "status": "blocked_vet_gate",
            "engine_used": "none",
            "fallback_reason": vg["reason"],
            "vet_gate": vg,
            "next_action": "lune run kit anim doctor",
        }
    seed = int(seed) if seed is not None else int(secrets.randbelow(2**31 - 1) + 1)

    env = check_environment(cache_dir)
    if not env["ready"]:
        return {
            "schema": 1,
            "status": "unavailable",
            "engine_used": "none",
            "seed": seed,
            "fallback_reason": (
                "HY-Motion 1.0 Lite weights or CUDA runtime not installed locally"
                if not env["weights_present"]
                else "CUDA GPU unavailable"
            ),
            "env": env,
            "next_action": "lune run kit anim doctor",
        }

    dur = min(DEFAULT_MAX_DURATION_S, max(0.8, float(duration_s)))
    repo_dir = env["repo_dir"]
    tmp_dir = tempfile.mkdtemp(prefix="hymotion_")
    try:
        out_npz = os.path.join(tmp_dir, "hymotion_out.npz")
        worker_py = os.path.join(tmp_dir, "run_worker.py")
        worker_src = r"""
import gc, importlib.util, os, sys, types
if os.getcwd() not in sys.path:
    sys.path.insert(0, os.getcwd())
if importlib.util.find_spec("openai") is None:
    _m = types.ModuleType("openai")
    _m.OpenAI = object
    sys.modules["openai"] = _m
import numpy as np
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, CLIPTextModel, CLIPTokenizer
from hymotion.network.text_encoders.model_constants import PROMPT_TEMPLATE_ENCODE_HUMAN_MOTION
from hymotion.utils.t2m_runtime import T2MRuntime

prompt, dur_s, seed_i, weights_dir, out_npz = sys.argv[1], float(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5]

# Stage 1: Encode text using 4-bit Qwen3-8B + CLIP (fits cleanly in 12 GB VRAM) -> offload to CPU
clip_id = os.environ.get("PARALLAX_HYMOTION_CLIP", "openai/clip-vit-large-patch14")
qwen_id = os.environ.get("PARALLAX_HYMOTION_LLM", "unsloth/Qwen3-8B-bnb-4bit")

clip_tok = CLIPTokenizer.from_pretrained(clip_id, max_length=77)
clip_mod = CLIPTextModel.from_pretrained(clip_id).eval().cuda()
c_enc = clip_tok([prompt], truncation=True, max_length=77, padding=True, return_tensors="pt")
with torch.no_grad():
    c_out = clip_mod(input_ids=c_enc["input_ids"].cuda(), attention_mask=c_enc["attention_mask"].cuda())
    vtxt_raw = c_out.pooler_output.unsqueeze(1).detach().cpu()
del clip_mod, c_out
gc.collect()
torch.cuda.empty_cache()

q_tok = AutoTokenizer.from_pretrained(qwen_id, padding_side="right")
q_mod = AutoModelForCausalLM.from_pretrained(qwen_id, device_map="auto").eval()

def _find_subseq(a, b):
    for idx in range(0, len(a) - len(b) + 1):
        if a[idx:idx + len(b)] == b:
            return idx
    return -1

msgs_marker = [
    {"role": "system", "content": PROMPT_TEMPLATE_ENCODE_HUMAN_MOTION},
    {"role": "user", "content": "<BOC>"},
]
s_marker = q_tok.apply_chat_template(msgs_marker, tokenize=False, add_generation_prompt=False, enable_thinking=False)
full_ids = q_tok(s_marker, return_tensors="pt", add_special_tokens=True)["input_ids"][0].tolist()
m_ids = q_tok("<BOC>", return_tensors="pt", add_special_tokens=False)["input_ids"][0].tolist()
pos = _find_subseq(full_ids, m_ids)
crop_start = pos if pos >= 0 else max(0, len(full_ids) - 1)

msgs = [
    {"role": "system", "content": PROMPT_TEMPLATE_ENCODE_HUMAN_MOTION},
    {"role": "user", "content": prompt},
]
llm_text = q_tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=False, enable_thinking=False)
max_len = 128 + crop_start
llm_enc = q_tok([llm_text], truncation=True, max_length=max_len, padding="max_length", return_attention_mask=True, return_tensors="pt")
with torch.no_grad():
    q_dev = next(q_mod.parameters()).device
    q_out = q_mod(input_ids=llm_enc["input_ids"].to(q_dev), attention_mask=llm_enc["attention_mask"].to(q_dev), output_hidden_states=True)
    ctxt_raw = q_out.hidden_states[-1][:, crop_start:max_len].float().detach().cpu()
    ctxt_len = (llm_enc["attention_mask"].sum(dim=-1) - crop_start).clamp(min=0, max=128).cpu()
del q_mod, q_out
gc.collect()
torch.cuda.empty_cache()

# Stage 2: Load HY-Motion-1.0-Lite DiT without text encoder (~1.84 GB VRAM) and synthesize
cfg_path = os.path.join(weights_dir, "config.yml")
ckpt_path = os.path.join(weights_dir, "latest.ckpt")
rt = T2MRuntime(
    config_path=cfg_path,
    ckpt_name=ckpt_path,
    skip_text=True,
    disable_prompt_engineering=True,
)
rt.load()
pl = rt.pipelines[0]
pl.eval()
dev = next(pl.parameters()).device
h_dict = {
    "text_vec_raw": vtxt_raw.to(dev),
    "text_ctxt_raw": ctxt_raw.to(dev),
    "text_ctxt_raw_length": ctxt_len.to(dev),
}
out = pl.generate(
    [prompt],
    [seed_i],
    dur_s,
    cfg_scale=5.0,
    use_special_game_feat=False,
    hidden_state_dict=h_dict,
)
rot6d = out["rot6d"][0].numpy()
transl = out["transl"][0].numpy()
k3d = out["keypoints3d"][0].numpy()
save_kw = {"rot6d": rot6d, "transl": transl, "fps": np.array(30.0)}
if np.abs(k3d).max() > 1e-4:
    k3d = k3d + transl[:, None, :]
    save_kw["keypoints3d"] = k3d
np.savez(out_npz, **save_kw)
print("HYMOTION_OK", rot6d.shape, transl.shape)
"""
        cat_low = str(category or "").strip().lower()
        expanded_prompt = expand_motion_prompt(prompt, category=cat_low or "combat")
        with open(worker_py, "w", encoding="utf-8") as fh:
            fh.write(worker_src)

        cmd = [sys.executable, worker_py, expanded_prompt, f"{dur:.3f}", str(int(seed)), env["weights_dir"], out_npz]
        proc = subprocess.run(cmd, cwd=repo_dir, capture_output=True, text=True)
        motion_file = out_npz if (proc.returncode == 0 and os.path.isfile(out_npz)) else _find_generated_motion_file(tmp_dir)
        if proc.returncode != 0 or not motion_file:
            return {
                "schema": 1,
                "status": "fail",
                "engine_used": "hy-motion-1.0-lite",
                "fallback_reason": (proc.stderr or proc.stdout or "inference failed").strip()[-320:],
                "exit": proc.returncode,
            }

        motion = SR.load_smpl_motion(motion_file)
        name = os.path.splitext(os.path.basename(out_clip))[0].replace(".clip", "")
        plow = str(prompt or "").lower()
        use_loop = bool(loop) if loop is not None else (
            any(tok in plow for tok in ("cycle", "loop", "looping"))
            or (cat_low == "locomotion" and any(tok in plow for tok in ("sprint", "run", "walk", "jog")))
        )
        clip = SR.retarget_smpl_to_clip(motion, rig=rig, fps=float(motion.get("fps", 30.0)), name=name, loop=use_loop, root=root)
        t_frames = (clip.get("joints") or {}).get("Torso", {}).get("frames") or []
        is_tumble = bool((clip.get("source") or {}).get("full3d_tumble")) or (
            str(rig).upper() == "R6" and bool(t_frames) and min(float(C.quat_mat(fr[:4])[1, 1]) for fr in t_frames) < 0.70
        )
        # Only stylize combat/locomotion (or unspecified legacy) clips, and revert if stylization degrades vision/validate_r6
        if stylize and preset and not is_tumble and cat_low in ("", "combat", "locomotion"):
            styled = ST.stylize_clip(clip, preset=preset, rig=rig, apply_polish=False, tighten_splay=tighten_splay, root=root)
            if str(rig).upper() == "R6":
                import anim_vision as AV  # noqa: PLC0415
                import validate_r6 as VR  # noqa: PLC0415
                eval_cat = cat_low if cat_low else None
                vr0 = VR.validate_clip(clip, category=eval_cat, root=root)
                vr1 = VR.validate_clip(styled, category=eval_cat, root=root)
                av0 = AV.score_clip(clip, category=eval_cat, root=root)
                av1 = AV.score_clip(styled, category=eval_cat, root=root)
                rank = {"FAIL": 0, "WARN": 1, "PASS": 2}
                degraded = (bool(vr0.get("pass")) and not bool(vr1.get("pass"))) or (
                    rank.get(str(av1.get("gate")), 0) < rank.get(str(av0.get("gate")), 0)
                ) or (float(av1.get("overall", 0.0)) < float(av0.get("overall", 0.0)) - 6.0)
                if not degraded:
                    clip = styled
            else:
                clip = styled
        if str(rig).upper() == "R6" and not is_tumble:
            r6_rig = C.load_rig("R6", root=_rig_root(root, "R6"))
            SR.despike_clip_rotations(clip, max_core_deg=14.0, max_arm_deg=38.0)
            SR.clamp_r6_arm_sockets(clip, r6_rig, max_detach=0.26)
            SR.clamp_r6_leg_sockets(clip, r6_rig, max_detach=0.40)
            if cat_low == "combat" or (isinstance(clip.get("sword"), dict) and bool((clip.get("sword") or {}).get("tip"))):
                SR.sync_hit_marker_to_peak(clip, r6_rig)
        src_patch: dict[str, Any] = {
            **(clip.get("source") or {}),
            "engine": "hy-motion-1.0-lite",
            "approach": "approach_a",
            "prompt": prompt,
            "expanded_prompt": expanded_prompt,
            "seed": int(seed),
            "duration_s": dur,
        }
        if cat_low:
            src_patch["category"] = cat_low
        clip["source"] = src_patch
        os.makedirs(os.path.dirname(os.path.abspath(out_clip)), exist_ok=True)
        with open(out_clip, "w", encoding="utf-8") as fh:
            json.dump(clip, fh, indent=1)
        return {
            "schema": 1,
            "status": "pass",
            "engine_used": "hy-motion-1.0-lite",
            "out": out_clip,
            "rig": clip.get("rig", rig),
            "frames": len(clip.get("times") or []),
            "seed": int(seed),
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or "--help" in args or "-h" in args:
        print(__doc__)
        return 0

    sub = args[0]
    if sub == "check":
        cdir = args[args.index("--cache-dir") + 1] if "--cache-dir" in args else None
        rep = check_environment(cdir)
        print(json.dumps(rep, indent=1))
        return 0
    if sub == "setup":
        cdir = args[args.index("--cache-dir") + 1] if "--cache-dir" in args else None
        rep = setup_hymotion(cdir, download_weights="--skip-weights" not in args)
        print(json.dumps(rep, indent=1))
        return 0 if rep.get("status") != "fail" else 1
    if sub == "generate":
        if len(args) < 2 or "--out" not in args:
            print(json.dumps({"schema": 1, "status": "fail", "summary": 'usage: hymotion_bridge.py generate "<prompt>" --out <clip.json>'}))
            return 2
        prompt = args[1]
        out_path = args[args.index("--out") + 1]
        duration = float(args[args.index("--duration") + 1]) if "--duration" in args else 2.5
        seed = int(args[args.index("--seed") + 1]) if "--seed" in args else 42
        rig = args[args.index("--rig") + 1] if "--rig" in args else "R6"
        preset = args[args.index("--preset") + 1] if "--preset" in args else "snappy"
        category = args[args.index("--category") + 1] if "--category" in args else None
        stylize = "--no-stylize" not in args
        loop_flag = True if "--loop" in args else (False if "--no-loop" in args else None)
        rep = generate_motion(prompt, out_path, duration_s=duration, seed=seed, rig=rig, preset=preset, stylize=stylize, category=category, loop=loop_flag)
        print(json.dumps(rep, indent=1))
        return 0 if rep.get("status") == "pass" else 1

    print(json.dumps({"schema": 1, "status": "fail", "summary": f"unknown subcommand {sub!r}"}))
    return 2


if __name__ == "__main__":
    sys.exit(main())
