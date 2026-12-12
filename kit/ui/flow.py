"""flow.py — a FLOW of screens as one film: the way a player moves between them (pros design the flow, not single
screens): each step a trigger, a transition and — the AAA touch — a SHARED ELEMENT that flies from one screen into the
next (the shop button's cart becomes the shop's title cart).

    python kit/ui/flow.py <Flow> [--ui assets/ui] [--models src/ui] [--build build/ui] [--library library/ui]

assets/ui/flows/<Flow>.json:
{
  "name": "SimShopFlow", "start": "SimHud",
  "steps": [
    {"from": "SimHud", "to": "SimShop", "on": "Hud.Menu.Shop", "transition": "shared",          (fade | push | shared | wipe_mask | blur_cross | hit_cut)
     "shared": {"from": "Hud.Menu.Shop.Icon", "to": "Shop.Window.Title.Icon"}, "seconds": 0.5},
    {"from": "SimShop", "to": "SimHud", "on": "Shop.Window.Close", "transition": "fade"}
  ]
}
Checks: every screen is compiled, every "on" is a button on its "from" screen, every shared piece exists on its screen,
the flow can come back to its start (a menu with no way back is a trap). -> build/ui/flows/<Flow>.gif (the film) +
<Flow>.png (a strip), saved with the flow in library/ui/flows/<Flow>/. In game: Ui.go(from, to, {shared = {a, b}}).
"""
import argparse
import json
import math
import os
import shutil
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import patterns as PAT  # noqa: E402
import preview as P  # noqa: E402

TRANSITIONS = ("fade", "push", "shared", "wipe_mask", "blur_cross", "hit_cut")
WIPE_MASKS = tuple(PAT.DISSOLVE_MASKS)
BUTTONS = ("TextButton", "ImageButton")


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}))
    return 0 if status == "pass" else 1


def classes(model):
    """{root-relative path: ClassName} of a compiled screen"""
    out = {}

    def walk(inst, path):
        out[path] = inst.get("ClassName")
        for c in inst.get("Children") or []:
            walk(c, f"{path}.{c.get('Name')}")

    for r in model.get("Children") or []:
        walk(r, r.get("Name"))
    return out


def has_focus_group(model):
    """True when any node in the compiled screen declares a gamepad SelectionGroup (focus group)."""
    found = False

    def walk(inst):
        nonlocal found
        if found:
            return
        props = inst.get("Properties") or {}
        attrs = (props.get("Attributes") or {}).get("Attributes") or {}
        if props.get("SelectionGroup") is True or "Kit_FocusGroup" in attrs:
            found = True
            return
        for c in inst.get("Children") or []:
            walk(c)

    walk(model or {})
    return found


def screen_first_focus(model):
    """Return the compiled ScreenGui's Kit_FirstFocus path if declared, else None."""
    attrs = (((model or {}).get("Properties") or {}).get("Attributes") or {}).get("Attributes") or {}
    val = (attrs.get("Kit_FirstFocus") or {}).get("String")
    return val if isinstance(val, str) and val.strip() else None


def check_focus_memory(flow, models):
    """Validate gamepad focus-memory across screen hops (especially return hops to screens with focus groups)."""
    issues = []
    steps = flow.get("steps") or []
    start = flow.get("start") or (steps[0].get("from") if steps else None)
    visited = {start} if start else set()
    for i, st in enumerate(steps):
        at = f"steps[{i}]"
        frm, to = st.get("from"), st.get("to")
        if frm:
            visited.add(frm)
        tm = models.get(to)
        explicit_focus = st.get("focus")
        if explicit_focus is not None and tm is not None:
            if explicit_focus not in classes(tm):
                issues.append(f"{at}.focus: no node '{explicit_focus}' on {to}")
        is_return = bool(to) and to in visited
        if is_return and tm is not None and has_focus_group(tm):
            restores = st.get("restoreFocus") is True or bool(explicit_focus)
            if not restores and not screen_first_focus(tm):
                issues.append(
                    f"{at}: return hop to '{to}' (carries SelectionGroup focus group) neither restores focus "
                    f"nor declares firstFocus (set \"restoreFocus\": true, \"focus\": \"<button>\", or spec.firstFocus)"
                )
        if to:
            visited.add(to)
    return issues


def check(flow, models):
    """every problem with a flow (an empty list: good)"""
    bad = []
    steps = flow.get("steps") or []
    if not steps:
        bad.append("a flow needs \"steps\": [{\"from\", \"to\", \"on\", \"transition\"}]")
    start = flow.get("start") or (steps[0].get("from") if steps else None)
    for i, st in enumerate(steps):
        at = f"steps[{i}]"
        for k in ("from", "to"):
            if st.get(k) not in models:
                bad.append(f"{at}.{k}: no compiled screen '{st.get(k)}' (lune run kit ui)")
        tr = st.get("transition", "fade")
        if tr not in TRANSITIONS:
            bad.append(f"{at}.transition: {tr} is not one of {', '.join(TRANSITIONS)}")
        fm, tm = models.get(st.get("from")), models.get(st.get("to"))
        if fm is not None and st.get("on") is not None:
            cls = classes(fm).get(st["on"])
            if cls is None:
                bad.append(f"{at}.on: no node '{st['on']}' on {st['from']}")
            elif cls not in BUTTONS:
                bad.append(f"{at}.on: '{st['on']}' is a {cls}, not a button the player can press")
        if tr == "shared":
            sh = st.get("shared") or {}
            if fm is not None and sh.get("from") not in classes(fm):
                bad.append(f"{at}.shared.from: no node '{sh.get('from')}' on {st.get('from')}")
            if tm is not None and sh.get("to") not in classes(tm):
                bad.append(f"{at}.shared.to: no node '{sh.get('to')}' on {st.get('to')}")
        if tr == "wipe_mask":
            mask_name = st.get("mask", "ink_wash_mask")
            if mask_name not in WIPE_MASKS:
                bad.append(f"{at}.mask: {mask_name} is not one of {', '.join(WIPE_MASKS)}")
    # a way back to the start from every screen the flow reaches
    edges = {}
    for st in steps:
        edges.setdefault(st.get("from"), set()).add(st.get("to"))
    reached = {s for st in steps for s in (st.get("from"), st.get("to"))}
    for s in sorted(x for x in reached if x):
        seen, todo = set(), [s]
        while todo:
            cur = todo.pop()
            for nxt in edges.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        if s != start and start not in seen:
            bad.append(f"{s}: no way back to {start} (a screen the player cannot leave is a trap: add a back / close step)")
    bad.extend(check_focus_memory(flow, models))
    return bad


def ease(k):
    return 1 - (1 - k) ** 3


def _hex_rgb255(color, default=(255, 255, 255)):
    if not isinstance(color, str):
        return default
    s = color.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) >= 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except ValueError:
            pass
    return default


def _zoom_crop(im, scale_factor, dx=0):
    """Center-zoom an RGB image by `scale_factor >= 1.0` with optional horizontal snap offset."""
    if abs(scale_factor - 1.0) <= 1e-4 and dx == 0:
        return im
    w, h = im.size
    nw = max(w, int(round(w * scale_factor)))
    nh = max(h, int(round(h * scale_factor)))
    zoomed = im.resize((nw, nh), Image.BILINEAR)
    left = max(0, min(nw - w, (nw - w) // 2 + int(dx)))
    top = max(0, min(nh - h, (nh - h) // 2))
    return zoomed.crop((left, top, left + w, top + h))


def _render_wipe_mask_frame(a_arr, b_arr, mask_field, k, feather=0.12, edge_rgb=None):
    """Feathered procedural mask dissolve wipe from screen A to screen B using a [0, 1] mask field."""
    f = max(0.015, float(feather))
    thr = float(k) * (1.0 + 2.0 * f) - f
    t = np.clip((thr + f - mask_field) / (2.0 * f), 0.0, 1.0)
    w = (t * t * (3.0 - 2.0 * t))[..., None]
    out = a_arr * (1.0 - w) + b_arr * w
    if edge_rgb is not None:
        edge = (4.0 * t * (1.0 - t))[..., None] * 0.65
        col = np.array(edge_rgb, dtype=np.float32)[None, None, :]
        out = out * (1.0 - edge) + col * edge
    return Image.fromarray(np.clip(np.round(out), 0, 255).astype(np.uint8), "RGB")


def _render_blur_cross_frame(a, b, k, max_blur=18.0):
    """Gaussian DOF blur ramp out of A and ramp into B with smooth crossfade."""
    r_a = max(0.0, float(max_blur) * min(1.0, float(k) * 1.4))
    r_b = max(0.0, float(max_blur) * min(1.0, (1.0 - float(k)) * 1.4))
    ia = a.filter(ImageFilter.GaussianBlur(radius=r_a)) if r_a > 0.2 else a
    ib = b.filter(ImageFilter.GaussianBlur(radius=r_b)) if r_b > 0.2 else b
    return Image.blend(ia, ib, float(k))


def _render_hit_cut_frame(a, b, raw_t, flash_rgb=(255, 255, 255), flash_strength=0.90, punch_scale=1.04):
    """Fast high-impact snap cut: brief anticipation punch -> white/accent flash frame -> snap settle."""
    t = max(0.0, min(1.0, float(raw_t)))
    flash_img = Image.new("RGB", a.size, flash_rgb)
    if t < 0.30:
        p = t / 0.30
        sc = 1.0 + (punch_scale - 1.0) * 0.6 * (p * p)
        base_im = _zoom_crop(a, sc, dx=int(-14 * p))
        return Image.blend(base_im, flash_img, min(1.0, 0.35 * flash_strength * (p * p)))
    if t <= 0.52:
        # Impact snap cut onto B with peak flash frame
        peak = 1.0 - abs((t - 0.40) / 0.14)
        peak = max(0.25, min(1.0, peak))
        base_im = _zoom_crop(b, punch_scale, dx=int(18 * (1.0 - (t - 0.30) / 0.22)))
        return Image.blend(base_im, flash_img, min(1.0, flash_strength * peak))
    # Rapid ease-out settle onto clean B
    p = ease((t - 0.52) / 0.48)
    sc = 1.0 + (punch_scale - 1.0) * (1.0 - p)
    base_im = _zoom_crop(b, sc, dx=0)
    rem_flash = max(0.0, (1.0 - p) * 0.28 * flash_strength)
    return Image.blend(base_im, flash_img, rem_flash) if rem_flash > 0.01 else base_im


def film(flow, models, scale=0.5, fps=20, hold=0.6):
    """the flow as frames: each step holds its screen, plays its transition, lands on the next"""
    frames = []
    shots = {}
    mask_cache = {}

    def shot(name):
        if name not in shots:
            im, _ = P.draw_viewport(models[name], 1920, 1080, "desktop")
            shots[name] = (im.convert("RGB"), dict(P.ALL_BOXES))
        return shots[name]

    def get_mask(mask_name, mask_scale, seed, size_wh):
        key = (mask_name, round(float(mask_scale), 4), int(seed), size_wh)
        if key not in mask_cache:
            m_img = PAT.generate_pattern(mask_name, size=256, scale=float(mask_scale), seed=int(seed)).convert("L")
            m_resized = m_img.resize(size_wh, Image.BILINEAR)
            arr = np.asarray(m_resized, dtype=np.float32) / 255.0
            lo, hi = float(arr.min()), float(arr.max())
            if hi - lo > 1e-5:
                arr = (arr - lo) / (hi - lo)
            mask_cache[key] = arr
        return mask_cache[key]

    def add(im, n=1):
        small = im.resize((int(1920 * scale), int(1080 * scale)), Image.LANCZOS)
        frames.extend([small] * n)

    for st in flow.get("steps") or []:
        a, abox = shot(st["from"])
        b, bbox = shot(st["to"])
        held = a.copy()
        if st.get("on") in abox:  # (the press: the trigger ringed for a beat)
            x, y, w, h = abox[st["on"]]
            ImageDraw.Draw(held).rounded_rectangle([x - 6, y - 6, x + w + 6, y + h + 6], radius=10, outline=(255, 255, 255), width=5)
        add(a, int(hold * fps * 0.6))
        add(held, int(hold * fps * 0.4))
        tr = st.get("transition", "fade")
        default_sec = 0.25 if tr == "hit_cut" else 0.5
        n = max(3 if tr == "hit_cut" else 2, int(round(float(st.get("seconds", default_sec)) * fps)))
        sh = st.get("shared") or {}
        piece = None
        if tr == "shared" and sh.get("from") in abox and sh.get("to") in bbox:
            fx_, fy_, fw_, fh_ = abox[sh["from"]]
            piece = a.crop((int(fx_), int(fy_), int(fx_ + fw_), int(fy_ + fh_)))

        a_arr = b_arr = mask_field = edge_rgb = None
        if tr == "wipe_mask":
            a_arr = np.asarray(a, dtype=np.float32)
            b_arr = np.asarray(b, dtype=np.float32)
            mask_name = st.get("mask", "ink_wash_mask")
            mask_field = get_mask(mask_name, st.get("mask_scale", 1.0), st.get("seed", 7), a.size)
            if st.get("edge_color"):
                edge_rgb = _hex_rgb255(st.get("edge_color"))
            elif mask_name == "burn_dissolve_mask":
                edge_rgb = (255, 132, 42)

        blur_r = float(st.get("blur", 18.0))
        flash_rgb = _hex_rgb255(st.get("flash_color"), (255, 255, 255))
        flash_strength = float(st.get("flash_strength", 0.90))
        punch_scale = float(st.get("punch_scale", 1.04))

        for i in range(1, n + 1):
            raw_t = i / n
            k = ease(raw_t)
            if tr == "push":
                im = Image.new("RGB", (1920, 1080))
                im.paste(a, (int(-1920 * k), 0))
                im.paste(b, (int(1920 * (1 - k)), 0))
            elif tr == "wipe_mask":
                im = _render_wipe_mask_frame(
                    a_arr, b_arr, mask_field, k,
                    feather=float(st.get("feather", 0.12)),
                    edge_rgb=edge_rgb,
                )
            elif tr == "blur_cross":
                im = _render_blur_cross_frame(a, b, k, max_blur=blur_r)
            elif tr == "hit_cut":
                im = _render_hit_cut_frame(
                    a, b, raw_t,
                    flash_rgb=flash_rgb,
                    flash_strength=flash_strength,
                    punch_scale=punch_scale,
                )
            else:
                im = Image.blend(a, b, k)
            if piece is not None:
                (fx_, fy_, fw_, fh_), (tx_, ty_, tw_, th_) = abox[sh["from"]], bbox[sh["to"]]
                cx = fx_ + (tx_ - fx_) * k
                cy = fy_ + (ty_ - fy_) * k - math.sin(math.pi * k) * 120  # (an arc, not a slide: it is THROWN)
                cw = max(1, int(fw_ + (tw_ - fw_) * k))
                ch = max(1, int(fh_ + (th_ - fh_) * k))
                im.paste(piece.resize((cw, ch), Image.LANCZOS), (int(cx), int(cy)))
            add(im)
        add(b, int(hold * fps))
    return frames


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("flow")
    ap.add_argument("--ui", default="assets/ui")
    ap.add_argument("--models", default="src/ui")
    ap.add_argument("--build", default="build/ui")
    ap.add_argument("--library", default="library/ui")
    a = ap.parse_args(argv)
    path = os.path.join(a.ui, "flows", f"{a.flow}.json")
    if not os.path.isfile(path):
        return emit("fail", f"flow: no {path}", "write it (the shape: top of kit/ui/flow.py)")
    with open(path, encoding="utf-8") as fh:
        flow = json.load(fh)
    names = {s for st in flow.get("steps") or [] for s in (st.get("from"), st.get("to")) if s}
    models = {}
    for n in names:
        mp = os.path.join(a.models, f"{n}.model.json")
        if os.path.isfile(mp):
            with open(mp, encoding="utf-8") as fh:
                models[n] = json.load(fh)
    bad = check(flow, models)
    if bad:
        return emit("fail", f"flow: {a.flow} - {len(bad)} problem(s)", bad[0], problems=bad)
    P.ART_DIR = os.path.join(a.build, "art")
    frames = film(flow, models)
    out_dir = os.path.join(a.build, "flows")
    os.makedirs(out_dir, exist_ok=True)
    gif = os.path.join(out_dir, f"{a.flow}.gif")
    pal = [f.convert("P", palette=Image.ADAPTIVE, colors=255) for f in frames]
    pal[0].save(gif, save_all=True, append_images=pal[1:], duration=50, loop=0, disposal=2)
    pick = [frames[round(k * (len(frames) - 1) / 7)] for k in range(8)]
    fw, fh = pick[0].size
    strip = Image.new("RGB", (fw * 4 + 24, fh * 2 + 8), (36, 36, 40))
    for k, f in enumerate(pick):
        strip.paste(f, ((k % 4) * (fw + 8), (k // 4) * (fh + 8)))
    png = os.path.join(out_dir, f"{a.flow}.png")
    strip.save(png)
    lib = os.path.join(a.library, "flows", a.flow)
    os.makedirs(lib, exist_ok=True)
    shutil.copyfile(path, os.path.join(lib, "flow.json"))
    shutil.copyfile(gif, os.path.join(lib, "film.gif"))
    shutil.copyfile(png, os.path.join(lib, "strip.png"))
    return emit("pass", f"flow: {a.flow} - {len(flow['steps'])} step(s) over {len(names)} screen(s), {len(frames)} frames -> {gif}",
                f"LOOK at {png} and play {gif}: does the shared piece read as ONE object travelling? can the player always get back?",
                gif=gif.replace(chr(92), "/"), strip=png.replace(chr(92), "/"))


if __name__ == "__main__":
    sys.exit(main())
