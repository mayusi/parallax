"""ref_board.py — PureRef-style visual + structured reference board per move dossier (§4.2).

Combines dossier phases, cited sources, reading cues, mistakes to avoid, R6 translation notes,
local footage frames, user-dropped reference images, and matched loved pose-bank entries into
a standalone `build/animations/ref_boards/<move>/board.json` + `index.html`.

    python kit/anim/ref_board.py <dossier_name> [--out <dir>] [--images <dir>] [--json]
"""
import html
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import proc_dossier as DS  # noqa: E402

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
POSE_BANK = os.path.join("_artifacts", "r6lib", "pose_bank.json")


def _scan_images(folder):
    if not folder or not os.path.isdir(folder):
        return []
    out = []
    for fn in sorted(os.listdir(folder)):
        if fn.lower().endswith(IMAGE_EXTS):
            out.append(os.path.join(folder, fn).replace("\\", "/"))
    return out


def _phase_tokens(phase):
    name = str(phase.get("name") or "").lower()
    if any(k in name for k in ("kamae", "guard", "idle", "ready", "start")):
        return ("guard", "idle", "wind", "ready")
    if any(k in name for k in ("furikaburi", "wind", "chamber", "coil", "antic")):
        return ("wind", "chamber", "antic")
    if any(k in name for k in ("cut", "strike", "hit", "kick", "thrust", "impact")):
        return ("strike", "contact", "peak", "swing")
    if any(k in name for k in ("zanshin", "follow", "recover", "settle", "end")):
        return ("follow", "recover", "land")
    return (name,) if name else ()


def _match_loved_poses(phases, category, limit=3):
    """Return top pose_bank matches grouped per dossier phase."""
    if not os.path.isfile(POSE_BANK):
        return {}, True
    try:
        bank = json.load(open(POSE_BANK, encoding="utf-8"))
    except (OSError, ValueError):
        return {}, True
    poses = bank.get("poses") or []
    cat = str(category or "").lower()
    grouped = {}
    for ph in phases:
        pname = str(ph.get("name") or "phase")
        toks = _phase_tokens(ph)
        scored = []
        for row in poses:
            rphase = str(row.get("phase") or "").lower()
            rkind = str(row.get("kind") or "").lower()
            score = 0
            if rphase and any(t in rphase or rphase in t for t in toks):
                score += 4
            if cat and (cat in rkind or (cat == "combat" and rkind in ("slash", "strike", "kick", "attack", "combat"))):
                score += 2
            if row.get("has_legs"):
                score += 1
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda item: (-item[0], str(item[1].get("name") or "")))
        seen = set()
        top = []
        for _, row in scored:
            nm = str(row.get("name") or "")
            if nm in seen:
                continue
            seen.add(nm)
            top.append({
                "name": nm,
                "pack": row.get("pack"),
                "kind": row.get("kind"),
                "phase": row.get("phase"),
                "t": row.get("t"),
                "duration": row.get("duration"),
                "turn_deg": row.get("turn"),
                "lean_deg": row.get("lean"),
                "stance_width": row.get("width"),
            })
            if len(top) >= limit:
                break
        grouped[pname] = top
    return grouped, False


def _render_html(board, out_dir):
    esc = html.escape
    rel = lambda p: esc(os.path.relpath(p, out_dir).replace("\\", "/"))  # noqa: E731

    phase_cards = []
    for ph in board["phases"]:
        pname = str(ph.get("name") or "")
        gs = ph.get("game_s") or [0, 0]
        matches = board["loved_matches"].get(pname) or []
        m_html = "".join(
            f"<li><b>{esc(str(m.get('name')))}</b> ({esc(str(m.get('kind')))}, phase={esc(str(m.get('phase')))}, "
            f"turn={m.get('turn_deg')}, lean={m.get('lean_deg')}, width={m.get('stance_width')})</li>"
            for m in matches
        ) or "<li class='muted'>No pose-bank matches found.</li>"
        phase_cards.append(
            f"<div class='card'><h3>{esc(pname)} <span class='tag'>{gs[0]}s..{gs[1]}s</span></h3>"
            f"<p>{esc(str(ph.get('body') or ''))}</p>"
            f"<div class='meta'>Source: {esc(str(ph.get('source') or ''))}</div>"
            f"<h4>Loved R6 Pose Matches</h4><ul>{m_html}</ul></div>"
        )

    img_cards = []
    for label, path in [("Footage", p) for p in board["footage_frames"]] + [("Reference", p) for p in board["reference_images"]]:
        img_cards.append(
            f"<div class='thumb'><img src='{rel(path)}' alt='{esc(label)}' />"
            f"<div class='cap'>{esc(label)}: {esc(os.path.basename(path))}</div></div>"
        )
    imgs_html = "".join(img_cards) or "<p class='muted'>No local footage frames or dropped reference images yet.</p>"

    cues_html = "".join(f"<li>{esc(str(x))}</li>" for x in board["reading_cues"])
    mistakes_html = "".join(f"<li>{esc(str(x))}</li>" for x in board["mistakes"])
    sources_html = "".join(
        f"<li><b>{esc(str(s.get('id') or ''))}</b>: {esc(str(s.get('cite') or ''))} — {esc(str(s.get('took') or ''))}</li>"
        for s in board["sources"]
    )
    r6_html = "".join(
        f"<li><b>{esc(str(k))}</b>: {esc(str(v))}</li>" for k, v in board["r6_translation"].items()
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Reference Board — {esc(board['dossier'])}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #121318; color: #e8ecf2; margin: 24px; line-height: 1.45; }}
  h1, h2, h3 {{ margin: 0 0 8px; color: #f6f8fc; }}
  .muted {{ color: #9aa3b2; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 14px; margin: 16px 0; }}
  .card {{ background: #1b1e27; border: 1px solid #2b3040; border-radius: 10px; padding: 14px; }}
  .tag {{ background: #29324a; color: #9ecbff; border-radius: 6px; padding: 2px 7px; font-size: 12px; margin-left: 6px; }}
  .meta {{ color: #9aa3b2; font-size: 12px; margin-bottom: 8px; }}
  .gallery {{ display: flex; flex-wrap: wrap; gap: 12px; margin: 12px 0; }}
  .thumb {{ background: #1b1e27; border: 1px solid #2b3040; border-radius: 8px; padding: 8px; max-width: 240px; }}
  .thumb img {{ max-width: 100%; border-radius: 4px; display: block; }}
  .cap {{ font-size: 12px; color: #9aa3b2; margin-top: 4px; word-break: break-all; }}
</style>
</head>
<body>
  <h1>Reference Board: {esc(board['dossier'])}</h1>
  <p class="muted">{esc(board['move'])} (category: {esc(board['category'])})</p>
  <div class="grid">
    <div class="card"><h2>Reading Cues</h2><ul>{cues_html}</ul></div>
    <div class="card"><h2>Mistakes to Avoid</h2><ul>{mistakes_html}</ul></div>
    <div class="card"><h2>R6 Translation</h2><ul>{r6_html}</ul></div>
  </div>
  <h2>Phases &amp; Loved Pose Matches</h2>
  <div class="grid">{"".join(phase_cards)}</div>
  <h2>Images &amp; Footage</h2>
  <div class="gallery">{imgs_html}</div>
  <div class="card"><h2>Sources</h2><ul>{sources_html}</ul></div>
</body>
</html>
"""


def build_board(dossier_name, out_dir=None, images_dir=None):
    """Build board.json + index.html for a move dossier."""
    d = DS.require(dossier_name)
    out = out_dir or os.path.join("build", "animations", "ref_boards", dossier_name)
    os.makedirs(out, exist_ok=True)

    footage = _scan_images(os.path.join("assets", "animations", "footage", dossier_name))
    footage += _scan_images(os.path.join("build", "animations", "footage", dossier_name))
    ref_imgs = _scan_images(images_dir) if images_dir else []
    default_refs = os.path.join("assets", "animations", "references", dossier_name)
    if os.path.isdir(default_refs):
        for p in _scan_images(default_refs):
            if p not in ref_imgs:
                ref_imgs.append(p)

    phases = list(d.get("phases") or [])
    loved_matches, pose_bank_missing = _match_loved_poses(phases, d.get("category"))
    board = {
        "schema": 1,
        "dossier": dossier_name,
        "move": str(d.get("move") or ""),
        "category": str(d.get("category") or ""),
        "phases": phases,
        "reading_cues": list(d.get("reading_cues") or []),
        "mistakes": list(d.get("mistakes") or []),
        "r6_translation": dict(d.get("r6_translation") or {}),
        "sources": list(d.get("sources") or []),
        "footage_frames": footage,
        "reference_images": ref_imgs,
        "loved_matches": loved_matches,
        "pose_bank_missing": pose_bank_missing,
    }
    json_path = os.path.join(out, "board.json").replace("\\", "/")
    html_path = os.path.join(out, "index.html").replace("\\", "/")
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(board, fh, indent=2)
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(_render_html(board, out))

    return {
        "dossier": dossier_name,
        "out_dir": out.replace("\\", "/"),
        "html": html_path,
        "json": json_path,
        "phase_count": len(phases),
        "loved_matches": sum(len(v) for v in loved_matches.values()),
        "image_count": len(ref_imgs),
        "footage_count": len(footage),
        "pose_bank_missing": pose_bank_missing,
    }


def _flag(args, name, default=None):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    pos = [a for i, a in enumerate(argv) if not a.startswith("-") and (i == 0 or argv[i - 1] not in ("--out", "--images"))]
    if not pos:
        print("usage: python kit/anim/ref_board.py <dossier_name> [--out <dir>] [--images <dir>] [--json]")
        sys.exit(2)
    res = build_board(pos[0], out_dir=_flag(argv, "--out"), images_dir=_flag(argv, "--images"))
    print(json.dumps(res, indent=1))
