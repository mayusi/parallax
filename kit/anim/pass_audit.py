"""pass_audit.py — Sprint 6 (§4.5): Records per-pass movement across engine passes (sim, stance, feet, hilt, plant,
polish) and flags a later pass that reverses an earlier pass's displacement ('clash').
"""
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clip as C  # noqa: E402

TRACKED = ("Torso", "Right Leg", "Left Leg", "Right Arm", "Left Arm")


class PassRecorder:
    """Snapshots clip transforms per pass and flags passes that fight an earlier pass's deltas."""

    def __init__(self, reversal_ratio=0.4, min_studs=0.05):
        self.snapshots = []
        self.reversal_ratio = float(reversal_ratio)
        self.min_studs = float(min_studs)

    def snapshot(self, clip, label):
        rig = C.load_rig("r6")
        W = C.world_frames(clip, rig)
        if not W:
            return
        n = len(W)
        # End effector / pivot positions [n, 3] per tracked part
        pts = {}
        for part in TRACKED:
            end_pt = np.array([0.0, -1.0, 0.0, 1.0]) if part != "Torso" else np.array([0.0, 0.0, 0.0, 1.0])
            pts[part] = np.array([(fr[part] @ end_pt)[:3] for fr in W if part in fr], float)
        self.snapshots.append({"label": label, "n": n, "pts": pts})

    def compare(self):
        """Returns {'passes': [...], 'clashes': [...]} measuring per-pass motion and pass-vs-pass reversals."""
        if len(self.snapshots) < 2:
            return {"passes": [{"label": s["label"]} for s in self.snapshots], "clashes": []}

        deltas = []
        passes_out = [{"label": self.snapshots[0]["label"], "max_move_studs": 0.0, "part": None}]
        for prev, cur in zip(self.snapshots, self.snapshots[1:]):
            n = min(prev["n"], cur["n"])
            part_deltas = {}
            worst_d, worst_p = 0.0, None
            for part in TRACKED:
                a = prev["pts"].get(part)
                b = cur["pts"].get(part)
                if a is None or b is None or not len(a) or not len(b):
                    continue
                dvec = b[:n] - a[:n]
                norms = np.linalg.norm(dvec, axis=1)
                mx = float(norms.max()) if len(norms) else 0.0
                part_deltas[part] = dvec
                if mx > worst_d:
                    worst_d, worst_p = mx, part
            deltas.append({"label": cur["label"], "part_deltas": part_deltas})
            passes_out.append({"label": cur["label"], "max_move_studs": round(worst_d, 4), "part": worst_p})

        clashes = []
        for i in range(len(deltas)):
            for j in range(i + 1, len(deltas)):
                for part in TRACKED:
                    da = deltas[i]["part_deltas"].get(part)
                    db = deltas[j]["part_deltas"].get(part)
                    if da is None or db is None:
                        continue
                    k = min(len(da), len(db))
                    da, db = da[:k], db[:k]
                    na2 = np.sum(da * da, axis=1)
                    mask = na2 >= (self.min_studs ** 2)
                    if not mask.any():
                        continue
                    # Reversal share: -dot(da, db) / ||da||^2 where positive means db undoes da
                    undo = -np.sum(da[mask] * db[mask], axis=1) / np.maximum(na2[mask], 1e-12)
                    max_undo = float(undo.max())
                    if max_undo >= self.reversal_ratio:
                        clashes.append({
                            "earlier": deltas[i]["label"],
                            "later": deltas[j]["label"],
                            "part": part,
                            "undo_ratio": round(max_undo, 3),
                        })
        return {"passes": passes_out, "clashes": clashes}
