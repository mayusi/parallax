"""autoloop.py — kit anim auto: the pipeline makes a sword move gate-clean and clean ON ITS OWN, as close to its design as
it can (the owner, 2026-11-28: "We have to be able to perfect animations without doing all this BS ... You need to figure
out the way" - then "Build it"). He is never the optimizer: no taps, no rounds; he sees one finished move.

What it may change, and why (measured on HIS OWN orderings, owner_judge.within_move, 2026-11-28):
  - the learned judge's score orders versions of one move like a coin (his A/B votes 0.49, his pieces of one family
    0.50): it rewards "the statistics of what he loves", the route he rejected. The loop never uses it.
  - JITTER - a joint's turning or sliding shaking more than anything he loved and kept - orders them (his A/B votes 0.99
    where the versions differ, his pieces 0.56, never inverted). The loop removes jitter.
  - the GATES (the move's dossier from its real source, the feet, pops, the blade's path...) are hard: a failing build is
    never kept and never loosened.
  - everything else - how wide, how low, how far, how fast - is TASTE, which nothing he judged predicts. The loop keeps
    the move's DESIGN (neutral efforts, proc_blade.TASTE_DEFAULT - the stance he called "great" - and the builder's
    footwork) and pays for every drift from it (DRIFT_COST), so it never wanders into a look nobody chose.

  1. THE DESIGN first: gate-clean and without jitter, it IS the answer (nothing changed, nothing to claim).
  2. GENERATE WIDE: proc_blade builds over the knobs (the four efforts, the taste axes, the footwork), half spread wide,
     half round the design, each through every candidate gate (proc_candidates.gate).
  3. REPAIR: each of the best few gate-clean builds is walked back toward the design (halving the step: the clean
     setting nearest the design on that line), then nudged; a change is kept only when it passes and ranks better.
  4. REPORT: the best build beside the design and beside what the pipeline built before (taste_session.base_efforts:
     the first gate-clean efforts of a spread), each one's drift, the knobs moved, the jitter left, the gates that
     refused most, and the GENERATOR GAPS - jitter in nearly every gate-clean build, which no setting removes: fix those
     in the generator, for every move at once. Rendered on his rig -> build/auto/<Name>/run_<K>/. Look at it before he does.

    python kit/anim/autoloop.py <Name> --dossier <move> [--blade <gesture>] [--intent calm|proper|aggressive]
                                [--budget 120] [--seed 1] [--no-render]
"""
import copy
import datetime
import json
import os
import sys
from collections import Counter

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

EFFORTS = ("time", "weight", "space", "flow")
# the knobs the search turns and how far (inside the taste session's ranges); the design sits inside every range
KNOBS = {"stance_width": (1.0, 2.0), "crouch": (-0.15, 0.2), "step": (0.8, 1.4), "snap": (0.7, 1.4), "hold": (0.6, 1.5),
         "turn": (-10.0, 20.0), "follow": (0.6, 1.6)}
FOOTWORK = ("planted", "turning")
DRIFT_COST = 0.02         # the cost of one knob moved across its whole range (one joint wholly over the top of his band
#                           costs 1/12 = 0.083: removing a jitter is worth a long way from the design, taste is not)
NUDGE = 0.12              # a refine step: this share of a knob's range (and of the efforts' -1..1)
LOCAL = 2.5               # the wide stage's local half: nudges this many times larger round the design
WIDE_SHARE = 0.5          # of the budget, the wide stage
REPAIR_STEPS = 5          # halvings of the line from a clean build back toward the design
KEEP = 4                  # the best clean builds repaired and refined
GENERATOR_SHARE = 0.75    # a jitter in at least this share of the gate-clean builds is the generator's, not a setting's


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status != "fail" else 1


def flag(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


def design_taste():
    """the builder's own taste (every knob's design value)"""
    import proc_blade as PB
    t = {k: PB.TASTE_DEFAULT[k] for k in KNOBS}
    t["stance_width"] = PB.STANCE_WIDTH if t["stance_width"] is None else t["stance_width"]
    return t


def sample(n, seed):
    """n settings spread over the efforts (the candidates' round-0 spread) and the knobs (a Latin hypercube)"""
    if n <= 0:
        return []
    import proc_candidates as PC
    rs = np.random.default_rng(seed)
    effs = PC.genomes_round0(n, seed)
    cols = {k: rs.permutation((np.arange(n) + rs.uniform(0.2, 0.8, n)) / n) for k in KNOBS}
    out = []
    for i in range(n):
        taste = {k: round(float(lo + cols[k][i] * (hi - lo)), 3) for k, (lo, hi) in KNOBS.items()}
        out.append({"efforts": {k: round(float(effs[i][k]), 3) for k in EFFORTS}, "taste": taste,
                    "footwork": FOOTWORK[int(rs.integers(len(FOOTWORK)))]})
    return out


def nudge(st, rs, scale=1.0):
    """one step from a setting: every knob and effort moved a little (scale x NUDGE of its range), the footwork kept"""
    nt = copy.deepcopy(st)
    for k, (lo, hi) in KNOBS.items():
        nt["taste"][k] = round(float(np.clip(st["taste"][k] + rs.normal(0, scale * NUDGE * (hi - lo)), lo, hi)), 3)
    for k in EFFORTS:
        nt["efforts"][k] = round(float(np.clip(st["efforts"][k] + rs.normal(0, scale * NUDGE * 2.0), -1.0, 1.0)), 3)
    return nt


def blend(design, st, t):
    """the setting a share t of the way from the design to st (st's footwork)"""
    return {"efforts": {k: round(design["efforts"][k] + t * (st["efforts"][k] - design["efforts"][k]), 3) for k in EFFORTS},
            "taste": {k: round(design["taste"][k] + t * (st["taste"][k] - design["taste"][k]), 3) for k in KNOBS},
            "footwork": st["footwork"]}


def drift(st, design):
    """how far a setting is from the design: each knob in shares of its range, each effort in shares of -1..1, a
    different footwork half a range (the straight-line length of all of it)"""
    d2 = sum(((st["taste"][k] - design["taste"][k]) / (hi - lo)) ** 2 for k, (lo, hi) in KNOBS.items())
    d2 += sum(((st["efforts"][k] - design["efforts"][k]) / 2.0) ** 2 for k in EFFORTS)
    d2 += 0.25 if st["footwork"] != design["footwork"] else 0.0
    return float(np.sqrt(d2))


def moved(st, design, top=4):
    """the knobs a setting moved furthest from the design, in words"""
    rows = [(abs(st["taste"][k] - design["taste"][k]) / (hi - lo), f"{k} {design['taste'][k]:g} -> {st['taste'][k]:g}")
            for k, (lo, hi) in KNOBS.items()]
    rows += [(abs(st["efforts"][k] - design["efforts"][k]) / 2.0, f"{k} effort {design['efforts'][k]:g} -> {st['efforts'][k]:g}")
             for k in EFFORTS]
    if st["footwork"] != design["footwork"]:
        rows.append((0.5, f"footwork {design['footwork']} -> {st['footwork']}"))
    return [w for s, w in sorted(rows, key=lambda r: -r[0]) if s >= 0.02][:top]


def builder(d, name, st, intent):
    """one proc_blade build of a setting -> (clip, gate ok, the gates' reasons)"""
    import proc_blade as PB
    import proc_candidates as PC
    c, b = PB.build(d, {**st["efforts"], "arms": PB.HABITS[0]}, name, intent=intent, footwork=st["footwork"], taste=st["taste"])
    ok, why, _w = PC.gate(c, d, b, "technique")
    return c, bool(ok), why


def _score_row(c, ok, why, st, model, design):
    import owner_judge as OJ
    row = {"settings": st, "ok": bool(ok), "why": list(why)[:2]}
    if ok:
        cost, over = OJ.artifacts(c, model)
        dr = drift(st, design)
        row.update(artifacts=round(cost, 4), over=over, drift=round(dr, 3), rank=round(cost + DRIFT_COST * dr, 5), clip=c)
    return row


def evaluate(make, st, model, design):
    """-> {settings, ok, why, artifacts, over, drift, rank, clip}: one build through the gates, its jitter and drift"""
    c, ok, why = make(st)
    return _score_row(c, ok, why, st, model, design)


def next_run(name, root):
    folder = os.path.join(root, name)
    ks = [int(f[4:]) for f in (os.listdir(folder) if os.path.isdir(folder) else []) if f.startswith("run_") and f[4:].isdigit()]
    return max(ks, default=0) + 1


def refusals(rows):
    """the gates that refused most, by name (a reason's first two words: 'dossier: blade_path')"""
    return [f"{w} ({n})" for w, n in Counter(" ".join(r["why"][0].split(" ")[:2]) for r in rows
                                             if not r["ok"] and r["why"]).most_common(3)]


def generator_gaps(good):
    """-> [{measure, share, says}]: the jitters in at least GENERATOR_SHARE of the gate-clean builds (no setting removes
    them: the generator makes them)"""
    n = len(good)
    seen = Counter(o["measure"] for r in good for o in r["over"])
    says = {o["measure"]: o["says"] for r in good for o in r["over"]}
    return [{"measure": k, "share": round(v / n, 2), "says": says[k]} for k, v in seen.most_common()
            if n and v / n >= GENERATOR_SHARE]


def search(make, design, model, budget, seed, base_row=None):
    """generate wide, repair toward the design, refine -> (every row built, the gate-clean rows by rank)"""
    rs = np.random.default_rng(seed + 1000)
    budget = max(0, int(budget))
    if budget == 0:
        good = [base_row] if base_row and base_row["ok"] else []
        return [], good
    wide_n = min(budget, max(1, int(round(budget * WIDE_SHARE))))
    local_n = wide_n // 2
    spread_n = wide_n - local_n
    starts = sample(spread_n, seed) + [nudge(design, rs, LOCAL) for _ in range(local_n)]
    rows = [evaluate(make, st, model, design) for st in starts]
    clean = [r for r in rows if r["ok"]] + ([base_row] if base_row and base_row["ok"] else [])
    best = sorted(clean, key=lambda r: r["rank"])[:KEEP]
    left = max(0, budget - len(starts))
    for j, b in enumerate(list(best)):                     # test design's footwork first if footwork drifted
        if left <= 0:
            break
        if b["settings"]["footwork"] != design["footwork"]:
            cand = evaluate(make, {**copy.deepcopy(b["settings"]), "footwork": design["footwork"]}, model, design)
            rows.append(cand)
            left -= 1
            if cand["ok"] and cand["rank"] < best[j]["rank"]:
                best[j] = cand
    for j, b in enumerate(list(best)):                     # walk each back toward the design (halving)
        lo, hi = 0.0, 1.0
        for _ in range(REPAIR_STEPS):
            if left <= 0:
                break
            mid = (lo + hi) / 2.0
            cand = evaluate(make, blend(design, b["settings"], mid), model, design)
            rows.append(cand)
            left -= 1
            if cand["ok"] and cand["rank"] <= best[j]["rank"]:
                hi, best[j] = mid, cand
            else:
                lo = mid
    i = 0
    while left > 0 and best:                               # then small nudges
        j = i % len(best)
        cand = evaluate(make, nudge(best[j]["settings"], rs), model, design)
        rows.append(cand)
        left, i = left - 1, i + 1
        if cand["ok"] and cand["rank"] < best[j]["rank"]:
            best[j] = cand
    good = [r for r in rows if r["ok"]] + ([base_row] if base_row and base_row["ok"] else [])
    return rows, sorted(good, key=lambda r: r["rank"])


def run(name, dossier, gesture=None, intent=None, budget=120, seed=1, model=None, render=True, root=None, make=None,
        old_pick=True):
    """the whole loop -> its report (written beside the best build)"""
    import owner_judge as OJ
    import proc_dossier as DS
    import taste_session as TS
    d = DS.require(dossier) if isinstance(dossier, str) else dossier
    if gesture:
        mf = d["build"].get("move_file")
        mf_sw = None
        if mf and os.path.isfile(mf):
            with open(mf, encoding="utf-8") as fh:
                mf_sw = json.load(fh).get("sword")
        sw = d["build"].get("sword") or mf_sw or {}
        d = {**d, "build": {**d["build"], "gestures": {"*": gesture}, "sword": sw}}
    how = "given"
    if model is None:
        model, how = OJ.fresh()
    root = root or os.path.join(os.environ.get("KIT_BUILD", "build"), "auto")
    k = next_run(name, root)
    out = os.path.join(root, name, f"run_{k}")
    os.makedirs(out, exist_ok=True)
    tag = f"{name}Auto{k}"
    make = make or (lambda st: builder(d, tag, st, intent))
    # THE DESIGN: neutral efforts, the builder's taste, the builder's own footwork (read off its single build)
    design = {"efforts": {e: 0.0 for e in EFFORTS}, "taste": design_taste(), "footwork": None}
    c0, ok0, why0 = make({**design, "footwork": None})
    design["footwork"] = (c0.get("source") or {}).get("footwork") or "planted"
    base = _score_row(c0, ok0, why0, design, model, design)
    rows, good = [base], [base] if base["ok"] else []
    clean_design = base["ok"] and base["artifacts"] == 0.0
    if not clean_design:
        built, good = search(make, design, model, budget, seed, base)
        rows += built
    if not good:
        return {"status": "fail", "name": name, "built": len(rows), "why": [r["why"] for r in rows[:5]]}
    top = good[0]
    before = None
    if old_pick and not clean_design:                       # what the pipeline built before: the first clean efforts of a spread
        eff, _c, _f = TS.base_efforts(d, tag, {}, intent)
        if eff is not None:
            st = {"efforts": {e: round(float(eff[e]), 3) for e in EFFORTS}, "taste": design_taste(), "footwork": design["footwork"]}
            before = {"settings": st, "drift": round(drift(st, design), 3), "moved": moved(st, design)}

    def brief(r):
        return {"settings": r["settings"], "artifacts": r["artifacts"], "drift": r["drift"], "rank": r["rank"],
                "moved": moved(r["settings"], design), "jitter": [o["says"] for o in r["over"][:5]]}
    report = {"schema": 1, "name": name, "run": k, "dossier": d.get("name"), "gesture": gesture, "intent": intent,
              "made": datetime.date.today().isoformat(), "seed": seed, "budget": budget,
              "ranks_by": f"jitter over the top of what he loved and kept + {DRIFT_COST} x drift from the design, gate-clean "
                          "only; the judge's score is never used (it orders versions like a coin: within_move)",
              "judge": {"how": how, "within_move": model.get("within_move"), "trained_on": model.get("trained_on")},
              "built": len(rows), "gate_clean": len(good), "refused_most": refusals(rows),
              "design": ({**brief(base), "clean": clean_design} if base["ok"] else {"settings": design, "failed": base["why"]}),
              "best": {**brief(top), "is_design": top is base}, "before": before,
              "generator_gaps": generator_gaps(good), "runners_up": [brief(r) for r in good[1:4]]}
    path = os.path.join(out, "best.clip.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(top["clip"], fh)
    report["best"]["clip"] = path.replace(os.sep, "/")
    if render:
        report["best"]["gif"] = _render(path, out, "best")
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=1)
    report["path"] = os.path.join(out, "report.json").replace(os.sep, "/")
    return report


def _render(clip_path, out, cid):
    import proc_picks as PP
    import taste_session as TS
    frames, _fid = PP.render({"id": cid, "clip": clip_path}, os.path.join(out, "look"), ("--views", "3"), size=TS.RENDER_SIZE)
    if frames is None:
        return None
    with open(clip_path, encoding="utf-8") as fh:
        c = json.load(fh)
    return TS.gif_of(frames, c, os.path.join(out, f"{cid}.gif")).replace(os.sep, "/")


def say(rep):
    """the report in one line"""
    b, dz, gg, bf = rep["best"], rep["design"], rep["generator_gaps"], rep.get("before")
    if b.get("is_design") and dz.get("clean"):
        return (f"anim auto {rep['name']} run {rep['run']}: the design itself is gate-clean with no jitter over the top of what "
                "he loves - nothing to change (taste stays the design's)")
    head = (f"the design failed {', '.join(dz['failed'][:1])}" if "failed" in dz else f"the design had jitter {dz['artifacts']}")
    got = f"the nearest clean build: drift {b['drift']} ({'; '.join(b['moved']) or 'nothing moved'}), jitter {b['artifacts']}"
    was = f"; before, the pipeline built drift {bf['drift']} ({'; '.join(bf['moved'][:2])})" if bf else ""
    gen = ("; generator gaps (in nearly every build - fix the generator): " + "; ".join(g["says"] for g in gg[:2])) if gg else ""
    return (f"anim auto {rep['name']} run {rep['run']}: {head}; of {rep['built']} builds {rep['gate_clean']} gate-clean - "
            f"{got}{was}{gen}")


def main(argv):
    if not argv or argv[0].startswith("--"):
        print(__doc__)
        return 1
    name = argv[0]
    dossier = flag(argv, "--dossier")
    if not dossier:
        return emit("fail", "anim auto: name the move's dossier (--dossier <move>)", "lune run kit anim auto <Name> --dossier <move>")
    try:
        budget = int(flag(argv, "--budget", 120))
        seed = int(flag(argv, "--seed", 1))
    except ValueError as e:
        return emit("fail", f"anim auto: invalid integer option ({e})",
                    "lune run kit anim auto <Name> --dossier <move> --budget 120 --seed 1")
    rep = run(name, dossier, flag(argv, "--blade"), flag(argv, "--intent"), budget,
              seed=seed, render="--no-render" not in argv)
    if rep.get("status") == "fail":
        return emit("fail", f"anim auto {name}: none of {rep['built']} builds passed the gates ({rep['why'][:2]})",
                    "read the gates' reasons; the move's dossier or gesture may need its own fix")
    b = rep["best"]
    return emit("pass", say(rep), f"look at {b.get('gif') or b['clip']} before the owner sees it", report=rep["path"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
