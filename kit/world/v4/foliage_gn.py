"""foliage_gn.py -- Botanical branching street trees, translucent sunlit canopies, wall ivy, and curb weeds
for Parallax World v4 (Blender-native, zero blocky green cubes!).

Builds realistic multi-level recursive tapered trunks, primary limbs, secondary twigs with 2K scanned bark
(`Bark012`/`Bark014`), plus hundreds of naturally curved, varied-hue botanical leaf-sprig cards shaded with
Alpha Cutout + Cycles `Translucent BSDF` so golden sunlight filters realistically through the canopy!
"""

from __future__ import annotations

import math
import os
import random
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
WORLD_DIR = os.path.dirname(HERE)
if WORLD_DIR not in os.sys.path:
    os.sys.path.insert(0, WORLD_DIR)
import arch_pbr  # noqa: E402


def build_bark_material(mat_name: str = "v4_tree_bark", style_mode: str = "cinema_blender"):
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    maps = arch_pbr.resolve_scan_maps("Bark012") or arch_pbr.resolve_scan_maps("Bark014")
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.6, 1.6, 1.6)
    nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])

    def _load(p, non_color):
        im = bpy.data.images.load(p, check_existing=True)
        try:
            im.colorspace_settings.name = "Non-Color" if non_color else "sRGB"
        except Exception:
            pass
        return im

    if maps.get("color"):
        t = nt.nodes.new("ShaderNodeTexImage")
        t.image = _load(maps["color"], False)
        nt.links.new(mp.outputs["Vector"], t.inputs["Vector"])
        nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (0.18, 0.13, 0.09, 1.0)
    if maps.get("roughness"):
        tr = nt.nodes.new("ShaderNodeTexImage")
        tr.image = _load(maps["roughness"], True)
        nt.links.new(mp.outputs["Vector"], tr.inputs["Vector"])
        nt.links.new(tr.outputs["Color"], bsdf.inputs["Roughness"])
    else:
        bsdf.inputs["Roughness"].default_value = 0.85
    if maps.get("normal"):
        tn = nt.nodes.new("ShaderNodeTexImage")
        tn.image = _load(maps["normal"], True)
        nt.links.new(mp.outputs["Vector"], tn.inputs["Vector"])
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nm.inputs["Strength"].default_value = 1.2 if style_mode != "stylized_aaa" else 0.55
        nt.links.new(tn.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def build_leaf_material(leaf_image_path: str, mat_name: str = "v4_botanical_leaves", style_mode: str = "cinema_blender"):
    """Build translucent alpha-cutout sunlit foliage shader with subtle world-space autumn/green hue variation."""
    import bpy

    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(leaf_image_path, check_existing=True)

    # Subtle world-space hue/value variation across the canopy so leaves look genuinely organic!
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    n_var = nt.nodes.new("ShaderNodeTexNoise")
    n_var.inputs["Scale"].default_value = 0.22
    nt.links.new(geo.outputs["Position"], n_var.inputs["Vector"])
    mr_h = nt.nodes.new("ShaderNodeMapRange")
    mr_h.inputs["From Min"].default_value = 0.2
    mr_h.inputs["From Max"].default_value = 0.8
    mr_h.inputs["To Min"].default_value = 0.45 if style_mode != "stylized_aaa" else 0.42
    mr_h.inputs["To Max"].default_value = 0.54
    nt.links.new(n_var.outputs["Fac"], mr_h.inputs["Value"])

    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 1.05 if style_mode != "stylized_aaa" else 1.25
    hsv.inputs["Value"].default_value = 0.88
    nt.links.new(mr_h.outputs["Result"], hsv.inputs["Hue"])
    nt.links.new(tex.outputs["Color"], hsv.inputs["Color"])

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.46
    nt.links.new(hsv.outputs["Color"], bsdf.inputs["Base Color"])

    transl = nt.nodes.new("ShaderNodeBsdfTranslucent")
    nt.links.new(hsv.outputs["Color"], transl.inputs["Color"])

    mix_tl = nt.nodes.new("ShaderNodeMixShader")
    mix_tl.inputs["Fac"].default_value = 0.34
    nt.links.new(bsdf.outputs["BSDF"], mix_tl.inputs[1])
    nt.links.new(transl.outputs["BSDF"], mix_tl.inputs[2])

    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    mix_a = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(tex.outputs["Alpha"], mix_a.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], mix_a.inputs[1])
    nt.links.new(mix_tl.outputs["Shader"], mix_a.inputs[2])
    nt.links.new(mix_a.outputs["Shader"], out.inputs["Surface"])
    return mat


def build_botanical_tree(
    name: str,
    location: tuple[float, float, float],
    height: float,
    bark_mat,
    leaf_mat,
    collection,
    seed: int = 7,
) -> list[Any]:
    """Generate a natural branching deciduous street tree (tapered trunk/limbs + sunlit leaf-sprig canopy)."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    rng = random.Random(seed)
    bm_wood = bmesh.new()
    bm_leaf = bmesh.new()
    uv_wood = bm_wood.loops.layers.uv.verify()
    uv_leaf = bm_leaf.loops.layers.uv.verify()

    def add_branch_tube(pts: list[Vector], r_start: float, r_end: float, segs: int = 8):
        rings = []
        n = len(pts)
        for i, p in enumerate(pts):
            t = i / max(1, n - 1)
            rad = r_start * (1.0 - t) + r_end * t
            if i == 0:
                d = (pts[1] - pts[0]).normalized()
            elif i == n - 1:
                d = (pts[-1] - pts[-2]).normalized()
            else:
                d = (pts[i + 1] - pts[i - 1]).normalized()
            up = Vector((0, 0, 1)) if abs(d.z) < 0.92 else Vector((1, 0, 0))
            u = d.cross(up).normalized()
            v = d.cross(u).normalized()
            ring = []
            for s in range(segs):
                ang = 2.0 * math.pi * (s / segs)
                # Subtle organic root flare at very base
                flare = 1.38 if (i == 0 and r_start > 0.45) else 1.0
                co = p + (u * math.cos(ang) + v * math.sin(ang)) * rad * flare
                ring.append(bm_wood.verts.new(co))
            rings.append((ring, t))
        for (r0, t0), (r1, t1) in zip(rings[:-1], rings[1:]):
            for s in range(segs):
                sn = (s + 1) % segs
                try:
                    f = bm_wood.faces.new((r0[s], r0[sn], r1[sn], r1[s]))
                    f.loops[0][uv_wood].uv = (s / segs, t0 * 3.0)
                    f.loops[1][uv_wood].uv = ((s + 1) / segs, t0 * 3.0)
                    f.loops[2][uv_wood].uv = ((s + 1) / segs, t1 * 3.0)
                    f.loops[3][uv_wood].uv = (s / segs, t1 * 3.0)
                except ValueError:
                    pass

    def add_leaf_sprig(pos: Vector, rot_eul: Euler, scale: float):
        """Add two crossed gently curved leaf-sprig cards so canopy reads dense from every angle!"""
        rm = rot_eul.to_matrix().to_4x4()
        for twist in (0.0, 0.55 * math.pi):
            tm = Matrix.Translation(pos) @ rm @ Matrix.Rotation(twist, 4, "Z")
            w = scale * 0.52
            h = scale
            # Gently arched 4-vert leaf card
            local_pts = [
                Vector((-w, 0.0, 0.0)),
                Vector((w, 0.0, 0.0)),
                Vector((w * 0.9, 0.24 * scale, h)),
                Vector((-w * 0.9, 0.24 * scale, h)),
            ]
            verts = [bm_leaf.verts.new(tm @ lp) for lp in local_pts]
            try:
                f = bm_leaf.faces.new(verts)
                for lp, uv in zip(f.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
                    lp[uv_leaf].uv = uv
            except ValueError:
                pass

    # Main trunk rising with gentle organic lean
    trunk_h = height * 0.44
    r_base = max(0.55, height * 0.036)
    trunk_pts = [
        Vector((0.0, 0.0, 0.0)),
        Vector((rng.uniform(-0.2, 0.2), rng.uniform(-0.2, 0.2), trunk_h * 0.35)),
        Vector((rng.uniform(-0.35, 0.35), rng.uniform(-0.35, 0.35), trunk_h * 0.72)),
        Vector((rng.uniform(-0.4, 0.4), rng.uniform(-0.4, 0.4), trunk_h)),
    ]
    add_branch_tube(trunk_pts, r_base, r_base * 0.62, segs=10)

    # 6 Primary spreading limbs -> 3 secondary sub-branches each -> lush sprig clusters!
    n_limbs = 6
    twig_tips: list[tuple[Vector, Vector]] = []
    for li in range(n_limbs):
        az = (2.0 * math.pi * li / n_limbs) + rng.uniform(-0.28, 0.28)
        elev = rng.uniform(0.52, 0.92)
        start_z_idx = 2 if li % 3 == 0 else 3
        p0 = trunk_pts[start_z_idx].copy()
        limb_len = height * rng.uniform(0.32, 0.44)
        dir_v = Vector((math.cos(az) * math.cos(elev), math.sin(az) * math.cos(elev), math.sin(elev))).normalized()
        p1 = p0 + dir_v * (limb_len * 0.45) + Vector((0, 0, rng.uniform(0.2, 0.8)))
        p2 = p0 + dir_v * limb_len + Vector((rng.uniform(-0.6, 0.6), rng.uniform(-0.6, 0.6), rng.uniform(-0.3, 0.8)))
        add_branch_tube([p0, p1, p2], r_base * 0.44, r_base * 0.16, segs=7)

        for sb in range(3):
            s_origin = p1.lerp(p2, 0.35 + 0.30 * sb)
            s_az = az + rng.uniform(-0.95, 0.95)
            s_el = rng.uniform(0.22, 0.85)
            s_len = limb_len * rng.uniform(0.45, 0.68)
            s_dir = Vector((math.cos(s_az) * math.cos(s_el), math.sin(s_az) * math.cos(s_el), math.sin(s_el))).normalized()
            s_mid = s_origin + s_dir * (s_len * 0.5)
            s_tip = s_origin + s_dir * s_len
            add_branch_tube([s_origin, s_mid, s_tip], r_base * 0.18, r_base * 0.06, segs=5)
            twig_tips.append((s_mid, s_dir))
            twig_tips.append((s_tip, s_dir))
        twig_tips.append((p2, dir_v))

    # Populate dense, airy, light-filtering leaf sprig clusters around all twig tips!
    for tip, tdir in twig_tips:
        for _ in range(11):
            jitter = Vector((rng.uniform(-2.6, 2.6), rng.uniform(-2.6, 2.6), rng.uniform(-1.6, 2.2)))
            pos = tip + jitter
            rot = Euler((rng.uniform(-0.9, 0.9), rng.uniform(-0.9, 0.9), rng.uniform(0.0, 2.0 * math.pi)), "XYZ")
            sc = rng.uniform(2.4, 3.9) * (height / 24.0)
            add_leaf_sprig(pos, rot, sc)

    bmesh.ops.recalc_face_normals(bm_wood, faces=bm_wood.faces)
    me_w = bpy.data.meshes.new(f"{name}_Trunk")
    bm_wood.to_mesh(me_w)
    bm_wood.free()
    me_w.materials.append(bark_mat)
    ob_w = bpy.data.objects.new(f"{name}_Trunk", me_w)
    ob_w.location = location
    collection.objects.link(ob_w)

    me_l = bpy.data.meshes.new(f"{name}_Canopy")
    bm_leaf.to_mesh(me_l)
    bm_leaf.free()
    me_l.materials.append(leaf_mat)
    ob_l = bpy.data.objects.new(f"{name}_Canopy", me_l)
    ob_l.location = location
    collection.objects.link(ob_l)

    return [ob_w, ob_l]


def scatter_wall_ivy(
    name: str,
    wall_origin: tuple[float, float, float],
    wall_normal: tuple[float, float, float],
    width: float,
    height: float,
    leaf_mat,
    collection,
    count: int = 85,
    seed: int = 19,
):
    """Scatter organic creeping ivy leaf clusters climbing a brick wall corner."""
    import bmesh
    import bpy
    from mathutils import Euler, Matrix, Vector

    rng = random.Random(seed)
    bm = bmesh.new()
    uv_l = bm.loops.layers.uv.verify()
    orig = Vector(wall_origin)
    nrm = Vector(wall_normal).normalized()
    tang = nrm.cross(Vector((0, 0, 1))).normalized()

    for _ in range(count):
        # Taper ivy width as it climbs up the brick wall
        tz = rng.random() ** 0.85
        z = tz * height
        spread = width * (1.0 - 0.55 * tz)
        u = rng.uniform(-spread * 0.5, spread * 0.5)
        pos = orig + tang * u + Vector((0, 0, z)) + nrm * rng.uniform(0.08, 0.35)
        sc = rng.uniform(0.9, 1.8)
        rot = Euler((rng.uniform(-0.5, 0.5), rng.uniform(-0.5, 0.5), rng.uniform(0, 6.28)), "XYZ")
        tm = Matrix.Translation(pos) @ rot.to_matrix().to_4x4()
        w, h = sc * 0.5, sc
        pts = [Vector((-w, 0, 0)), Vector((w, 0, 0)), Vector((w, 0.15, h)), Vector((-w, 0.15, h))]
        verts = [bm.verts.new(tm @ p) for p in pts]
        try:
            f = bm.faces.new(verts)
            for lp, uv in zip(f.loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
                lp[uv_l].uv = uv
        except ValueError:
            pass

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(leaf_mat)
    ob = bpy.data.objects.new(name, me)
    collection.objects.link(ob)
    return ob
