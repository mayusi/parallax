"""loved_lib.py — the owner's rated R6 library, read by the kit itself: the labels (every clip with its owner verdict,
licence and group) and a clip by its id. Statistics and calibration only (ruling 3: loved clips calibrate, they are
never a pose source).

The kit read these through diagnostics/translate_test.py, a scratch script whose own imports (r6_style, kimodo_intent)
load _artifacts/kimodo/somaskel77.json the moment they are imported: with that one unrelated file missing,
`kit anim picks` crashed before it drew a card (2026-11-26, the demonic sword's round 0 needed --no-loved). These two
readers need only the library itself:
    _artifacts/r6data/labels.jsonl          one label per clip ("augmentation": null rows are the originals)
    _artifacts/r6lib/clips/<id>.clip.json   the clip (made 60 a second here; a joint it lacks is held at rest)
Both are git-ignored and local (the owner's 2026-10-12 ratings of 700 picks - never ask him to rate them again).

    import loved_lib as LL;  LL.labels();  c = LL.loved_clip("<id>")[0]
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

LABELS = os.path.join(ROOT, "_artifacts", "r6data", "labels.jsonl")
CLIPS = os.path.join(ROOT, "_artifacts", "r6lib", "clips")
JOINTS = ("Torso", "Head", "Right Arm", "Left Arm", "Right Leg", "Left Leg")
_LAB = None


def available():
    """True when the rated library is on this machine (it is local and git-ignored: a fresh install has none)"""
    return os.path.isfile(LABELS) and os.path.isdir(CLIPS)


def labels():
    """every ORIGINAL clip's label (the augmented copies left out), cached -> [dict]; OSError when the library is not
    on this machine"""
    global _LAB
    if _LAB is None:
        out = []
        with open(LABELS, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if not s:
                    continue
                rec = json.loads(s)
                if isinstance(rec, dict) and rec.get("augmentation") is None:
                    out.append(rec)
        _LAB = out
    return _LAB


def loved_clip(cid):
    """-> (clip, None, None): the library clip at 60 a second with all six R6 joints (a missing one held at rest). The
    tuple keeps the shape the scratch reader returned; every kit caller reads the clip ([0]) - the rotation and
    position tensors it also computed are not made here"""
    import warp as W
    with open(os.path.join(CLIPS, f"{cid}.clip.json"), encoding="utf-8") as fh:
        c = W.to60(json.load(fh))
    for j in JOINTS:
        if j not in c["joints"]:
            c["joints"][j] = {"frames": [[0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]] * len(c["times"])}
    return c, None, None
