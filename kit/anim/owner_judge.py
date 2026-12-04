"""owner_judge.py — THE OWNER-ALIGNED JUDGE (the owner, 2026-11-28: "We have to be able to perfect animations without doing
all this BS ... You need to figure out the way"; then "Build it"). He is never the optimizer: this judge learns ONLY from
judgments he already gave - his ratings of the R6 library (2026-10-12: "save it all, I can't do this again") and his
scored verdicts on the kit's own pieces - and every verdict he gives on finished work retrains it, at no cost to him.

What it is, plainly: a logistic model over motion measures (each joint's turning speed and slide, holds, snaps, bursts,
lag, crouch, lean, the hand's sweep, the guard's width - no names, no pictures), saved as plain numbers in
assets/animations/calibration/owner_judge.json (no pickle). Measured on the day it was built (2026-11-28): his loved
library combat vs bad / laggy, AUC 0.82 held out; our pieces of move FAMILIES it never saw, 0.76. That is telling KINDS of
moves apart. It does NOT order VERSIONS of one move like he does: on his blind A/B votes (2026-10-13) it picked his choice
0.49 of the time, on his scored pieces of one family 0.50 - it scores "looks like the statistics of what he loves", the
route he rejected ("horrible" after every number matched). So score() never picks between versions of a move.

What does order versions: ARTIFACTS - JITTER, a joint's turning or sliding speed shaking faster than its own motion (the
share of the speed left after an 83 ms moving average: a uniformly faster smooth move does not raise it; judder, noise and
pops do), over the top of the band of what he loved and kept. On the same A/B votes it picked his choice 0.99 of the
time where the versions differ, on his pieces of one family 0.56 (never inverted, where the whole band - "be average" -
inverts to 0.26). The first try, the median jerk and the fastest slide, also ranked the votes (0.98) but read a faster
smooth move as an artifact (the calm katana kesa, 2026-11-28: the same head curve, a quicker windup). artifacts() is what
kit anim auto (autoloop.py) uses. Every training re-measures the numbers (the A/B versions are diagnostics/out clips, on
the kit's home only). None of it is a gate or a claim of quality (his verdict is the only one; gates-are-not-quality).

  score(clip)     -> the chance he would keep a move of this KIND, 0..1, by the model
  artifacts(clip) -> (cost 0..1, the joints whose turning / sliding jitters over the top of what he loved and kept)
  gaps(clip)      -> where the clip sits outside what he loves (the p10-p90 band of the clips he loved and kept), the
                     measures the model leans on first, in words
  train()         -> the model, refitted on everything he has judged; fresh() retrains only when his judgments changed

    python kit/anim/owner_judge.py train
    python kit/anim/owner_judge.py score <clip.json> ...
    python kit/anim/owner_judge.py gaps <clip.json>
    python kit/anim/owner_judge.py artifacts <clip.json> ...
"""
import glob
import hashlib
import json
import math
import os
import re
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MODEL = os.path.join(ROOT, "assets", "animations", "calibration", "owner_judge.json")
VERDICTS = os.path.join(ROOT, "kit", "knowledge", "vault", "anim", "verdicts")
BUILT = os.path.join(ROOT, "build", "animations")
JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
KEEP, REJECT = 7.0, 3.0          # his scores: >= KEEP kept, <= REJECT rejected (the golden set and the graveyard)
STILL_DEG_S = 30.0               # a frame whose fastest joint turns under this is still
# what each measure means to him, for the gap words (the model never reads these)
WORDS = {"Torso_w_mean": "how much the torso turns on average", "Torso_w_p95": "how fast the torso turns at its fastest",
         "Torso_slide_range": "how far the body travels", "Head_jerk": "how jerky the head is",
         "RightLeg_slide_range": "how much the right leg slides (R6's knee)", "LeftLeg_slide_range": "how much the left leg slides",
         "RightArm_w_p95": "how fast the right arm swings", "LeftArm_w_p95": "how fast the left arm swings",
         "still_share": "how much of it stands still", "snappy": "how snappy it is (peak against typical speed)",
         "longest_still_s": "its longest hold", "bursts": "how many bursts of speed", "arm_lag_f": "how far the arms trail the torso",
         "crouch_max_studs": "how low the body goes", "crouch_hold_share": "how long the crouch is held",
         "leg_slide_in_max": "how far a leg pushes into the torso", "lean_fwd_max_deg": "how far it leans forward",
         "hand_sweep_studs": "how far the hand sweeps across the body", "hand_drop_studs": "how far the hand drops",
         "finish_hold_s": "how long the finish is held", "guard_width": "how wide the feet stand at the start", "dur": "its length"}
for _j in JOINTS:
    _k, _n = _j.replace(" ", ""), _j.lower()
    WORDS.setdefault(f"{_k}_jerk", f"how jerky the {_n} is")
    WORDS.setdefault(f"{_k}_slide_v_p95", f"how fast the {_n} slides at its fastest")
    WORDS.setdefault(f"{_k}_jit", f"how much the {_n}'s turning shakes (jitter)")
    WORDS.setdefault(f"{_k}_sjit", f"how much the {_n}'s slide shakes (jitter)")
# the ARTIFACT measures: each joint's JITTER, of its turning speed and of its slide speed - what orders versions of one
# move like he does (module docstring); only going OVER the top of his band counts
ARTIFACT_KINDS = ("_jit", "_sjit")
JITTER_S = 0.083                 # the moving average a jitter is measured against (5 frames at 60 a second)
JITTER_FLOOR = {"_jit": 30.0, "_sjit": 0.5}   # a still joint's speed (degrees / studs a second): no ratio of nothing
# his blind A/B votes of 2026-10-13 (assets/animations/verdicts.json "pairwise"): each version's clip under diagnostics/out,
# by the scripts that made them (diagnostics/pairwise_kimodo.py, style_ablation.py, fold_ablation.py, the translate set)
AB_DIR = os.path.join(ROOT, "diagnostics", "out")
AB_TRANSLATE = {"Kimodo-R6": "KimodoR6_r16_style", "GMR": "GMR", "T2 STyMo": "T2_stymo", "T1 m2m": "T1_m2m",
                "T3 effcond": "T3_effcond", "T3 effector-conditioned": "T3_effcond"}


def _qang(a, b):
    return 2.0 * math.degrees(math.acos(min(1.0, abs(float(np.dot(a, b))))))


def _finite_round(v, ndigits=3):
    """Round finite numbers; return None instead of NaN/Inf so serialized JSON stays valid."""
    return round(float(v), ndigits) if isinstance(v, (int, float, np.floating)) and math.isfinite(float(v)) else None


def _frontmatter(text):
    """Return only the leading YAML frontmatter block if present, else text."""
    if text.startswith("---"):
        m = re.match(r"^---\s*\r?\n(.*?)\r?\n---(?:\s*\r?\n|$)", text, re.S)
        if m:
            return m.group(1)
    return text


def jitter(sig, fps, floor):
    """the share of a speed curve that shakes: rms(the curve - its JITTER_S moving average) / rms(the curve), the ends
    (half a window) left out; a curve whose rms is under `floor` counts as that floor"""
    sig = np.asarray(sig, float)
    win = max(3, int(round(JITTER_S * fps)) | 1)
    h = win // 2
    if len(sig) <= 2 * h + 2:
        return 0.0
    rest = (sig - np.convolve(sig, np.ones(win) / win, mode="same"))[h:-h]
    return float(np.sqrt(np.mean(rest ** 2)) / max(float(np.sqrt(np.mean(sig[h:-h] ** 2))), floor))


def features(c):
    """-> {measure: value} of one R6 clip (60 a second or its own rate; the six parts required)"""
    import clip as C
    fps = float(c.get("fps", 60))
    n = len(c["times"])
    f = {"dur": n / fps}
    speeds = []
    for j in JOINTS:
        fr = np.array([list(x[:7]) if len(x) >= 7 else list(x[:4]) + [0.0, 0.0, 0.0] for x in c["joints"][j]["frames"]], float)
        q, p = fr[:, :4], fr[:, 4:7]
        w = np.array([_qang(q[i], q[i + 1]) * fps for i in range(n - 1)]) if n > 1 else np.zeros(1)
        v = np.linalg.norm(np.diff(p, axis=0), axis=1) * fps if n > 1 else np.zeros(1)
        k = j.replace(" ", "")
        f[f"{k}_w_p95"] = float(np.percentile(w, 95))
        f[f"{k}_w_mean"] = float(w.mean())
        f[f"{k}_slide_range"] = float(np.linalg.norm(p.max(0) - p.min(0)))
        f[f"{k}_slide_v_p95"] = float(np.percentile(v, 95))
        f[f"{k}_jerk"] = float(np.median(np.abs(np.diff(w)) * fps)) if len(w) > 1 else 0.0
        f[f"{k}_jit"] = jitter(w, fps, JITTER_FLOOR["_jit"])
        f[f"{k}_sjit"] = jitter(v, fps, JITTER_FLOOR["_sjit"])
        speeds.append(w)
    S = np.max(np.vstack(speeds), axis=0)
    f["still_share"] = float(np.mean(S < STILL_DEG_S))
    f["snappy"] = float(np.percentile(S, 95) / max(float(np.median(S)), 1.0))
    run = best = 0
    for x in S:
        run = run + 1 if x < STILL_DEG_S else 0
        best = max(best, run)
    f["longest_still_s"] = best / fps
    thr = 0.5 * float(S.max() or 1.0)
    f["bursts"] = float(sum(1 for i in range(1, len(S)) if S[i] >= thr > S[i - 1]))
    f["arm_lag_f"] = float(max(int(np.argmax(speeds[2])), int(np.argmax(speeds[3]))) - int(np.argmax(speeds[0])))
    try:
        import shape_ref as SR
        m = SR.measure(c)
        for k in ("crouch_max_studs", "crouch_hold_share", "leg_slide_in_max", "lean_fwd_max_deg", "hand_sweep_studs",
                  "hand_drop_studs", "finish_hold_s", "spin_turns_per_s"):
            v = m.get(k)
            f[k] = float(v) if isinstance(v, (int, float)) and v == v else 0.0
    except Exception:  # noqa: BLE001 - a clip shape_ref cannot read keeps its motion measures
        pass
    try:
        W = C.world_frames(c, C.load_rig("R6", root=ROOT))
        Ti = np.linalg.inv(W[0]["Torso"])
        xs = [float((Ti @ np.r_[(W[0][lg] @ np.array([0.0, -1.0, 0.0, 1.0]))[:3], 1.0])[0]) for lg in ("Right Leg", "Left Leg")]
        f["guard_width"] = abs(xs[0] - xs[1])
    except Exception:  # noqa: BLE001
        pass
    return f


def usable(c):
    return c.get("rig") in (None, "R6") and all(j in (c.get("joints") or {}) for j in JOINTS) and len(c.get("times") or []) >= 10


# ---------------------------------------------------------------- what he has judged
def judged_pieces(verdicts=None, built=None):
    """-> [(name, clip path, 1 kept | 0 rejected, source)]: the kit's own pieces he scored (>= KEEP or <= REJECT) whose
    built clip is on disk; a piece judged twice counts once (its kept verdict wins)"""
    verdicts = VERDICTS if verdicts is None else verdicts
    built = BUILT if built is None else built
    rows = {}
    for p in sorted(glob.glob(os.path.join(verdicts, "*.md"))):
        with open(p, encoding="utf-8") as fh:
            t = _frontmatter(fh.read(4096))
        m = dict(re.findall(r"^(name|score|source)\s*:\s*(.+)$", t, re.M))
        try:
            name, score_val = m["name"].strip().strip('"'), float(m["score"])
        except (KeyError, ValueError):
            continue
        path = os.path.join(built, f"{name}.clip.json")
        if (score_val >= KEEP or score_val <= REJECT) and os.path.isfile(path):
            y = 1 if score_val >= KEEP else 0
            if name not in rows or y > rows[name][2]:
                rows[name] = (name, path, y, m.get("source", "").strip())
    return list(rows.values())


def judged_library():
    """-> [(id, 1 love | 0 bad / laggy)]: his ratings of the library's COMBAT clips (none when the library is not here)"""
    import loved_lib as LL
    if not LL.available():
        return []
    return [(lb["id"], 1 if lb["owner_verdict"] == "love" else 0) for lb in LL.labels()
            if lb.get("group") == "combat" and lb.get("owner_verdict") in ("love", "bad", "laggy")]


def scored_pieces(verdicts=None, built=None):
    """-> {name: (his best score, clip path)}: every kit piece he scored whose built clip is on disk"""
    verdicts = VERDICTS if verdicts is None else verdicts
    built = BUILT if built is None else built
    out = {}
    for p in sorted(glob.glob(os.path.join(verdicts, "*.md"))):
        with open(p, encoding="utf-8") as fh:
            t = _frontmatter(fh.read(4096))
        m = dict(re.findall(r"^(name|score)\s*:\s*(.+)$", t, re.M))
        try:
            name, s = m["name"].strip().strip('"'), float(m["score"])
        except (KeyError, ValueError):
            continue
        path = os.path.join(built, f"{name}.clip.json")
        if os.path.isfile(path) and s > out.get(name, (-1.0, ""))[0]:
            out[name] = (s, path)
    return out


def ab_version(clip, label, root=AB_DIR):
    """the clip file of one version he voted on (2026-10-13), or None when it is not on this machine"""
    if label == "B":
        p = os.path.join(root, "r6_style", f"{clip}_B.clip.json")
    elif label == "plain B":
        p = os.path.join(root, "translate", "T4_B", f"{clip}.clip.json")
        p = p if os.path.isfile(p) else os.path.join(root, "r6_style", f"{clip}_B.clip.json")
    elif label == "B+style":
        p = os.path.join(root, "r6_style", f"{clip}_styled.clip.json")
    elif label == "M":
        p = os.path.join(root, "route_m", f"{clip}_M.clip.json")
    elif label in AB_TRANSLATE:
        p = os.path.join(root, "translate", AB_TRANSLATE[label], f"{clip}.clip.json")
    elif label.startswith("B+") and " " in label:
        factor, strength = label[2:].rsplit(" ", 1)
        p = os.path.join(root, "style_ablation", f"{clip}_{factor}_{strength}.clip.json")
    elif label.startswith("B "):
        p = os.path.join(root, "fold_ablation", f"{clip}_fold_{label[2:].replace(' ', '_').replace('.', '')}.clip.json")
    else:
        return None
    return p if os.path.isfile(p) else None


def ab_pairs(verdicts_json=os.path.join(ROOT, "assets", "animations", "verdicts.json"), root=AB_DIR):
    """-> [(winner clip path, loser clip path)]: his decisive blind A/B votes on versions of one move whose two clips are
    here (ties and the taste session's taps left out)"""
    if not os.path.isfile(verdicts_json):
        return []
    with open(verdicts_json, encoding="utf-8") as fh:
        votes = json.load(fh).get("pairwise", [])
    out = []
    for v in votes:
        if v.get("winner") in (None, "tie") or str(v.get("clip", "")).startswith("taste:"):
            continue
        lose = v["b"] if v["winner"] == v["a"] else v["a"]
        pw, pl = ab_version(v["clip"], v["winner"], root), ab_version(v["clip"], lose, root)
        if pw and pl:
            out.append((pw, pl))
    return out


def inputs_sha(pieces=None, library=None):
    """what the judge learns from, as one hash: his verdicts (name, label) and his library ratings"""
    pieces = judged_pieces() if pieces is None else pieces
    library = judged_library() if library is None else library
    body = json.dumps({"pieces": sorted((n, y) for n, _p, y, _s in pieces), "library": sorted(library)})
    return hashlib.sha256(body.encode("utf-8")).hexdigest()[:16]


def family(name):
    m = re.match(r"[A-Z][a-z]+", name)
    return m.group(0) if m else name[:4]


# ---------------------------------------------------------------- the model (fit with scikit-learn, kept as numbers)
def _fit(X, y, c_reg=0.3):
    from sklearn.linear_model import LogisticRegression
    mu, sd = X.mean(0), X.std(0) + 1e-9
    m = LogisticRegression(C=c_reg, max_iter=4000, class_weight="balanced").fit((X - mu) / sd, y)
    return {"mean": mu.tolist(), "scale": sd.tolist(), "coef": m.coef_[0].tolist(), "intercept": float(m.intercept_[0])}


def _prob(model, X):
    z = (np.asarray(X, float) - np.asarray(model["mean"])) / np.asarray(model["scale"])
    logit = np.clip(z @ np.asarray(model["coef"]) + model["intercept"], -500.0, 500.0)
    return 1.0 / (1.0 + np.exp(-logit))


def auc(y, p):
    """the chance a kept one is ranked above a rejected one (ties half)"""
    y, p = np.asarray(y), np.asarray(p)
    pos, neg = p[y == 1], p[y == 0]
    if not len(pos) or not len(neg):
        return float("nan")
    return float(((pos[:, None] > neg[None]).sum() + 0.5 * (pos[:, None] == neg[None]).sum()) / (len(pos) * len(neg)))


def train(path=None, cache=None):
    """refit the judge on everything he has judged -> the model (written), with its held-out numbers"""
    path = MODEL if path is None else path
    import clip as C
    import loved_lib as LL
    pieces, library = judged_pieces(), judged_library()
    feats, labels, groups, kinds = [], [], [], []
    for cid, y in library:
        try:
            c = LL.loved_clip(cid)[0]
        except OSError:
            continue
        if usable(c):
            feats.append(features(c))
            labels.append(y)
            groups.append("library")
            kinds.append("library")
    for name, p, y, _src in pieces:
        with open(p, encoding="utf-8") as fh:
            c = json.load(fh)
        if usable(c):
            feats.append(features(c))
            labels.append(y)
            groups.append(family(name))
            kinds.append("piece")
    del C
    if not feats:
        raise ValueError("owner_judge: no judged clips available to train from")
    y = np.array(labels)
    if len(set(y.tolist())) < 2:
        raise ValueError("owner_judge: training requires both kept and rejected clips")
    names = sorted({k for f in feats for k in f})
    X = np.array([[float(f.get(k, 0.0)) for k in names] for f in feats])
    kinds, groups = np.array(kinds), np.array(groups)
    lib, pcs = kinds == "library", kinds == "piece"
    # held out: the library in 5 folds (pieces always in training); our pieces by FAMILY (a move family never seen)
    rs = np.random.default_rng(0)
    lib_n = int(lib.sum())
    p_lib = np.full(lib_n, np.nan)
    Xl, yl = X[lib], y[lib]
    if lib_n >= 2:
        k_folds = min(5, lib_n)
        fold = rs.permutation(np.arange(lib_n) % k_folds)
        for k in range(k_folds):
            te = fold == k
            X_tr = np.vstack([Xl[~te], X[pcs]]) if int(pcs.sum()) else Xl[~te]
            y_tr = np.r_[yl[~te], y[pcs]] if int(pcs.sum()) else yl[~te]
            if len(set(y_tr.tolist())) < 2:
                continue
            mdl = _fit(X_tr, y_tr)
            p_lib[te] = _prob(mdl, Xl[te])
    pcs_n = int(pcs.sum())
    p_pc = np.full(pcs_n, np.nan)
    Xp, yp, gp = X[pcs], y[pcs], groups[pcs]
    for g in sorted(set(gp)):
        te = gp == g
        X_tr = np.vstack([Xl, Xp[~te]]) if lib_n else Xp[~te]
        y_tr = np.r_[yl, yp[~te]] if lib_n else yp[~te]
        if len(set(y_tr.tolist())) < 2:
            continue
        mdl = _fit(X_tr, y_tr)
        p_pc[te] = _prob(mdl, Xp[te])
    model = _fit(X, y)
    loved = X[y == 1]
    band = {k: [float(np.percentile(loved[:, i], 10)), float(np.percentile(loved[:, i], 90))] for i, k in enumerate(names)}
    valid_lib = ~np.isnan(p_lib)
    valid_pc = ~np.isnan(p_pc)
    lib_auc = auc(yl[valid_lib], p_lib[valid_lib]) if valid_lib.any() else float("nan")
    pc_auc = auc(yp[valid_pc], p_pc[valid_pc]) if valid_pc.any() else float("nan")
    out = {"schema": 1, "about": "the owner-aligned judge (kit/anim/owner_judge.py): a logistic model over motion measures, "
                                 "learned only from his own judgments; score() tells KINDS of moves apart and never picks "
                                 "between versions of one move (within_move); artifacts() does; neither is a gate or a verdict",
           "features": names, **model, "loved_band": band,
           "trained_on": {"library": lib_n, "library_loved": int(yl.sum()), "pieces": pcs_n,
                          "pieces_kept": int(yp.sum()), "families": len(set(gp))},
           "held_out": {"library_auc": _finite_round(lib_auc, 3),
                        "unseen_family_auc": _finite_round(pc_auc, 3)},
           "inputs_sha": inputs_sha(pieces, library)}
    out["within_move"] = within_move(out, X, y, groups, names)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=1)
        fh.write("\n")
    return out


def _art_cost(x, lo, hi, idx):
    """the artifact cost of one row of measures against a band (the mean excess over the top, each capped at 1)"""
    x, lo, hi = (np.asarray(a, float)[idx] for a in (x, lo, hi))
    return float(np.minimum(np.maximum(x - hi, 0.0) / np.maximum(hi - lo, 1e-6), 1.0).mean()) if len(idx) else 0.0


def _order(pairs, rank):
    """-> (the share of (better, worse) pairs the rank orders the same way, the pairs it did not tie)"""
    hits = [rank(a) > rank(b) for a, b in pairs if rank(a) != rank(b)]
    return (_finite_round(float(np.mean(hits)), 3) if hits else None), len(hits)


def within_move(model, X, y, groups, names):
    """the question kit anim auto asks - which VERSION of one move is better - measured on his own orderings:
    ab_votes       his blind A/B votes (2026-10-13) on versions of one move (never trained on; their clips must be here)
    family_pairs   his scored pieces of one move family >= 2 points apart, the family held out of the fit and the band
    each for score() (the learned model) and for the artifact cost; a share of 0.5 is a coin"""
    idx = [i for i, k in enumerate(names) if k.endswith(ARTIFACT_KINDS)]
    lo0 = [model["loved_band"][k][0] for k in names]
    hi0 = [model["loved_band"][k][1] for k in names]
    out = {}
    cache = {}

    def vec(path):
        if path not in cache:
            with open(path, encoding="utf-8") as fh:
                c = json.load(fh)
            f = features(c) if usable(c) else None
            cache[path] = None if f is None else [float(f.get(k, 0.0)) for k in names]
        return cache[path]
    ab = [(w, lo) for w, lo in ab_pairs() if vec(w) and vec(lo)]
    if ab:
        s, n_s = _order(ab, lambda p: float(_prob(model, [vec(p)])[0]))
        a, n_a = _order(ab, lambda p: -_art_cost(vec(p), lo0, hi0, idx))
        out["ab_votes"] = {"votes": len(ab), "score": s, "artifacts": a, "artifacts_untied": n_a}
    else:
        out["ab_votes"] = None
    scored = {n: (s, p) for n, (s, p) in scored_pieces().items() if vec(p)}
    fams = {}
    for n in scored:
        fams.setdefault(family(n), []).append(n)
    pairs = []
    for g, ns in fams.items():
        for i, a in enumerate(ns):
            for b in ns[i + 1:]:
                if abs(scored[a][0] - scored[b][0]) >= 2:
                    pairs.append((a, b) if scored[a][0] > scored[b][0] else (b, a))
    hits_s, hits_a = [], []
    for g in sorted({family(a) for a, _ in pairs}):
        keep = groups != g
        if not keep.any() or len(set(y[keep].tolist())) < 2:
            continue
        mdl = _fit(X[keep], y[keep])
        pos = X[keep & (y == 1)]
        if not len(pos):
            continue
        lo, hi = np.percentile(pos, 10, axis=0), np.percentile(pos, 90, axis=0)
        for a, b in [p for p in pairs if family(p[0]) == g]:
            pa, pb = _prob(mdl, [vec(scored[a][1]), vec(scored[b][1])])
            if pa != pb:
                hits_s.append(bool(pa > pb))
            ca, cb = _art_cost(vec(scored[a][1]), lo, hi, idx), _art_cost(vec(scored[b][1]), lo, hi, idx)
            if ca != cb:
                hits_a.append(bool(ca < cb))
    out["family_pairs"] = {"pairs": len(pairs), "score": _finite_round(float(np.mean(hits_s)), 3) if hits_s else None,
                           "artifacts": _finite_round(float(np.mean(hits_a)), 3) if hits_a else None,
                           "artifacts_untied": len(hits_a)}
    return out


def artifacts(c, model=None, f=None):
    """-> (cost 0..1, [{measure, value, top, over, says}]): the joints whose turning or sliding JITTERS more than anything
    he loved and kept (over the TOP of the p10-p90 band; shaking less is never an artifact), each measure's excess a share
    of its band (capped at 1), the cost their mean - what orders versions of one move (model["within_move"])"""
    model = model or load()
    f = features(c) if f is None else f
    ks = [k for k in model["features"] if k.endswith(ARTIFACT_KINDS)]
    rows, total = [], 0.0
    for k in ks:
        lo, hi = model["loved_band"][k]
        v = float(f.get(k, 0.0))
        over = min(1.0, max(0.0, v - hi) / max(hi - lo, 1e-6))
        total += over
        if over > 0:
            rows.append({"measure": k, "value": round(v, 4), "top": round(hi, 4), "over": round(over, 3),
                         "says": f"{WORDS.get(k, k)}: over the top of what he loves ({hi:.3f}, this {v:.3f})"})
    return total / max(len(ks), 1), sorted(rows, key=lambda r: -r["over"])


def load(path=MODEL):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def fresh(path=MODEL):
    """the model, retrained first when his judgments changed since it was fitted (and the library is on this machine to
    refit from) -> (model, 'retrained' | 'current' | 'kept: <why>')"""
    import loved_lib as LL
    have = os.path.isfile(path)
    if not LL.available():
        if have:
            return load(path), "kept: the rated library is not on this machine to refit from"
        raise SystemExit("owner_judge: no model and no rated library to fit one from")
    if have:
        existing = load(path)
        if existing.get("inputs_sha") == inputs_sha():
            return existing, "current"
        prev_pieces = int((existing.get("trained_on") or {}).get("pieces") or 0)
        cur_pieces = len(judged_pieces())
        if cur_pieces < prev_pieces:
            return existing, f"kept: local worktree has {cur_pieces} judged pieces (< {prev_pieces} in existing model)"
    return train(path), "retrained"


def score(c, model=None):
    """-> the chance (0..1) he would keep this clip, by the model"""
    model = model or load()
    f = features(c)
    return float(_prob(model, [[float(f.get(k, 0.0)) for k in model["features"]]])[0])


def gaps(c, model=None, top=5):
    """-> [{measure, value, band, says, weight}]: where the clip sits outside the band of what he loved and kept, the
    measures the model leans on most first"""
    model = model or load()
    f = features(c)
    out = []
    for i, k in enumerate(model["features"]):
        lo, hi = model["loved_band"][k]
        v = float(f.get(k, 0.0))
        if lo <= v <= hi:
            continue
        w = abs(model["coef"][i])
        side = "less" if v < lo else "more"
        out.append({"measure": k, "value": round(v, 3), "band": [round(lo, 3), round(hi, 3)], "weight": round(w, 3),
                    "says": f"{WORDS.get(k, k)}: {side} than what he loves (his band {lo:.2f}-{hi:.2f}, this {v:.2f})"})
    return sorted(out, key=lambda r: -r["weight"])[:top]


def main(argv):
    cmd = argv[0] if argv else "help"
    if cmd == "train":
        m = train()
        h, t, wm = m["held_out"], m["trained_on"], m["within_move"]
        ab, fp = wm.get("ab_votes") or {}, wm["family_pairs"]
        print(json.dumps({"schema": 1, "status": "pass",
                          "summary": f"owner judge: learned from {t['library']} library clips he rated ({t['library_loved']} loved) and "
                                     f"{t['pieces']} kit pieces he judged ({t['pieces_kept']} kept, {t['families']} families); held out: "
                                     f"library AUC {h['library_auc']}, unseen move families AUC {h['unseen_family_auc']}. Versions of one "
                                     f"move: his A/B votes - score {ab.get('score')}, artifacts {ab.get('artifacts')} ({ab.get('votes', 0)} "
                                     f"votes); his pieces of one family - score {fp['score']}, artifacts {fp['artifacts']} "
                                     f"({fp['pairs']} pairs). It ranks, never decides",
                          "next_action": "none - proceed", "model": MODEL.replace(os.sep, "/"), "within_move": wm}))
        return 0
    if cmd in ("score", "gaps", "artifacts") and len(argv) >= 2:
        model = load()
        for p in argv[1:]:
            with open(p, encoding="utf-8") as fh:
                c = json.load(fh)
            row = {"clip": p, "score": round(score(c, model), 3)}
            if cmd == "gaps":
                row["gaps"] = gaps(c, model)
            if cmd == "artifacts":
                cost, rows = artifacts(c, model)
                row.update(artifact_cost=round(cost, 4), artifacts=rows)
            print(json.dumps(row))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
