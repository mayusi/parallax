"""move_review_page.py — Standalone single-move review page, diff strip, synced playback, local verdict server & plain-words failure page (Deep-Dive Sec 4D).

Generates:
  1. `build_review_page`: one clean local HTML page per move showing side-by-side synced Reference
     vs 3-View Result playback controls, Key-Beat contact strip, "What Changed" diff strip against
     a prior round strip (when present), marked Hit timestamps, past owner words, and an interactive
     verdict submission form (`POST /verdict`) with copyable `lune run kit verdict anim ...` fallback.
  2. `build_failure_page`: when the kit rejects its own build, one picture + one plain-words sentence
     explaining why so nobody digs through raw JSON.
  3. `serve_review_page`: optional localhost HTTP server serving the review page + safe `POST /verdict`.

CLI:
    python kit/anim/move_review_page.py build <Name> --out <review.html> [--clip <c>] [--gif <g>] [--strip <s>] [--prior-strip <p>] [--ref <r>]
    python kit/anim/move_review_page.py failure <Name> --reason "<why>" --out <failure.html> [--picture <p>] [--next-action <cmd>]
    python kit/anim/move_review_page.py serve <Name> --html <review.html> [--port 8765]
"""
from __future__ import annotations

import datetime
import html
import http.server
import json
import math
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
from typing import Any, Callable

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

_SAFE_PIECE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,120}$")


def _rel_uri(target: str | None, base_html: str) -> str:
    if not target:
        return ""
    try:
        return os.path.relpath(os.path.abspath(target), os.path.dirname(os.path.abspath(base_html))).replace("\\", "/")
    except ValueError:
        return "file:///" + os.path.abspath(target).replace("\\", "/")


def build_diff_strip(
    prior_strip_path: str,
    current_strip_path: str,
    out_diff_path: str,
) -> dict[str, Any]:
    """Build a visual 'What Changed' comparison strip (Prior | Current | Diff Heatmap) and pixel delta metrics."""
    import numpy as np  # noqa: PLC0415
    from PIL import Image, ImageDraw  # noqa: PLC0415

    with Image.open(current_strip_path) as cur_im:
        cur_rgb = cur_im.convert("RGB")
        cw, ch = cur_rgb.size
        cur_arr = np.asarray(cur_rgb, dtype=np.float32)

    with Image.open(prior_strip_path) as prev_im:
        prev_rgb = prev_im.convert("RGB")
        if prev_rgb.size != (cw, ch):
            prev_rgb = prev_rgb.resize((cw, ch), Image.Resampling.BILINEAR)
        prev_arr = np.asarray(prev_rgb, dtype=np.float32)

    abs_diff = np.abs(cur_arr - prev_arr).mean(axis=2)
    changed_mask = abs_diff > 12.0
    changed_pct = round(float(changed_mask.mean()) * 100.0, 2)
    mean_abs_diff = round(float(abs_diff.mean()), 2)
    max_abs_diff = round(float(abs_diff.max()), 2)

    # Render heatmap: dimmed grayscale current image + bright magenta/amber overlay on changed pixels
    gray = cur_arr.mean(axis=2, keepdims=True) * 0.35
    heat = np.repeat(gray, 3, axis=2)
    norm_d = np.clip((abs_diff - 12.0) / 85.0, 0.0, 1.0)
    heat[:, :, 0] = np.where(changed_mask, np.clip(180.0 + 75.0 * norm_d, 0, 255), heat[:, :, 0])
    heat[:, :, 1] = np.where(changed_mask, np.clip(70.0 + 165.0 * (1.0 - norm_d), 0, 255), heat[:, :, 1])
    heat[:, :, 2] = np.where(changed_mask, np.clip(90.0 + 140.0 * norm_d, 0, 255), heat[:, :, 2])
    heat_im = Image.fromarray(heat.astype(np.uint8), mode="RGB")

    banner_h = 26
    total_h = (ch + banner_h) * 3
    canvas = Image.new("RGB", (cw, total_h), (18, 20, 26))
    draw = ImageDraw.Draw(canvas)

    rows = [
        (f"PRIOR ROUND ({os.path.basename(prior_strip_path)})", prev_rgb),
        (f"CURRENT ROUND ({os.path.basename(current_strip_path)})", cur_rgb),
        (f"WHAT CHANGED DIFF HEATMAP — {changed_pct:.2f}% pixels changed (mean delta={mean_abs_diff:.1f})", heat_im),
    ]
    y_off = 0
    for label, img in rows:
        draw.rectangle([0, y_off, cw, y_off + banner_h - 1], fill=(28, 33, 44))
        draw.text((10, y_off + 6), label, fill=(235, 240, 250))
        canvas.paste(img, (0, y_off + banner_h))
        y_off += banner_h + ch

    os.makedirs(os.path.dirname(os.path.abspath(out_diff_path)), exist_ok=True)
    canvas.save(out_diff_path)
    return {
        "diff_strip": out_diff_path,
        "changed_pct": changed_pct,
        "mean_abs_diff": mean_abs_diff,
        "max_abs_diff": max_abs_diff,
    }


def _discover_prior_strip(strip_path: str | None) -> str | None:
    if not strip_path:
        return None
    d = os.path.dirname(os.path.abspath(strip_path))
    base = os.path.basename(strip_path)
    stem, ext = os.path.splitext(base)
    for cand in (
        os.path.join(d, f"{stem}.prev{ext}"),
        os.path.join(d, f"{stem}.prior{ext}"),
    ):
        if os.path.isfile(cand):
            return cand
    return None


def build_review_page(
    name: str,
    *,
    clip_path: str | None = None,
    gif_path: str | None = None,
    strip_path: str | None = None,
    prior_strip_path: str | None = None,
    ref_path: str | None = None,
    out_html: str,
    root: str = ROOT,
) -> dict[str, Any]:
    """Generate a single-move standalone local HTML review page with synced playback, diff strip, and verdict form."""
    hits: list[dict[str, Any]] = []
    dur_s = 0.0
    fps = 60
    if clip_path and os.path.isfile(clip_path):
        with open(clip_path, encoding="utf-8") as fh:
            c = json.load(fh)
        dur_s = float((c.get("times") or [0.0])[-1])
        fps = int(c.get("fps") or 60)
        hits = [e for e in (c.get("events") or []) if isinstance(e, dict) and e.get("name") in ("Hit", "ReactHit")]

    past_words: list[str] = []
    try:
        import verdict_feedback as VF  # noqa: PLC0415

        past_words = VF.edits_for_piece(name, root=root).get("matched_critiques") or []
    except Exception:
        past_words = []

    eff_prior = prior_strip_path if (prior_strip_path and os.path.isfile(prior_strip_path)) else _discover_prior_strip(strip_path)
    diff_info: dict[str, Any] | None = None
    diff_strip_path: str | None = None
    if strip_path and os.path.isfile(strip_path) and eff_prior and os.path.isfile(eff_prior):
        out_dir = os.path.dirname(os.path.abspath(out_html))
        out_stem = os.path.splitext(os.path.basename(out_html))[0]
        diff_strip_path = os.path.join(out_dir, f"{out_stem}.diff_strip.png")
        try:
            diff_info = build_diff_strip(eff_prior, strip_path, diff_strip_path)
        except Exception:
            diff_info = None
            diff_strip_path = None

    gif_rel = _rel_uri(gif_path, out_html) if (gif_path and os.path.isfile(gif_path)) else _rel_uri(gif_path, out_html)
    strip_rel = _rel_uri(strip_path, out_html) if strip_path else ""
    prior_rel = _rel_uri(eff_prior, out_html) if eff_prior else ""
    diff_rel = _rel_uri(diff_strip_path, out_html) if diff_strip_path else ""
    ref_rel = _rel_uri(ref_path, out_html) if ref_path else ""

    hit_badges = "".join(
        f'<span class="badge" data-hit-t="{float(h.get("t", 0.0)):.3f}">{html.escape(str(h.get("name")))} @ {float(h.get("t", 0.0)):.3f}s</span>'
        for h in hits
    ) or '<span class="muted">No Hit events</span>'
    past_html = "".join(f"<li>{html.escape(w)}</li>" for w in past_words) or '<li class="muted">No prior critiques recorded.</li>'

    # Side-by-side synced playback block
    playback_panes = []
    if ref_rel:
        playback_panes.append(
            f'<div class="pane"><div class="pane-label">Reference</div>'
            f'<div class="media-wrap"><img id="ref-media" class="sync-media" data-base-src="{html.escape(ref_rel)}" src="{html.escape(ref_rel)}" alt="Reference"><canvas id="ref-canvas" class="pause-canvas" hidden></canvas></div></div>'
        )
    if gif_rel:
        playback_panes.append(
            f'<div class="pane"><div class="pane-label">3-View Live Result</div>'
            f'<div class="media-wrap"><img id="res-media" class="sync-media" data-base-src="{html.escape(gif_rel)}" src="{html.escape(gif_rel)}" alt="3-View GIF"><canvas id="res-canvas" class="pause-canvas" hidden></canvas></div></div>'
        )
    synced_block = ""
    if playback_panes:
        synced_block = f"""
    <div class="card wide" id="synced-playback-card">
      <div class="card-head">
        <h3>Side-by-Side Synced Playback</h3>
        <div class="sync-controls">
          <button type="button" id="btn-play-pause" class="btn">Pause</button>
          <button type="button" id="btn-restart-sync" class="btn">Restart Sync</button>
          <label class="ctrl-label">Rate:
            <select id="sel-rate">
              <option value="0.25">0.25x</option>
              <option value="0.5">0.5x</option>
              <option value="1" selected>1.0x</option>
            </select>
          </label>
          <span id="sync-status" class="muted">Synced live loop</span>
        </div>
      </div>
      <div class="side-by-side">
        {"".join(playback_panes)}
      </div>
    </div>"""

    strip_block = (
        f'<div class="card wide"><h3>Key-Beat Contact Strip</h3><img src="{html.escape(strip_rel)}" alt="Contact Strip"></div>'
        if strip_rel
        else ""
    )

    diff_block = ""
    if diff_info and diff_rel:
        diff_block = f"""
    <div class="card wide" id="what-changed-card">
      <div class="card-head">
        <h3>What Changed (Prior vs Current Diff Strip)</h3>
        <div class="sync-controls">
          <span class="badge">{diff_info['changed_pct']:.2f}% pixels changed</span>
          <span class="muted">mean RGB delta: {diff_info['mean_abs_diff']:.1f}</span>
          <button type="button" id="btn-diff-view" class="btn">Diff Heatmap</button>
          <button type="button" id="btn-prior-view" class="btn">Prior Only</button>
          <button type="button" id="btn-curr-view" class="btn">Current Only</button>
        </div>
      </div>
      <img id="diff-img" src="{html.escape(diff_rel)}" data-diff="{html.escape(diff_rel)}" data-prior="{html.escape(prior_rel)}" data-curr="{html.escape(strip_rel)}" alt="What Changed Diff Strip">
    </div>"""

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Review: {html.escape(name)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; background: #12141a; color: #e6eaf2; margin: 0; padding: 24px; }}
  h1 {{ margin: 0 0 8px 0; font-size: 24px; }}
  h3 {{ margin: 0 0 10px 0; font-size: 16px; }}
  .meta {{ color: #9aa4b8; margin-bottom: 16px; font-size: 14px; }}
  .badge {{ display: inline-block; background: #263147; color: #ffd166; border: 1px solid #3c4d6b; border-radius: 6px; padding: 3px 8px; margin: 2px 4px 2px 0; font-size: 12px; }}
  .muted {{ color: #7e889b; font-size: 13px; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; margin-top: 16px; }}
  .card {{ background: #1a1e27; border: 1px solid #2b3242; border-radius: 10px; padding: 14px; }}
  .wide {{ grid-column: 1 / -1; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; margin-bottom: 10px; }}
  .sync-controls {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }}
  .side-by-side {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 14px; align-items: start; }}
  .pane {{ background: #12161f; border: 1px solid #262e3e; border-radius: 8px; padding: 10px; }}
  .pane-label {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.06em; color: #9aa4b8; margin-bottom: 6px; }}
  .media-wrap {{ position: relative; }}
  img, .pause-canvas {{ max-width: 100%; border-radius: 6px; background: #0c0e12; display: block; }}
  .btn {{ background: #253048; color: #e6eaf2; border: 1px solid #3a4a6a; border-radius: 6px; padding: 6px 12px; font-size: 13px; cursor: pointer; }}
  .btn:hover {{ background: #31405f; }}
  .btn-primary {{ background: #2b6cb0; border-color: #3b82f6; }}
  .btn-primary:hover {{ background: #3182ce; }}
  .ctrl-label {{ font-size: 13px; color: #b8c2d6; }}
  .verdict-box {{ display: flex; gap: 10px; flex-wrap: wrap; align-items: center; margin-top: 10px; }}
  input, select {{ background: #11141b; color: #e6eaf2; border: 1px solid #343d50; border-radius: 6px; padding: 8px 10px; font-size: 14px; }}
  input[type=text] {{ flex: 1; min-width: 260px; }}
  pre {{ background: #0d1016; padding: 10px 12px; border-radius: 6px; color: #7ee787; overflow-x: auto; margin: 10px 0 6px 0; }}
  .status-line {{ margin-top: 8px; font-size: 13px; min-height: 18px; }}
  .status-ok {{ color: #7ee787; }}
  .status-err {{ color: #ff6b6b; }}
</style>
</head>
<body>
  <h1>{html.escape(name)}</h1>
  <div class="meta">Duration: {dur_s:.3f}s &bull; {fps} fps &bull; Events: {hit_badges}</div>
  <div class="grid">
    {synced_block}
    {diff_block}
    {strip_block}
    <div class="card">
      <h3>Past Owner Words</h3>
      <ul>{past_html}</ul>
    </div>
    <div class="card">
      <h3>Record Verdict (0–10 + Your Words)</h3>
      <div class="verdict-box">
        <label>Score: <input id="sc" type="number" min="0" max="10" step="0.5" value="8" style="width:72px"></label>
        <input id="wd" type="text" placeholder="e.g. legs look solid, love the hit 10 knockback">
        <button type="button" id="btn-submit-verdict" class="btn btn-primary">Submit Verdict</button>
      </div>
      <div id="verdict-status" class="status-line muted"></div>
      <div class="card-head" style="margin-top:8px;margin-bottom:0;">
        <span class="muted">CLI fallback (for static file viewing):</span>
        <button type="button" id="btn-copy-cmd" class="btn">Copy Command</button>
      </div>
      <pre id="cmd">lune run kit verdict anim {html.escape(name)} 8 ""</pre>
    </div>
  </div>
<script>
  const piece = {json.dumps(name)};
  const sc = document.getElementById('sc');
  const wd = document.getElementById('wd');
  const cmd = document.getElementById('cmd');
  const vStatus = document.getElementById('verdict-status');
  const btnSubmit = document.getElementById('btn-submit-verdict');
  const btnCopy = document.getElementById('btn-copy-cmd');

  function upd() {{
    const w = (wd.value || '').replace(/"/g, "'");
    cmd.textContent = `lune run kit verdict anim ${{piece}} ${{sc.value || 0}} "${{w}}"`;
  }}
  sc.addEventListener('input', upd);
  wd.addEventListener('input', upd);
  upd();

  btnCopy.addEventListener('click', async () => {{
    try {{
      await navigator.clipboard.writeText(cmd.textContent);
      vStatus.className = 'status-line status-ok';
      vStatus.textContent = 'Copied verdict CLI command to clipboard.';
    }} catch (_e) {{
      vStatus.className = 'status-line muted';
      vStatus.textContent = 'Select and copy the command box above.';
    }}
  }});

  btnSubmit.addEventListener('click', async () => {{
    if (!window.location.protocol.startsWith('http')) {{
      vStatus.className = 'status-line muted';
      vStatus.textContent = 'Opened as static file — run the copied CLI command or start serve_review_page.';
      return;
    }}
    vStatus.className = 'status-line muted';
    vStatus.textContent = 'Recording verdict...';
    try {{
      const resp = await fetch('/verdict', {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ piece, score: parseFloat(sc.value || '0'), words: wd.value || '' }})
      }});
      const data = await resp.json();
      if (resp.ok && data.status === 'pass') {{
        const faults = (data.parsed_faults || []).length ? ` (faults: ${{data.parsed_faults.join(', ')}})` : '';
        vStatus.className = 'status-line status-ok';
        vStatus.textContent = `Recorded ${{piece}} = ${{data.score}}/10 via ${{data.method}}${{faults}}`;
      }} else {{
        vStatus.className = 'status-line status-err';
        vStatus.textContent = `Error: ${{data.summary || resp.statusText}}`;
      }}
    }} catch (err) {{
      vStatus.className = 'status-line status-err';
      vStatus.textContent = `Failed to reach /verdict server: ${{err}}`;
    }}
  }});

  // Side-by-side synced playback controls
  const medias = Array.from(document.querySelectorAll('.sync-media'));
  const btnPlay = document.getElementById('btn-play-pause');
  const btnRestart = document.getElementById('btn-restart-sync');
  const selRate = document.getElementById('sel-rate');
  const syncStatus = document.getElementById('sync-status');
  let paused = false;
  let rateTimer = null;

  function restartSync() {{
    const stamp = Date.now();
    medias.forEach((img) => {{
      const base = img.getAttribute('data-base-src') || img.src.split('?')[0];
      img.src = base + (base.includes('?') ? '&' : '?') + 'sync=' + stamp;
    }});
    if (syncStatus) syncStatus.textContent = 'Restarted both views in sync';
  }}

  function setPaused(nextPaused) {{
    paused = nextPaused;
    medias.forEach((img) => {{
      const wrap = img.parentElement;
      const canvas = wrap ? wrap.querySelector('.pause-canvas') : null;
      if (!canvas) return;
      if (paused && img.naturalWidth > 0) {{
        canvas.width = img.naturalWidth;
        canvas.height = img.naturalHeight;
        const ctx = canvas.getContext('2d');
        if (ctx) ctx.drawImage(img, 0, 0);
        img.hidden = true;
        canvas.hidden = false;
      }} else {{
        canvas.hidden = true;
        img.hidden = false;
      }}
    }});
    if (btnPlay) btnPlay.textContent = paused ? 'Play' : 'Pause';
    if (syncStatus) syncStatus.textContent = paused ? 'Paused (synced frame hold)' : 'Synced live loop';
  }}

  if (btnPlay) btnPlay.addEventListener('click', () => setPaused(!paused));
  if (btnRestart) btnRestart.addEventListener('click', () => {{ setPaused(false); restartSync(); }});
  if (selRate) {{
    selRate.addEventListener('change', () => {{
      if (rateTimer) {{ clearInterval(rateTimer); rateTimer = null; }}
      const r = parseFloat(selRate.value || '1');
      if (r < 1.0 && !paused) {{
        const periodMs = Math.max(250, Math.round(({max(dur_s, 0.5):.3f} / r) * 1000));
        rateTimer = setInterval(() => {{ if (!paused) restartSync(); }}, periodMs);
      }}
      if (syncStatus) syncStatus.textContent = `Synced rate ${{r}}x`;
    }});
  }}

  // Diff strip view switcher
  const diffImg = document.getElementById('diff-img');
  if (diffImg) {{
    const bDiff = document.getElementById('btn-diff-view');
    const bPrior = document.getElementById('btn-prior-view');
    const bCurr = document.getElementById('btn-curr-view');
    if (bDiff) bDiff.addEventListener('click', () => {{ diffImg.src = diffImg.dataset.diff; }});
    if (bPrior) bPrior.addEventListener('click', () => {{ diffImg.src = diffImg.dataset.prior; }});
    if (bCurr) bCurr.addEventListener('click', () => {{ diffImg.src = diffImg.dataset.curr; }});
  }}
</script>
</body>
</html>
"""
    os.makedirs(os.path.dirname(os.path.abspath(out_html)), exist_ok=True)
    with open(out_html, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(doc)
    res: dict[str, Any] = {
        "schema": 1,
        "status": "pass",
        "html": out_html,
        "hits": len(hits),
        "has_synced_playback": bool(playback_panes),
        "has_diff_strip": bool(diff_info),
    }
    if diff_info:
        res["diff_strip"] = diff_info["diff_strip"]
        res["diff_stats"] = {
            "changed_pct": diff_info["changed_pct"],
            "mean_abs_diff": diff_info["mean_abs_diff"],
            "max_abs_diff": diff_info["max_abs_diff"],
        }
    return res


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


def record_verdict_safe(
    piece: str,
    score: float,
    words: str = "",
    *,
    root: str = ROOT,
    use_cli: bool = True,
) -> dict[str, Any]:
    """Safely record an owner verdict via sanctioned `lune run kit verdict anim` CLI or fallback file contract."""
    piece_s = str(piece or "").strip()
    if not _SAFE_PIECE_RE.match(piece_s):
        raise ValueError(f"invalid piece name: {piece_s!r}")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(float(score)):
        raise ValueError(f"invalid score: {score!r}")
    sc_val = float(score)
    if sc_val < 0.0 or sc_val > 10.0:
        raise ValueError(f"score must be in [0, 10], got {sc_val}")
    words_s = str(words or "").strip()[:500]

    parsed = {"faults": [], "edits": {}}
    try:
        import verdict_feedback as VF  # noqa: PLC0415

        parsed = VF.parse_verdict_words(words_s)
    except Exception:
        pass

    lune_bin = shutil.which("lune") if use_cli else None
    if lune_bin and os.path.isdir(os.path.join(root, "kit")):
        proc = subprocess.run(
            [lune_bin, "run", "kit", "verdict", "anim", piece_s, f"{sc_val:g}", words_s],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0:
            return {
                "schema": 1,
                "status": "pass",
                "piece": piece_s,
                "score": sc_val,
                "words": words_s,
                "parsed_faults": parsed.get("faults", []),
                "suggested_edits": parsed.get("edits", {}),
                "method": "lune_cli",
            }

    # Sanctioned fallback: verdict_actions + .verify/make/verdicts_log.json
    action_taken = "logged"
    try:
        import verdict_actions as VA  # noqa: PLC0415

        if sc_val <= 3.0:
            VA.record_rejection(
                piece_s,
                sc_val,
                route="unknown",
                words=words_s,
                path=os.path.join(root, VA.REJECTED_PATH),
                root=root,
            )
            action_taken = "rejected_recorded"
        elif sc_val >= 7.0:
            VA.on_keeper(
                piece_s,
                sc_val,
                path=os.path.join(root, VA.KEEPERS_PATH),
            )
            action_taken = "keeper_recorded"
    except Exception:
        pass

    log_path = os.path.join(root, ".verify", "make", "verdicts_log.json")
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    log_doc: dict[str, Any] = {"schema": 1, "verdicts": []}
    if os.path.isfile(log_path):
        try:
            with open(log_path, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict) and isinstance(loaded.get("verdicts"), list):
                log_doc = loaded
        except (OSError, ValueError):
            pass
    log_doc["verdicts"].append({
        "piece": piece_s,
        "score": sc_val,
        "words": words_s,
        "parsed_faults": parsed.get("faults", []),
        "suggested_edits": parsed.get("edits", {}),
        "action": action_taken,
        "date": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
    })
    with open(log_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(log_doc, fh, indent=1)
        fh.write("\n")

    return {
        "schema": 1,
        "status": "pass",
        "piece": piece_s,
        "score": sc_val,
        "words": words_s,
        "parsed_faults": parsed.get("faults", []),
        "suggested_edits": parsed.get("edits", {}),
        "method": "file_contract",
        "log": os.path.relpath(log_path, root).replace("\\", "/"),
    }


def serve_review_page(
    name: str,
    html_path: str,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    root: str = ROOT,
    verdict_handler: Callable[[str, float, str], dict[str, Any]] | None = None,
    use_cli: bool = True,
    background: bool = False,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    """Start a localhost interactive review server serving `html_path` + safe `POST /verdict`."""
    abs_html = os.path.abspath(html_path)
    if not os.path.isfile(abs_html):
        raise FileNotFoundError(f"review HTML not found: {abs_html}")
    base_dir = os.path.dirname(abs_html)
    abs_root = os.path.abspath(root)

    def _is_within(path: str, parent: str) -> bool:
        try:
            return os.path.commonpath([os.path.abspath(path), os.path.abspath(parent)]) == os.path.abspath(parent)
        except ValueError:
            return False

    class _ReviewHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            parsed_url = urllib.parse.urlparse(self.path)
            rel = urllib.parse.unquote(parsed_url.path or "/")
            if rel in ("/", "/index.html"):
                target = abs_html
            else:
                rel_clean = rel.lstrip("/")
                target = os.path.abspath(os.path.join(base_dir, rel_clean))
                if not (_is_within(target, base_dir) or _is_within(target, abs_root)):
                    self.send_error(403, "Forbidden")
                    return
            if not os.path.isfile(target):
                self.send_error(404, "Not Found")
                return
            ctype, _ = mimetypes.guess_type(target)
            with open(target, "rb") as fh:
                body = fh.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            parsed_url = urllib.parse.urlparse(self.path)
            if parsed_url.path != "/verdict":
                self._send_json(404, {"schema": 1, "status": "fail", "summary": "unknown endpoint"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                length = -1
            if length <= 0 or length > 65536:
                self._send_json(400, {"schema": 1, "status": "fail", "summary": "invalid body length"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    raise ValueError("JSON object required")
                p_name = str(body.get("piece") or name).strip()
                score = float(body["score"])
                words = str(body.get("words") or "")
                if verdict_handler is not None:
                    res = verdict_handler(p_name, score, words)
                else:
                    res = record_verdict_safe(p_name, score, words, root=root, use_cli=use_cli)
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(400, {"schema": 1, "status": "fail", "summary": str(exc)})

    server = http.server.ThreadingHTTPServer((host, int(port)), _ReviewHandler)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    if background:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        return server, url
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return server, url


def _flag(argv: list[str], key: str, default: str | None = None) -> str | None:
    if key in argv:
        idx = argv.index(key)
        if idx + 1 < len(argv) and not argv[idx + 1].startswith("--"):
            return argv[idx + 1]
    return default


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__ or "")
        return 0
    indent = 1 if "--pretty" in args else None
    cmd = args[0]
    if cmd == "build" and len(args) >= 2:
        name = args[1]
        out_html = _flag(args, "--out") or os.path.join(ROOT, "build", "animations", f"{name}.review.html")
        rep = build_review_page(
            name,
            clip_path=_flag(args, "--clip"),
            gif_path=_flag(args, "--gif"),
            strip_path=_flag(args, "--strip"),
            prior_strip_path=_flag(args, "--prior-strip"),
            ref_path=_flag(args, "--ref"),
            out_html=out_html,
            root=ROOT,
        )
        print(json.dumps(rep, indent=indent))
        return 0
    if cmd == "failure" and len(args) >= 2:
        name = args[1]
        out_html = _flag(args, "--out") or os.path.join(ROOT, "build", "animations", f"{name}.failure.html")
        reason = _flag(args, "--reason") or "Animation failed verification gates."
        rep = build_failure_page(
            name,
            reason,
            picture_path=_flag(args, "--picture"),
            next_action=_flag(args, "--next-action"),
            out_html=out_html,
        )
        print(json.dumps(rep, indent=indent))
        return 0
    if cmd == "serve" and len(args) >= 2:
        name = args[1]
        html_p = _flag(args, "--html") or os.path.join(ROOT, "build", "animations", f"{name}.review.html")
        port = int(_flag(args, "--port") or "8765")
        print(json.dumps({"schema": 1, "status": "pass", "serving": f"http://127.0.0.1:{port}/", "html": html_p}, indent=indent))
        serve_review_page(name, html_p, port=port, root=ROOT, background=False)
        return 0
    print(json.dumps({"schema": 1, "status": "fail", "summary": "usage: move_review_page.py build|failure|serve <Name> ..."}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
