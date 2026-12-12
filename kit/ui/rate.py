"""rate.py — the owner's ONE-KEY rating & Elo pairwise taste workbench (Parallax UI v10, Pillar G1).

Single-screen rating (backwards-compatible):
    python kit/ui/rate.py <Screen> [--port 47813] [--ui build/ui] [--specs assets/ui]

Pairwise Elo A/B workbench & taste weight calibration (v10):
    python kit/ui/rate.py --pair <ScreenA> <ScreenB> [--ui build/ui] [--out <html_or_dir>] [--serve]
    python kit/ui/rate.py --record-pair <A> <B> <winner> [--margin 1|2] [--note "..."] [--out build/ui/elo_pairs.json]
    python kit/ui/rate.py --calibrate [--pairs build/ui/elo_pairs.json] [--ui build/ui] [--out build/ui/taste_weights.json]

Integrates Parallax's Elo / Bradley-Terry pairwise grading (`kit/grading/pairs.py` when present)
and side-by-side `coherence.py` `.diffmap.png` previews so quick A/B human votes continuously
calibrate candidate-ranking weights (`build/ui/taste_weights.json`) to your exact aesthetic taste.
"""
import argparse
import base64
import hmac
import html
import importlib.util
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

PICTURES = (
    ("the engine (Studio)", "{ui}/booth/{s}_engine.png"),
    ("the preview", "{ui}/{s}.png"),
    ("style diffmap (coherence)", "{ui}/{s}.diffmap.png"),
    ("beside the real game (verifier)", "build/judge/ui/{s}/verify/pairs.png"),
    ("the reel in the engine", "{ui}/booth/{s}_reel_compare.png"),
)

DEFAULT_ELO = 1500.0
DEFAULT_K = 32.0

DEFAULT_TASTE_WEIGHTS = {
    "lab_similarity": 0.28,
    "texture_match": 0.22,
    "ml_cosine": 0.20,
    "lighting_coherence": 0.15,
    "anti_pil_craft": 0.15,
}


def emit(status, summary, next_action, **extra):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **extra}), flush=True)
    return 0 if status == "pass" else 1


def data_uri(path):
    with open(path, "rb") as fh:
        return "data:image/png;base64," + base64.b64encode(fh.read()).decode("ascii")


def _load_grading_pairs_module():
    """Safely load Parallax's kit/grading/pairs.py if available."""
    here = os.path.dirname(os.path.abspath(__file__))
    pairs_py = os.path.normpath(os.path.join(here, "..", "grading", "pairs.py"))
    if not os.path.isfile(pairs_py):
        return None
    try:
        spec = importlib.util.spec_from_file_location("kit_grading_pairs_ui_rate", pairs_py)
        if spec is None or spec.loader is None:
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------------------
# Elo & Pairwise Grading Helpers
# ---------------------------------------------------------------------------

def elo_update(ra, rb, outcome, k=DEFAULT_K):
    """Compute updated Elo ratings (new_ra, new_rb) for a single A-vs-B comparison.

    `outcome` may be:
      - float in [0.0, 1.0]: 1.0 = A wins, 0.5 = tie, 0.0 = B wins
      - str: "a" -> 1.0, "b" -> 0.0, "tie" / "draw" -> 0.5
    """
    ra_f = float(ra)
    rb_f = float(rb)
    if isinstance(outcome, str):
        key = outcome.strip().lower()
        if key == "a":
            sa = 1.0
        elif key == "b":
            sa = 0.0
        elif key in ("tie", "draw", "same"):
            sa = 0.5
        else:
            raise ValueError(f"elo_update: unknown outcome '{outcome}' (expected 'a', 'b', 'tie', or float 0..1)")
    else:
        sa = float(outcome)
        if not 0.0 <= sa <= 1.0:
            raise ValueError(f"elo_update: numeric outcome {sa} must be in [0.0, 1.0]")

    ea = 1.0 / (1.0 + 10.0 ** ((rb_f - ra_f) / 400.0))
    eb = 1.0 - ea
    sb = 1.0 - sa
    k_f = float(k)
    return round(ra_f + k_f * (sa - ea), 2), round(rb_f + k_f * (sb - eb), 2)


def _normalize_winner(screen_a, screen_b, winner):
    w = str(winner).strip()
    wl = w.lower()
    if wl in ("a", "left", "1"):
        return "a"
    if wl in ("b", "right", "2"):
        return "b"
    if wl in ("tie", "draw", "same", "0.5"):
        return "tie"
    if w == screen_a or wl == screen_a.lower():
        return "a"
    if w == screen_b or wl == screen_b.lower():
        return "b"
    raise ValueError(f"rate: invalid winner '{winner}' (use 'a', 'b', 'tie', '{screen_a}', or '{screen_b}')")


def _pair_side_name(side):
    if isinstance(side, dict):
        return str(side.get("asset") or side.get("screen") or "")
    return str(side)


def compute_elo_ratings(pairs, initial=DEFAULT_ELO, k=DEFAULT_K):
    """Replay pairwise results chronologically and return {screen: elo_rating}."""
    ratings = {}
    for p in pairs:
        a = _pair_side_name(p.get("a"))
        b = _pair_side_name(p.get("b"))
        if not a or not b:
            continue
        ra = ratings.get(a, float(initial))
        rb = ratings.get(b, float(initial))
        margin = float(p.get("margin") or 1)
        eff_k = float(k) * (1.25 if margin >= 2 else 1.0)
        new_ra, new_rb = elo_update(ra, rb, p.get("winner", "tie"), k=eff_k)
        ratings[a] = new_ra
        ratings[b] = new_rb
    return ratings


def _resolve_pairs_store_path(out_path, ui="build/ui"):
    if not out_path:
        return os.path.join(ui, "elo_pairs.json")
    if out_path.lower().endswith(".json"):
        return out_path
    return os.path.join(out_path, "elo_pairs.json")


def load_pairs_store(path):
    """Load recorded pairs store JSON (accepts dict store or legacy list of pairs)."""
    if not path or not os.path.isfile(path):
        return {"schema": 1, "elo": {}, "pairs": []}
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    if isinstance(raw, list):
        return {"schema": 1, "elo": compute_elo_ratings(raw), "pairs": raw}
    if isinstance(raw, dict):
        pairs = raw.get("pairs") if isinstance(raw.get("pairs"), list) else []
        elo = raw.get("elo") if isinstance(raw.get("elo"), dict) else compute_elo_ratings(pairs)
        return {"schema": 1, "elo": dict(elo), "pairs": list(pairs)}
    return {"schema": 1, "elo": {}, "pairs": []}


def record_pair(
    screen_a,
    screen_b,
    winner,
    out_path="build/ui/elo_pairs.json",
    margin=1,
    note="",
    initial_elo=DEFAULT_ELO,
    k=DEFAULT_K,
):
    """Record a pairwise A/B verdict, update Elo (+ Bradley-Terry strengths), and persist to `out_path`."""
    store_path = _resolve_pairs_store_path(out_path)
    norm_w = _normalize_winner(screen_a, screen_b, winner)
    margin_i = 2 if int(margin) >= 2 else 1
    store = load_pairs_store(store_path)

    entry = {
        "a": {"asset": screen_a, "project": "ui"},
        "b": {"asset": screen_b, "project": "ui"},
        "winner": norm_w,
        "margin": margin_i,
        "note": str(note or "").strip(),
        "source": "kit/ui/rate.py",
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    store["pairs"].append(entry)
    elo = compute_elo_ratings(store["pairs"], initial=initial_elo, k=k)
    store["elo"] = elo

    bt = {}
    pairs_mod = _load_grading_pairs_module()
    if pairs_mod is not None and store["pairs"]:
        try:
            raw_bt = pairs_mod.strengths(store["pairs"])
            bt = {k_name.split("/")[-1]: round(float(v), 4) for k_name, v in raw_bt.items()}
        except Exception:  # noqa: BLE001
            bt = {}
    store["bradley_terry"] = bt
    store["updated_at"] = entry["at"]

    parent = os.path.dirname(os.path.abspath(store_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(store_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(store, fh, indent=1)

    return {
        "pair": entry,
        "elo": elo,
        "bradley_terry": bt,
        "total_pairs": len(store["pairs"]),
        "out": store_path.replace("\\", "/"),
    }


def _extract_screen_features(screen, ui):
    """Extract normalized [0, 1] craft metrics from <ui>/<Screen>.coherence.json when available."""
    coh_path = os.path.join(ui, f"{screen}.coherence.json")
    if not os.path.isfile(coh_path):
        return None
    try:
        with open(coh_path, encoding="utf-8") as fh:
            rep = json.load(fh)
    except (OSError, ValueError):
        return None

    style = rep.get("style") or {}
    lighting = rep.get("lighting") or {}
    pil_results = rep.get("pil_results") or []

    lab_d = style.get("lab_distance")
    lab_sim = max(0.0, min(1.0, 1.0 - float(lab_d))) if isinstance(lab_d, (int, float)) else 0.5

    tex_d = style.get("texture_distance")
    tex_sim = max(0.0, min(1.0, 1.0 - float(tex_d))) if isinstance(tex_d, (int, float)) else 0.5

    ml = style.get("ml_similarity") or {}
    ml_cos = float(ml.get("mean_cosine")) if isinstance(ml.get("mean_cosine"), (int, float)) else 0.5
    ml_cos = max(0.0, min(1.0, ml_cos))

    spread = lighting.get("max_spread_deg")
    light_coh = max(0.0, min(1.0, 1.0 - float(spread) / 180.0)) if isinstance(spread, (int, float)) else 0.5

    pil_scores = [float(r["pil_score"]) for r in pil_results if isinstance(r, dict) and isinstance(r.get("pil_score"), (int, float))]
    anti_pil = max(0.0, min(1.0, 1.0 - (sum(pil_scores) / len(pil_scores)))) if pil_scores else 0.5

    return {
        "lab_similarity": round(lab_sim, 4),
        "texture_match": round(tex_sim, 4),
        "ml_cosine": round(ml_cos, 4),
        "lighting_coherence": round(light_coh, 4),
        "anti_pil_craft": round(anti_pil, 4),
    }


def calibrate_taste_weights(pairs_path=None, ui="build/ui", out_path="build/ui/taste_weights.json"):
    """Calibrate candidate-ranking taste weights from recorded Elo pairs + coherence metrics."""
    store_path = _resolve_pairs_store_path(pairs_path, ui=ui)
    store = load_pairs_store(store_path)
    pairs = store["pairs"]
    elo = compute_elo_ratings(pairs)

    pairs_mod = _load_grading_pairs_module()
    bt = {}
    if pairs_mod is not None and pairs:
        try:
            raw_bt = pairs_mod.strengths(pairs)
            bt = {k_name.split("/")[-1]: round(float(v), 4) for k_name, v in raw_bt.items()}
        except Exception:  # noqa: BLE001
            bt = {}

    screens = sorted(elo.keys())
    features = {}
    for s in screens:
        feat = _extract_screen_features(s, ui)
        if feat is not None:
            features[s] = feat

    # Start from prior weights; shift toward features whose ordering agrees with human pairs
    raw_weights = dict(DEFAULT_TASTE_WEIGHTS)
    feature_agreement = {}

    for fname in DEFAULT_TASTE_WEIGHTS:
        scores_map = {s: features[s][fname] for s in features}
        scores_map_prefixed = {f"ui/{s}": v for s, v in scores_map.items()}
        scores_combined = {**scores_map, **scores_map_prefixed}

        share = None
        decided = 0
        if pairs_mod is not None and pairs and scores_map:
            try:
                share, _right, decided, _wrong, _skipped = pairs_mod.agreement(pairs, scores_combined)
            except Exception:  # noqa: BLE001
                share, decided = None, 0
        elif pairs and scores_map:
            right = 0
            for p in pairs:
                if p.get("winner") == "tie":
                    continue
                sa = scores_map.get(_pair_side_name(p.get("a")))
                sb = scores_map.get(_pair_side_name(p.get("b")))
                if sa is None or sb is None or sa == sb:
                    continue
                decided += 1
                if (sa > sb) == (p.get("winner") == "a"):
                    right += 1
            share = (right / decided) if decided else None

        if share is not None and decided > 0:
            feature_agreement[fname] = round(float(share), 4)
            # Smooth Bayesian update: agreement > 0.5 boosts weight, < 0.5 trims weight
            confidence = min(1.0, decided / 6.0)
            factor = 1.0 + confidence * (float(share) - 0.5) * 1.4
            raw_weights[fname] = max(0.03, raw_weights[fname] * factor)

    total_w = sum(raw_weights.values()) or 1.0
    norm_weights = {k: round(v / total_w, 4) for k, v in raw_weights.items()}
    # Ensure exact sum to 1.0000 after rounding
    drift = round(1.0 - sum(norm_weights.values()), 4)
    if drift != 0.0:
        top_k = max(norm_weights, key=norm_weights.get)
        norm_weights[top_k] = round(norm_weights[top_k] + drift, 4)

    # Overall calibrated scorer agreement on recorded pairs
    overall_agreement = None
    if pairs and features:
        blended = {}
        for s, fdict in features.items():
            val = sum(fdict[k] * norm_weights[k] for k in norm_weights)
            blended[s] = val
            blended[f"ui/{s}"] = val
        if pairs_mod is not None:
            try:
                sh, _r, dec, _w, _sk = pairs_mod.agreement(pairs, blended)
                overall_agreement = round(float(sh), 4) if (sh is not None and dec > 0) else None
            except Exception:  # noqa: BLE001
                overall_agreement = None

    target_out = out_path if str(out_path).lower().endswith(".json") else os.path.join(out_path, "taste_weights.json")
    os.makedirs(os.path.dirname(os.path.abspath(target_out)), exist_ok=True)
    payload = {
        "schema": 1,
        "kind": "taste_weights",
        "pairs_source": store_path.replace("\\", "/"),
        "pairs_used": len(pairs),
        "screens_ranked": len(screens),
        "screens_with_coherence": len(features),
        "weights": norm_weights,
        "feature_agreement": feature_agreement,
        "agreement": overall_agreement,
        "elo": elo,
        "bradley_terry": bt,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(target_out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(payload, fh, indent=1)
    payload["out"] = target_out.replace("\\", "/")
    return payload


# ---------------------------------------------------------------------------
# HTML Pages (Single-Screen Rating + Pairwise Elo A/B Workbench)
# ---------------------------------------------------------------------------

def page(screen, ui, token=""):
    figs = []
    for label, pat in PICTURES:
        p = pat.format(ui=ui, s=screen)
        if os.path.isfile(p):
            figs.append(f'<figure><figcaption>{html.escape(label)} — {html.escape(p)}</figcaption><img src="{data_uri(p)}"></figure>')
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Rate {html.escape(screen)}</title>
<style>body{{background:#111;color:#eee;font:15px system-ui;margin:16px}} img{{max-width:100%;border:1px solid #333}}
figure{{margin:0 0 18px}} figcaption{{color:#9ab;margin:4px 0}} .keys button{{font:20px system-ui;width:52px;height:52px;margin:2px}}
input{{width:60%;font:15px system-ui;padding:6px}}</style></head><body>
<h2>Rate {html.escape(screen)} — press 0-9 (or click 10); words optional</h2>
<form id="f" method="POST" action="/rate"><input type="hidden" name="token" value="{html.escape(token)}"><input name="words" placeholder="your words (optional)" autofocus>
<input type="hidden" name="score" id="score"><div class="keys">{''.join(f'<button type="button" onclick="go({n})">{n}</button>' for n in range(11))}</div></form>
{''.join(figs) or '<p>No pictures yet: run kit ui ' + html.escape(screen) + ' (and kit ui booth for the engine).</p>'}
<script>function go(n){{document.getElementById('score').value=n;document.getElementById('f').submit()}}
document.addEventListener('keydown',e=>{{if(document.activeElement.name==='words'&&e.key!=='Enter')return;
if(/^[0-9]$/.test(e.key)){{e.preventDefault();go(parseInt(e.key))}}}});</script></body></html>"""


def _find_screen_preview(screen, ui):
    for pat in ("{ui}/booth/{s}_engine.png", "{ui}/{s}.desktop.png", "{ui}/{s}.png"):
        p = pat.format(ui=ui, s=screen)
        if os.path.isfile(p):
            return p
    return None


def pair_page(screen_a, screen_b, ui="build/ui", elo=None, token="", action="/pair"):
    """Render a side-by-side dark-studio Elo A/B comparison page with coherence diffmap support."""
    elo = elo or {}
    ra = elo.get(screen_a, DEFAULT_ELO)
    rb = elo.get(screen_b, DEFAULT_ELO)

    def _side_block(side_key, name, rating):
        prev = _find_screen_preview(name, ui)
        diff = os.path.join(ui, f"{name}.diffmap.png")
        parts = [f'<div class="side"><h3>{side_key}: {html.escape(name)} <span class="elo">Elo {rating:.1f}</span></h3>']
        if prev:
            parts.append(f'<figure><figcaption>Preview — {html.escape(prev)}</figcaption><img src="{data_uri(prev)}"></figure>')
        else:
            parts.append(f'<p class="mute">No preview PNG found for {html.escape(name)} in {html.escape(ui)}</p>')
        if os.path.isfile(diff):
            parts.append(f'<figure><figcaption>Coherence Diffmap — {html.escape(diff)}</figcaption><img src="{data_uri(diff)}"></figure>')
        parts.append("</div>")
        return "".join(parts)

    side_a = _side_block("A", screen_a, ra)
    side_b = _side_block("B", screen_b, rb)

    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Elo A/B: {html.escape(screen_a)} vs {html.escape(screen_b)}</title>
<style>
body{{background:#0e1015;color:#eceff5;font:15px/1.45 system-ui,sans-serif;margin:18px}}
h2{{margin:0 0 8px;color:#e8b85b}} .elo{{font:13px monospace;color:#48d5e8;margin-left:8px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-top:12px}}
.side{{background:#161922;border:1px solid #2b3140;border-radius:10px;padding:12px}}
figure{{margin:0 0 12px}} figcaption{{color:#9aa3b8;font-size:12px;margin:4px 0}}
img{{width:100%;border-radius:6px;border:1px solid #2f3545;background:#000}}
.vote{{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:12px 0;padding:10px;background:#161922;border:1px solid #2b3140;border-radius:8px}}
button{{background:#242937;color:#eceff5;border:1px solid #3c4459;border-radius:6px;padding:9px 14px;cursor:pointer;font-weight:600}}
button:hover{{background:#e8b85b;color:#111;border-color:#e8b85b}}
input[name="note"]{{flex:1;min-width:220px;background:#0c0d11;color:#eceff5;border:1px solid #343b4e;border-radius:6px;padding:8px}}
.mute{{color:#8c95ab}}
@media(max-width:860px){{.grid{{grid-template-columns:1fr}}}}
</style></head><body>
<h2>Elo Pairwise Taste Workbench — {html.escape(screen_a)} vs {html.escape(screen_b)}</h2>
<form id="pf" method="POST" action="{html.escape(action)}" class="vote">
  <input type="hidden" name="token" value="{html.escape(token)}">
  <input type="hidden" name="winner" id="winner" value="">
  <input type="hidden" name="margin" id="margin" value="1">
  <button type="button" onclick="pick('a',2)">A clearly (1)</button>
  <button type="button" onclick="pick('a',1)">A better (2)</button>
  <button type="button" onclick="pick('tie',1)">Tie (3)</button>
  <button type="button" onclick="pick('b',1)">B better (4)</button>
  <button type="button" onclick="pick('b',2)">B clearly (5)</button>
  <input name="note" placeholder="why (optional)">
</form>
<p class="mute" id="cli-hint">CLI: <code>python kit/ui/rate.py --record-pair {html.escape(screen_a)} {html.escape(screen_b)} &lt;a|b|tie&gt;</code></p>
<div class="grid">{side_a}{side_b}</div>
<script>
function pick(w,m){{
  document.getElementById('winner').value=w;
  document.getElementById('margin').value=String(m);
  if(location.protocol==='http:'||location.protocol==='https:'){{document.getElementById('pf').submit();return;}}
  const note=document.querySelector('input[name="note"]').value||'';
  const cmd=`python kit/ui/rate.py --record-pair {html.escape(screen_a)} {html.escape(screen_b)} ${{w}} --margin ${{m}}`+(note?` --note "${{note.replace(/"/g,'\\\\"')}}"`:'');
  document.getElementById('cli-hint').innerHTML='Recorded choice locally — run: <code>'+cmd+'</code>';
}}
document.addEventListener('keydown',e=>{{
  if(document.activeElement.name==='note')return;
  if(e.key==='1')pick('a',2);else if(e.key==='2')pick('a',1);else if(e.key==='3')pick('tie',1);else if(e.key==='4')pick('b',1);else if(e.key==='5')pick('b',2);
}});
</script></body></html>"""


def record(screen, score, words, cmd):
    words = words.strip() or "(rated by key, no words)"
    if words.startswith("-"):  # (never read as a flag by the verdict command)
        words = "(" + words.lstrip("-").strip() + ")"
    r = subprocess.run(cmd + ["verdict", "screen", screen, str(score), words], capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [ln for ln in r.stdout.splitlines() if ln.startswith("summary:")]
    return r.returncode == 0, (tail[-1] if tail else r.stdout[-300:])


def _serve_pair_page(screen_a, screen_b, a):
    token = secrets.token_urlsafe(24)
    host_ok = {f"127.0.0.1:{a.port}", f"localhost:{a.port}"}
    store_path = _resolve_pairs_store_path(a.pairs or a.out, ui=a.ui)
    elo = load_pairs_store(store_path).get("elo") or {}
    body = pair_page(screen_a, screen_b, ui=a.ui, elo=elo, token=token).encode("utf-8")
    result = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _local(self):
            return self.client_address[0] in ("127.0.0.1", "::1") and (self.headers.get("Host") or "") in host_ok

        def _origin_ok(self):
            o = self.headers.get("Origin")
            return o is None or o in {f"http://{h}" for h in host_ok}

        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            if not self._local() or not hmac.compare_digest((q.get("t") or [""])[0], token):
                return self.send_error(403)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self._local() or not self._origin_ok() or urlparse(self.path).path != "/pair":
                return self.send_error(403)
            n = min(int(self.headers.get("Content-Length") or 0), 65536)
            form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            if not hmac.compare_digest((form.get("token") or [""])[0], token):
                return self.send_error(403)
            w = (form.get("winner") or [""])[0]
            m = int((form.get("margin") or ["1"])[0] or 1)
            note = (form.get("note") or [""])[0]
            try:
                rec = record_pair(screen_a, screen_b, w, out_path=store_path, margin=m, note=note)
            except ValueError as exc:
                return self.send_error(400, str(exc))
            result.update(rec)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = f"Recorded {screen_a} vs {screen_b} -> {rec['pair']['winner']} (Elo: {rec['elo'].get(screen_a):.1f} / {rec['elo'].get(screen_b):.1f})"
            self.wfile.write(f"<body style='background:#111;color:#eee;font:18px system-ui'><p>{html.escape(msg)}</p><p>You can close this tab.</p></body>".encode("utf-8"))
            threading.Thread(target=srv.shutdown, daemon=True).start()

    srv = HTTPServer(("127.0.0.1", a.port), H)
    print(f"rate --pair {screen_a} {screen_b}: open http://127.0.0.1:{a.port}/?t={token}", flush=True)
    srv.serve_forever()
    if not result:
        return emit("fail", f"rate pair {screen_a} vs {screen_b}: closed without a vote", f"python kit/ui/rate.py --pair {screen_a} {screen_b}")
    return emit(
        "pass",
        f"rate pair {screen_a} vs {screen_b}: winner={result['pair']['winner']} (Elo {result['elo'].get(screen_a):.1f} vs {result['elo'].get(screen_b):.1f})",
        "run python kit/ui/rate.py --calibrate to export updated taste weights",
        **result,
    )


def main(argv=None):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("screen", nargs="?", default=None)
    ap.add_argument("--port", type=int, default=47813)
    ap.add_argument("--ui", default="build/ui")
    ap.add_argument("--specs", default="assets/ui")
    ap.add_argument("--lune", default="lune")
    # v10 Elo pairwise workbench & calibration flags
    ap.add_argument("--pair", nargs=2, metavar=("SCREEN_A", "SCREEN_B"), help="Generate/serve side-by-side Elo A/B comparison page")
    ap.add_argument("--record-pair", nargs=3, metavar=("A", "B", "WINNER"), help="Record a pairwise Elo verdict (winner: a|b|tie|<name>)")
    ap.add_argument("--margin", type=int, default=1, help="Pairwise victory margin (1=better, 2=clearly better)")
    ap.add_argument("--note", default="", help="Optional note for --record-pair")
    ap.add_argument("--calibrate", action="store_true", help="Calibrate and export candidate-ranking weights (taste_weights.json)")
    ap.add_argument("--pairs", default=None, help="Path to elo_pairs.json store (default: <ui>/elo_pairs.json)")
    ap.add_argument("--out", default=None, help="Output file or directory for --pair, --record-pair, or --calibrate")
    ap.add_argument("--serve", action="store_true", help="Serve --pair locally on 127.0.0.1 instead of writing static HTML")
    a = ap.parse_args(argv)

    # Mode 1: --record-pair <A> <B> <winner> --out <path>
    if a.record_pair:
        sa, sb, w = a.record_pair
        try:
            res = record_pair(sa, sb, w, out_path=a.out or a.pairs or os.path.join(a.ui, "elo_pairs.json"), margin=a.margin, note=a.note)
        except ValueError as exc:
            return emit("fail", str(exc), "pass winner as 'a', 'b', 'tie', or one of the two screen names")
        return emit(
            "pass",
            f"rate record-pair: {sa} ({res['elo'].get(sa):.1f}) vs {sb} ({res['elo'].get(sb):.1f}) -> {res['pair']['winner']} ({res['total_pairs']} total pair(s))",
            f"run python kit/ui/rate.py --calibrate --pairs {res['out']} to update taste_weights.json",
            **res,
        )

    # Mode 2: --calibrate
    if a.calibrate:
        out_weights = a.out or os.path.join(a.ui, "taste_weights.json")
        res = calibrate_taste_weights(pairs_path=a.pairs, ui=a.ui, out_path=out_weights)
        w_str = ", ".join(f"{k}={v:.2f}" for k, v in res["weights"].items())
        return emit(
            "pass",
            f"rate calibrate: {res['pairs_used']} pair(s), {res['screens_ranked']} screen(s) -> {res['out']} ({w_str})",
            "paint.py and coherence.py candidate ranking can load taste_weights.json",
            **res,
        )

    # Mode 3: --pair <ScreenA> <ScreenB>
    if a.pair:
        sa, sb = a.pair
        if a.serve:
            return _serve_pair_page(sa, sb, a)
        store_path = _resolve_pairs_store_path(a.pairs, ui=a.ui)
        elo = load_pairs_store(store_path).get("elo") or {}
        html_doc = pair_page(sa, sb, ui=a.ui, elo=elo)
        if a.out:
            out_html = a.out if a.out.lower().endswith(".html") else os.path.join(a.out, f"{sa}_vs_{sb}.html")
        else:
            out_html = os.path.join(a.ui, "rate", f"{sa}_vs_{sb}.html")
        os.makedirs(os.path.dirname(os.path.abspath(out_html)), exist_ok=True)
        with open(out_html, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(html_doc)
        return emit(
            "pass",
            f"rate pair {sa} vs {sb}: wrote A/B page {out_html.replace(chr(92), '/')}",
            f"open {out_html.replace(chr(92), '/')} and record your pick with --record-pair {sa} {sb} <a|b|tie>",
            html=out_html.replace("\\", "/"),
            screen_a=sa,
            screen_b=sb,
            elo={sa: elo.get(sa, DEFAULT_ELO), sb: elo.get(sb, DEFAULT_ELO)},
        )

    # Mode 4 (legacy default): single-screen one-key rating server
    if not a.screen:
        return emit("fail", "rate: pass <Screen> or --pair / --record-pair / --calibrate", "run python kit/ui/rate.py <Screen>")
    if not os.path.isfile(os.path.join(a.specs, f"{a.screen}.json")):
        return emit("fail", f"rate: no {a.specs}/{a.screen}.json", "name a screen in assets/ui")
    result = {}
    # a per-run secret: any web page the owner has open can POST to 127.0.0.1, so a rating needs the token printed here
    # (the URL) and a Host of exactly this server (DNS rebinding) — security review 2026-10-16
    token = secrets.token_urlsafe(24)
    host_ok = {f"127.0.0.1:{a.port}", f"localhost:{a.port}"}
    body = page(a.screen, a.ui, token).encode("utf-8")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _local(self):
            return self.client_address[0] in ("127.0.0.1", "::1") and (self.headers.get("Host") or "") in host_ok

        def _origin_ok(self):
            o = self.headers.get("Origin")
            return o is None or o in {f"http://{h}" for h in host_ok}

        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            if not self._local() or not hmac.compare_digest((q.get("t") or [""])[0], token):
                return self.send_error(403)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self._local() or not self._origin_ok() or urlparse(self.path).path != "/rate":
                return self.send_error(403)
            n = min(int(self.headers.get("Content-Length") or 0), 65536)
            form = parse_qs(self.rfile.read(n).decode("utf-8", "replace"))
            if not hmac.compare_digest((form.get("token") or [""])[0], token):
                return self.send_error(403)
            try:
                score = int((form.get("score") or ["-1"])[0])
            except ValueError:
                score = -1
            if not 0 <= score <= 10:
                return self.send_error(400, "score 0-10")
            ok, said = record(a.screen, score, (form.get("words") or [""])[0], [a.lune, "run", "kit"])
            result.update({"ok": ok, "score": score, "said": said})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<body style='background:#111;color:#eee;font:18px system-ui'><p>{html.escape(said)}</p><p>You can close this tab.</p></body>".encode("utf-8"))
            threading.Thread(target=srv.shutdown, daemon=True).start()

    srv = HTTPServer(("127.0.0.1", a.port), H)
    print(f"rate {a.screen}: open http://127.0.0.1:{a.port}/?t={token} — one key records the verdict", flush=True)
    srv.serve_forever()
    if not result:
        return emit("fail", f"rate {a.screen}: closed without a rating", f"lune run kit ui rate {a.screen}")
    return emit("pass" if result["ok"] else "fail", f"rate {a.screen}: the owner gave {result['score']}/10 — {result['said']}",
                "the verdict is in the vault: kit status --dept ui shows it")


if __name__ == "__main__":
    raise SystemExit(main())
