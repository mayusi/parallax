"""taste_session.py — THE OWNER'S TASTE SESSION (his pick 2026-11-28 from the animation idea branches, D1 in
board/plans/2026-11-28-anim-idea-branches.md): ten minutes of blind A/B pairs of ONE move, one thing changed in each pair;
he taps the better one, and the generator learns his value on each axis. His verdicts are few and coarse (the taste model
waits for 20 scored pieces); thirty taps carry more signal than a week of verdicts, and he is never asked to rate the
library again.

  make   the move's BASE build (the axes at his profile's values, else the builder's own) and, per axis, a LOW and a HIGH
         version with only that axis moved (proc_blade.TASTE_DEFAULT: stance_width, crouch, step, snap, hold, turn,
         follow; footwork planted / turning). Every version passes the candidate gates (proc_candidates.gate) - one that
         fails tries half the move, then is left out and SAID. Each is rendered on his rig (look_r6, dark blade, 360 px)
         as a real-time gif of the front three-quarter and the side only (2026-11-26: he judges from the front), no
         label that says which is which. A pairwise manifest (pairwise.py, "kind": "taste") lists the pairs: per axis
         low-base, base-high, low-high.
  serve  the blind A/B page (pairwise.serve): a pair at a time, A / B / about the same, every tap saved at once in
         assets/animations/verdicts.json "pairwise" (clip "taste:<Name>:s<K>:<axis>").
  learn  per axis, the value his taps favour (wins + half the ties over the times shown; CLEAR only when it won at least
         two decisive taps and two thirds of them) -> assets/animations/taste/profile.json (per kind: "blade"), with his
         taps counted; the next session starts from it, the step halved where the middle value won, kept where an end
         did. kit anim candidates --taste builds on its CLEAR values.

REJECTED by the owner 2026-11-28, 1/10 (kit/knowledge/vault/anim/verdicts/taste-session--2026-11-28.md): `make`
and `serve` REFUSE on the command line (B6 of board/plans/2026-11-28-anim-pipeline-deep-dive.md); `learn` and `profile`
still read the taps already saved, and make() / plan() stay importable.

    python kit/anim/taste_session.py learn <Name> [--session K]
    python kit/anim/taste_session.py profile [--kind blade]
"""
import datetime
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

TASTE_DIR = os.path.join("assets", "animations", "taste")
PROFILE = os.path.join(TASTE_DIR, "profile.json")
KIND = "blade"
# axis -> what he would say changed, how a step moves it ("x" = times, "+" = plus), the first session's step, its range
AXES = {
    "stance_width": ("how wide the feet stand", "+", 0.4, (0.8, 2.4)),
    "crouch": ("how low the body sits", "+", 0.12, (-0.3, 0.3)),
    "step": ("how far the lunge travels (the front foot and the body)", "x", 1.33, (0.5, 1.8)),
    "snap": ("how fast the cut snaps (lower = faster)", "x", 1.33, (0.5, 2.0)),
    "hold": ("how long the finish is held", "x", 1.7, (0.3, 2.5)),
    "turn": ("how far the body turns through the cut", "+", 15.0, (-35.0, 35.0)),
    "follow": ("how loose the limbs trail", "x", 1.5, (0.3, 2.0)),
    "footwork": ("the feet planted, or the stance turning with the body", "choice", None, ("planted", "turning")),
}
NEUTRAL = {"time": 0.0, "weight": 0.0, "space": 0.0, "flow": 0.0}


REFUSED = ("taste: REFUSED - the owner rejected the taste session 1/10 (2026-11-28): \"I'm not gonna do this for every "
           "animation we make ... We have to be able to perfect animations without doing all this BS\" "
           "(kit/knowledge/vault/anim/verdicts/taste-session--2026-11-28.md). learn and profile still read the "
           "taps already saved")
REFUSED_NEXT = ("never put a tapping page in front of him: build the move from its sources and show him the finished one - "
                'lune run kit anim <Name>, then lune run kit verdict anim <Name> <0-10> "<his words>"')


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status != "fail" else 1


def flag(argv, name, default=None):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else default


# ---------------------------------------------------------------- the profile
def load_profile(path=None):
    try:
        with open(path or PROFILE, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"about": "the owner's taste per axis, learned from his blind A/B taps (kit/anim/taste_session.py)",
                "kinds": {}}


def base_values(profile=None, kind=KIND):
    """-> {axis: (value, step)}: his profile's values where he has one, else the builder's own and the first step"""
    import proc_blade as PB
    have = ((profile or load_profile()).get("kinds") or {}).get(kind, {}).get("axes", {})
    out = {}
    for ax, (_, how, step, rng) in AXES.items():
        own = PB.TASTE_DEFAULT[ax]
        if ax == "stance_width" and own is None:
            own = PB.STANCE_WIDTH
        if ax == "footwork":
            own = own or "planted"
        row = have.get(ax) or {}
        out[ax] = (row.get("value", own), row.get("step", step))
    return out


def clear_taste(profile=None, kind=KIND):
    """-> the taste dict proc_blade.build takes: only the axes he made CLEAR (an unclear axis stays the builder's own)"""
    have = ((profile or load_profile()).get("kinds") or {}).get(kind, {}).get("axes", {})
    return {ax: row["value"] for ax, row in have.items() if row.get("clear") and ax in AXES}


def moved(ax, value, step, sign):
    """one step of an axis away from `value` (sign -1 low, +1 high), inside its range"""
    _, how, _, rng = AXES[ax]
    v = value * (step ** sign) if how == "x" else value + sign * step
    return round(min(max(v, rng[0]), rng[1]), 4)


# ---------------------------------------------------------------- make
def plan(axes=None, profile=None):
    """-> (base taste, [(clip id, axis, version, value)]): the base, then per axis its low and high (footwork: the other
    choice). Pure: what is built, nothing built"""
    base = base_values(profile)
    taste = {ax: v for ax, (v, _) in base.items()}
    rows = [("base", None, "base", None)]
    for ax in (axes or list(AXES)):
        if ax not in AXES:
            raise ValueError(f"taste: no axis {ax!r} - one of {', '.join(AXES)}")
        value, step = base[ax]
        if AXES[ax][1] == "choice":
            other = [c for c in AXES[ax][3] if c != value][0]
            rows.append((f"{ax}-other", ax, "other", other))
            continue
        for version, sign in (("low", -1), ("high", 1)):
            v = moved(ax, value, step, sign)
            if v != value:
                rows.append((f"{ax}-{version}", ax, version, v))
    return taste, rows


def build_one(d, name, taste, intent, efforts=None):
    import proc_blade as PB
    import proc_candidates as PC
    fw = taste.get("footwork")
    t = {k: v for k, v in taste.items() if k != "footwork"}
    c, b = PB.build(d, {**(efforts or NEUTRAL), "arms": PB.HABITS[0]}, name, intent=intent, footwork=fw, taste=t)
    ok, why, _warn = PC.gate(c, d, b, "technique")
    return c, ok, why


def base_efforts(d, name, taste, intent, tries=24, seed=7):
    """-> (efforts, clip, failures): the efforts every version of the session is made at - the move's own (neutral) when
    its base passes the candidate gates, else the first of a spread of efforts (the candidates' own round-0 spread)
    whose base does; a session never loosens a gate (2026-11-28: the katana kesa at neutral efforts ran its blade 57.7
    deg off its line, its dossier allows 45)"""
    import proc_candidates as PC
    failures = []
    for eff in [dict(NEUTRAL)] + [{k: g[k] for k in NEUTRAL} for g in PC.genomes_round0(tries, seed)]:
        c, ok, why = build_one(d, name, taste, intent, eff)
        if ok:
            return eff, c, failures
        failures.append({"efforts": eff, "why": why[:2]})
    return None, None, failures


GIF_HEIGHT = 380         # a view's height in a version's gif, px (the body, not the blade's whole sweep, fills it)
RENDER_SIZE = 720        # the renders behind it (look_r6 --size), so the crop stays sharp


def body_box(frames_dir, frames, view):
    """the box the rig's coloured blocks fill over the whole clip in one view, with room round it for the hands and the
    blade near the body -> (x0, y0, x1, y1). A look frames the blade's whole sweep and left the body ~80 px tall: too
    small to tell one stance from another (2026-11-28)"""
    from PIL import Image
    box = None
    im = None
    for f in frames[::3]:
        im = Image.open(os.path.join(frames_dir, f"{view}_{f:04d}.png")).convert("RGB")
        b = im.convert("HSV").getchannel("S").point(lambda x: 255 if x > 90 else 0).getbbox()
        if b:
            box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    if im is None:
        return (0, 0, 1, 1)
    if box is None:
        return (0, 0, im.width, im.height)
    w, h = box[2] - box[0], box[3] - box[1]
    px, py = int(0.45 * w), int(0.18 * h)
    return (max(0, box[0] - px), max(0, box[1] - py), min(im.width, box[2] + px), min(im.height, box[3] + int(0.08 * h)))


def gif_of(frames_dir, clip, path, views=("three-quarter", "side")):
    """the version as a real-time gif: the front three-quarter and the side, each cropped to the body's own space over
    the clip and scaled to one height (R6 parts are one size, so a wider stance still reads wider), the Hit held - and
    NO words that say which version it is (a blind pick)"""
    from PIL import Image
    import proc_picks as PP
    with open(os.path.join(frames_dir, "look.json"), encoding="utf-8") as fh:
        info = json.load(fh)
    frames, have = info["frames"], info["views"]
    use = [v for v in views if v in have] or have[:2]
    boxes = {v: body_box(frames_dir, frames, v) for v in use}
    hit = next((e["t"] for e in clip.get("events", []) if e.get("name") == "Hit"), None)
    hit_f = int(round(hit * 60)) if hit is not None else None
    step = PP.frame_step(clip)
    picks = list(range(0, len(frames), step))
    base = PP.real_time_ms(len(picks), step)
    tiles, durs = [], []
    for n_, k in enumerate(picks):
        f = frames[k]
        ims = []
        for v in use:
            im = Image.open(os.path.join(frames_dir, f"{v}_{f:04d}.png")).convert("RGB").crop(boxes[v])
            ims.append(im.resize((max(1, int(im.width * GIF_HEIGHT / im.height)), GIF_HEIGHT), Image.LANCZOS))
        tile = Image.new("RGB", (sum(i.width for i in ims) + 6 * (len(ims) - 1), GIF_HEIGHT), (235, 236, 240))
        x = 0
        for im in ims:
            tile.paste(im, (x, 0))
            x += im.width + 6
        tiles.append(tile.convert("P", palette=Image.ADAPTIVE, colors=128))
        durs.append(base[n_] + (PP.FRAME_MS * PP.HIT_HOLD if hit_f is not None and f <= hit_f < f + step else 0))
    durs[-1] += 600                                          # (a breath before it loops)
    tiles[0].save(path, save_all=True, append_images=tiles[1:], duration=durs, loop=0)
    return path


def next_session(name):
    folder = os.path.join(TASTE_DIR, name)
    if not os.path.isdir(folder):
        return 1
    ks = [int(f[len("session_"):-len(".json")]) for f in os.listdir(folder)
          if f.startswith("session_") and f.endswith(".json") and f[len("session_"):-len(".json")].isdigit()]
    return max(ks, default=0) + 1


def make(name, dossier, gesture=None, intent=None, axes=None, jobs=3, render=None):
    """-> the session record (written): its versions, what each changes, the gif of each, the pairs; and the pairwise
    manifest beside it. render: (clip id, clip path, out dir) -> (frames dir, fidelity) | (None, why) - look_r6 by
    default (a test passes its own)"""
    import proc_dossier as DS
    import proc_picks as PP
    d = DS.require(dossier)
    if gesture:
        mf = d["build"].get("move_file")
        mf_sw = None
        if mf and os.path.isfile(mf):
            with open(mf, encoding="utf-8") as fh:
                mf_sw = json.load(fh).get("sword")
        sw = d["build"].get("sword") or mf_sw or {}
        d = {**d, "build": {**d["build"], "gestures": {"*": gesture}, "sword": sw}}
    k = next_session(name)
    out = os.path.join(os.environ.get("KIT_BUILD", "build"), "taste", name, f"session_{k}")
    os.makedirs(os.path.join(out, "look"), exist_ok=True)
    base, rows = plan(axes)
    eff, _, fails = base_efforts(d, f"{name}Taste{k}", base, intent)
    if eff is None:
        raise SystemExit(f"taste: no base build of {name} passes the candidate gates (neutral and {len(fails) - 1} other "
                         f"efforts; first: {fails[0]['why']}) - nothing to compare")
    versions, left_out = {}, []
    for cid, ax, version, value in rows:
        taste = dict(base)
        tried = [None] if ax is None else [value] if AXES[ax][1] == "choice" else [value, round((value + base[ax]) / 2, 4)]
        made = None
        for v in tried:
            if ax is not None:
                taste[ax] = v
            c, ok, why = build_one(d, f"{name}Taste{k}", taste, intent, eff)
            if ok:
                made = (c, v)
                break
        if made is None:
            left_out.append({"version": cid, "axis": ax, "value": value, "why": why[:2]})
            continue
        c, v = made
        path = os.path.join(out, f"{cid}.clip.json")
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(c, fh)
        versions[cid] = {"axis": ax, "version": version, "value": v, "clip": path.replace(os.sep, "/"),
                         "taste": {**base, **({ax: v} if ax else {})}}
    render = render or (lambda cid, clip, look: PP.render({"id": cid, "clip": clip}, look, ("--views", "3"),
                                                          size=RENDER_SIZE))
    with ThreadPoolExecutor(jobs) as ex:
        res = dict(zip(versions, ex.map(lambda cid: render(cid, versions[cid]["clip"], os.path.join(out, "look")), versions)))
    for cid, (frames_dir, fid) in res.items():
        if frames_dir is None:
            left_out.append({"version": cid, "axis": versions[cid]["axis"], "value": versions[cid]["value"],
                             "why": [f"render: {str(fid)[:120]}"]})
            continue
        with open(versions[cid]["clip"], encoding="utf-8") as fh:
            clip = json.load(fh)
        versions[cid]["gif"] = gif_of(frames_dir, clip, os.path.join(out, f"{cid}.gif")).replace(os.sep, "/")
        versions[cid]["fidelity"] = fid
    versions = {cid: v for cid, v in versions.items() if v.get("gif")}
    if "base" not in versions:
        raise SystemExit(f"taste: the base version of {name} could not be rendered - nothing to compare")
    clips, pairs_n = {}, 0
    for ax in [a for a in (axes or list(AXES)) if any(v["axis"] == a for v in versions.values())]:
        mine = {v["version"]: v["gif"] for v in versions.values() if v["axis"] == ax}
        vs = {"base": versions["base"]["gif"], **mine}
        pairs = [[a, b] for a, b in (("low", "base"), ("base", "high"), ("low", "high"), ("base", "other")) if a in vs and b in vs]
        if not pairs:
            continue
        clips[f"taste:{name}:s{k}:{ax}"] = {"reference": versions["base"]["gif"], "versions": vs, "pairs": pairs}
        pairs_n += len(pairs)
    man = {"title": f"Taste: {name} (session {k})", "kind": "taste", "clips": clips}
    os.makedirs(os.path.join(TASTE_DIR, name), exist_ok=True)
    man_path = os.path.join(TASTE_DIR, name, f"session_{k}.pairwise.json")
    with open(man_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(man, fh, indent=1)
    rec = {"schema": 1, "name": name, "session": k, "dossier": dossier, "gesture": gesture, "intent": intent, "kind": KIND,
           "made": datetime.date.today().isoformat(), "base": base, "efforts": eff,
           "axes": {ax: {"says": AXES[ax][0], "values": {v["version"]: v["value"] for v in versions.values() if v["axis"] == ax}}
                    for ax in (axes or list(AXES))},
           "versions": versions, "left_out": left_out, "pairs": pairs_n, "manifest": man_path.replace(os.sep, "/")}
    path = os.path.join(TASTE_DIR, name, f"session_{k}.json")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=1)
    rec["path"] = path.replace(os.sep, "/")
    return rec


# ---------------------------------------------------------------- learn
def session_votes(name, k, votes=None):
    """-> {axis: [(a version, b version, winner version | 'tie')]} for one session's taps"""
    if votes is None:
        import pairwise as PW
        votes = PW.votes()
    pre = f"taste:{name}:s{k}:"
    out = {}
    for v in votes:
        if str(v.get("clip", "")).startswith(pre):
            out.setdefault(v["clip"][len(pre):], []).append((v["a"], v["b"], v["winner"]))
    return out


def preference(taps):
    """[(a, b, winner|'tie')] -> (best version | None, {version: score}, decisive taps, agreeing taps). score = (wins +
    half the ties) over the times shown; CLEAR = the best won >= 2 decisive taps and >= 2/3 of the decisive taps it was in"""
    shown, won = {}, {}
    for a, b, w in taps:
        for x in (a, b):
            shown[x] = shown.get(x, 0) + 1
            won.setdefault(x, 0.0)
        if w == "tie":
            won[a] += 0.5
            won[b] += 0.5
        elif w in (a, b):
            won[w] += 1.0
    if not shown:
        return None, {}, 0, 0
    score = {x: won[x] / shown[x] for x in shown}
    best = max(score, key=lambda x: (score[x], x == "base"))       # (a tie between values: the base stays)
    dec = [(a, b, w) for a, b, w in taps if w != "tie" and best in (a, b)]
    agree = sum(1 for a, b, w in dec if w == best)
    clear = agree >= 2 and agree >= (2 / 3) * len(dec)
    return (best if clear else None), score, len(dec), agree


def learn(name, k, votes=None, profile_path=None):
    """the session's taps -> the profile (written) and the plain words of what he showed -> (profile, [lines])"""
    with open(os.path.join(TASTE_DIR, name, f"session_{k}.json"), encoding="utf-8") as fh:
        rec = json.load(fh)
    taps = session_votes(name, k, votes)
    prof = load_profile(profile_path)
    kind = prof.setdefault("kinds", {}).setdefault(rec.get("kind", KIND), {"axes": {}})
    lines = []
    for ax, a in rec["axes"].items():
        vals = {**{"base": rec["base"][ax]}, **a["values"]}
        t = taps.get(ax, [])
        best, score, dec, agree = preference(t)
        row = kind["axes"].get(ax, {})
        step = row.get("step", AXES[ax][2])
        if not t:
            lines.append(f"{ax} ({AXES[ax][0]}): no taps yet")
            continue
        if best is None:
            lines.append(f"{ax} ({AXES[ax][0]}): no clear preference ({len(t)} tap(s)) - stays {vals['base']}")
            row.update(value=vals["base"], clear=False)
        else:
            if best == "base" and AXES[ax][1] != "choice":
                step = (step ** 0.5) if AXES[ax][1] == "x" else step / 2        # (the middle won: look closer next time)
            lines.append(f"{ax} ({AXES[ax][0]}): {best} = {vals[best]} ({agree} of {dec} decisive tap(s))"
                         + (" - the builder's own value" if best == "base" else ""))
            row.update(value=vals[best], clear=True)
        row.update(step=round(step, 4) if step is not None else None, taps=row.get("taps", 0) + len(t),
                   sessions=sorted(set(row.get("sessions", [])) | {f"{name}/s{k}"}),
                   score={x: round(sc, 3) for x, sc in score.items()})
        kind["axes"][ax] = row
    kind["updated"] = datetime.date.today().isoformat()
    os.makedirs(os.path.dirname(profile_path or PROFILE), exist_ok=True)
    with open(profile_path or PROFILE, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(prof, fh, indent=1)
        fh.write("\n")
    return prof, lines


def latest(name):
    k = next_session(name) - 1
    if k < 1:
        raise SystemExit(f"taste: {name} has no session yet - lune run kit anim taste {name} --dossier <move> [--blade <gesture>]")
    return k


def main(argv):
    cmd = argv[0] if argv else "help"
    if cmd == "profile":
        p = load_profile()
        kind = (p.get("kinds") or {}).get(flag(argv, "--kind", KIND), {})
        rows = [f"{ax}: {r.get('value')} ({'clear' if r.get('clear') else 'not clear'}, {r.get('taps', 0)} tap(s))"
                for ax, r in (kind.get("axes") or {}).items()]
        return emit("pass", "taste profile: " + ("; ".join(rows) if rows else "no taps yet"), "none - proceed", profile=kind)
    if cmd in ("make", "serve"):
        return emit("fail", REFUSED, REFUSED_NEXT)
    if cmd != "learn" or len(argv) < 2:
        print(__doc__)
        return 1
    name = argv[1]
    k = int(flag(argv, "--session", 0) or 0) or latest(name)
    prof, lines = learn(name, k)
    return emit("pass", f"taste {name} session {k}: " + " | ".join(lines),
                "kit anim candidates <Name> ... --taste builds on the clear values (no new session: the owner rejected "
                "the taste session 1/10)", profile=PROFILE.replace(os.sep, "/"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv[1:]))
