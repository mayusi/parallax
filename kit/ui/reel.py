"""reel.py — a screen's GAMEPLAY animation, rendered: the preview shows how a screen arrives (motion strip); a reel shows
what happens in play (a hit, the ghost trail draining, a counter rolling, a low-health pulse) as an animated GIF and a
strip of frames, drawn by the same renderer as the preview (kit/ui/preview.py), from a keyframe script.

    python kit/ui/reel.py <Screen> [--ui assets/ui] [--models src/ui] [--out build/ui/reels]

The script: assets/ui/<Screen>.reel.json
{
  "duration": 3.6, "fps": 20, "viewport": "desktop",
  "crop": [x, y, w, h],               (a 1920x1080 region to show; default the whole screen)
  "scale": 0.5,                       (output scale of the cropped region)
  "tracks": [
    {"node": "Bar.Fill", "prop": "size_x", "ease": "out", "keys": [[0, 0.82], [0.6, 0.82], [0.72, 0.54]]},
    {"node": "Hp", "prop": "text", "keys": [[0, "82"], [0.62, "54"]]},
    ...
  ]
}
"node" matches a node path by suffix ("Bar.Fill" finds "Hud.Health.Bar.Fill"). Props:
  per-instant (the preview's animation hook): alpha, scale, dx, dy, wipe, text (step)
  model (written into a copy of the compiled model per frame): size_x, size_y (the Size scale; a Fill's value),
  color (BackgroundColor3), image_color (ImageColor3), text_color (TextColor3), rotation, transparency (BackgroundTransparency),
  image_alpha (ImageTransparency), visible (step), art (step: "<identity>/<piece>" — a flipbook of pictures),
  grad_offset (the x Offset of its "Band" / "Fx_Burn" UIGradient), fx_alpha (an fx layer's own transparency),
  path_t (a "path" node drawn to that share of its length; a "draw" key adds it by itself)
Every node's runtime fx (the spec's "fx": shimmer, ping, burn_in, split, flicker -> Kit_Fx) is added as tracks by
itself (fx_tracks): the reel draws what Ui.fx plays.
Easing per track: linear | in | out | inout | step. Colours interpolate in RGB.
-> build/ui/reels/<Screen>.gif + <Screen>.reel.png (eight frames). A reel is the designer's statement of the game
code's calls (Ui.bar, Ui.punch, Ui.flash, Ui.counter...): it shows the look of the motion, it does not run the runtime.
"""
import argparse
import concurrent.futures
import copy
import json
import math
import os
import pickle
import shutil
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import preview as P  # noqa: E402
import sound as S  # noqa: E402

SFX_SAMPLE_RATE = S.SAMPLE_RATE

HOOK = {"alpha", "scale", "dx", "dy", "wipe", "text"}
MODEL = {"size_x", "size_y", "color", "image_color", "text_color", "rotation", "transparency", "image_alpha", "visible", "art",
         "grad_offset", "fx_alpha", "path_t"}


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def ease(kind, k):
    k = max(0.0, min(1.0, k))
    if kind == "in":
        return k * k
    if kind == "out":
        return 1 - (1 - k) * (1 - k)
    if kind == "inout":
        return 0.5 - 0.5 * math.cos(math.pi * k)
    if kind == "back":  # out-back (passes the target ~10% and settles: the Ui runtime's 'back')
        c1 = 1.70158
        return 1 + (c1 + 1) * (k - 1) ** 3 + c1 * (k - 1) ** 2
    if kind == "overshoot":  # tactile punchy arrival (~15% overshoot, crisp settle)
        c1 = 2.25
        return 1 + (c1 + 1) * (k - 1) ** 3 + c1 * (k - 1) ** 2
    if kind == "snap_back":  # brief anticipation pull-back -> crisp snap past target -> tight settle
        if k <= 0.0:
            return 0.0
        if k >= 1.0:
            return 1.0
        c1 = 1.70158
        c2 = c1 * 1.525
        if k < 0.5:
            return ((2 * k) ** 2 * ((c2 + 1) * 2 * k - c2)) / 2.0
        return ((2 * k - 2) ** 2 * ((c2 + 1) * (2 * k - 2) + c2) + 2.0) / 2.0
    if kind == "spring_settle":  # damped mechanical spring bounce (needle / heavy card settle)
        if k <= 0.0:
            return 0.0
        if k >= 1.0:
            return 1.0
        zeta, omega = 6.2, 13.5
        def _sp(x):
            return 1.0 - math.exp(-zeta * x) * (math.cos(omega * x) + (zeta / omega) * math.sin(omega * x))
        return _sp(k) / _sp(1.0)
    if kind == "elastic":
        if k in (0.0, 1.0):
            return k
        return 2 ** (-10 * k) * math.sin((k * 10 - 0.75) * (2 * math.pi / 3)) + 1
    if kind == "bounce":
        n1, d1 = 7.5625, 2.75
        if k < 1 / d1:
            return n1 * k * k
        if k < 2 / d1:
            k -= 1.5 / d1
            return n1 * k * k + 0.75
        if k < 2.5 / d1:
            k -= 2.25 / d1
            return n1 * k * k + 0.9375
        k -= 2.625 / d1
        return n1 * k * k + 0.984375
    return k


def hex_rgb(v):
    v = v.lstrip("#")
    return [int(v[i:i + 2], 16) / 255 for i in (0, 2, 4)]


def value_at(track, t):
    keys = sorted(track["keys"], key=lambda kv: kv[0])
    kind = track.get("ease", "linear")
    if t <= keys[0][0]:
        v = keys[0][1]
        return hex_rgb(v) if isinstance(v, str) and v.startswith("#") else v
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            if kind == "step" or isinstance(v0, (str, bool)) and not (isinstance(v0, str) and v0.startswith("#") and len(v0) == 7):
                return v1 if t >= t1 else v0
            k = ease(kind, (t - t0) / max(t1 - t0, 1e-6))
            if isinstance(v0, str) and v0.startswith("#"):
                a, b = hex_rgb(v0), hex_rgb(v1)
                return [a[i] + (b[i] - a[i]) * k for i in range(3)]
            return v0 + (v1 - v0) * k
    v = keys[-1][1]
    return hex_rgb(v) if isinstance(v, str) and v.startswith("#") else v


def find_paths(model, suffix):
    out = []

    def walk(inst, path):
        if path == suffix or path.endswith("." + suffix):
            out.append((path, inst))
        for c in inst.get("Children") or []:
            walk(c, f"{path}.{c.get('Name')}")

    for r in model.get("Children") or []:
        walk(r, r.get("Name"))
    return out


def apply_model(inst, prop, v):
    p = inst.setdefault("Properties", {})
    if prop in ("size_x", "size_y"):
        u = copy.deepcopy((p.get("Size") or {}).get("UDim2") or [[0, 0], [0, 0]])
        u[0 if prop == "size_x" else 1][0] = float(v)
        p["Size"] = {"UDim2": u}
    elif prop == "color":
        p["BackgroundColor3"] = {"Color3": list(v)}
    elif prop == "image_color":
        p["ImageColor3"] = {"Color3": list(v)}
    elif prop == "text_color":  # (a row that turns ink when the selection's swipe lands under it)
        p["TextColor3"] = {"Color3": list(v)}
    elif prop == "rotation":
        p["Rotation"] = float(v)
    elif prop == "transparency":
        p["BackgroundTransparency"] = float(v)
    elif prop == "image_alpha":
        p["ImageTransparency"] = float(v)
    elif prop == "visible":
        p["Visible"] = bool(v)
    elif prop == "grad_offset":  # (an fx band sweeping: the Offset of the node's Band / Fx_Burn gradient)
        for g in inst.get("Children") or []:
            if g.get("ClassName") == "UIGradient" and g.get("Name") in ("Band", "Fx_Burn"):
                g.setdefault("Properties", {})["Offset"] = {"Vector2": [float(v), 0.0]}
    elif prop == "fx_alpha":  # (an fx layer's own transparency, whatever it is: a picture, a text, a fill)
        cls = inst.get("ClassName")
        key = "ImageTransparency" if cls in ("ImageLabel", "ImageButton") else ("TextTransparency" if cls in ("TextLabel", "TextButton") else "BackgroundTransparency")
        p[key] = float(v)
    elif prop == "path_t":  # (a vector line drawn to this share of its length: a "path" node's draw-on)
        p.setdefault("Attributes", {}).setdefault("Attributes", {})["Kit_PathT"] = {"Float64": float(v)}
    elif prop == "art":
        # a FLIPBOOK: swap the picture an image shows ("<identity>/<piece>"; in game: the ImageLabel's Image)
        attrs = p.setdefault("Attributes", {}).setdefault("Attributes", {})
        attrs["KitArt"] = {"String": str(v)}


def set_number(inst, text):
    """a 'number' node (a frame carrying Kit_Digits): show `text` by swapping each cell's picture — the reel's twin of
    Ui.number; cells past the text hide. False when the node is not a number (a label's text is the hook's)"""
    attrs = ((inst.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    digits = (attrs.get("Kit_Digits") or {}).get("String")
    if not digits:
        return False
    text = str(text)
    cells = {c.get("Name"): c for c in inst.get("Children") or []}
    cw = float((attrs.get("Kit_DigitCell") or {}).get("Float64") or (attrs.get("Kit_DigitCell") or {}).get("Int64") or 0)
    align = (attrs.get("Kit_DigitAlign") or {}).get("String") or "center"
    width = attrs.get("Kit_DigitWidth") or {}
    width = float(width.get("Float64") or width.get("Int64") or cw)
    narrow = {}
    for pair in ((attrs.get("Kit_DigitNarrow") or {}).get("String") or "").split(";"):
        if "=" in pair:
            k, _, v = pair.partition("=")
            try:
                narrow[k] = float(v)
            except ValueError:
                pass

    def code_of(ch):
        return ch if ch.isalnum() else f"u{ord(ch)}"

    def adv_of(ch):
        return int(cw * narrow.get(code_of(ch), 1) + 0.5) if narrow else cw

    total = sum(adv_of(ch) for ch in text)  # (Kit_DigitCell is the advance: each cell centres in its slot, as in Ui.number)
    slot = 0
    for i in range(1, max(len(text), len(cells)) + 1):
        cell = cells.get(f"C{i}")
        if not cell:
            continue  # (the reel keeps the compiled cells: lay the node out for its widest text)
        p = cell.setdefault("Properties", {})
        if i <= len(text):
            ch = text[i - 1]
            code = ch if ch.isalnum() else f"u{ord(ch)}"
            p.setdefault("Attributes", {}).setdefault("Attributes", {})["KitArt"] = {"String": f"{digits}_{code}"}
            p["Visible"] = True
            if cw:  # (re-laid like Ui.number: a shorter text re-centres instead of leaving the old slots)
                a_ = adv_of(ch)
                x = slot + (a_ - width) / 2
                slot += a_
                sx, ox = (1, -(total - x)) if align == "right" else (0, x) if align == "left" else (0.5, x - total / 2)
                p["Position"] = {"UDim2": [[sx, ox], [0, 0]]}
        else:
            p["Visible"] = False
    return True


def sync_art(src, dst):
    """copy every piece in assets/ui/art that is newer than its built copy (a re-rendered flipbook, a redrawn piece):
    the reel paints from the built art, and a reel run right after `kit ui spin` showed the OLD frames -> the count copied"""
    import shutil
    n = 0
    if not os.path.isdir(src):
        return 0
    for ident in os.listdir(src):
        sd, dd = os.path.join(src, ident), os.path.join(dst, ident)
        if not os.path.isdir(sd):
            continue
        for f in os.listdir(sd):
            if not f.endswith(".png"):
                continue
            sp, dp = os.path.join(sd, f), os.path.join(dd, f)
            if os.path.isfile(dp) and os.path.getmtime(dp) >= os.path.getmtime(sp):
                continue
            if not os.path.isfile(dp) and not os.path.isdir(dd):
                continue  # (an identity the compiler has not built yet: kit ui makes it)
            if os.path.isfile(dp):
                from PIL import Image  # noqa: PLC0415
                with Image.open(sp) as a_, Image.open(dp) as b_:
                    if a_.size != b_.size:  # (a new size needs the art index too: only kit ui rebuilds it)
                        print(f"reel: {ident}/{f} changed size — run `lune run kit ui` to rebuild the art index", file=sys.stderr)
                        continue
            shutil.copy2(sp, dp)
            n += 1
    return n


MOVE = {"dx", "dy", "scale", "rotation", "size_x", "size_y"}


def nums(tr):
    """a track's numeric keys in time order (a reel file may list them out of order)"""
    return sorted((k for k in tr.get("keys") or [] if isinstance(k[1], (int, float))), key=lambda k: k[0])


def is_gameplay(tr, dur):
    """a value DRIVEN BY PLAY — a tach needle all race long: it keeps moving in 3+ of the reel's 4 quarters (an entrance
    with a spring settle and an exit key moves in two at most, however many keys it has)"""
    keys = nums(tr)
    quarters = {min(3, int(4 * k1[0] / dur)) for k1, k2 in zip(keys, keys[1:]) if k2[1] != k1[1]} if dur > 0 else set()
    return len(keys) >= 6 and len(quarters) >= 3


def is_meter(tr):
    """a size meter DRAINING (a nitro bar, a health loss): the game's timing, not an entrance — a bar that wipes IN
    (grows) is still an entrance"""
    keys = nums(tr)
    return tr.get("prop") in ("size_x", "size_y") and len(keys) >= 2 and keys[-1][1] < keys[0][1]


def entrance(tr, drift=0.8):
    """a track's ENTRANCE: the first unbroken run of moving segments — it ends at the first hold (a segment that does
    not change) or at a slow segment longer than `drift` s (ambient drift, not an entrance) -> (start, settle) or None"""
    keys = nums(tr)
    segs = list(zip(keys, keys[1:]))
    i = 0
    while i < len(segs) and segs[i][1][1] == segs[i][0][1]:
        i += 1
    if i == len(segs):
        return None
    start, settle = segs[i][0][0], segs[i][0][0]
    v_start, moved = segs[i][0][1], 0.0
    while i < len(segs):
        (t0, v0), (t1, v1) = segs[i]
        # (a slow segment AFTER the arrival is drift only when it is small next to the arrival — a big slow tail, like
        # [-600 -> -300 in 0.2 s -> 0 in 1.2 s], is still the entrance)
        # (and a slow creep of a few % of the travel — a slide held while it drifts on — is the HOLD: the piece has arrived)
        if v1 == v0 or (moved > 0 and t1 - t0 > drift and abs(v1 - v0) < 0.25 * moved) or                 (moved > 0 and t1 - t0 >= 0.3 and abs(v1 - v0) < 0.05 * moved):
            break
        settle = t1
        moved = abs(v1 - v_start)
        i += 1
    return (start, settle) if settle > start else None


def is_ambient(tr, dur):
    """an AMBIENT loop or a tiny drift (a sway that comes back, a 0.6% push-in, a slow turn): life, not an entrance"""
    keys = nums(tr)
    if len(keys) < 2:
        return False
    vals = [k[1] for k in keys]
    rng = max(vals) - min(vals)
    span = keys[-1][0] - keys[0][0]
    tiny = {"scale": 0.03, "dx": 10, "dy": 10, "rotation": 5, "alpha": 0.08}.get(tr.get("prop"), 0)
    hold = max([k2[0] - k1[0] for k1, k2 in zip(keys, keys[1:]) if k2[1] == k1[1]] or [0])
    # (a value that comes back is a loop only without a long HOLD between: enter -> hold -> leave is not ambient)
    returns = abs(vals[-1] - vals[0]) <= 0.1 * rng and len(keys) >= 3 and span >= 0.6 * dur and hold < 0.4
    return rng <= tiny + 1e-9 or returns or (tr.get("prop") == "rotation" and len(keys) <= 3 and span >= 0.8 * dur)


def is_pulse(tr):
    """a PULSE TRAIN: the value leaves its rest and comes back to it twice or more (a flare on each beat) — beats, not an
    entrance"""
    keys = nums(tr)
    if len(keys) < 4:
        return False
    vals = [k[1] for k in keys]
    rng = max(vals) - min(vals)
    near = [abs(v - vals[0]) <= 0.05 * max(rng, 1e-9) for v in vals]
    back = sum(1 for a, b in zip(near, near[1:]) if b and not a)  # (returns to the rest after being away)
    return rng > 0 and back >= 2


def is_shake(tr):
    """a shake: 3+ direction flips packed into 0.6 s, or a JOLT — 2 flips inside 0.15 s (a wobbly settle over a long slide
    is not one)"""
    keys = nums(tr)
    flips = [k2[0] for k1, k2, k3 in zip(keys, keys[1:], keys[2:]) if (k2[1] - k1[1]) * (k3[1] - k2[1]) < 0]
    rng = (max(k[1] for k in keys) - min(k[1] for k in keys)) if keys else 0
    at_rest = bool(keys) and abs(keys[-1][1] - keys[0][1]) <= 0.1 * max(rng, 1e-9)  # (a spring SETTLE starts elsewhere)
    jolt = any(flips[j + 1] - flips[j] <= 0.15 for j in range(len(flips) - 1))
    return at_rest and (jolt or any(flips[j + 2] - flips[j] <= 0.6 for j in range(len(flips) - 2)))


def hide_times(tracks):
    """when each node goes out of sight: visible -> false, alpha -> 0, transparency -> 1"""
    out = {}
    for tr in tracks:
        p, keys = tr.get("prop"), sorted(tr.get("keys") or [], key=lambda k: k[0])
        gone = {"visible": lambda v: v is False, "alpha": lambda v: v == 0, "transparency": lambda v: v == 1}.get(p)
        if gone:
            out.setdefault(tr.get("node", ""), []).extend(k2[0] for k1, k2 in zip(keys, keys[1:]) if gone(k2[1]) and not gone(k1[1]))
    return out


def critique(tracks, dur, fps, focus=()):
    """MOTION notes from the reel's own keys (research 2026-10-14: Material 3 motion tokens — entrances ~150-600 ms with
    an ease-out, exits shorter; never linear for UI movement; siblings staggered 2-5 frames; a small overshoot on the hero
    beat; a still moment to READ before the end). Advice, not a gate: a deliberate slam may break a rule"""
    notes = []
    hidden = hide_times(tracks)
    for tr in tracks:
        p, ease = tr.get("prop"), tr.get("ease", "linear")
        node = tr.get("node", "")
        if p not in MOVE or ease == "step":
            continue
        keys = nums(tr)
        if len(keys) < 2:
            continue
        loop = is_ambient(tr, dur) or is_pulse(tr)  # (a slow turn, a sway that comes back, a tiny drift, beats: not an entrance)
        shake = is_shake(tr)
        # (a value DRIVEN BY GAMEPLAY — a tach needle all race long, many keys over most of the reel — is not an entrance;
        # a meter draining at a steady rate is right to be linear)
        if is_gameplay(tr, dur) or is_meter(tr):
            continue
        if ease == "linear" and not loop and not shake:
            notes.append({"node": node, "prop": p, "note": f"{node}.{p} moves LINEAR: use ease out to enter, ease in to leave"})
        en = entrance(tr)
        # (a piece moving until it is hidden — a damage number floating up — floats AWAY: not a slow entrance)
        if en and any(abs(h - en[1]) <= 0.05 for h in hidden.get(node, [])):
            en = None
        if en and not loop and not shake:
            d = en[1] - en[0]
            if d > 0.8:
                notes.append({"node": node, "prop": p, "note": f"{node}.{p} takes {d:.2f} s to settle: entrances read best at 0.15-0.6 s"})
    # siblings that all start together: stagger them
    starts = {}
    for tr in tracks:
        # (slides and fades only: pieces PUNCHING together on one hit, or sharing one shake, are simultaneous on purpose)
        if tr.get("prop") in ("dx", "dy", "alpha") and tr.get("ease") != "step" and not is_shake(tr) and not is_ambient(tr, dur):
            en = entrance(tr)
            if en:
                parent = tr["node"].rsplit(".", 1)[0] if "." in tr["node"] else ""  # (root-level pieces share the root)
                starts.setdefault((parent, tr["prop"], round(en[0] * fps)), set()).add(tr["node"])
    for (parent, p, f), nodes in starts.items():
        if len(nodes) >= 3:
            notes.append({"node": parent, "prop": p, "note": f"{len(nodes)} pieces under {parent} start their {p} on the same frame: stagger them 2-5 frames"})
    # the hero / focus beat: an overshoot gives it weight
    for tr in tracks:
        node = tr.get("node", "")
        if focus and tr.get("prop") == "scale" and any(node == f or node.endswith("." + f) or f.endswith("." + node) for f in focus):
            vals = [k[1] for k in tr.get("keys") or [] if isinstance(k[1], (int, float))]
            rest = vals[-1] if vals else 1
            # (only a hero that ARRIVES by scale: one already on screen at rest that just punches, or a tiny push-in, has no
            # entrance to overshoot)
            # (a 'back' / 'elastic' / 'bounce' / tactile spring ease overshoots by itself, though no key shows it)
            arrives = vals and abs(vals[0] - rest) > 0.05 and not is_ambient(tr, dur) and tr.get("ease") not in (
                "back", "elastic", "bounce", "overshoot", "snap_back", "spring_settle"
            )
            if arrives and not any((v - rest) * (vals[0] - rest) < 0 for v in vals):
                notes.append({"node": tr["node"], "prop": "scale", "note": f"the hero {tr['node']} arrives without an overshoot: pass the rest a little (~3-8%) and settle"})
    # a still moment to read
    last = 0.0
    for tr in tracks:
        en = entrance(tr) if tr.get("prop") in MOVE | {"alpha"} else None
        # (a blink, a loop, a shake, a gameplay-driven value or a meter is not an entrance)
        loop = tr.get("ease") == "step" or is_ambient(tr, dur) or is_pulse(tr) or is_shake(tr) or is_gameplay(tr, dur) or is_meter(tr)
        if en and not loop and en[1] < dur:
            last = max(last, en[1])
    if dur - last < 0.4:
        notes.append({"node": "", "prop": "", "note": f"the last entrance settles {dur - last:.2f} s before the end: leave ~0.5 s still to READ it"})
    return notes


def frame_names(m):
    """a macro's frames: a list, or a template "<id>/<name>_{k}" / "<id>/<name>_f{k:03d}" with "count" (k = 0..count-1)"""
    fr = m.get("frames")
    if isinstance(fr, str):
        return [fr.format(k=k) for k in range(int(m.get("count", 1)))]
    return list(fr or [])


def burst_presets(base):
    """the screen's burst presets (Kit_Burst_<name> = "sprite=..;count=..;...") -> {name: {k: v}}"""
    a = ((base.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    out = {}
    for k, v in a.items():
        if k.startswith("Kit_Burst_"):
            d = {}
            for pair in str((v or {}).get("String") or "").split(";"):
                kk, _, vv = pair.partition("=")
                if kk:
                    d[kk] = vv
            out[k[len("Kit_Burst_"):]] = d
    return out


def burst_parts(p, seed):
    """one burst's particles as Ui.burst flies them (seeded: a reel draws the same film every time)"""
    import random
    rnd = random.Random(seed)
    pair = lambda s, a, b: tuple(float(x) for x in s.split(",")) if s and "," in s else (a, b)  # noqa: E731
    s0, s1 = pair(p.get("speed"), 220, 520)
    z0, z1 = pair(p.get("size"), 12, 30)
    spread, angle, spin = float(p.get("spread", 360)), float(p.get("angle", -90)), float(p.get("spin", 180))
    cols = [c for c in (p.get("colors") or "#ffffff").split(",") if c.startswith("#")] or ["#ffffff"]
    parts = []
    for _ in range(int(float(p.get("count", 14)))):
        a = math.radians(angle + spread * (rnd.random() - 0.5))
        spd = s0 + (s1 - s0) * rnd.random()
        parts.append({"v": (math.cos(a) * spd, math.sin(a) * spd), "size": z0 + (z1 - z0) * rnd.random(),
                      "rot": rnd.random() * 360, "spin": spin * (rnd.random() * 2 - 1), "col": tuple(int(round(c * 255)) for c in hex_rgb(cols[rnd.randrange(len(cols))]))})
    return parts


def burst_frame(im, t, fires, presets):
    """draw every burst alive at time t over a frame (fires: [(t0, origin (x, y), preset name, seed)])"""
    for t0, origin, name, seed in fires:
        p = presets.get(name)
        if not p:
            continue
        life = float(p.get("life", 0.6))
        dt = t - t0
        if dt < 0 or dt > life:
            continue
        k = dt / life
        g = float(p.get("gravity", 900))
        sprite = P.art_image(p.get("art")) if p.get("art") else None
        for q in burst_parts(p, seed):
            x = origin[0] + q["v"][0] * dt
            y = origin[1] + q["v"][1] * dt + 0.5 * g * dt * dt
            sz = max(1, int(q["size"] * ((1 - 0.7 * k) if p.get("shrink", "1") != "0" else 1)))
            alpha = (1 - k) if p.get("fade", "1") != "0" else 1
            if sprite is not None:
                spr = P.tint(sprite.resize((sz, sz), Image.LANCZOS), tuple(int(c) for c in q["col"]), 1 - alpha)
            else:
                spr = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
                ImageDraw.Draw(spr).ellipse([0, 0, sz - 1, sz - 1], fill=tuple(int(c) for c in q["col"]) + (int(255 * alpha),))
            spr = spr.rotate(-(q["rot"] + q["spin"] * dt), expand=True, resample=Image.BICUBIC)
            px_, py_ = int(x - spr.width / 2), int(y - spr.height / 2)
            if 0 <= px_ < im.width - spr.width and 0 <= py_ < im.height - spr.height:
                im.alpha_composite(spr, (px_, py_))
    return im


def visible_at(model, path):
    """is a node shown in this frame's model (itself and every ancestor Visible)"""
    node, parts = None, path.split(".")
    level = model.get("Children") or []
    for name in parts:
        node = next((c for c in level if c.get("Name") == name), None)
        if node is None or (node.get("Properties") or {}).get("Visible") is False:
            return False
        level = node.get("Children") or []
    return True


def burst_nodes(base):
    """[(path, preset, delay)] for every node whose burst fires when it shows"""
    out = []

    def walk(inst, path):
        a = ((inst.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
        if (a.get("Kit_BurstOn") or {}).get("String") == "show":
            out.append((path, (a.get("Kit_BurstPreset") or {}).get("String"), float((a.get("Kit_BurstDelay") or {}).get("Float64") or 0)))
        for c in inst.get("Children") or []:
            walk(c, f"{path}.{c.get('Name')}")

    for r in base.get("Children") or []:
        walk(r, r.get("Name"))
    return out


def expand_macros(tracks, dur):
    """REEL MACROS — the mechanics every reel repeats, one line each (a library of motion MECHANICS, never a look):
      {"macro": "flipbook", "node": N, "frames": [...] | "<id>/<p>_{k}", "count": n, "from": t0, "to": t1, "reverse": false}
          the frames played once, evenly from t0 to t1, holding the last (a drip running, a spin, an iris, a swipe)
      {"macro": "cycle", "node": N, "frames": ..., "fps": 12}   the frames looped all reel long (film grain, a flicker)
      {"macro": "weave", "node": N, "amp": [2, 3], "fps": 12, "seed": 7}   film gate weave: the picture jitters by whole
          pixels at the film's rate (dx and dy, step)
      {"macro": "burst", "node": N, "at": t, "preset": "smash"}   UI particles fly out of the node at t (Ui.burst);
          a node with a "burst" key fires by itself when it shows
    a plain track passes through untouched"""
    import random as _r
    out = []
    for m in tracks:
        kind = m.get("macro")
        if not kind:
            out.append(m)
            continue
        node = m.get("node", "")
        if kind == "burst":  # (UI particles: drawn over the frames by the main loop, not a track)
            continue
        if kind in ("cycle", "weave") and float(m.get("fps", 12)) <= 0:
            out.append({"node": node, "prop": f"macro {kind}: fps must be > 0", "keys": []})
            continue
        if kind == "flipbook":
            fr = frame_names(m)
            if not fr:
                out.append({"node": node, "prop": "art", "ease": "step", "keys": [], "from_macro": "flipbook"})  # (check_tracks: no keys)
                continue
            if m.get("reverse"):
                fr = fr[::-1]
            t0, t1 = float(m.get("from", 0)), float(m.get("to", dur))
            n = max(1, len(fr))
            keys = ([[0, fr[0]]] if t0 > 0 else []) + [[round(t0 + (t1 - t0) * k / n, 4), f] for k, f in enumerate(fr)]
            out.append({"node": node, "prop": "art", "ease": "step", "keys": keys, "from_macro": "flipbook"})
        elif kind == "cycle":
            fr = frame_names(m)
            step = 1.0 / float(m.get("fps", 12))
            n = int(dur / step) + 1
            out.append({"node": node, "prop": "art", "ease": "step", "from_macro": "cycle",
                        "keys": [[round(i * step, 4), fr[i % len(fr)]] for i in range(n)] if fr else []})
        elif kind == "weave":
            amp = m.get("amp", [2, 2])
            ax, ay = (amp, amp) if isinstance(amp, (int, float)) else (amp[0], amp[1])
            rnd = _r.Random(int(m.get("seed", 7)))
            step = 1.0 / float(m.get("fps", 12))
            n = int(dur / step) + 1
            for prop, a_ in (("dx", ax), ("dy", ay)):
                out.append({"node": node, "prop": prop, "ease": "step", "from_macro": "weave",
                            "keys": [[round(i * step, 4), rnd.randint(-max(1, int(round(a_))), max(1, int(round(a_))))] for i in range(n)]})
        else:
            out.append(m)  # (an unknown macro reaches check_tracks: "unknown prop")
    return out


def check_tracks(tracks, base):
    """every problem with a reel's tracks against the compiled model (an empty list: good)"""
    bad = []
    for tr in tracks:
        if tr.get("prop") not in HOOK | MODEL:
            bad.append(f"{tr.get('node')}.{tr.get('prop')}: unknown prop (hook: {', '.join(sorted(HOOK))}; model: {', '.join(sorted(MODEL))})")
        elif not find_paths(base, tr.get("node", "")):
            bad.append(f"{tr.get('node')}: no node with that path suffix")
        elif not tr.get("keys"):
            bad.append(f"{tr.get('node')}.{tr.get('prop')}: no keys")
        elif tr.get("prop") in ("size_x", "size_y") and not all(isinstance(k[1], (int, float)) for k in tr["keys"]):
            bad.append(f"{tr.get('node')}.{tr.get('prop')}: every key must be a number, a share of the parent (0..1)")
        elif tr.get("prop") in ("size_x", "size_y") and any(abs(float(k[1])) > 4 for k in tr["keys"]):
            # (size_x / size_y write the Size SCALE: a key of 694 is a clip 694 times its parent, the drop never shows)
            big = max(abs(float(k[1])) for k in tr["keys"])
            bad.append(f"{tr.get('node')}.{tr.get('prop')}: a key of {big:g} looks like PIXELS; size_x / size_y are a share of the parent "
                       "(0..1): size the node in % and key shares")
    return bad


def parse_fx(enc):
    """Kit_Fx "kind:k=v,k=v;..." -> [(kind, {k: v})]"""
    out = []
    for item in (enc or "").split(";"):
        kind, _, rest = item.partition(":")
        if not kind:
            continue
        v = {}
        for kv in rest.split(","):
            k, _, x = kv.partition("=")
            try:
                v[k] = float(x)
            except ValueError:
                pass
        out.append((kind, v))
    return out


def fx_for(path, enc, dur):
    """the tracks one node's fx play over a reel of `dur` seconds (the same timings as Ui.fx; split / flicker bursts
    from a random seeded by the node's path, so a reel draws the same film every time)"""
    import random
    rnd = random.Random(sum(ord(c) for c in path))
    tracks = []
    for kind, v in parse_fx(enc):
        if kind == "shimmer":
            per, t = v.get("period", 2.6), v.get("delay", 0.0)
            keys = [[0, -1.0]]
            while t < dur:
                keys += [[t, -1.0], [t + per * 0.45, 1.0], [t + per * 0.45 + 0.001, -1.0]]
                t += per
            tracks.append({"node": path + ".Fx_Shimmer", "prop": "grad_offset", "ease": "inout", "keys": keys})
        elif kind == "ping":
            per, t, s_, a_ = v.get("period", 1.6), v.get("delay", 0.0), v.get("scale", 1.12), v.get("alpha", 0.6)
            sk, ak = [[0, 1.0]], [[0, 1.0]]
            while t < dur:
                sk += [[t, 1.0], [t + per * 0.6, s_], [t + per - 0.001, s_]]
                ak += [[t - 0.001 if t > 0 else 0, 1.0], [t, 1 - a_], [t + per * 0.6, 1.0]]
                t += per
            tracks.append({"node": path + ".Fx_Ping", "prop": "scale", "ease": "out", "keys": sk})
            tracks.append({"node": path + ".Fx_Ping", "prop": "fx_alpha", "ease": "out", "keys": ak})
        elif kind == "burn_in":
            d0, d1 = v.get("delay", 0.0), v.get("delay", 0.0) + v.get("dur", 0.6)
            tracks.append({"node": path, "prop": "grad_offset", "ease": "inout", "keys": [[0, -1.0], [d0, -1.0], [d1, 1.0]]})
            tracks.append({"node": path + ".Fx_BurnEdge", "prop": "grad_offset", "ease": "inout", "keys": [[0, -1.0], [d0, -1.0], [d1, 1.0]]})
            tracks.append({"node": path + ".Fx_BurnEdge", "prop": "fx_alpha", "ease": "linear",
                           "keys": [[0, 1.0], [max(0.0, d0 - 0.001), 1.0], [d0, 0.0], [d1, 0.0], [d1 + 0.15, 1.0]]})
        elif kind in ("split", "flicker"):
            every, burst = v.get("every", 3.0 if kind == "split" else 3.5), v.get("dur", 0.14 if kind == "split" else 0.35)
            t = every * (0.7 + rnd.random() * 0.6)
            if kind == "split":
                ka, kb, al = [[0, 0.0]], [[0, 0.0]], [[0, 1.0]]
            else:
                fl = [[0, 1.0]]
            while t < dur:
                f = t
                while f < t + burst:
                    j = rnd.randint(-1, 1)
                    if kind == "split":
                        px = v.get("px", 4)
                        ka.append([f, px + j])
                        kb.append([f, -px - j])
                        al.append([f, 1 - v.get("alpha", 0.55)])
                    else:
                        fl.append([f, 1 - v.get("depth", 0.4) if rnd.random() < 0.5 else 1.0])
                    f += 1 / 30
                if kind == "split":
                    al.append([t + burst, 1.0])
                else:
                    fl.append([t + burst, 1.0])
                t += burst + every * (0.7 + rnd.random() * 0.6)
            if kind == "split":
                for nm, ks in (("Fx_SplitA", ka), ("Fx_SplitB", kb)):
                    tracks.append({"node": f"{path}.{nm}", "prop": "dx", "ease": "step", "keys": ks})
                    tracks.append({"node": f"{path}.{nm}", "prop": "fx_alpha", "ease": "step", "keys": al})
                # (during a burst the piece shows as its copy ON TOP of the ghosts, as Ui.fx does)
                on = [[k[0], 0.0 if k[1] < 1 else 1.0] for k in al]
                tracks.append({"node": f"{path}.Fx_SplitC", "prop": "fx_alpha", "ease": "step", "keys": on})
            else:
                tracks.append({"node": path, "prop": "alpha", "ease": "step", "keys": fl})
    return tracks


def fx_tracks(base, dur, given=()):
    """every node's runtime fx as tracks (a node + prop the reel script already keys is left to the script)"""
    out = []
    taken = {(tr.get("node"), tr.get("prop")) for tr in given}

    def walk(inst, path):
        a = ((inst.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
        enc = (a.get("Kit_Fx") or {}).get("String")
        if enc:
            out.extend(tr for tr in fx_for(path, enc, dur) if (tr["node"], tr["prop"]) not in taken)
        draw = (a.get("Kit_PathDraw") or {}).get("String")
        if draw and (path, "path_t") not in taken:  # (a vector line drawing itself on, as Ui.path does at bind)
            d_, _, w_ = draw.partition(",")
            d_, w_ = float(d_ or 0.6), float(w_ or 0)
            out.append({"node": path, "prop": "path_t", "ease": "out", "keys": [[0, 0.0], [w_, 0.0], [w_ + d_, 1.0]]})
        for c in inst.get("Children") or []:
            walk(c, f"{path}.{c.get('Name')}")

    for r in base.get("Children") or []:
        walk(r, r.get("Name"))
    return out


def frame_state(base, tracks, t):
    """the reel at time t: (the model with the tracks' model properties set, the anim hook the preview draws on top)"""
    model = copy.deepcopy(base)
    hook = {}
    for tr in tracks:
        v = value_at(tr, t)
        for path, inst in find_paths(model, tr["node"]):
            if tr["prop"] == "text" and set_number(inst, v):
                continue  # (a digit-set number: its cells' pictures change, as Ui.number does in game)
            if tr["prop"] in MODEL:
                apply_model(inst, tr["prop"], v)
            else:
                h = hook.setdefault(path, {})
                if tr["prop"] in ("dx", "dy") and tr["prop"] in h:
                    h[tr["prop"]] += v  # (offsets ADD: a gate weave rides on top of a slide, it does not replace it)
                else:
                    h[tr["prop"]] = v

    def anim(path, inst, hook=hook):
        # a node rides on its nearest animated ancestor (dx / dy / alpha / scale of a group move its children)
        st = {}
        node = path
        while node:
            if node in hook:
                for k, v in hook[node].items():
                    if k == "text" and node != path:
                        continue
                    if k in ("dx", "dy"):
                        st[k] = st.get(k, 0) + v
                        if node != path:  # (an ancestor's slide moves the clip it imposes, the node's own does not)
                            st["c" + k] = st.get("c" + k, 0) + v
                    elif k in ("alpha", "scale") and k in st:
                        st[k] *= v
                    else:
                        st.setdefault(k, v)
            node = node.rpartition(".")[0]
        if "text" in st and st["text"] is not None:
            st["text"] = str(st["text"])
        return st or None

    return model, anim


STATE_PROPS = ("Size", "Rotation", "Visible", "BackgroundTransparency", "ImageTransparency", "TextColor3", "BackgroundColor3", "ImageColor3")


def export_states(a, base, tracks, moments):
    """the reel's state at chosen moments, per animated node, as the ENGINE takes it (kit/ui/booth.luau reel mode):
    the model properties the tracks set (Size, Visible, transparencies, colours, the picture's KitArt) and the hooks
    the preview draws on top (dx / dy offsets, scale, alpha, text) — the same numbers this reel's frames are drawn from,
    so an engine capture beside the preview's frame shows only the difference in DRAWING"""
    out = {"schema": 1, "screen": a.screen, "moments": []}
    for t in moments:
        model = copy.deepcopy(base)
        nodes = {}
        for tr in tracks:
            v = value_at(tr, t)
            for path, inst in find_paths(model, tr["node"]):
                st = nodes.setdefault(path, {})
                if tr["prop"] == "text" and set_number(inst, v):
                    st["number"] = str(v)
                    continue
                if tr["prop"] in MODEL:
                    apply_model(inst, tr["prop"], v)
                    st["_model"] = inst
                elif tr["prop"] in ("dx", "dy"):
                    st[tr["prop"]] = st.get(tr["prop"], 0) + float(v)
                elif tr["prop"] == "text":
                    st["text"] = str(v)
                else:
                    st[tr["prop"]] = v
        rows = {}
        for path, st in nodes.items():
            inst = st.pop("_model", None)
            row = {k: v for k, v in st.items()}
            if inst is not None:
                p = inst.get("Properties") or {}
                for k in STATE_PROPS:
                    if k in p:
                        row[k] = p[k]
                art = (((p.get("Attributes") or {}).get("Attributes") or {}).get("KitArt") or {}).get("String")
                if art:
                    row["KitArt"] = art
            rows[path] = row
        out["moments"].append({"t": t, "nodes": rows})
    path = a.states_out or os.path.join(a.out, f"{a.screen}.states.json")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    # the PREVIEW's own frame at each moment (full 1920x1080), to lay beside the engine's capture
    frames_dir = os.path.splitext(path)[0] + "_preview"
    os.makedirs(frames_dir, exist_ok=True)
    for i, t in enumerate(moments, 1):
        model, anim = frame_state(base, tracks, t)
        im, _ = P.draw_viewport(model, 1920, 1080, "desktop", anim)
        im.convert("RGB").save(os.path.join(frames_dir, f"preview_{i:03d}.png"))
    out["preview_frames"] = frames_dir.replace("\\", "/")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=1)
    return emit("pass", f"reel {a.screen}: the state of {len(rows)} animated node(s) at {len(moments)} moment(s) -> {path}",
                "play them in the engine: the booth's reel mode (kit/ui/booth.luau) sets these on the built screen and grabs each moment")


_WORKER_STATE = {}


def _collect_art_names(base, tracks):
    """Collect every KitArt name referenced by the base model or art tracks so caches warm once."""
    names = set()

    def walk(inst):
        a = ((inst.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
        art = (a.get("KitArt") or {}).get("String")
        if art:
            names.add(art)
        for c in inst.get("Children") or []:
            walk(c)

    walk(base)
    for tr in tracks:
        if tr.get("prop") == "art":
            for _, v in tr.get("keys") or []:
                if isinstance(v, str) and v:
                    names.add(v)
    return names


def _prewarm_caches(base, tracks, sw, sh, art_dir, ground_dir=None):
    """Cache decoded static art pieces and pre-scaled backdrop once per process/worker."""
    P.ART_DIR = art_dir
    if ground_dir:
        P.GROUND_DIR = ground_dir
    for art_name in _collect_art_names(base, tracks):
        P.art_image(art_name)
    sa = ((base.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    ident = (sa.get("Kit_Identity") or {}).get("String")
    if ident:
        bg = P.ground_image(ident)
        if bg is not None and (bg.width > sw * 1.1 or bg.height > sh * 1.1):
            # Pre-scale oversized static backdrop once so every frame doesn't repeat a 4K LANCZOS resize
            P._ground_cache[ident] = bg.resize((sw, sh), Image.LANCZOS)


def _worker_init(art_dir, ground_dir, base, tracks, sw, sh, label, crop, out_scale, presets, fires):
    _WORKER_STATE.clear()
    _WORKER_STATE.update({
        "base": base,
        "tracks": tracks,
        "sw": sw,
        "sh": sh,
        "label": label,
        "crop": crop,
        "out_scale": out_scale,
        "presets": presets or {},
        "fires": fires or [],
    })
    _prewarm_caches(base, tracks, sw, sh, art_dir, ground_dir)


def _render_frame_local(t, base, tracks, sw, sh, label, crop, out_scale, presets, fires):
    model, anim = frame_state(base, tracks, t)
    im, _ = P.draw_viewport(model, sw, sh, label, anim)
    if presets and fires:
        live = []
        for t0, who, preset, seed in fires:
            bx = P.ALL_BOXES.get(who) or next((b for k, b in P.ALL_BOXES.items() if k.endswith("." + str(who))), None)
            if bx:
                live.append((t0, (bx[0] + bx[2] / 2, bx[1] + bx[3] / 2), preset, seed))
        if live:
            im = burst_frame(im.convert("RGBA"), t, live, presets)
    im = im.convert("RGB").crop((crop[0], crop[1], crop[0] + crop[2], crop[1] + crop[3]))
    im = im.resize((max(1, int(crop[2] * out_scale)), max(1, int(crop[3] * out_scale))), Image.LANCZOS)
    pal = im.convert("P", palette=Image.ADAPTIVE, colors=255)
    return im, pal


def _worker_render_task(item):
    idx, t = item
    st = _WORKER_STATE
    im, pal = _render_frame_local(
        t, st["base"], st["tracks"], st["sw"], st["sh"], st["label"],
        st["crop"], st["out_scale"], st["presets"], st["fires"],
    )
    return idx, im.size, im.tobytes(), pal.tobytes(), pal.getpalette()


def _state_signature(tracks, t, presets, fires):
    """Hashable snapshot of all track values at time t (returns None if an active burst is flying at t)."""
    if presets and fires:
        for t0, _, name, _ in fires:
            p = presets.get(name)
            if p:
                life = float(p.get("life", 0.6))
                if t0 <= t <= t0 + life:
                    return None
    sig = []
    for tr in tracks:
        v = value_at(tr, t)
        if isinstance(v, list):
            sig.append(tuple(round(float(x), 4) for x in v))
        elif isinstance(v, float):
            sig.append(round(v, 5))
        else:
            sig.append(v)
    return tuple(sig)


def render_frames(base, tracks, n, fps, sw, sh, label, crop, out_scale, art_dir,
                  presets=None, watch=None, fires_init=None, workers=None):
    """Render all `n` frames with static-cache warming, held-frame deduplication, and parallel CPU workers
    (ProcessPoolExecutor -> safe ThreadPoolExecutor/sequential fallback) in deterministic frame order.
    Returns ([(t, rgb_im), ...], [pal_im, ...])."""
    presets = presets or {}
    watch = watch or []
    fires = list(fires_init or [])

    # Fast pre-pass to detect visibility-triggered bursts before dispatching parallel frame workers
    if presets and watch:
        shown = {pth: False for pth, _, _ in watch}
        for i in range(n):
            t = i / fps
            model, _ = frame_state(base, tracks, t)
            for pth, preset, delay in watch:
                v = visible_at(model, pth)
                if v and not shown[pth]:
                    fires.append((t + delay, pth, preset, len(fires) + 1))
                shown[pth] = v

    # Deduplicate identical held frames (zero redraw cost on static pauses / read holds)
    unique_items = []
    frame_map = {}  # frame_idx -> source unique_idx
    sig_to_idx = {}
    for i in range(n):
        t = i / fps
        sig = _state_signature(tracks, t, presets, fires)
        if sig is not None and sig in sig_to_idx:
            frame_map[i] = sig_to_idx[sig]
        else:
            unique_items.append((i, t))
            frame_map[i] = i
            if sig is not None:
                sig_to_idx[sig] = i

    if workers is None or workers <= 0:
        workers = min(os.cpu_count() or 1, 8, max(1, len(unique_items)))
    else:
        workers = max(1, min(workers, len(unique_items)))

    rendered = {}
    # Use ProcessPoolExecutor when multiple unique frames exist and preview.draw_viewport is not monkeypatched
    can_mp = (
        workers > 1
        and len(unique_items) > 2
        and __name__ in ("reel", "__main__")
        and getattr(P.draw_viewport, "__module__", "") == P.__name__
    )
    if can_mp:
        try:
            with concurrent.futures.ProcessPoolExecutor(
                max_workers=workers,
                initializer=_worker_init,
                initargs=(art_dir, P.GROUND_DIR, base, tracks, sw, sh, label, crop, out_scale, presets, fires),
            ) as pool:
                for idx, sz, rgb_b, pal_b, pal_tbl in pool.map(_worker_render_task, unique_items):
                    im = Image.frombytes("RGB", sz, rgb_b)
                    pal = Image.frombytes("P", sz, pal_b)
                    if pal_tbl:
                        pal.putpalette(pal_tbl)
                    rendered[idx] = (im, pal)
        except (AttributeError, pickle.PicklingError, TypeError, RuntimeError, OSError):
            rendered.clear()
            can_mp = False

    if not rendered:
        _prewarm_caches(base, tracks, sw, sh, art_dir, P.GROUND_DIR)
        use_threads = workers > 1 and len(unique_items) > 2 and not (presets and fires) and getattr(P.draw_viewport, "__module__", "") == P.__name__
        if use_threads:
            def _t_task(item):
                idx, t = item
                return idx, _render_frame_local(t, base, tracks, sw, sh, label, crop, out_scale, presets, fires)
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                for idx, pair in pool.map(_t_task, unique_items):
                    rendered[idx] = pair
        else:
            for idx, t in unique_items:
                rendered[idx] = _render_frame_local(t, base, tracks, sw, sh, label, crop, out_scale, presets, fires)

    frames = []
    pals = []
    for i in range(n):
        t = i / fps
        im, pal = rendered[frame_map[i]]
        frames.append((t, im))
        pals.append(pal)
    return frames, pals


_SFX_EVENT_ALIASES = (
    ("confirm", ("stamp", "thud", "confirm", "accept", "equip", "buy", "lock", "impact", "hit", "slam")),
    ("back", ("back", "cancel", "undo", "dismiss", "return")),
    ("error", ("error", "err", "deny", "buzz", "fail", "block", "crack", "shatter")),
    ("open", ("open", "enter", "unfold", "reveal", "whoosh", "boot", "appear")),
    ("close", ("close", "exit", "shut", "dismiss", "hide")),
    ("hover", ("hover", "focus", "over", "brush", "scan")),
    ("tick", ("tick", "count", "pip", "notch", "roll", "step", "drum")),
    ("moment", ("moment", "fanfare", "chime", "bell", "chord", "victory", "tear", "rip", "levelup")),
    ("press", ("press", "click", "tap", "snap", "clack", "switch", "latch", "pop")),
)


def _event_alias(name):
    low = str(name or "").strip().lower()
    if low in S.EVENTS:
        return low
    for ev, kws in _SFX_EVENT_ALIASES:
        if any(kw in low for kw in kws):
            return ev
    return "press"


def _resample_audio(samples, src_sr, dst_sr):
    arr = np.asarray(samples, dtype=np.float64)
    if int(src_sr) == int(dst_sr) or arr.size <= 1:
        return arr
    new_len = max(1, int(round(arr.size * float(dst_sr) / float(src_sr))))
    coords = np.linspace(0.0, float(arr.size - 1), new_len, dtype=np.float64)
    return ndimage.map_coordinates(arr, [coords], order=3, mode="nearest")


def _resample_pitch(samples, pitch):
    """Resample audio by playback-rate pitch multiplier (pitch > 1.0 = higher pitch & shorter)."""
    p = max(0.25, min(4.0, float(pitch)))
    arr = np.asarray(samples, dtype=np.float64)
    if abs(p - 1.0) <= 1e-4 or arr.size <= 1:
        return arr
    new_len = max(1, int(round(arr.size / p)))
    coords = np.linspace(0.0, float(arr.size - 1), new_len, dtype=np.float64)
    return ndimage.map_coordinates(arr, [coords], order=3, mode="nearest")


def _load_audio_file(path, target_sr=SFX_SAMPLE_RATE):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".wav":
        data, sr = S.read_wav(path)
        return _resample_audio(data, sr, target_sr)
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError(f"ffmpeg required to decode non-WAV audio file: {path}")
    res = subprocess.run(
        [ff, "-v", "error", "-i", path, "-ac", "1", "-ar", str(int(target_sr)), "-f", "s16le", "pipe:1"],
        capture_output=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ffmpeg failed decoding {path}: {err}")
    return np.frombuffer(res.stdout, dtype="<i2").astype(np.float64) / 32768.0


def resolve_sfx_cue(
    cue,
    foley_dir=None,
    identity=None,
    material=None,
    ui_dir="assets/ui",
    sounds_root="build/ui/sounds",
    seed=7,
    sample_rate=SFX_SAMPLE_RATE,
):
    """Resolve an SFX cue dict to `(samples_float64, source_label)` via file lookup or on-the-fly synthesis."""
    ref = str(cue.get("sound") or "").strip()
    if not ref:
        raise ValueError("sfx cue missing 'sound' field")

    candidates = []
    if os.path.isfile(ref):
        candidates.append(ref)
    if foley_dir:
        for cand in (
            os.path.join(foley_dir, ref),
            os.path.join(foley_dir, f"{ref}.wav"),
            os.path.join(foley_dir, f"{ref}.ogg"),
        ):
            if os.path.isfile(cand):
                candidates.append(cand)
    if ui_dir:
        cand = os.path.join(ui_dir, ref)
        if os.path.isfile(cand):
            candidates.append(cand)
    if identity:
        if sounds_root:
            for ext in (".wav", ".ogg"):
                cand = os.path.join(sounds_root, identity, f"{ref}{ext}")
                if os.path.isfile(cand):
                    candidates.append(cand)
        id_path = os.path.join(ui_dir, "identities", f"{identity}.json") if ui_dir else ""
        if id_path and os.path.isfile(id_path):
            try:
                with open(id_path, encoding="utf-8") as fh:
                    id_data = json.load(fh)
                mapped = (id_data.get("audio") or {}).get(ref)
                if isinstance(mapped, str) and os.path.isfile(mapped):
                    candidates.append(mapped)
            except (OSError, json.JSONDecodeError):
                pass

    for path in candidates:
        return _load_audio_file(path, target_sr=sample_rate), path.replace("\\", "/")

    # Synthesize on the fly via kit/ui/sound.py
    ids_dir = os.path.join(ui_dir, "identities") if ui_dir else "assets/ui/identities"
    mat = S.resolve_material(identity, identities_dir=ids_dir, requested=cue.get("material") or material or "auto")
    ev = _event_alias(ref)
    sig = S.synth_event(mat, ev, seed=int(cue.get("seed", seed)), sample_rate=sample_rate)
    return sig, f"synth:{mat}/{ev}"


def _soft_limit(x, knee=0.85, ceiling=0.98):
    """Smooth soft-clipping limiter: linear below `knee`, asymptotic tanh knee up to `ceiling`."""
    ax = np.abs(x)
    over = np.maximum(0.0, ax - knee)
    head = max(1e-4, ceiling - knee)
    limited = np.where(ax <= knee, ax, knee + head * np.tanh(over / head))
    return np.sign(x) * limited


def mix_sfx_tracks(
    sfx_cues,
    duration,
    foley_dir=None,
    identity=None,
    material=None,
    ui_dir="assets/ui",
    sounds_root="build/ui/sounds",
    seed=7,
    sample_rate=SFX_SAMPLE_RATE,
):
    """Mix all scheduled SFX cues into a mono float64 waveform with pitch resampling and soft-clip headroom."""
    n_samples = max(1, int(round(max(0.05, float(duration)) * sample_rate)))
    mix = np.zeros(n_samples, dtype=np.float64)
    placed = []
    for idx, cue in enumerate(sfx_cues or []):
        at = max(0.0, float(cue.get("at", 0.0)))
        gain = float(cue.get("gain", 1.0))
        pitch = float(cue.get("pitch", 1.0))
        sig, src = resolve_sfx_cue(
            cue,
            foley_dir=foley_dir,
            identity=identity,
            material=material,
            ui_dir=ui_dir,
            sounds_root=sounds_root,
            seed=int(seed) + idx,
            sample_rate=sample_rate,
        )
        sig = _resample_pitch(sig, pitch) * gain
        start = int(round(at * sample_rate))
        if start < n_samples and sig.size > 0:
            take = min(sig.size, n_samples - start)
            mix[start : start + take] += sig[:take]
        placed.append({"at": round(at, 4), "sound": cue.get("sound"), "source": src, "gain": gain, "pitch": pitch})
    mix = _soft_limit(mix, knee=0.85, ceiling=0.98)
    fout = min(n_samples // 4, max(16, int(0.008 * sample_rate)))
    if fout > 0:
        mix[-fout:] *= np.linspace(1.0, 0.0, fout)
    return mix, placed


def mux_mp4(frames, fps, mp4_path, audio_samples=None, sample_rate=SFX_SAMPLE_RATE):
    """Mux rendered RGB frames and mixed mono audio into an H.264 (yuv420p) + AAC MP4 via ffmpeg."""
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("ffmpeg is not installed or not on PATH")
    if not frames:
        raise ValueError("mux_mp4 requires at least one frame")
    w, h = frames[0][1].size
    if audio_samples is None:
        audio_samples = np.zeros(max(1, int(round((len(frames) / float(fps)) * sample_rate))), dtype=np.float64)

    os.makedirs(os.path.dirname(os.path.abspath(mp4_path)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="parallax_reel_audio_")
    wav_path = os.path.join(tmp_dir, "mix.wav")
    try:
        S.write_wav(wav_path, audio_samples, sr=sample_rate)
        cmd = [
            ff, "-y", "-loglevel", "error",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "pipe:0",
            "-i", wav_path,
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-preset", "veryfast", "-crf", "20",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart",
            mp4_path,
        ]
        raw_video = b"".join(im.convert("RGB").tobytes() for _, im in frames)
        res = subprocess.run(cmd, input=raw_video, capture_output=True, check=False)
        if res.returncode != 0 or not os.path.isfile(mp4_path):
            err = res.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg mux failed (exit {res.returncode}): {err}")
        return mp4_path
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("screen")
    ap.add_argument("--ui", default="assets/ui")
    ap.add_argument("--models", default="src/ui")
    ap.add_argument("--out", default="build/ui/reels")
    ap.add_argument("--art", default="build/ui/art", help="the drawn + uploaded art the preview paints (kit ui writes it)")
    ap.add_argument("--states", default=None, help="t,t,...: export the animated nodes' state at these moments (the booth's reel mode)")
    ap.add_argument("--states-out", default=None)
    ap.add_argument("--workers", type=int, default=0, help="parallel CPU worker processes (0 = auto)")
    ap.add_argument("--sounds", default="build/ui/sounds", help="directory of synthesized UI foley banks")
    ap.add_argument("--mp4", action="store_true", help="also mux an H.264 + AAC MP4 even without sfx cues")
    a = ap.parse_args(argv)
    P.ART_DIR = a.art  # (the preview's art lookup, set in its own main otherwise: without it every piece is a placeholder)
    synced = sync_art(os.path.join(a.ui, "art"), a.art)
    reel_path = os.path.join(a.ui, f"{a.screen}.reel.json")
    model_path = os.path.join(a.models, f"{a.screen}.model.json")
    if not os.path.isfile(reel_path):
        return emit("fail", f"reel: no script at {reel_path}", "write it (the shape: top of kit/ui/reel.py), then run again")
    if not os.path.isfile(model_path):
        return emit("fail", f"reel: no compiled model at {model_path}", "lune run kit ui")
    reel = json.load(open(reel_path, encoding="utf-8"))
    base = json.load(open(model_path, encoding="utf-8"))
    dur = float(reel.get("duration", 3.0))
    tracks = expand_macros(reel.get("tracks") or [], dur)
    tracks = tracks + fx_tracks(base, dur, tracks)  # (the screen's runtime fx, as Ui.fx plays them)
    bad = check_tracks(tracks, base)
    if bad:
        return emit("fail", f"reel: {len(bad)} bad track(s)", bad[0], problems=bad)
    fps = int(reel.get("fps", 20))
    label = reel.get("viewport", "desktop")
    sw, sh = {"desktop": (1920, 1080), "tablet": (1024, 768), "phone": (844, 390)}[label]
    crop = reel.get("crop") or [0, 0, sw, sh]
    out_scale = float(reel.get("scale", 0.5))
    if a.states:
        return export_states(a, base, tracks, [float(x) for x in a.states.split(",") if x.strip()])
    n = max(2, int(round(dur * fps)) + 1)
    presets = burst_presets(base)
    watch = burst_nodes(base) if presets else []
    fires_init = []  # (t0, origin, preset, seed): a node's burst fires when it shows, a "burst" macro at its time
    for m in reel.get("tracks") or []:
        if m.get("macro") == "burst":
            fires_init.append((float(m.get("at", 0)), m.get("node"), m.get("preset"), len(fires_init) + 1))
    frames, pal = render_frames(
        base, tracks, n, fps, sw, sh, label, crop, out_scale, a.art,
        presets=presets, watch=watch, fires_init=fires_init, workers=a.workers,
    )
    os.makedirs(a.out, exist_ok=True)
    gif = os.path.join(a.out, f"{a.screen}.gif")
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=int(1000 / fps), loop=0, disposal=2)
    # the strip: eight frames, each stamped with its time
    # "strip": the moments to show (an impact lasts a few frames: an even spread misses it); else eight even ones
    want = reel.get("strip")
    if isinstance(want, list) and want:
        pick = [min(frames, key=lambda f, t=t: abs(f[0] - float(t))) for t in want[:8]]
        pick += [frames[-1]] * (8 - len(pick))
    else:
        pick = [frames[round(k * (len(frames) - 1) / 7)] for k in range(8)]
    fw, fh = pick[0][1].size
    strip = Image.new("RGB", (fw * 4 + 24, fh * 2 + 8), (36, 36, 40))
    for k, (t, f) in enumerate(pick):
        f = f.copy()
        ImageDraw.Draw(f).text((6, f.height - 16), f"t = {t:.2f} s", fill=(255, 255, 255), font=P.font("GothamBold", 12))
        strip.paste(f, ((k % 4) * (fw + 8), (k // 4) * (fh + 8)))
    png = os.path.join(a.out, f"{a.screen}.reel.png")
    strip.save(png)
    focus = reel.get("focus") or []
    spec_path = os.path.join(a.ui, f"{a.screen}.json")
    if not focus and os.path.isfile(spec_path):
        spec = json.load(open(spec_path, encoding="utf-8"))
        # the spec names paths from the root (Hud.List.Boon1.Dia); tracks name a suffix (Boon1.Dia / List.Boon1)
        focus = [".".join(p.split(".")[-2:]) for p in (spec.get("hero"), spec.get("focus")) if isinstance(p, str)]
    notes = critique(tracks, dur, fps, focus)
    with open(os.path.join(a.out, f"{a.screen}.critic.json"), "w", encoding="utf-8", newline=chr(10)) as fh:
        json.dump({"schema": 1, "screen": a.screen, "notes": notes}, fh, indent=1)
    said = f"; motion: {len(notes)} note(s) — " + " | ".join(n["note"] for n in notes[:3]) if notes else "; motion: no notes"
    # PHOTOSENSITIVITY (WCAG 2.3.1): no more than 3 flashes in any second over a quarter of a 10-degree field, red
    # stricter — the screen's own fx (flicker, split, ping, flashes) are counted on the film itself (kit/ui/flash.py)
    import flash as _flash
    fl = _flash.flash_report([f for _, f in frames], fps)
    with open(os.path.join(a.out, f"{a.screen}.flash.json"), "w", encoding="utf-8", newline=chr(10)) as fh:
        json.dump({"schema": 1, "screen": a.screen, **fl}, fh, indent=1)
    if fl["fail"]:
        return emit("fail", f"reel: {a.screen} FLASHES — {fl['max_hz']} flashes/s (red {fl['red_max_hz']}) over "
                    f"{fl['area_share'] * 100:.1f}% of the frame (WCAG 2.3.1: at most 3 a second over a quarter of a "
                    "10-degree field)", f"slow or shrink what flashes near {fl['where']} (flicker / split every >= 0.34 s, "
                    "a smaller region, no saturated red strobe); players can also ask for Ui.setReduceFlashing(true)",
                    gif=gif.replace("\\", "/"), flash=fl)
    said += f"; flashes: {fl['max_hz']}/s max (ok)"
    sfx_cues = reel.get("sfx") or []
    want_mp4 = bool(sfx_cues) or bool(reel.get("mp4")) or bool(a.mp4)
    mp4_out = None
    cue_reports = []
    if want_mp4:
        sa = ((base.get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
        identity = reel.get("identity") or (sa.get("Kit_Identity") or {}).get("String")
        audio_dur = max(dur, len(frames) / float(fps))
        try:
            mix, cue_reports = mix_sfx_tracks(
                sfx_cues,
                audio_dur,
                foley_dir=reel.get("foley_dir"),
                identity=identity,
                material=reel.get("material"),
                ui_dir=a.ui,
                sounds_root=a.sounds,
                seed=int(reel.get("seed", 7)),
            )
            mp4_path = os.path.join(a.out, f"{a.screen}.mp4")
            mux_mp4(frames, fps, mp4_path, audio_samples=mix)
            mp4_out = mp4_path.replace("\\", "/")
            said += f"; mp4: {mp4_out} ({len(cue_reports)} cue(s))"
        except Exception as exc:  # noqa: BLE001
            return emit("fail", f"reel: {a.screen} audio/mp4 mux failed: {exc}",
                        "verify ffmpeg is installed and sfx cue paths/names are valid",
                        gif=gif.replace("\\", "/"), strip=png.replace("\\", "/"))
    return emit("pass", f"reel: {a.screen} — {len(frames)} frames over {dur:g} s at {fps} fps, {len(tracks)} track(s) -> {gif}{said}",
                (f"improve the motion ({os.path.join(a.out, a.screen + '.critic.json')}), then LOOK at {png}" if notes else
                 f"LOOK at {png} (eight frames) and play {mp4_out or gif}: does every hit read, does the ghost drain AFTER the hit, does the low state pulse?"),
                gif=gif.replace("\\", "/"), strip=png.replace("\\", "/"), mp4=mp4_out,
                audio_cues=len(cue_reports), notes=notes)


if __name__ == "__main__":
    raise SystemExit(main())
