"""atlas.py — an identity's small pieces packed into SHEETS (the pros' texture atlas): one upload, one texture to
stream, one draw batch for many little pictures (icons, words, digits, pips). The compiler points a piece's image at
its sheet with ImageRectOffset / ImageRectSize once the sheet is uploaded; the preview keeps drawing the piece itself.

    pack(out_dir, meta) -> {sheet_name: [piece, ...]}   (called by plates.py for every identity, every run)
    pack_flipbook_sheet(frames, out_path, max_sheet=1024, pad=2) -> grid metadata dict

Parallax UI v10 upgrade:
  - MaxRects Best-Short-Side-Fit (BSSF) bin packing for tighter sheet utilization
  - Configurable max_side (default 256 for backwards compatibility, up to 512 when requested)
  - Bleed-safe extruded 2px edge padding: repeats the 1px piece border outward into the pad so linear
    filtering in Roblox never bleeds transparent black fringes along sprite edges
  - `pack_flipbook_sheet()` for packing animated flipbook frames into <=1024x1024 Roblox spritesheets
"""
import math
import os

from PIL import Image

SHEET = 1024
MAX_SIDE = 256
MAX_SIDE_LIMIT = 512
PAD = 2


class MaxRectsBin:
    """2D MaxRects bin packer using the Best-Short-Side-Fit (BSSF) heuristic."""

    def __init__(self, width, height):
        self.width = int(width)
        self.height = int(height)
        self.free_rects = [(0, 0, self.width, self.height)]

    def insert(self, rw, rh):
        """Find the best free rectangle for (rw, rh) via BSSF. Returns (x, y) or None."""
        best_score = None
        best_rect = None
        for fx, fy, fw, fh in self.free_rects:
            if rw <= fw and rh <= fh:
                leftover_h = abs(fw - rw)
                leftover_v = abs(fh - rh)
                short_fit = min(leftover_h, leftover_v)
                long_fit = max(leftover_h, leftover_v)
                score = (short_fit, long_fit, fy, fx)
                if best_score is None or score < best_score:
                    best_score = score
                    best_rect = (fx, fy, rw, rh)
        if best_rect is None:
            return None
        self._place_rect(best_rect)
        return best_rect[0], best_rect[1]

    def _place_rect(self, used):
        ux, uy, uw, uh = used
        next_free = []
        for fx, fy, fw, fh in self.free_rects:
            if not (ux < fx + fw and ux + uw > fx and uy < fy + fh and uy + uh > fy):
                next_free.append((fx, fy, fw, fh))
                continue
            # Split intersecting free rect along all 4 sides of the placed rect
            if ux > fx:
                next_free.append((fx, fy, ux - fx, fh))
            if ux + uw < fx + fw:
                next_free.append((ux + uw, fy, (fx + fw) - (ux + uw), fh))
            if uy > fy:
                next_free.append((fx, fy, fw, uy - fy))
            if uy + uh < fy + fh:
                next_free.append((fx, uy + uh, fw, (fy + fh) - (uy + uh)))
        self.free_rects = _prune_free_rects(next_free)


def _prune_free_rects(rects):
    """Remove any free rectangle fully contained within another free rectangle."""
    pruned = []
    n = len(rects)
    for i in range(n):
        ax, ay, aw, ah = rects[i]
        if aw <= 0 or ah <= 0:
            continue
        contained = False
        for j in range(n):
            if i == j:
                continue
            bx, by, bw, bh = rects[j]
            if bx <= ax and by <= ay and bx + bw >= ax + aw and by + bh >= ay + ah:
                if (bx, by, bw, bh) != (ax, ay, aw, ah) or j < i:
                    contained = True
                    break
        if not contained:
            pruned.append((ax, ay, aw, ah))
    return pruned


def candidates(meta, max_side=MAX_SIDE):
    """Return eligible small, non-9-sliced, non-glint pieces sorted for MaxRects packing."""
    cap = min(int(max_side), MAX_SIDE_LIMIT)
    out = []
    for name, m in meta.items():
        if name.startswith("atlas_") or m.get("slice") or m.get("glint_of"):
            continue
        size = m.get("size")
        w, h = (size, size) if isinstance(size, (int, float)) else (tuple(size) if size else (None, None))
        if not w or not h or w > cap or h > cap:
            continue
        out.append((name, int(w), int(h)))
    return sorted(out, key=lambda t: (-max(t[1], t[2]), -(t[1] * t[2]), -t[2], -t[1], t[0]))


def place(items, sheet_size=SHEET, pad=PAD):
    """MaxRects BSSF packing: [(name, w, h)] -> {name: (sheet_index, x, y)}.

    Each item reserves (w + 2*pad, h + 2*pad) so its extruded bleed border never collides with
    neighboring pieces or sheet edges.
    """
    bins = []
    spots = {}
    pad = max(0, int(pad))
    sheet_size = int(sheet_size)
    for name, w, h in items:
        rw = int(w) + 2 * pad
        rh = int(h) + 2 * pad
        if rw > sheet_size or rh > sheet_size:
            raise ValueError(f"atlas: piece '{name}' ({w}x{h} + pad {pad}) exceeds sheet size {sheet_size}")
        placed = None
        for idx, b in enumerate(bins):
            pos = b.insert(rw, rh)
            if pos is not None:
                placed = (idx, pos[0] + pad, pos[1] + pad)
                break
        if placed is None:
            b = MaxRectsBin(sheet_size, sheet_size)
            pos = b.insert(rw, rh)
            if pos is None:
                raise ValueError(f"atlas: piece '{name}' ({w}x{h}) could not fit in empty {sheet_size}x{sheet_size} sheet")
            bins.append(b)
            placed = (len(bins) - 1, pos[0] + pad, pos[1] + pad)
        spots[name] = placed
    return spots


def extrude_paste(canvas, piece, x, y, pad=PAD):
    """Paste `piece` (RGBA) onto `canvas` at (x, y) and extrude its 1px border outward by `pad` px.

    Extrusion eliminates dark transparent-black fringes when Roblox samples atlased textures with
    bilinear filtering or mipmaps.
    """
    im = piece.convert("RGBA")
    w, h = im.size
    canvas.paste(im, (x, y))
    pad = max(0, int(pad))
    if pad == 0 or w <= 0 or h <= 0:
        return
    cw, ch = canvas.size

    # Top and bottom 1px strips extruded vertically
    top_row = im.crop((0, 0, w, 1))
    bot_row = im.crop((0, h - 1, w, h))
    for d in range(1, pad + 1):
        if y - d >= 0:
            canvas.paste(top_row, (x, y - d))
        if y + h - 1 + d < ch:
            canvas.paste(bot_row, (x, y + h - 1 + d))

    # Left and right 1px strips extruded horizontally
    left_col = im.crop((0, 0, 1, h))
    right_col = im.crop((w - 1, 0, w, h))
    for d in range(1, pad + 1):
        if x - d >= 0:
            canvas.paste(left_col, (x - d, y))
        if x + w - 1 + d < cw:
            canvas.paste(right_col, (x + w - 1 + d, y))

    # 4 corner pad blocks filled with each respective corner pixel
    tl = im.getpixel((0, 0))
    tr = im.getpixel((w - 1, 0))
    bl = im.getpixel((0, h - 1))
    br = im.getpixel((w - 1, h - 1))
    for dy in range(1, pad + 1):
        for dx in range(1, pad + 1):
            if x - dx >= 0 and y - dy >= 0:
                canvas.putpixel((x - dx, y - dy), tl)
            if x + w - 1 + dx < cw and y - dy >= 0:
                canvas.putpixel((x + w - 1 + dx, y - dy), tr)
            if x - dx >= 0 and y + h - 1 + dy < ch:
                canvas.putpixel((x - dx, y + h - 1 + dy), bl)
            if x + w - 1 + dx < cw and y + h - 1 + dy < ch:
                canvas.putpixel((x + w - 1 + dx, y + h - 1 + dy), br)


def pack(out_dir, meta, held=(), max_side=MAX_SIDE, sheet_size=SHEET, pad=PAD, extrude=True):
    """Pack the identity's small pieces (already drawn in out_dir) into atlas sheets; adds them + each
    piece's rect to meta. A HELD piece (assets/ui/upload.hold.json) never goes in: a sheet is uploaded whole."""
    for f in os.listdir(out_dir) if os.path.isdir(out_dir) else []:
        if f.startswith("atlas_") and f.endswith(".png"):
            os.remove(os.path.join(out_dir, f))  # (sheets are remade every run: a stale one must never be uploaded)
    items = [
        (n, w, h)
        for n, w, h in candidates(meta, max_side=max_side)
        if n not in held and os.path.isfile(os.path.join(out_dir, f"{n}.png"))
    ]
    if len(items) < 2:
        return {}
    spots = place(items, sheet_size=sheet_size, pad=pad)
    sheets = {}
    for name, w, h in items:
        s, x, y = spots[name]
        sheets.setdefault(s, Image.new("RGBA", (sheet_size, sheet_size), (0, 0, 0, 0)))
        with Image.open(os.path.join(out_dir, f"{name}.png")) as raw:
            im = raw.convert("RGBA")
            if im.size != (w, h):
                im = im.resize((w, h), Image.LANCZOS)
            if extrude:
                extrude_paste(sheets[s], im, x, y, pad=pad)
            else:
                sheets[s].alpha_composite(im, (x, y))
        meta[name]["atlas"] = [f"atlas_{s}", x, y, w, h]
    made = {}
    for s, im in sheets.items():
        nm = f"atlas_{s}"
        im.save(os.path.join(out_dir, f"{nm}.png"))
        meta[nm] = {"size": sheet_size, "slice": None, "file": True, "atlas_sheet": True, "pad": pad, "extruded": bool(extrude)}
        made[nm] = [n for n, _, _ in items if spots[n][0] == s]
    return made


def pack_flipbook_sheet(frames, out_path, max_sheet=SHEET, pad=PAD):
    """Pack an ordered sequence of flipbook frames (PIL Images or file paths) into a <=max_sheet x max_sheet
    Roblox-compliant spritesheet PNG with bleed-safe extruded edge padding.

    Returns exact grid metadata dict:
      {path, sheet_size, frames, cols, rows, cell_size, stride, pad, rects}
    """
    if not frames:
        raise ValueError("pack_flipbook_sheet: frames must not be empty")
    max_sheet = max(16, int(max_sheet))
    pad = max(0, int(pad))

    loaded = []
    for fr in frames:
        if isinstance(fr, Image.Image):
            loaded.append(fr.convert("RGBA"))
        else:
            with Image.open(fr) as im:
                loaded.append(im.convert("RGBA"))

    n = len(loaded)
    src_w = max(im.width for im in loaded)
    src_h = max(im.height for im in loaded)

    # Search all valid (cols, rows) grid layouts to maximize usable cell area inside max_sheet x max_sheet
    best = None
    for cols in range(1, n + 1):
        rows = int(math.ceil(n / cols))
        avail_w = (max_sheet // cols) - 2 * pad
        avail_h = (max_sheet // rows) - 2 * pad
        if avail_w < 1 or avail_h < 1:
            continue
        scale = min(1.0, avail_w / max(1, src_w), avail_h / max(1, src_h))
        cell_w = max(1, int(math.floor(src_w * scale)))
        cell_h = max(1, int(math.floor(src_h * scale)))
        stride_w = cell_w + 2 * pad
        stride_h = cell_h + 2 * pad
        sheet_w = cols * stride_w
        sheet_h = rows * stride_h
        if sheet_w > max_sheet or sheet_h > max_sheet:
            continue
        area = cell_w * cell_h
        # Prefer largest cell area, then smallest wasted sheet area, then squarer grid
        waste = (cols * rows - n) * area + abs(sheet_w - sheet_h)
        key = (area, -waste, -abs(cols - rows))
        if best is None or key > best[0]:
            best = (key, cols, rows, cell_w, cell_h, stride_w, stride_h, sheet_w, sheet_h)

    if best is None:
        raise ValueError(f"pack_flipbook_sheet: cannot fit {n} frame(s) into {max_sheet}x{max_sheet} with pad={pad}")

    _, cols, rows, cell_w, cell_h, stride_w, stride_h, sheet_w, sheet_h = best
    sheet = Image.new("RGBA", (sheet_w, sheet_h), (0, 0, 0, 0))
    rects = []
    for idx, im in enumerate(loaded):
        c = idx % cols
        r = idx // cols
        x = c * stride_w + pad
        y = r * stride_h + pad
        frame_im = im if im.size == (cell_w, cell_h) else im.resize((cell_w, cell_h), Image.LANCZOS)
        extrude_paste(sheet, frame_im, x, y, pad=pad)
        rects.append([x, y, cell_w, cell_h])

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    sheet.save(out_path)
    return {
        "path": str(out_path).replace("\\", "/"),
        "sheet_size": [sheet_w, sheet_h],
        "frames": n,
        "cols": cols,
        "rows": rows,
        "cell_size": [cell_w, cell_h],
        "stride": [stride_w, stride_h],
        "pad": pad,
        "rects": rects,
    }
