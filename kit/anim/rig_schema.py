"""rig_schema.py — Canonical, engine-agnostic rig definitions and coordinate contracts.

All R6 authoring, blocking, retargeting, video-pose lifting, and IK solving share one
canonical rig contract anchored to ``assets/rigs/R6_IK.blend`` and
``assets/rigs/R6_IK.rig.json``, plus R15 (``kit/anim/rigs/r15.json``) and arbitrary
custom/creature rig chains.

Coordinate Spaces
-----------------
- ``stage``   : (+x right, +y up from floor, +z forward) — pose specs & authoring API.
- ``char``    : (+x right, +y up from HRP, -z forward)   — neutral clip.json / engine FK.
- ``blender`` : (+x right, +y forward, +z up from floor) — ``assets/rigs/R6_IK.blend``
                armature space where HumanoidRootPart rests at [0, 0, 3.0].

Pure numpy + stdlib; zero engine runtime dependencies (core/ layer).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# ---------------------------------------------------------------------------
# Coordinate Conversions
# ---------------------------------------------------------------------------

# Roblox/neutral character-space vector -> Blender armature-space vector:
#   char (x, y, z) -> blender (x, -z, y)
P3_CHAR_TO_BLENDER = np.array(
    [[1.0, 0.0, 0.0], [0.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=float
)
P3_BLENDER_TO_CHAR = P3_CHAR_TO_BLENDER.T


def stage_to_blender(v: Any) -> np.ndarray:
    """Convert stage vector/point (x right, y up, z fwd) -> Blender (x right, y fwd, z up)."""
    arr = np.asarray(v, dtype=float)
    return np.array([arr[0], arr[2], arr[1]], dtype=float)


def blender_to_stage(v: Any) -> np.ndarray:
    """Convert Blender vector/point (x right, y fwd, z up) -> stage (x right, y up, z fwd)."""
    arr = np.asarray(v, dtype=float)
    return np.array([arr[0], arr[2], arr[1]], dtype=float)


def stage_to_char(v: Any, hrp_y: float = 0.0) -> np.ndarray:
    """Convert stage (x right, y up from floor, z fwd) -> character (x, y - hrp_y, -z)."""
    arr = np.asarray(v, dtype=float)
    return np.array([arr[0], arr[1] - float(hrp_y), -arr[2]], dtype=float)


def char_to_stage(v: Any, hrp_y: float = 0.0) -> np.ndarray:
    """Convert character (x, y, -z fwd) -> stage (x right, y + hrp_y, z fwd)."""
    arr = np.asarray(v, dtype=float)
    return np.array([arr[0], arr[1] + float(hrp_y), -arr[2]], dtype=float)


def char_to_blender(v: Any, hrp_y: float = 3.0) -> np.ndarray:
    """Convert character-space point (relative to HRP) -> Blender armature point."""
    arr = np.asarray(v, dtype=float)
    return P3_CHAR_TO_BLENDER @ arr + np.array([0.0, 0.0, float(hrp_y)], dtype=float)


def blender_to_char(v: Any, hrp_y: float = 3.0) -> np.ndarray:
    """Convert Blender armature point -> character-space point (relative to HRP)."""
    arr = np.asarray(v, dtype=float)
    return P3_BLENDER_TO_CHAR @ (arr - np.array([0.0, 0.0, float(hrp_y)], dtype=float))


def rot_char_to_blender(R: np.ndarray) -> np.ndarray:
    """Convert a 3x3 character-space rotation matrix -> Blender armature rotation."""
    return P3_CHAR_TO_BLENDER @ np.asarray(R, dtype=float) @ P3_BLENDER_TO_CHAR


def rot_blender_to_char(R: np.ndarray) -> np.ndarray:
    """Convert a 3x3 Blender armature rotation matrix -> character-space rotation."""
    return P3_BLENDER_TO_CHAR @ np.asarray(R, dtype=float) @ P3_CHAR_TO_BLENDER


def rot_stage_to_blender(R_stage: np.ndarray) -> np.ndarray:
    """Convert a 3x3 stage-space rotation matrix -> Blender armature rotation."""
    S = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]], dtype=float)
    return S @ np.asarray(R_stage, dtype=float) @ S.T


# ---------------------------------------------------------------------------
# Canonical R6 Constants (verified against assets/rigs/R6_IK.rig.json)
# ---------------------------------------------------------------------------

R6_PARTS = [
    "HumanoidRootPart",
    "Torso",
    "Head",
    "Right Arm",
    "Left Arm",
    "Right Leg",
    "Left Leg",
]
R6_CONTROLLERS = [
    "Main Controller",
    "Body",
    "Head.001",
    "Arm.R",
    "Arm.L",
    "Foot.R",
    "Foot.L",
]
R6_FK_LEG_CONTROLLERS = ["FKLeg.R", "FKLeg.L"]
R6_SOFTIK_BONES = ("SoftIK.L", "SoftIK.R")
R6_HRP_BLENDER = np.array([0.0, 0.0, 3.0], dtype=float)
R6_PIVOT_BLENDER = {
    "Torso": np.array([0.0, 0.0, 3.0], dtype=float),
    "Head": np.array([0.0, 0.0, 4.0], dtype=float),
    "Right Arm": np.array([1.0, 0.0, 3.5], dtype=float),
    "Left Arm": np.array([-1.0, 0.0, 3.5], dtype=float),
    "Right Leg": np.array([1.0, 0.0, 2.0], dtype=float),
    "Left Leg": np.array([-1.0, 0.0, 2.0], dtype=float),
}
R6_HIP_BLENDER = {
    "Right Leg": np.array([0.5, 0.0, 2.0], dtype=float),
    "Left Leg": np.array([-0.5, 0.0, 2.0], dtype=float),
}
R6_HAND_BLENDER = {
    "Right Arm": np.array([1.5, 0.0, 2.0], dtype=float),
    "Left Arm": np.array([-1.5, 0.0, 2.0], dtype=float),
}
R6_CENTRE_BLENDER = {
    "Torso": np.array([0.0, 0.0, 3.0], dtype=float),
    "Head": np.array([0.0, 0.0, 4.5], dtype=float),
    "Right Arm": np.array([1.5, 0.0, 3.0], dtype=float),
    "Left Arm": np.array([-1.5, 0.0, 3.0], dtype=float),
    "Right Leg": np.array([0.5, 0.0, 1.0], dtype=float),
    "Left Leg": np.array([-0.5, 0.0, 1.0], dtype=float),
}
R6_FOOT_REST_BLENDER = {
    "Foot.R": np.array([0.5, 0.0, 0.0], dtype=float),
    "Foot.L": np.array([-0.5, 0.0, 0.0], dtype=float),
}
R6_ARM_REACH = float(np.linalg.norm(R6_HAND_BLENDER["Right Arm"] - R6_PIVOT_BLENDER["Right Arm"]))  # ~1.5811
R6_ARM_STRETCH = 0.5
R6_LEG_LENGTH = 2.0


@dataclass
class ChainDef:
    """A kinematic chain for analytic 2-bone IK or multi-link FABRIK."""

    name: str
    joints: list[str]
    rest_pivots: list[np.ndarray]
    bone_lengths: list[float]
    pole: np.ndarray | None = None
    cone_limits_deg: list[float] | None = None
    end_effector_offset: np.ndarray = field(default_factory=lambda: np.zeros(3, dtype=float))


@dataclass
class RigSchema:
    """Unified rig descriptor for R6 (canonical R6_IK.blend), R15, or custom/creature rigs."""

    name: str
    rig_type: str  # "R6" | "R15" | "custom"
    engine_rig: dict[str, Any]
    root: str
    order: list[str]
    sizes: dict[str, np.ndarray]
    rest_pos: dict[str, np.ndarray]
    ground_y: float
    hrp_height: float
    chains: dict[str, ChainDef] = field(default_factory=dict)
    r6_ik_spec: dict[str, Any] | None = None
    blend_path: str | None = None
    controllers: list[str] = field(default_factory=list)
    softik_bones: tuple[str, ...] = ()

    def pivot_char(self, joint: str) -> np.ndarray:
        """Rest joint pivot in character space (origin at HumanoidRootPart)."""
        if joint not in self.engine_rig["joints"]:
            return self.rest_pos.get(joint, np.zeros(3, dtype=float)).copy()
        j = self.engine_rig["joints"][joint]
        parent = j["parent"]
        parent_pos = self.rest_pos.get(parent, np.zeros(3, dtype=float))
        c0 = np.asarray(j["c0"][:3], dtype=float)
        return parent_pos + c0

    def is_r6(self) -> bool:
        return self.rig_type.upper() == "R6"

    def is_r15(self) -> bool:
        return self.rig_type.upper() == "R15"


def _cf_pos(comp: list[float]) -> np.ndarray:
    return np.asarray(comp[:3], dtype=float)


def _cf_rot(comp: list[float]) -> np.ndarray:
    return np.asarray(comp[3:], dtype=float).reshape(3, 3)


def _compute_rest_positions(engine_rig: dict[str, Any]) -> dict[str, np.ndarray]:
    root = engine_rig["root"]
    if "rest" in engine_rig and root in engine_rig["rest"]:
        return {k: _cf_pos(v) for k, v in engine_rig["rest"].items()}
    pos = {root: np.zeros(3, dtype=float)}
    rot = {root: np.eye(3, dtype=float)}
    for part in engine_rig["order"]:
        j = engine_rig["joints"][part]
        p = j["parent"]
        c0_p, c0_r = _cf_pos(j["c0"]), _cf_rot(j["c0"])
        c1_p, c1_r = _cf_pos(j["c1"]), _cf_rot(j["c1"])
        r_part = rot[p] @ c0_r @ c1_r.T
        p_part = pos[p] + rot[p] @ c0_p - r_part @ c1_p
        rot[part] = r_part
        pos[part] = p_part
    return pos


def _build_r15_chains(engine_rig: dict[str, Any], rest_pos: dict[str, np.ndarray]) -> dict[str, ChainDef]:
    joints = engine_rig["joints"]
    sizes = engine_rig.get("sizes", {})

    def pivot(part: str) -> np.ndarray:
        j = joints[part]
        return rest_pos[j["parent"]] + _cf_pos(j["c0"])

    specs = [
        ("right_arm", ["RightUpperArm", "RightLowerArm", "RightHand"], [0.0, 0.0, 1.0]),
        ("left_arm", ["LeftUpperArm", "LeftLowerArm", "LeftHand"], [0.0, 0.0, 1.0]),
        ("right_leg", ["RightUpperLeg", "RightLowerLeg", "RightFoot"], [0.0, 0.0, -1.0]),
        ("left_leg", ["LeftUpperLeg", "LeftLowerLeg", "LeftFoot"], [0.0, 0.0, -1.0]),
    ]
    chains: dict[str, ChainDef] = {}
    for name, parts, pole in specs:
        if not all(p in joints for p in parts):
            continue
        pivots = [pivot(p) for p in parts]
        end_part = parts[-1]
        end_half_y = float(sizes.get(end_part, [1.0, 0.3, 1.0])[1]) / 2.0
        end_tip = rest_pos[end_part] + np.array([0.0, -end_half_y, 0.0], dtype=float)
        lengths = [
            float(np.linalg.norm(pivots[1] - pivots[0])),
            float(np.linalg.norm(pivots[2] - pivots[1])),
        ]
        chains[name] = ChainDef(
            name=name,
            joints=parts,
            rest_pivots=pivots,
            bone_lengths=lengths,
            pole=np.asarray(pole, dtype=float),
            end_effector_offset=end_tip - pivots[2],
        )
    return chains


def _build_custom_chains(engine_rig: dict[str, Any], rest_pos: dict[str, np.ndarray]) -> dict[str, ChainDef]:
    """Infer leaf chains from an arbitrary custom/creature rig tree."""
    joints = engine_rig.get("joints", {})
    root = engine_rig.get("root", "HumanoidRootPart")
    children: dict[str, list[str]] = {}
    for name, j in joints.items():
        children.setdefault(j["parent"], []).append(name)
    leaves = [p for p in engine_rig.get("order", []) if not children.get(p)]
    chains: dict[str, ChainDef] = {}
    for leaf in leaves:
        seq = []
        cur = leaf
        while cur and cur != root and cur in joints:
            seq.append(cur)
            cur = joints[cur]["parent"]
        seq.reverse()
        if len(seq) < 2:
            continue
        pivots = [rest_pos[joints[p]["parent"]] + _cf_pos(joints[p]["c0"]) for p in seq]
        lengths = [float(np.linalg.norm(pivots[i + 1] - pivots[i])) for i in range(len(pivots) - 1)]
        chains[leaf] = ChainDef(
            name=leaf,
            joints=seq,
            rest_pivots=pivots,
            bone_lengths=lengths,
            pole=np.array([0.0, 0.0, -1.0], dtype=float),
        )
    return chains


def load_schema(rig: str | dict[str, Any] = "R6", root: str = ROOT) -> RigSchema:
    """Load a canonical RigSchema for 'R6', 'R15', a rig JSON path, or an engine rig dict."""
    base = root or ROOT
    if isinstance(rig, dict):
        engine_rig = rig
        rig_name = str(engine_rig.get("rig", "custom"))
    else:
        key = str(rig)
        candidate = key if os.path.isfile(key) else os.path.join(base, "kit", "anim", "rigs", f"{key.lower()}.json")
        if not os.path.isfile(candidate):
            raise FileNotFoundError(f"rig_schema: cannot find rig definition for {rig!r} ({candidate})")
        with open(candidate, encoding="utf-8") as fh:
            engine_rig = json.load(fh)
        rig_name = str(engine_rig.get("rig", key))

    rest_pos = _compute_rest_positions(engine_rig)
    sizes = {k: np.asarray(v, dtype=float) for k, v in (engine_rig.get("sizes") or {}).items()}
    root_name = str(engine_rig.get("root", "HumanoidRootPart"))
    order = list(engine_rig.get("order") or [])

    # Ground height from lowest part bottom at rest
    lows = [
        float(rest_pos[p][1] - sizes[p][1] / 2.0)
        for p in order
        if p in rest_pos and p in sizes
    ]
    ground_y = min(lows) if lows else -3.0
    hrp_height = max(0.0, -ground_y)

    upper = rig_name.upper()
    if upper == "R6":
        ik_json = os.path.join(base, "assets", "rigs", "R6_IK.rig.json")
        r6_ik_spec = None
        if os.path.isfile(ik_json):
            with open(ik_json, encoding="utf-8") as fh:
                r6_ik_spec = json.load(fh)
        blend = os.path.join(base, "assets", "rigs", "R6_IK.blend")
        chains = {}
        for side, shoulder, hand in (
            ("right_arm", "Right Arm", np.array([1.5, -1.0, 0.0])),
            ("left_arm", "Left Arm", np.array([-1.5, -1.0, 0.0])),
        ):
            piv = rest_pos[joints_p := shoulder]
            j_c0 = _cf_pos(engine_rig["joints"][joints_p]["c0"])
            p0 = rest_pos[engine_rig["joints"][joints_p]["parent"]] + j_c0
            chains[side] = ChainDef(
                name=side,
                joints=[shoulder],
                rest_pivots=[p0],
                bone_lengths=[float(np.linalg.norm(hand - p0))],
                end_effector_offset=hand - piv,
            )
        return RigSchema(
            name="R6",
            rig_type="R6",
            engine_rig=engine_rig,
            root=root_name,
            order=order,
            sizes=sizes,
            rest_pos=rest_pos,
            ground_y=ground_y,
            hrp_height=hrp_height,
            chains=chains,
            r6_ik_spec=r6_ik_spec,
            blend_path=blend if os.path.isfile(blend) else os.path.join("assets", "rigs", "R6_IK.blend"),
            controllers=list(R6_CONTROLLERS),
            softik_bones=R6_SOFTIK_BONES,
        )

    if upper == "R15":
        return RigSchema(
            name="R15",
            rig_type="R15",
            engine_rig=engine_rig,
            root=root_name,
            order=order,
            sizes=sizes,
            rest_pos=rest_pos,
            ground_y=ground_y,
            hrp_height=hrp_height,
            chains=_build_r15_chains(engine_rig, rest_pos),
        )

    return RigSchema(
        name=rig_name,
        rig_type="custom",
        engine_rig=engine_rig,
        root=root_name,
        order=order,
        sizes=sizes,
        rest_pos=rest_pos,
        ground_y=ground_y,
        hrp_height=hrp_height,
        chains=_build_custom_chains(engine_rig, rest_pos),
    )


def validate_r6_blend_binding(arm: Any) -> list[str]:
    """Verify inside Blender that an armature exposes all canonical R6_IK.blend bones."""
    if arm is None or not hasattr(arm, "pose"):
        return ["missing Rig1 armature"]
    bones = arm.pose.bones
    required = R6_PARTS + R6_CONTROLLERS + list(R6_SOFTIK_BONES) + R6_FK_LEG_CONTROLLERS
    missing = [name for name in required if name not in bones]
    return [f"missing bone: {m}" for m in missing]
