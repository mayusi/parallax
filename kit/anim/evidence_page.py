"""evidence_page.py — Standalone one-page evidence sheet per finished animation (§4.8).

Combines reference board, design/blocking lock state, clip metrics, procedural gates, pass audit,
ACL export fidelity reading, and preview artifacts into `build/animations/evidence/<Name>/index.html`
and `evidence.json`.

    python kit/anim/evidence_page.py <Name> [--dossier <d>] [--clip <path>] [--out <dir>] [--json]
"""
import html
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402
import fidelity as FID  # noqa: E402
import proc_gates as PG  # noqa: E402
import ref_board as RB  # noqa: E402


def _collect_previews(name):
    found = []
    for folder in (
        os.path.join("assets", "animations", f"{name}.look"),
        os.path.join("assets", "animations", f"{name}.sheet"),
        os.path.join("build", "animations"),
    ):
        if not os.path.isdir(folder):
            continue
        for fn in sorted(os.listdir(folder)):
            low = fn.lower()
            if folder.endswith(("look", "sheet")) or low.startswith(name.lower()):
                if low.endswith((".png", ".gif", ".jpg", ".html")):
                    found.append(os.path.join(folder, fn).replace("\\", "/"))
    return found


def _design_blocking_status(name, dossier_name):
    design_state = "not present"
    if dossier_name:
        ddoc = os.path.join("assets", "animations", "direction", f"{dossier_name}.md")
        if os.path.isfile(ddoc):
            design_state = f"present ({ddoc.replace(os.sep, '/')})"
    blocking_state = "not checked"
    rec_path = os.path.join("assets", "animations", f"{name}.block.json")
    if os.path.isfile(rec_path):
        try:
            rec = json.load(open(rec_path, encoding="utf-8"))
            approved = rec.get("approved") or {}
            blocking_state = f"approved (id={approved.get('id')})" if approved else "recorded (unapproved)"
        except (OSError, ValueError):
            blocking_state = "unreadable"
    return {"design": design_state, "blocking": blocking_state}


def build_evidence(name, dossier_name=None, clip_path=None, out_dir=None):
    """Build evidence.json + standalone index.html for a clip."""
    cpath = clip_path or FID.find_clip_path(name)
    clip_data = None
    if cpath and os.path.isfile(cpath):
        clip_data = json.load(open(cpath, encoding="utf-8"))
    dossier = dossier_name or (clip_data.get("dossier") if isinstance(clip_data, dict) else None)

    ref_info = {"status": "no dossier"}
    if dossier:
        board_html = os.path.join("build", "animations", "ref_boards", dossier, "index.html")
        try:
            if not os.path.isfile(board_html):
                ref_info = RB.build_board(dossier)
            else:
                ref_info = {"dossier": dossier, "html": board_html.replace("\\", "/"), "status": "present"}
        except BaseException as exc:
            ref_info = {"dossier": dossier, "status": f"unavailable ({exc})"}

    db_state = _design_blocking_status(name, dossier)

    metrics_data = "not present"
    gates_data = "not checked"
    pass_record = "not present"
    if isinstance(clip_data, dict):
        rig = C.load_rig(clip_data.get("rig") or "R6")
        metrics_data = C.metrics(clip_data, rig)
        pass_record = clip_data.get("pass_record") or "not recorded"
        if dossier and os.path.isfile(os.path.join("assets", "animations", "dossiers", f"{dossier}.json")):
            try:
                gates_data = PG.check(clip_data, dossier)
            except BaseException as exc:
                gates_data = {"status": f"error ({exc})"}

    fid_data = "no exported model.json"
    mpath = FID.find_model_path(name)
    if isinstance(clip_data, dict) and mpath and os.path.isfile(mpath):
        try:
            fid_data = FID.measure_fidelity(clip_data, json.load(open(mpath, encoding="utf-8")))
        except BaseException as exc:
            fid_data = {"status": f"error ({exc})"}

    previews = _collect_previews(name)
    sections = {
        "reference_board": ref_info,
        "design_and_blocking": db_state,
        "metrics": metrics_data,
        "proc_gates": gates_data,
        "pass_record": pass_record,
        "fidelity": fid_data,
        "previews": previews,
    }

    out = out_dir or os.path.join("build", "animations", "evidence", name)
    os.makedirs(out, exist_ok=True)
    json_path = os.path.join(out, "evidence.json").replace("\\", "/")
    html_path = os.path.join(out, "index.html").replace("\\", "/")
    payload = {"schema": 1, "name": name, "dossier": dossier, "clip": cpath, "sections": sections}
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    esc = html.escape
    rel = lambda p: esc(os.path.relpath(p, out).replace("\\", "/"))  # noqa: E731
    media = "".join(
        f"<div class='thumb'><img src='{rel(p)}' alt='{esc(os.path.basename(p))}' /><div class='cap'>{esc(os.path.basename(p))}</div></div>"
        for p in previews
        if p.lower().endswith((".png", ".gif", ".jpg"))
    ) or "<p class='muted'>No rendered previews on disk.</p>"

    ref_link = (
        f"<a href='{rel(ref_info['html'])}'>{esc(ref_info['html'])}</a>"
        if isinstance(ref_info, dict) and ref_info.get("html")
        else esc(json.dumps(ref_info))
    )

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Evidence Page — {esc(name)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #101217; color: #e8ecf2; margin: 24px; line-height: 1.45; }}
  h1, h2 {{ margin: 0 0 8px; color: #f6f8fc; }}
  a {{ color: #7cc0ff; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; margin: 16px 0; }}
  .card {{ background: #191d26; border: 1px solid #2b3040; border-radius: 10px; padding: 14px; }}
  pre {{ white-space: pre-wrap; word-break: break-word; background: #12151c; padding: 10px; border-radius: 6px; font-size: 12px; }}
  .gallery {{ display: flex; flex-wrap: wrap; gap: 12px; }}
  .thumb {{ background: #191d26; border: 1px solid #2b3040; border-radius: 8px; padding: 8px; max-width: 240px; }}
  .thumb img {{ max-width: 100%; display: block; border-radius: 4px; }}
  .cap, .muted {{ font-size: 12px; color: #9aa3b2; }}
</style>
</head>
<body>
  <h1>Evidence Page: {esc(name)}</h1>
  <p class="muted">Dossier: {esc(str(dossier or 'none'))} | Clip: {esc(str(cpath or 'not present'))}</p>
  <div class="grid">
    <div class="card"><h2>Reference Board</h2><p>{ref_link}</p></div>
    <div class="card"><h2>Design &amp; Blocking</h2><pre>{esc(json.dumps(db_state, indent=2))}</pre></div>
    <div class="card"><h2>Export Fidelity (ACL)</h2><pre>{esc(json.dumps(fid_data, indent=2))}</pre></div>
  </div>
  <div class="grid">
    <div class="card"><h2>Clip Metrics</h2><pre>{esc(json.dumps(metrics_data, indent=2))}</pre></div>
    <div class="card"><h2>Procedural Gates</h2><pre>{esc(json.dumps(gates_data, indent=2))}</pre></div>
    <div class="card"><h2>Pass Audit</h2><pre>{esc(json.dumps(pass_record, indent=2))}</pre></div>
  </div>
  <div class="card"><h2>Previews &amp; Renders</h2><div class="gallery">{media}</div></div>
</body>
</html>
"""
    with open(html_path, "w", encoding="utf-8") as fh:
        fh.write(page)

    return {
        "name": name,
        "dossier": dossier,
        "out_dir": out.replace("\\", "/"),
        "html": html_path,
        "json": json_path,
        "sections": sections,
    }


def _flag(args, name, default=None):
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else default


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    argv = sys.argv[1:]
    pos = [a for i, a in enumerate(argv) if not a.startswith("-") and (i == 0 or argv[i - 1] not in ("--dossier", "--clip", "--out"))]
    if not pos:
        print("usage: python kit/anim/evidence_page.py <Name> [--dossier <d>] [--clip <path>] [--out <dir>] [--json]")
        sys.exit(2)
    res = build_evidence(pos[0], dossier_name=_flag(argv, "--dossier"), clip_path=_flag(argv, "--clip"), out_dir=_flag(argv, "--out"))
    print(json.dumps(res, indent=1))
