"""move_review_page.py — Standalone single-move review page & plain-words failure page (Deep-Dive Sec 4D).

Generates:
  1. `build_review_page`: one clean local HTML page per move showing the 3-view GIF, contact strip,
     marked Hit timestamps, past owner words, and an interactive verdict command box.
  2. `build_failure_page`: when the kit rejects its own build, one picture + one plain-words sentence
     explaining why so nobody digs through raw JSON.
"""
from __future__ import annotations

import html
import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _rel_uri(target: str | None, base_html: str) -> str:
    if not target:
        return ""
    try:
        return os.path.relpath(os.path.abspath(target), os.path.dirname(os.path.abspath(base_html))).replace("\\", "/")
    except ValueError:
        return "file:///" + os.path.abspath(target).replace("\\", "/")


def build_review_page(
    name: str,
    *,
    clip_path: str | None = None,
    gif_path: str | None = None,
    strip_path: str | None = None,
    ref_path: str | None = None,
    out_html: str,
    root: str = ROOT,
) -> dict[str, Any]:
    """Generate a single-move standalone local HTML review page."""
    hits: list[dict[str, Any]] = []
    dur_s = 0.0
    fps = 60
    if clip_path and os.path.isfile(clip_path):
        c = json.load(open(clip_path, encoding="utf-8"))
        dur_s = float((c.get("times") or [0.0])[-1])
        fps = int(c.get("fps") or 60)
        hits = [e for e in (c.get("events") or []) if isinstance(e, dict) and e.get("name") in ("Hit", "ReactHit")]

    past_words: list[str] = []
    try:
        import verdict_feedback as VF  # noqa: PLC0415

        past_words = VF.edits_for_piece(name, root=root).get("matched_critiques") or []
    except Exception:
        past_words = []

    gif_rel = _rel_uri(gif_path, out_html)
    strip_rel = _rel_uri(strip_path, out_html)
    ref_rel = _rel_uri(ref_path, out_html)

    hit_badges = "".join(
        f'<span class="badge">{html.escape(str(h.get("name")))} @ {float(h.get("t", 0.0)):.3f}s</span>'
        for h in hits
    ) or '<span class="muted">No Hit events</span>'
    past_html = "".join(f"<li>{html.escape(w)}</li>" for w in past_words) or '<li class="muted">No prior critiques recorded.</li>'
    ref_block = f'<div class="card"><h3>Reference</h3><img src="{html.escape(ref_rel)}" alt="Reference"></div>' if ref_rel else ""
    gif_block = f'<div class="card"><h3>3-View Live Playback</h3><img src="{html.escape(gif_rel)}" alt="3-View GIF"></div>' if gif_rel else ""
    strip_block = f'<div class="card wide"><h3>Key-Beat Contact Strip</h3><img src="{html.escape(strip_rel)}" alt="Contact Strip"></div>' if strip_rel else ""

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Review: {html.escape(name)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #12141a; color: #e6eaf2; margin: 0; padding: 24px; }}
  h1 {{ margin: 0 0 8px 0; font-size: 24px; }}
  .meta {{ color: #9aa4b8; margin-bottom: 16px; font-size: 14px; }}
  .badge {{ display: inline-block; background: #263147; color: #ffd166; border: 1px solid #3c4d6b; border-radius: 6px; padding: 3px 8px; margin: 2px 4px 2px 0; font-size: 12px; }}
  .muted {{ color: #7e889b; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; margin-top: 16px; }}
  .card {{ background: #1a1e27; border: 1px solid #2b3242; border-radius: 10px; padding: 14px; }}
  .wide {{ grid-column: 1 / -1; }}
  img {{ max-width: 100%; border-radius: 6px; background: #0c0e12; }}
  .verdict-box {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-top: 10px; }}
  input, select {{ background: #11141b; color: #e6eaf2; border: 1px solid #343d50; border-radius: 6px; padding: 8px 10px; font-size: 14px; }}
  input[type=text] {{ flex: 1; min-width: 260px; }}
  pre {{ background: #0d1016; padding: 10px 12px; border-radius: 6px; color: #7ee787; overflow-x: auto; }}
</style>
</head>
<body>
  <h1>{html.escape(name)}</h1>
  <div class="meta">Duration: {dur_s:.3f}s &bull; {fps} fps &bull; Events: {hit_badges}</div>
  <div class="grid">
    {gif_block}
    {ref_block}
    {strip_block}
    <div class="card">
      <h3>Past Owner Words</h3>
      <ul>{past_html}</ul>
    </div>
    <div class="card">
      <h3>Record Verdict (0–10 + Your Words)</h3>
      <div class="verdict-box">
        <label>Score: <input id="sc" type="number" min="0" max="10" value="8" style="width:64px"></label>
        <input id="wd" type="text" placeholder="e.g. legs look solid, love the hit 10 knockback">
      </div>
      <pre id="cmd">lune run kit verdict anim {html.escape(name)} 8 ""</pre>
    </div>
  </div>
<script>
  const sc = document.getElementById('sc'), wd = document.getElementById('wd'), cmd = document.getElementById('cmd');
  const piece = {json.dumps(name)};
  function upd() {{
    const w = (wd.value || '').replace(/"/g, "'");
    cmd.textContent = `lune run kit verdict anim ${{piece}} ${{sc.value || 0}} "${{w}}"`;
  }}
  sc.addEventListener('input', upd);
  wd.addEventListener('input', upd);
</script>
</body>
</html>
"""
    os.makedirs(os.path.dirname(os.path.abspath(out_html)), exist_ok=True)
    with open(out_html, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(doc)
    return {"schema": 1, "status": "pass", "html": out_html, "hits": len(hits)}


def build_failure_page(
    name: str,
    reason: str,
    *,
    picture_path: str | None = None,
    next_action: str | None = None,
    out_html: str,
) -> dict[str, Any]:
    """Generate a one-picture + one-plain-sentence failure page when the kit rejects a build."""
    pic_rel = _rel_uri(picture_path, out_html)
    pic_block = f'<img src="{html.escape(pic_rel)}" alt="Rejected build frame">' if pic_rel else ""
    next_block = f'<p class="next"><strong>Next:</strong> <code>{html.escape(next_action)}</code></p>' if next_action else ""
    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Rejected: {html.escape(name)}</title>
<style>
  body {{ font-family: system-ui, sans-serif; background: #171215; color: #f5e6e8; max-width: 920px; margin: 32px auto; padding: 0 20px; }}
  h1 {{ color: #ff6b6b; margin-bottom: 8px; }}
  .reason {{ font-size: 18px; background: #26191e; border-left: 4px solid #ff6b6b; padding: 14px 16px; border-radius: 6px; }}
  img {{ max-width: 100%; border-radius: 8px; margin-top: 18px; border: 1px solid #442830; }}
  .next {{ margin-top: 16px; color: #ffd166; }}
</style>
</head>
<body>
  <h1>Build Rejected: {html.escape(name)}</h1>
  <p class="reason">{html.escape(reason)}</p>
  {pic_block}
  {next_block}
</body>
</html>
"""
    os.makedirs(os.path.dirname(os.path.abspath(out_html)), exist_ok=True)
    with open(out_html, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(doc)
    return {"schema": 1, "status": "pass", "html": out_html}
