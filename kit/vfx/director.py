"""director.py - the VFX CREATIVE DIRECTOR (owner 2026-10-24: "keep outputting more VFX ... original ideas ... I want to
see how creative you can get with making a creative director ... improve the vault ... lessons and learning, so that
pipeline improves by itself"). The ideas are the author's; the director is the discipline and the memory around them:

    lune run kit vfx director learn                 distil the owner's taste from the vault -> kit/knowledge/vault/vfx/director.md
    lune run kit vfx director coverage              which of the pipeline's techniques the effects use, and which they never do
    lune run kit vfx director new <name> --idea "<the concept in one line>"
                                                    a concept brief (assets/effects/briefs/<name>.md) carrying the taste
                                                    profile, the techniques nobody has used yet and the required sections
    lune run kit vfx director check <name>          the brief is a design, not a wish: every section filled, >= 3 timed
                                                    beats, a palette that is its OWN (far from every other brief's),
                                                    >= 3 techniques with one never used before, an impact style, a
                                                    dissipation, what it is NOT
    lune run kit vfx director round <name> [--force] one iteration, no hands: its generator, the taste rules, a HEADLESS
                                                    recording (autorec.py), the gate, the critique sheet
    lune run kit vfx director review <name>         after `kit vfx play <name> --record`: the critique sheet - the gate's
                                                    failures, each beat against the lifecycle sheet, the lessons that apply

An original effect declares "scene": {"original": "<brief name>"} instead of a breakdown set (it has no source scene):
the scene gate then requires its brief and the owner's go-ahead for originals (kit approve vfx originals ...).
The loop that makes it learn: every verdict and lesson lands in the vault; `learn` folds them into the taste profile;
every new brief starts from that profile and from the techniques nobody has tried; `review` turns each recording into
critique that becomes lessons. Prints one JSON line (status / summary / next_action) like every kit tool.
"""
import glob
import json
import math
import os
import random
import re
import sys
import time
from collections import Counter

VAULT = os.path.join("kit", "knowledge", "vault", "vfx")
BRIEFS = os.path.join("assets", "effects", "briefs")
EFFECTS = os.path.join("assets", "effects")
SECTIONS = ["Concept", "Shape language", "Palette", "Beats", "Techniques", "Impact style", "Dissipation", "It is NOT"]
IMPACT_STYLES = ["impact_frames", "impact_frames_slash", "impact_frames_kanada", "impact_frames_silhouette",
                 "impact_frames_flashinvert", "impact_frames_mono", "impact_frames_smash", "impact_frames_void",
                 "impact_frames_shatter", "host frames", "none"]  # host frames: the preset's own impact layers (drawn from ITS shape)
# Creative Director v2 taxonomies: scale tiers, art styles, gameplay roles
SCALE_TIERS = {
    "micro": {"duration": (0.25, 0.85), "layers": (6, 22), "about": "parry sparks, muzzle flashes, micro hit reactions"},
    "small": {"duration": (0.7, 1.6), "layers": (15, 38), "about": "dash puffs, melee swings, short projectiles"},
    "medium": {"duration": (1.5, 3.2), "layers": (28, 60), "about": "signature combat skills, combo finishers"},
    "large": {"duration": (3.0, 4.5), "layers": (50, 85), "about": "multi-beat domain/arena skills, barrages"},
    "colossal": {"duration": (4.5, 7.0), "layers": (70, 120), "about": "boss-scale / sky-spanning ultimates"},
}
ART_STYLES = ("realistic_pbr", "anime_sakuga", "sumi_ink", "scifi_holo", "avant_garde")
GAMEPLAY_ROLES = (
    "parry", "muzzle", "melee_combo", "projectile", "mobility_dash", "shield_counter",
    "heal_buff", "aura_loop", "tactical_breach", "line_advance", "sky_barrage", "colossal_ultimate",
    "ambient_weather", "physics_sim",
)
VFX_CATEGORIES = (
    "pure_slash", "spatial_fold", "mesh_aura", "liquid_water", "dissolve_stealth",
    "organic_strand", "curse_debuff", "optical_refraction", "environmental", "impact_explosion",
)
NON_EXPLOSION_CATEGORIES = (
    "pure_slash", "spatial_fold", "mesh_aura", "liquid_water", "dissolve_stealth",
    "organic_strand", "curse_debuff", "optical_refraction",
)
NO_DEBRIS_CATEGORIES = (
    "pure_slash", "spatial_fold", "dissolve_stealth", "liquid_water", "organic_strand",
)

# Creative Director v4 Uniqueness Overhaul — 6 Orthogonal Uniqueness Axes
SPATIAL_ORIGINS = (
    "ground_up", "top_down_sky", "inward_implosion", "asymmetric_midair", "horizontal_beam", "screen_glitch",
)
RHYTHM_MODES = (
    "standard_arc", "staccato_stop_motion", "freeze_and_snap", "reverse_rewind", "multi_pulse", "digital_glitch",
)
VALUE_STRATEGIES = (
    "luminous_glow", "negative_space_void", "matte_physical", "refractive_transparent", "rgb_chromatic",
)
BANNED_CLICHE_TOKENS = (
    "no_ground_decal", "no_center_shell", "no_glow_sparks", "no_neon", "no_radial_explosion", "no_magic_ring",
)
ORIGINAL_CONCEPT_SEEDS = (
    {
        "metaphor": "marionette_sky_strings",
        "pitch": "Taut crimson-silver puppeteer strings drop vertically from an unseen sky crossbar, yanking the target off the ground with two plucked harmonic jerks before snapping.",
        "preferred_origin": "top_down_sky",
        "preferred_rhythm": "multi_pulse",
        "preferred_value": "matte_physical",
        "motion_physics": "overhead_tension_pluck",
        "recommended_cliches": ["no_ground_decal", "no_center_shell", "no_magic_ring", "no_radial_explosion"],
    },
    {
        "metaphor": "event_horizon_implosion",
        "pitch": "Light and dust violently collapse INWARD into a stark pitch-black void sphere rimmed by a razor-thin white accretion horizon, holding dead silent before snapping shut.",
        "preferred_origin": "inward_implosion",
        "preferred_rhythm": "freeze_and_snap",
        "preferred_value": "negative_space_void",
        "motion_physics": "inward_gravitational_collapse",
        "recommended_cliches": ["no_ground_decal", "no_glow_sparks", "no_magic_ring", "no_radial_explosion"],
    },
    {
        "metaphor": "shattered_clockwork_mirror",
        "pitch": "Asymmetric jagged mirror-glass shards freeze midair around a fractured ivory clock face, holding motionless in suspended time before snapping cleanly backward.",
        "preferred_origin": "asymmetric_midair",
        "preferred_rhythm": "freeze_and_snap",
        "preferred_value": "refractive_transparent",
        "motion_physics": "frozen_shard_suspension",
        "recommended_cliches": ["no_ground_decal", "no_center_shell", "no_magic_ring", "no_neon"],
    },
    {
        "metaphor": "origami_talisman_flock",
        "pitch": "Matte cream rice-paper talismans and folded origami cranes flutter in stepped stop-motion through midair, singeing from their corners into floating charcoal ash curls.",
        "preferred_origin": "asymmetric_midair",
        "preferred_rhythm": "staccato_stop_motion",
        "preferred_value": "matte_physical",
        "motion_physics": "stepped_paper_flutter",
        "recommended_cliches": ["no_ground_decal", "no_center_shell", "no_neon", "no_glow_sparks"],
    },
    {
        "metaphor": "chladni_acoustic_refraction",
        "pitch": "Invisible concentric standing-wave pressure lenses ripple horizontally through clear air, tracing crisp geometric Chladni nodal patterns with zero glowing neon.",
        "preferred_origin": "horizontal_beam",
        "preferred_rhythm": "multi_pulse",
        "preferred_value": "refractive_transparent",
        "motion_physics": "standing_wave_nodal_oscillation",
        "recommended_cliches": ["no_ground_decal", "no_neon", "no_glow_sparks", "no_magic_ring"],
    },
    {
        "metaphor": "vhs_rgb_reality_tear",
        "pitch": "Hard-edged offset cyan, magenta, and white chromatic scanline bars slice horizontally across space in jarring stepped glitch frames before snapping reality back.",
        "preferred_origin": "screen_glitch",
        "preferred_rhythm": "digital_glitch",
        "preferred_value": "rgb_chromatic",
        "motion_physics": "hard_scanline_jitter_snap",
        "recommended_cliches": ["no_ground_decal", "no_center_shell", "no_magic_ring", "no_radial_explosion"],
    },
)

# Clean Reset Core & Expansion VFX Families (9 restrained, family-authentic templates)
CLEAN_RESET_FAMILIES = (
    {
        "id": "shader_looks",
        "name": "Shader-Style Looks",
        "recipe_builder": "shader_phase_veil",
        "canonical_showcases": ["shadow_phase_step"],
        "shells": [],
        "bakers": ["kit/vfx/shader_bake.py"],
        "signature_textures": [
            "shader_erode_veil_fb", "shader_erode_ribbon_fb", "shader_flow_wisp_fb",
            "shader_shadow_pool_decal", "shader_rim_streak",
        ],
        "default_stage": "combat",
        "default_actor_anim": "stealth_cloak",
        "default_target_anim": "none",
    },
    {
        "id": "water_liquid",
        "name": "Water & Liquid",
        "recipe_builder": "ocean_wave_arc",
        "canonical_showcases": ["ocean_wave_sweep", "tidal_bore_water_surge"],
        "shells": ["water_crescent_wave", "water_bore_crest"],
        "bakers": ["kit/vfx/family_bakers.py", "kit/vfx/water.py", "kit/vfx/liquid.py"],
        "signature_textures": [
            "water_caustic_flow", "water_crest_foam_streak", "water_splash_arc_fb",
            "water_wet_trail_decal", "water_foam_wisp",
        ],
        "default_stage": "combat",
        "default_actor_anim": "cast_thrust",
        "default_target_anim": "none",
    },
    {
        "id": "mesh_silhouettes",
        "name": "Mesh & Silhouettes",
        "recipe_builder": "sculpted_vortex_lance",
        "canonical_showcases": ["golden_vortex_lance", "living_flame_mesh_mantle", "infinite_spiral_curse"],
        "shells": ["vortex_lance_helix", "crescent_slash_blade", "spiral_torsion_ribbons", "flame_lick_crown"],
        "bakers": ["kit/vfx/family_bakers.py", "kit/vfx/shell_library.py"],
        "signature_textures": ["mesh_golden_vortex_flow", "mesh_slash_energy_arc"],
        "default_stage": "combat",
        "default_actor_anim": "cast_thrust",
        "default_target_anim": "none",
    },
    {
        "id": "anime_sakuga",
        "name": "2D Anime / Sakuga",
        "recipe_builder": "sakuga_ink_slash",
        "canonical_showcases": ["sakuga_draw_slash"],
        "shells": ["crescent_slash_blade"],
        "unique_shells": [],
        "bakers": ["kit/vfx/family_bakers.py"],
        "signature_textures": [
            "sakuga_draw_slash_fb", "sakuga_cel_sparks_fb", "sakuga_ink_burst_fb", "sakuga_speed_slash_cut",
        ],
        "default_stage": "combat",
        "default_actor_anim": "blade_draw",
        "default_target_anim": "none",
    },
    {
        "id": "trails_character",
        "name": "Trails & Character-Attached",
        "recipe_builder": "blade_combo_trail",
        "canonical_showcases": ["storm_blade_combo"],
        "shells": ["crescent_slash_blade"],
        "unique_shells": [],
        "bakers": ["kit/vfx/family_bakers.py"],
        "signature_textures": ["pulsar_ribbon_skin", "blade_slash_streak", "ember_spark_soft"],
        "default_stage": "combat",
        "default_actor_anim": "blade_combo",
        "default_target_anim": "none",
    },
    {
        "id": "physics_daylight_pbr",
        "name": "Physics & Daylight PBR",
        "recipe_builder": "daylight_kinetic_shatter",
        "canonical_showcases": ["daylight_ground_shatter", "gpu_volumetric_incense_ember"],
        "shells": ["impact_slab_chunk", "ornate_incense_censer"],
        "bakers": ["kit/vfx/family_bakers.py", "kit/vfx/gpusim.py"],
        "signature_textures": [
            "pbr_ground_crater_decal", "pbr_matte_dust_plume_fb", "pbr_gravel_debris_spray",
        ],
        "default_stage": "combat",
        "default_actor_anim": "ground_slam",
        "default_target_anim": "none",
    },
    {
        "id": "shield_parry",
        "name": "Shield & Parry",
        "recipe_builder": "aegis_hex_shield",
        "canonical_showcases": [],
        "shells": ["hex_aegis_buckler"],
        "bakers": ["kit/vfx/expanded_bakers.py", "kit/vfx/shell_library.py"],
        "signature_textures": [
            "shield_hex_grid_flow", "shield_hex_ripple_fb", "parry_deflect_spark_fb",
        ],
        "default_stage": "duel",
        "default_actor_anim": "cast_thrust",
        "default_target_anim": "guard_brace",
    },
    {
        "id": "healing_support",
        "name": "Healing & Support",
        "recipe_builder": "lotus_heal_sanctuary",
        "canonical_showcases": [],
        "shells": ["lotus_petal_bloom"],
        "bakers": ["kit/vfx/expanded_bakers.py", "kit/vfx/shell_library.py"],
        "signature_textures": [
            "heal_petal_drift_fb", "heal_ribbon_flow", "heal_botanical_decal",
        ],
        "default_stage": "combat",
        "default_actor_anim": "flame_stance",
        "default_target_anim": "none",
    },
    {
        "id": "ice_crystallization",
        "name": "Ice & Crystallization",
        "recipe_builder": "glacial_spire_freeze",
        "canonical_showcases": [],
        "shells": ["glacial_crystal_cluster"],
        "bakers": ["kit/vfx/expanded_bakers.py", "kit/vfx/shell_library.py"],
        "signature_textures": [
            "frost_crystal_refract", "frost_ground_rime_decal", "frost_mist_shard_fb",
        ],
        "default_stage": "duel",
        "default_actor_anim": "cast_thrust",
        "default_target_anim": "hit_stagger",
    },
)

# what `coverage` counts: layer kinds, mesh shapes, technique keys, parts (the pipeline's vocabulary; banned `erode` removed)
TECH_KEYS = ["echo", "bursts", "flicker", "rim", "boil", "haze", "path", "onDeath", "lit", "views", "onMaterial", "sweep",
             "wobble", "step", "outline", "toon", "kick", "streaks", "aberration", "zoom", "dirt", "vignette",
             "squash", "flipbook", "trail", "curl", "attract", "selective", "flare", "split", "slash",
             "edgeFade", "povTilt", "groundLift", "impactMode", "yutapon", "flowbake", "fracture", "inkgrammar"]


def infer_scale_tier(preset):
    """Return explicit preset.scale_tier if valid, else classify from duration + layer count."""
    explicit = preset.get("scale_tier")
    if isinstance(explicit, str) and explicit.lower() in SCALE_TIERS:
        return explicit.lower()
    dur = float(preset.get("duration") or 0)
    n_layers = len(preset.get("layers") or [])
    if dur <= 0.85 and n_layers <= 22:
        return "micro"
    if dur <= 1.6 and n_layers <= 38:
        return "small"
    if dur <= 3.2 and n_layers <= 60:
        return "medium"
    if dur <= 4.5 and n_layers <= 85:
        return "large"
    return "colossal"


def out(status, summary, next_action, **kw):
    print(json.dumps({"schema": 1, "status": status, "summary": summary, "next_action": next_action, **kw}))
    return 0 if status == "pass" else 1


def read(p):
    try:
        return open(p, encoding="utf-8").read()
    except OSError:
        return ""


def table_rows(md):
    rows, lines = [], md.splitlines()
    for i, line in enumerate(lines):
        header = i + 1 < len(lines) and re.match(r"^\|\s*:?-", lines[i + 1])  # a table's header sits on its separator
        if line.startswith("|") and not re.match(r"^\|\s*:?-", line) and not header:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) >= 4:
                rows.append(cells)
    return rows


# ------------------------------------------------------------------ learn: the owner's taste, distilled from the vault
def calibration_lines():
    try:
        c = calibrate(quiet=True)
    except Exception as e:  # noqa: BLE001 - a broken calibration must not stop learn; it is reported instead
        return [f"- calibration failed: {e}"]
    lines = [f"- loved: {', '.join(c['loved'])}", f"- rejected: {', '.join(c['rejected'])}"]
    for rid, f in c["fired"].items():
        ev = (c.get("evidence") or {}).get(rid) or []
        blunt = (c.get("too_blunt") or {}).get(rid) or []
        lines.append(f"- {rid}: catches {', '.join(f['rejected']) or '-'}" + (f"; his named fault on {', '.join(ev)}" if ev else "")
                     + (f"; TOO BLUNT on {', '.join(blunt)}" if blunt else "")
                     + (f"; HOLLOW: misses {', '.join(c['hollow'][rid])}" if (c.get("hollow") or {}).get(rid) else ""))
    return lines


def learn():
    golden = table_rows(read(os.path.join(VAULT, "golden.md")))
    grave = table_rows(read(os.path.join(VAULT, "graveyard.md")))
    orders = [ln.strip("- ").strip() for ln in read(os.path.join(VAULT, "orders.md")).splitlines() if ln.startswith("- ")]
    rules = [ln.strip("- ").strip() for ln in read(os.path.join(VAULT, "rules.md")).splitlines() if ln.startswith("- ")]
    lessons = []
    for p in sorted(glob.glob(os.path.join(VAULT, "lessons", "*.md"))):
        body = read(p)
        text = re.sub(r"^---.*?---\s*", "", body, flags=re.S).strip()
        first = next((ln for ln in text.splitlines() if ln.strip() and not ln.startswith("#")), "")
        lessons.append((os.path.basename(p)[:10], first[:260]))
    # the recurring themes across lessons + verdict words: which words keep coming back (what the owner keeps asking for)
    corpus = " ".join(l[1] for l in lessons) + " " + " ".join(" ".join(r) for r in grave + golden)
    themes = {}
    for word, pattern in (("look at the render / frames", r"\blook(ed)? at\b|\brender"), ("real source frames", r"\bframes?\b|\bsource\b"),
                          ("fade / dissipation", r"\bfade|dissipat|breaks? down"), ("scale / size", r"\bscale|colossal|size\b"),
                          ("readability from the game camera", r"\bcamera|\bview"), ("originality", r"\boriginal|re-?skin|own look"),
                          ("volume / 3D meshes", r"\bmesh|volume|3d\b"), ("timing / snap", r"\btiming|snap|hold|hit-?stop"),
                          ("colour / palette", r"\bcolou?r|palette|hue"), ("textures drawn in code", r"\bcode-drawn|in code|procedural")):
        themes[word] = len(re.findall(pattern, corpus, re.I))
    loved = [f"- **{r[0]}** {r[1]} - \"{r[3][:140]}\"" + (f" -> decided by: {r[4][:160]}" if len(r) > 4 and r[4] else "") for r in golden]
    hated = [f"- **{r[0]}** {r[1]} - \"{r[3][:140]}\"" + (f" -> {r[4][:160]}" if len(r) > 4 and r[4] else "") for r in grave]
    lines = ["# The creative director's taste profile (VFX)", "",
             f"Distilled {time.strftime('%Y-%m-%d %H:%M')} by `kit vfx director learn` from golden.md, graveyard.md, orders.md, "
             "rules.md and every lesson - re-run after every verdict / lesson. Every new brief starts from this page.", "",
             "## What the owner LOVED (do more of what decided these)", *(loved or ["- (no golden pieces yet)"]), "",
             "## What the owner REJECTED (never again)", *(hated or ["- (no graveyard yet)"]), "",
             "## Standing orders", *([f"- {o[:220]}" for o in orders[-12:]] or ["- (none)"]), "",
             "## Live rules", *([f"- {r[:220]}" for r in rules[-12:]] or ["- (none)"]), "",
             "## Recurring themes (how often each comes back across lessons + verdicts: the owner's real priorities)",
             *[f"- {k}: {v}" for k, v in sorted(themes.items(), key=lambda kv: -kv[1])], "",
             "## Taste rules (checked on every preset by `kit vfx director lint`; kit/knowledge/vault/vfx/director_rules.json)",
             *[f"- **{r['id']}** ({r.get('piece', '')}): {r['lesson']}" for r in load_rules()], "",
             "## Calibration (every rule on the owner's loved and rejected pieces; a rule may never condemn a loved one)",
             *calibration_lines(), "",
             "## The newest lessons (the brief's checklist)", *[f"- {d}: {t}" for d, t in lessons[-15:]], ""]
    os.makedirs(VAULT, exist_ok=True)
    dest = os.path.join(VAULT, "director.md")
    open(dest, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
    return out("pass", f"director learn: taste profile from {len(golden)} loved, {len(grave)} rejected, {len(lessons)} lessons, "
               f"{len(orders)} orders -> {dest.replace(os.sep, '/')}", "lune run kit vfx director new <name> --idea \"...\"", profile=dest.replace(os.sep, "/"))


def _load_methods_module():
    """Import sibling kit/vfx/methods.py cleanly regardless of sys.path."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import methods as methods_mod
    return methods_mod


def _owner_methods_coverage(loaded_presets):
    """Evaluate kit/vfx/methods.py proofs across loaded presets -> (proven_count, total_provable, proven_ids, unused_ids)."""
    try:
        methods_mod = _load_methods_module()
        all_methods, _ = methods_mod.load()
    except (ImportError, OSError, ValueError):
        return 0, 0, [], []
    provable = [m for m in all_methods if methods_mod.usable(m) and m.get("proof")]
    specs = methods_mod.Specs(os.path.join("assets", "textures"))
    proven_ids, unused_ids = [], []
    for m in provable:
        hit = False
        for d, set_name in loaded_presets:
            layers = d.get("layers") or []
            if methods_mod.proved(m, layers, specs, EFFECTS, set_name):
                hit = True
                break
        if hit:
            proven_ids.append(m["id"])
        else:
            unused_ids.append(m["id"])
    return len(proven_ids), len(provable), proven_ids, unused_ids


# ------------------------------------------------------------------ coverage: the vocabulary used, and never used
def coverage(quiet=False, exclude=None):
    counts = {k: 0 for k in TECH_KEYS}
    parts, kinds, shapes = {}, {}, {}
    scale_tiers = {t: 0 for t in SCALE_TIERS}
    art_styles = {s: 0 for s in ART_STYLES}
    gameplay_roles = {r: 0 for r in GAMEPLAY_ROLES}
    vfx_categories = {c: 0 for c in VFX_CATEGORIES}
    loaded_presets = []
    # exclude: the brief's OWN effect (review 2026-10-24: once built, its "new" technique stopped counting as new and
    # check failed the brief it had passed)
    files = [p for p in glob.glob(os.path.join(EFFECTS, "*.json")) if not os.path.basename(p).startswith("_")
             and os.path.basename(p)[:-5] != exclude and not os.path.basename(p).startswith(f"{exclude}_")]
    for p in files:
        try:
            d = json.load(open(p, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        scene = d.get("scene") if isinstance(d.get("scene"), dict) else {}
        set_name = scene.get("set") if isinstance(scene.get("set"), str) else os.path.basename(p)[:-5]
        loaded_presets.append((d, set_name))
        tier = infer_scale_tier(d)
        scale_tiers[tier] = scale_tiers.get(tier, 0) + 1
        st = d.get("art_style")
        if isinstance(st, str) and st.lower() in art_styles:
            art_styles[st.lower()] += 1
        role = d.get("gameplay_role")
        if isinstance(role, str) and role.lower() in gameplay_roles:
            gameplay_roles[role.lower()] += 1
        cat = d.get("vfx_category")
        if isinstance(cat, str) and cat.lower() in vfx_categories:
            vfx_categories[cat.lower()] += 1
        for u in d.get("use") or []:
            if isinstance(u, dict) and u.get("part"):
                parts[u["part"]] = parts.get(u["part"], 0) + 1
        blob = json.dumps(d)
        for k in TECH_KEYS:
            counts[k] += len(re.findall(r'"%s"\s*:' % re.escape(k), blob))
        for l in d.get("layers") or []:
            if isinstance(l, dict):
                kinds[l.get("kind", "?")] = kinds.get(l.get("kind", "?"), 0) + 1
                if l.get("kind") == "mesh":
                    shapes[l.get("shape", "?")] = shapes.get(l.get("shape", "?"), 0) + 1
                if l.get("kind") == "debris" and str(l.get("style") or "").lower() == "yutapon":
                    counts["yutapon"] += 1
                if l.get("kind") == "debris" and l.get("pieces"):
                    counts["fracture"] += 1
                if str(l.get("impactMode") or "").lower() == "slash_split":
                    counts["split"] += 1
                    counts["slash"] += 1
                tex = str(l.get("texture") or "")
                if tex.startswith("flow_"):
                    counts["flowbake"] += 1
                if "ink_" in tex or tex.startswith("ink"):
                    counts["inkgrammar"] += 1
    # mesh SHAPES count as vocabulary too (2026-10-24: the new torus was not "new" to check): every shape the runtimes
    # know, at 0 when no effect uses it
    for sh in ("ring", "disc", "tube", "crown", "cone", "sphere", "torus", "dome", "spiral", "arc", "flame", "tongue", "bolt", "spikes", "cards", "corona"):
        shapes.setdefault(sh, 0)
    all_parts = [os.path.basename(p)[:-5] for p in glob.glob(os.path.join(EFFECTS, "parts", "*.json"))]
    unused_parts = sorted(p for p in all_parts if not parts.get(p))
    rare = sorted((k for k in TECH_KEYS if counts[k] <= 2), key=lambda k: counts[k]) + sorted(sh for sh, n in shapes.items() if n <= 2)
    om_proven, om_total, om_proven_ids, om_unused_ids = _owner_methods_coverage(loaded_presets)
    res = {"effects": len(files), "never_or_rarely_used_keys": rare, "unused_parts": unused_parts,
           "keys": counts, "kinds": kinds, "mesh_shapes": shapes, "parts": parts,
           "scale_tiers": scale_tiers, "art_styles": art_styles, "gameplay_roles": gameplay_roles,
           "vfx_categories": vfx_categories,
           "owner_methods_proven": om_proven, "owner_methods_total": om_total,
           "proven_owner_methods": om_proven_ids, "unused_owner_methods": om_unused_ids}
    if quiet:
        return res
    return out("pass", f"director coverage: {len(files)} effects; owner methods {om_proven}/{om_total}; rarely / never used: {', '.join(rare[:12]) or '-'}; parts never used: "
               f"{', '.join(unused_parts[:10]) or '-'}", "build a brief around one of them: lune run kit vfx director new <name> --idea \"...\"", **res)


def suggest(count=5, quiet=False):
    """Recommend concrete next (scale_tier, art_style, gameplay_role, unused_methods) combos prioritizing zero-count gaps."""
    cov = coverage(quiet=True)
    tier_order = sorted(SCALE_TIERS.keys(), key=lambda t: (cov["scale_tiers"].get(t, 0), list(SCALE_TIERS).index(t)))
    style_order = sorted(ART_STYLES, key=lambda s: (cov["art_styles"].get(s, 0), ART_STYLES.index(s)))
    role_order = sorted(GAMEPLAY_ROLES, key=lambda r: (cov["gameplay_roles"].get(r, 0), GAMEPLAY_ROLES.index(r)))
    unused_methods = sorted((k for k in TECH_KEYS if cov["keys"].get(k, 0) == 0), key=lambda k: TECH_KEYS.index(k))
    rare_methods = unused_methods or sorted(TECH_KEYS, key=lambda k: cov["keys"].get(k, 0))

    # Pair roles naturally with compatible scales when possible, while always prioritizing zero-count scales/styles/roles
    role_scale_hint = {
        "parry": "micro", "muzzle": "micro", "mobility_dash": "small", "melee_combo": "small",
        "projectile": "small", "shield_counter": "medium", "heal_buff": "medium", "aura_loop": "medium",
        "tactical_breach": "medium", "physics_sim": "medium", "line_advance": "large", "sky_barrage": "large",
        "ambient_weather": "large", "colossal_ultimate": "colossal",
    }
    zero_tiers = [t for t in SCALE_TIERS if cov["scale_tiers"].get(t, 0) == 0]
    zero_styles = [s for s in ART_STYLES if cov["art_styles"].get(s, 0) == 0]
    zero_roles = [r for r in GAMEPLAY_ROLES if cov["gameplay_roles"].get(r, 0) == 0]

    suggestions = []
    used_roles = set()
    n = max(1, int(count))
    for i in range(n):
        tier = tier_order[i % len(tier_order)]
        style = style_order[i % len(style_order)]
        rem_zero_roles = [r for r in zero_roles if r not in used_roles]
        if rem_zero_roles:
            # Always prioritize zero-count roles before non-zero roles
            role = next((r for r in rem_zero_roles if role_scale_hint.get(r) == tier), rem_zero_roles[0])
            # When all scale tiers are already covered (non-zero), align tier to the role's natural scale
            if cov["scale_tiers"].get(tier, 0) > 0:
                tier = role_scale_hint.get(role, tier)
        else:
            # Pick the highest-priority unused role matching this tier, else the next lowest-count role
            role = next((r for r in role_order if r not in used_roles and role_scale_hint.get(r) == tier), None)
            if role is None:
                role = next((r for r in role_order if r not in used_roles), role_order[i % len(role_order)])
        used_roles.add(role)
        m_start = (i * 3) % len(rare_methods)
        methods = [rare_methods[(m_start + k) % len(rare_methods)] for k in range(min(3, len(rare_methods)))]
        spec = SCALE_TIERS[tier]
        suggestions.append({
            "scale_tier": tier,
            "duration_range": list(spec["duration"]),
            "layer_range": list(spec["layers"]),
            "art_style": style,
            "gameplay_role": role,
            "unused_methods": methods,
            "reason": (f"scale '{tier}' ({cov['scale_tiers'].get(tier, 0)} existing), "
                       f"style '{style}' ({cov['art_styles'].get(style, 0)} existing), "
                       f"role '{role}' ({cov['gameplay_roles'].get(role, 0)} existing)"),
        })
    unused_owner_methods = cov.get("unused_owner_methods") or []
    fam_info = families(quiet=True)
    res = {
        "effects": cov["effects"],
        "suggestions": suggestions,
        "zero_scale_tiers": zero_tiers,
        "zero_art_styles": zero_styles,
        "zero_gameplay_roles": zero_roles,
        "unused_methods": unused_methods,
        "owner_methods_proven": cov.get("owner_methods_proven", 0),
        "owner_methods_total": cov.get("owner_methods_total", 0),
        "unused_owner_methods": unused_owner_methods,
        "clean_reset_families": fam_info["families"],
        "missing_restrained_families": fam_info["missing_restrained_families"],
    }
    if quiet:
        return res
    top = suggestions[0]
    return out(
        "pass",
        f"director suggest ({cov['effects']} effects): {len(zero_tiers)} zero scale tier(s), "
        f"{len(zero_styles)} zero art style(s), {len(unused_methods)} unused method(s), "
        f"{len(fam_info['missing_restrained_families'])}/{len(CLEAN_RESET_FAMILIES)} Clean Reset family gap(s) — "
        f"top pick: {top['scale_tier']} / {top['art_style']} / {top['gameplay_role']}",
        f"lune run kit vfx director new <name> --idea \"{top['scale_tier']} {top['art_style']} {top['gameplay_role']}\"",
        **res,
    )


def families(quiet=False):
    """Report all 9 Clean Reset VFX Families, covering showcases, sculpted shells, bakers, and missing restrained showcases."""
    loaded = []
    for path in sorted(glob.glob(os.path.join(EFFECTS, "*.json"))):
        base = os.path.basename(path)
        if base.startswith("_"):
            continue
        try:
            d = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict):
            loaded.append((base[:-5], d))

    out_families = []
    missing_ids = []
    for spec in CLEAN_RESET_FAMILIES:
        fid = spec["id"]
        canon = set(spec["canonical_showcases"])
        sig_shells = set(spec["unique_shells"]) if "unique_shells" in spec else set(spec["shells"])
        sig_texs = set(spec["signature_textures"])
        showcases = []
        restrained_showcases = []

        for pname, d in loaded:
            layers = [l for l in (d.get("layers") or []) if isinstance(l, dict)]
            meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
            declared_fam = str(meta.get("clean_reset_family") or "").strip().lower()
            used_shells = {str(l.get("shell") or "") for l in layers if l.get("shell")}
            used_texs = {str(l.get("texture") or "") for l in layers if l.get("texture")}
            has_blade_trail = fid == "trails_character" and any(
                l.get("kind") == "trail" and str(l.get("target") or "") == "@blade" for l in layers
            )
            matched = (
                pname in canon
                or declared_fam == fid
                or has_blade_trail
                or (bool(sig_shells) and bool(used_shells & sig_shells))
                or (fid != "trails_character" and bool(sig_texs) and len(used_texs & sig_texs) >= 2)
            )
            if not matched:
                continue
            showcases.append(pname)
            vr_ok, vr_val = _extract_visual_read(d)
            has_vr = vr_ok and isinstance(vr_val, str) and len(vr_val.strip()) >= 15
            if len(layers) <= 26 and (has_vr or pname in canon):
                restrained_showcases.append(pname)

        has_restrained = len(restrained_showcases) > 0
        if not has_restrained:
            missing_ids.append(fid)
        out_families.append({
            "id": fid,
            "name": spec["name"],
            "recipe_builder": spec["recipe_builder"],
            "shells": list(spec["shells"]),
            "bakers": list(spec["bakers"]),
            "signature_textures": list(spec["signature_textures"]),
            "default_stage": spec["default_stage"],
            "default_actor_anim": spec["default_actor_anim"],
            "default_target_anim": spec["default_target_anim"],
            "showcases": sorted(set(showcases)),
            "restrained_showcases": sorted(set(restrained_showcases)),
            "status": "covered" if has_restrained else "missing_restrained_showcase",
        })

    covered = len(out_families) - len(missing_ids)
    res = {
        "total_families": len(out_families),
        "covered_families": covered,
        "missing_restrained_families": missing_ids,
        "families": out_families,
    }
    if quiet:
        return res
    next_msg = (
        f"author restrained showcase(s) using recipes.py builders for: {', '.join(missing_ids)}"
        if missing_ids
        else "all 9 Clean Reset VFX families have restrained showcases"
    )
    return out(
        "pass",
        f"director families: {covered}/{len(out_families)} Clean Reset VFX families covered; "
        f"missing restrained showcase: {', '.join(missing_ids) or 'none'}",
        next_msg,
        **res,
    )


def _extract_uniqueness_brief(p):
    """Return meta.uniqueness_brief (or director.uniqueness_brief / root uniqueness_brief) dict if present."""
    if not isinstance(p, dict):
        return {}
    for box_key in ("meta", "director"):
        box = p.get(box_key)
        if isinstance(box, dict) and isinstance(box.get("uniqueness_brief"), dict):
            return box["uniqueness_brief"]
    ub = p.get("uniqueness_brief")
    return ub if isinstance(ub, dict) else {}


def fingerprint(preset):
    """Extract structural DNA of a VFX preset to detect template repetition across the portfolio."""
    p = preset if isinstance(preset, dict) else {}
    cg = _load_craft_gate_module()
    ub = _extract_uniqueness_brief(p)
    points_map = p.get("points") if isinstance(p.get("points"), dict) else {}
    booth = p.get("booth") if isinstance(p.get("booth"), dict) else {}
    layers = [l for l in (p.get("layers") or []) if isinstance(l, dict)]
    blob = json.dumps(p).lower()

    target_pos = booth.get("targetPos") if isinstance(booth.get("targetPos"), list) and len(booth.get("targetPos")) >= 3 else None
    centers = [(0.0, 0.0)]
    if target_pos:
        centers.append((float(target_pos[0]), float(target_pos[2])))

    uses_ground_decal = False
    uses_center_shell = False
    uses_glow_sparks = False
    has_high_origin = False
    has_long_beam = False
    has_stepped = False
    glass_meshes = 0
    neon_meshes = 0
    total_meshes = 0

    for l in layers:
        kind = str(l.get("kind") or "")
        shape = str(l.get("shape") or "").strip().lower()
        tex = str(l.get("texture") or "").strip().lower()
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        px, py, pz = cg._resolve_point(l.get("point"), points_map)

        if py >= 8.0:
            has_high_origin = True
        if l.get("step") is not None:
            has_stepped = True

        if kind == "decal":
            uses_ground_decal = True
        elif kind == "mesh":
            total_meshes += 1
            mat = mesh_material(l)
            if mat == "Glass":
                glass_meshes += 1
            elif mat == "Neon":
                neon_meshes += 1
            if shape in ("disc", "ring") and py <= 0.30 and not params.get("vertical"):
                uses_ground_decal = True
            near_center = any(abs(px - cx) <= 2.2 and abs(pz - cz) <= 2.2 for cx, cz in centers)
            if near_center and (l.get("shell") or shape in ("tube", "cone", "crown", "dome", "sphere", "spiral")):
                if not (shape in ("disc", "ring") and py <= 0.30):
                    uses_center_shell = True
        elif kind == "sprite":
            sz = float(max_value(l.get("size", 1.0)) or 1.0)
            le = float(l.get("lightEmission") or 0.0)
            if ("spark" in tex or "ember" in tex) or (
                le >= 0.6 and sz <= 1.2 and not any(w in tex for w in ("smoke", "dust", "wisp", "petal", "mist", "foam"))
            ):
                uses_glow_sparks = True
        elif kind == "beam":
            fr = cg._resolve_point(l.get("from"), points_map)
            to = cg._resolve_point(l.get("to"), points_map)
            if math.hypot(to[0] - fr[0], to[2] - fr[2]) >= 6.0:
                has_long_beam = True

    # Spatial origin
    decl_origin = str(ub.get("spatial_origin") or "").strip().lower()
    if decl_origin in SPATIAL_ORIGINS:
        spatial_origin = decl_origin
    elif "glitch" in blob or "scanline" in blob:
        spatial_origin = "screen_glitch"
    elif str(booth.get("targetAnim") or "").lower() == "marionette_lift" or has_high_origin:
        spatial_origin = "top_down_sky"
    elif str(booth.get("targetAnim") or "").lower() == "void_pull" or "singularity" in blob or "implos" in blob:
        spatial_origin = "inward_implosion"
    elif has_long_beam and not uses_ground_decal:
        spatial_origin = "horizontal_beam"
    elif uses_ground_decal:
        spatial_origin = "ground_up"
    else:
        spatial_origin = "asymmetric_midair"

    # Rhythm mode
    decl_rhythm = str(ub.get("rhythm_mode") or "").strip().lower()
    hits = p.get("hits") if isinstance(p.get("hits"), list) else []
    if decl_rhythm in RHYTHM_MODES:
        rhythm_mode = decl_rhythm
    elif "glitch" in blob:
        rhythm_mode = "digital_glitch"
    elif has_stepped:
        rhythm_mode = "staccato_stop_motion"
    elif len(hits) >= 2 and p.get("hitstop"):
        rhythm_mode = "freeze_and_snap"
    elif len(hits) >= 3:
        rhythm_mode = "multi_pulse"
    else:
        rhythm_mode = "standard_arc"

    # Value strategy
    decl_val = str(ub.get("value_strategy") or "").strip().lower()
    if decl_val in VALUE_STRATEGIES:
        value_strategy = decl_val
    elif "glitch" in blob or "rgb_slice" in blob:
        value_strategy = "rgb_chromatic"
    elif "singularity" in blob or "black_hole" in blob or "event_horizon" in blob:
        value_strategy = "negative_space_void"
    elif total_meshes > 0 and (glass_meshes / float(total_meshes)) >= 0.5:
        value_strategy = "refractive_transparent"
    elif str(p.get("art_style") or "").lower() == "realistic_pbr" and neon_meshes == 0:
        value_strategy = "matte_physical"
    else:
        value_strategy = "luminous_glow"

    parts = []
    if uses_ground_decal:
        parts.append("decal")
    if uses_center_shell:
        parts.append("center_shell")
    if uses_glow_sparks:
        parts.append("sparks")
    motif = "+".join(parts) if parts else "minimal"
    sig = f"{spatial_origin}|{motif}|{rhythm_mode}"

    return {
        "spatial_origin": spatial_origin,
        "rhythm_mode": rhythm_mode,
        "value_strategy": value_strategy,
        "uses_ground_decal": uses_ground_decal,
        "uses_center_shell": uses_center_shell,
        "uses_glow_sparks": uses_glow_sparks,
        "template_signature": sig,
        "metaphor": ub.get("metaphor"),
        "banned_cliches": list(ub.get("banned_cliches") or []),
    }


def originality(quiet=False):
    """Scan assets/effects/*.json for structural template fatigue and underexplored uniqueness axes."""
    sig_groups = {}
    origin_counts = {k: 0 for k in SPATIAL_ORIGINS}
    rhythm_counts = {k: 0 for k in RHYTHM_MODES}
    value_counts = {k: 0 for k in VALUE_STRATEGIES}
    rpg_combo = 0
    total = 0

    for path in sorted(glob.glob(os.path.join(EFFECTS, "*.json"))):
        base = os.path.basename(path)
        if base.startswith("_"):
            continue
        try:
            d = json.load(open(path, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict) or d.get("version") != 3:
            continue
        total += 1
        name = base[:-5]
        fp = fingerprint(d)
        sig = fp["template_signature"]
        sig_groups.setdefault(sig, []).append(name)
        origin_counts[fp["spatial_origin"]] = origin_counts.get(fp["spatial_origin"], 0) + 1
        rhythm_counts[fp["rhythm_mode"]] = rhythm_counts.get(fp["rhythm_mode"], 0) + 1
        value_counts[fp["value_strategy"]] = value_counts.get(fp["value_strategy"], 0) + 1
        if fp["uses_ground_decal"] and fp["uses_center_shell"]:
            rpg_combo += 1

    ranked = sorted(sig_groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    top_sig = ranked[0][0] if ranked else None
    top_count = len(ranked[0][1]) if ranked else 0
    top_share = round(top_count / float(max(total, 1)), 4)
    rpg_share = round(rpg_combo / float(max(total, 1)), 4)
    fatigue = top_share > 0.40 or rpg_share > 0.40

    thresh = max(2, int(round(total * 0.12)))
    under_origins = sorted([k for k, v in origin_counts.items() if v <= thresh], key=lambda k: (origin_counts[k], k))
    under_rhythms = sorted([k for k, v in rhythm_counts.items() if v <= thresh], key=lambda k: (rhythm_counts[k], k))
    under_values = sorted([k for k, v in value_counts.items() if v <= thresh], key=lambda k: (value_counts[k], k))
    if not under_origins:
        under_origins = sorted(SPATIAL_ORIGINS, key=lambda k: origin_counts[k])[:3]
    if not under_rhythms:
        under_rhythms = sorted(RHYTHM_MODES, key=lambda k: rhythm_counts[k])[:3]
    if not under_values:
        under_values = sorted(VALUE_STRATEGIES, key=lambda k: value_counts[k])[:3]

    sig_summary = {
        sig: {"count": len(names), "share": round(len(names) / float(max(total, 1)), 4), "presets": names}
        for sig, names in ranked
    }
    res = {
        "total_presets": total,
        "distinct_signatures": len(sig_groups),
        "most_common_template": top_sig,
        "most_common_template_share": top_share,
        "ground_decal_plus_center_shell_share": rpg_share,
        "template_fatigue": fatigue,
        "underexplored_origins": under_origins,
        "underexplored_rhythms": under_rhythms,
        "underexplored_values": under_values,
        "origin_counts": origin_counts,
        "rhythm_counts": rhythm_counts,
        "value_counts": value_counts,
        "signatures": sig_summary,
    }
    if quiet:
        return res
    flag = "TEMPLATE FATIGUE DETECTED" if fatigue else "healthy structural diversity"
    return out(
        "pass",
        f"director originality ({total} presets): {len(sig_groups)} distinct template signatures; "
        f"top='{top_sig}' ({top_share:.0%}), ground_decal+center_shell={rpg_share:.0%} — {flag}",
        "run `python kit/vfx/director.py concept` to generate a divergent non-elemental brief avoiding overused templates"
        if fatigue
        else "keep exploring underexplored origins/rhythms/values",
        **res,
    )


MOTION_ARCHETYPES = [
    {
        "id": "tension_snap_rebound",
        "name": "Tension-Snap & Elastic Rebound",
        "summary": "Coiled kinetic load builds under elastic strain, snaps across a single razor beat, and rebounds with secondary whip follow-through.",
        "ease_signature": ["anticipate", "snap", "backOut", "settle"],
        "camera_arc": "slow dolly-in during strain -> punchy FOV pullback on snap -> steady hold on rebound",
        "recommended_v4_tech": ["parent", "#socket", "chain_whip_lash", "erodeEdge"],
        "storyboard": [
            {"act": "act1_tension", "cause": "anchor latches and pulls taut under rising elastic load", "motion_intent": "slow inward compression with micro-tremor anticipation", "focal_subject": "taut_anchor_core"},
            {"act": "act2_snap", "cause": "stored strain exceeds breaking threshold and releases violently", "motion_intent": "sub-150ms snap acceleration with whip-crack tip overshoot", "focal_subject": "snapping_filament_chain"},
            {"act": "act3_rebound", "cause": "elastic recoil oscillates back through equilibrium with secondary debris", "motion_intent": "damped backOut oscillation and trailing spark cascade", "focal_subject": "rebound_wave_ring"},
            {"act": "act4_settle", "cause": "residual kinetic energy dissipates as glowing burn-edge ash", "motion_intent": "clean settle deceleration into incandescent erodeEdge dissolve", "focal_subject": "cooling_ember_core"},
        ],
    },
    {
        "id": "predator_strike_recoil",
        "name": "Predator Strike & Recoil",
        "summary": "A living articulated silhouette stalks in a coiled S-curve, locks focus, lunges along a predator vector, and coils back cleanly.",
        "ease_signature": ["quadInOut", "anticipate", "expoOut", "cubicIn"],
        "camera_arc": "low stalking orbit -> tight tracking sweep on lunge -> elevated recoil reveal",
        "recommended_v4_tech": ["spline", "leviathan_continuous_body", "parent", "#socket", "rimLight"],
        "storyboard": [
            {"act": "act1_stalk", "cause": "ink-and-gold omen brushstroke traces the predator's awakening path", "motion_intent": "sinuous sweeping arc gathering ambient motes into the wake", "focal_subject": "calligraphy_omen_arc"},
            {"act": "act2_coil", "cause": "articulated serpent body emerges and coils taut around its target axis", "motion_intent": "continuous S-wave undulation tightening into pre-strike tension", "focal_subject": "leviathan_continuous_body"},
            {"act": "act3_strike", "cause": "coiled spine releases into a lunging strike with trailing whisker ribbons", "motion_intent": "explosive expoOut lunge with brief timewarp apex hang-time", "focal_subject": "leviathan_head"},
            {"act": "act4_recoil", "cause": "predator whips skyward and dissolves head-to-tail in molten gold", "motion_intent": "rapid upward whip resolving along an incandescent erodeEdge frontier", "focal_subject": "leviathan_tail_dissolve"},
        ],
    },
    {
        "id": "architectural_tectonic_assembly",
        "name": "Architectural Tectonic Assembly",
        "summary": "Massive sculptural monoliths rise, fracture, lock into geometric alignment with mechanical weight, and seal cleanly.",
        "ease_signature": ["cubicIn", "backOut", "settle", "expoIn"],
        "camera_arc": "low heroic tilt-up -> crisp lock-in freeze -> sweeping architectural reveal",
        "recommended_v4_tech": ["mirror_monolith_shatter", "swarm.shell", "iridescence", "pbr_maps"],
        "storyboard": [
            {"act": "act1_omen", "cause": "tectonic tremor cracks the dormant monolith along geometric faults", "motion_intent": "weighted low-frequency rise with crawling fracture anticipation", "focal_subject": "monolith_structure"},
            {"act": "act2_rupture", "cause": "internal pressure shears the structure into tumbling rigid shards", "motion_intent": "heavy gravity-governed fracture, bounce, and angular tumble", "focal_subject": "shattered_monolith_shards"},
            {"act": "act3_alignment", "cause": "suspended fragments lock into an orbiting geometric storm", "motion_intent": "timewarp weightless hover framed by orbiting 3D shell swarm", "focal_subject": "dimensional_rift_core"},
            {"act": "act4_seal", "cause": "violent magnetic rewind slams every fragment flush and seals the seam", "motion_intent": "accelerating reverse-rewind snap into clean burn-edge closure", "focal_subject": "sealed_monolith"},
        ],
    },
    {
        "id": "fluid_surge_gravity_cascade",
        "name": "Fluid Surge & Gravity Cascade",
        "summary": "Cohesive liquid or plasma swells upward against gravity, crests into secondary droplets/tendrils, and cascades back to equilibrium.",
        "ease_signature": ["quadOut", "backOut", "cubicInOut", "expoIn"],
        "camera_arc": "skimming surface glide -> upward surge track -> calm descent pull",
        "recommended_v4_tech": ["ferrofluid_spikes_surge", "jelly_bell_swim", "sprite.field", "decal.spin"],
        "storyboard": [
            {"act": "act1_surface", "cause": "subsurface field excites concentric capillary ripples across the pool", "motion_intent": "low-amplitude radial undulation building vertical pressure", "focal_subject": "liquid_surface_pool"},
            {"act": "act2_surge", "cause": "crest breaks surface tension and erupts upward into sculptural peaks", "motion_intent": "buoyant backOut crest eruption launching crown droplets", "focal_subject": "erupting_fluid_crown"},
            {"act": "act3_crest", "cause": "suspended droplets hover at zero-velocity apex while travelling waves ripple", "motion_intent": "weightless apex float with phase-lagged secondary filaments", "focal_subject": "apex_droplet_canopy"},
            {"act": "act4_cascade", "cause": "gravity reclaims the column and pulls every spire back into flat calm", "motion_intent": "accelerating expoIn collapse fading into a feathered surface ring", "focal_subject": "settling_ripple_ring"},
        ],
    },
    {
        "id": "calligraphic_brush_sweep",
        "name": "Calligraphic Brush-Stroke Sweep",
        "summary": "An ink-and-gold gesture paints itself cleanly through empty space with dry-brush acceleration, crisp stop, and ember bleed.",
        "ease_signature": ["expoOut", "snap", "cubicOut", "quadIn"],
        "camera_arc": "tight macro lead-in -> lateral pan tracking brush tip -> calm negative-space hold",
        "recommended_v4_tech": ["calligraphy_brush_sweep", "trail", "erodeEdge", "sprite.curl"],
        "storyboard": [
            {"act": "act1_press", "cause": "brush tip touches empty studio space and loads dark sumi ink", "motion_intent": "deliberate micro-pause press gathering crisp ink silhouette", "focal_subject": "brush_origin_drop"},
            {"act": "act2_sweep", "cause": "continuous wrist whip paints a sweeping 3D calligraphic ribbon", "motion_intent": "high-velocity expoOut arc tapering cleanly toward the flick", "focal_subject": "calligraphy_brush_sweep"},
            {"act": "act3_flourish", "cause": "momentum flings trailing gold-leaf splatters along the tangent wake", "motion_intent": "curl-advected splatter drift contrasting the poised main stroke", "focal_subject": "trailing_gold_splatter"},
            {"act": "act4_bleed", "cause": "wet ink evaporates from its feathered edge inward along a gold seam", "motion_intent": "unhurried erodeEdge burn-back leaving spotless obsidian space", "focal_subject": "evaporating_ink_stroke"},
        ],
    },
    {
        "id": "implosive_vacuum_shock_release",
        "name": "Implosive Vacuum & Shock Release",
        "summary": "Everything collapses inward into a pitch-black silence point, holds a beat of dead vacuum, then detonates in a crisp directional release.",
        "ease_signature": ["expoIn", "snap", "expoOut", "settle"],
        "camera_arc": "pulling inward toward horizon -> dead-still vacuum beat -> snappy shock pullback",
        "recommended_v4_tech": ["impact.chroma", "sprite.field", "erodeEdge", "rimLight"],
        "storyboard": [
            {"act": "act1_draw", "cause": "gravitational horizon strips surrounding light and drags motes inward", "motion_intent": "accelerating expoIn radial suction toward pitch-black center", "focal_subject": "singularity_horizon"},
            {"act": "act2_vacuum", "cause": "total compression freezes sound and motion for a stark contrast beat", "motion_intent": "dead-still hitstop hold with razor-thin lensing crescent", "focal_subject": "lensing_crescent_core"},
            {"act": "act3_release", "cause": "over-compressed core vents in a directional shock + chromatic dispersion", "motion_intent": "instantaneous snap expansion with subtle radial RGB chroma pulse", "focal_subject": "directional_shock_wave"},
            {"act": "act4_afterglow", "cause": "residual dust cools into faint drifting filaments in dark negative space", "motion_intent": "gentle settle deceleration dissolving cleanly to zero", "focal_subject": "cooling_dust_filaments"},
        ],
    },
]


def motion_plan(archetype=None, seed=None, list_all=False, quiet=False):
    """Creative Direction v6: generate or inspect a 4-act causal Choreographic Motion Plan."""
    if list_all:
        rows = [{"id": a["id"], "name": a["name"], "ease_signature": a["ease_signature"]} for a in MOTION_ARCHETYPES]
        if quiet:
            return {"archetypes": rows, "count": len(rows)}
        return out(
            "pass",
            f"director motion-plan: {len(rows)} choreographic motion archetypes available",
            "run `python kit/vfx/director.py motion-plan --archetype <id>` to inspect a 4-act causal storyboard",
            count=len(rows),
            archetypes=rows,
        )

    chosen = None
    if archetype:
        needle = str(archetype).strip().lower()
        for item in MOTION_ARCHETYPES:
            if item["id"] == needle or needle in item["id"] or needle in item["name"].lower():
                chosen = item
                break
        if chosen is None:
            valid = ", ".join(a["id"] for a in MOTION_ARCHETYPES)
            if quiet:
                return {"error": f"unknown archetype '{archetype}'", "valid": valid}
            return out(
                "fail",
                f"director motion-plan: unknown archetype '{archetype}' (valid: {valid})",
                "run `python kit/vfx/director.py motion-plan --list`",
            )
    else:
        rng = random.Random(seed) if seed is not None else random.Random(0)
        chosen = rng.choice(MOTION_ARCHETYPES)

    res = {
        "archetype": chosen["id"],
        "name": chosen["name"],
        "description": chosen["summary"],
        "ease_signature": list(chosen["ease_signature"]),
        "camera_arc": chosen["camera_arc"],
        "recommended_v4_tech": list(chosen["recommended_v4_tech"]),
        "storyboard": list(chosen["storyboard"]),
        "meta_snippet": {
            "motion_archetype": chosen["id"],
            "storyboard": list(chosen["storyboard"]),
        },
        "available_archetypes": [a["id"] for a in MOTION_ARCHETYPES],
    }
    if quiet:
        return res
    return out(
        "pass",
        f"director motion-plan: '{chosen['name']}' ({chosen['id']}) — 4 causal acts ready",
        "embed meta_snippet.storyboard into your complex preset JSON (validated by Rule #33 causal-story-coherence)",
        **res,
    )


def concept(seed=None, quiet=False):
    """Generate a divergent non-elemental creative brief across 6 orthogonal uniqueness axes."""
    orig = originality(quiet=True)
    rng = random.Random(seed) if seed is not None else random.Random()

    under_o = orig["underexplored_origins"] or list(SPATIAL_ORIGINS)
    under_r = orig["underexplored_rhythms"] or list(RHYTHM_MODES)
    under_v = orig["underexplored_values"] or list(VALUE_STRATEGIES)

    # Prefer concept seeds whose native axes align with underexplored portfolio gaps
    scored_seeds = []
    for item in ORIGINAL_CONCEPT_SEEDS:
        score = (
            int(item["preferred_origin"] in under_o)
            + int(item["preferred_rhythm"] in under_r)
            + int(item["preferred_value"] in under_v)
        )
        scored_seeds.append((score, item))
    best_score = max(s for s, _ in scored_seeds)
    pool = [item for s, item in scored_seeds if s >= max(1, best_score - 1)]
    chosen = rng.choice(pool)

    origin = chosen["preferred_origin"] if chosen["preferred_origin"] in under_o else rng.choice(under_o)
    rhythm = chosen["preferred_rhythm"] if chosen["preferred_rhythm"] in under_r else rng.choice(under_r)
    value_strat = chosen["preferred_value"] if chosen["preferred_value"] in under_v else rng.choice(under_v)

    banned = list(chosen["recommended_cliches"])
    top_sig = str(orig.get("most_common_template") or "")
    if "decal" in top_sig and "no_ground_decal" not in banned:
        banned.insert(0, "no_ground_decal")
    if "center_shell" in top_sig and "no_center_shell" not in banned and origin != "inward_implosion":
        banned.append("no_center_shell")
    if value_strat in ("matte_physical", "refractive_transparent") and "no_neon" not in banned:
        banned.append("no_neon")
    banned = [tok for tok in dict.fromkeys(banned) if tok in BANNED_CLICHE_TOKENS][:4]

    brief = {
        "metaphor": chosen["metaphor"],
        "spatial_origin": origin,
        "rhythm_mode": rhythm,
        "value_strategy": value_strat,
        "motion_physics": chosen["motion_physics"],
        "banned_cliches": banned,
    }
    res = {
        "seed": seed,
        "avoided_template": orig.get("most_common_template"),
        "brief": brief,
        "visual_read": chosen["pitch"],
        "meta_snippet": {
            "visual_read": chosen["pitch"],
            "uniqueness_brief": brief,
        },
    }
    if quiet:
        return res
    return out(
        "pass",
        f"director concept: '{brief['metaphor']}' ({origin} | {rhythm} | {value_strat} | banned={','.join(banned)})",
        "embed meta_snippet in your preset JSON; director lint & review --v4 will enforce banned_cliches strictly",
        **res,
    )


# ------------------------------------------------------------------ new: a brief that starts from the taste + the unexplored
def new(name, idea):
    if not re.fullmatch(r"[a-z][a-z0-9_]{2,40}", name or ""):
        return out("fail", "director new: needs a snake_case name", "lune run kit vfx director new <name> --idea \"...\"")
    os.makedirs(BRIEFS, exist_ok=True)
    path = os.path.join(BRIEFS, f"{name}.md")
    if os.path.isfile(path):
        return out("fail", f"director new: {path} exists", f"lune run kit vfx director check {name}")
    if not os.path.isfile(os.path.join(VAULT, "director.md")):
        learn()
    cov = coverage(quiet=True)
    taste = read(os.path.join(VAULT, "director.md"))
    loved = re.search(r"## What the owner LOVED.*?\n(.*?)\n## ", taste, re.S)
    hated = re.search(r"## What the owner REJECTED.*?\n(.*?)\n## ", taste, re.S)
    tier_summary = ", ".join(
        f"{k} ({v['duration'][0]}-{v['duration'][1]}s, {v['layers'][0]}-{v['layers'][1]} layers)"
        for k, v in SCALE_TIERS.items()
    )
    body = [f"# {name} - {idea or '<the concept in one line>'}", "",
            "## Concept", "<what it IS, the feeling, the story beat; why it is not something seen before>", "",
            "## References", "<the REAL frames it is built from (2026-11-10, R-vfx-5: every 8+ piece was built from real frames; the"
            " brief-only originals scored 4-6): real footage of the phenomenon, or an anime scene of its kind - each clip and what"
            " it shows. They become the preset's scene.set: lune run kit vfx breakdown <set> --clip <file>, refs lore, refs"
            " measure, then the owner approves the chart (ONE test frame)>", "",
            "## Shape language", "<the shapes that carry it (angular / organic / radial / layered ...) and why>", "",
            "## Palette", "- primary: [r, g, b]", "- secondary: [r, g, b]", "- accent: [r, g, b]", "",
            "## Beats", "| Beat | Time | What happens | Technique |", "|---|---|---|---|",
            "| anticipation | 0.0-0.4 s | | |", "| release | 0.4-0.5 s | | |", "| peak | 0.5-1.0 s | | |", "| dissipation | 1.0-2.0 s | | |", "",
            "## Techniques", "- <>", "", "## Impact style", f"<one of: {', '.join(IMPACT_STYLES)}>", "",
            "## Dissipation", "<how it BREAKS DOWN (baked dissolve flipbook, sweep tail, shrink, scatter) - never a plain fade>", "",
            "## It is NOT", "<the look it must not become (the last effect's look, a genre swap, a re-skin)>", "",
            "---", "## The director's notes (generated: read before designing, do not edit)",
            f"- Scale tiers: {tier_summary}",
            f"- Art styles: {', '.join(ART_STYLES)}",
            f"- Gameplay roles: {', '.join(GAMEPLAY_ROLES)}",
            f"- Techniques the effects have rarely / never used: {', '.join(cov['never_or_rarely_used_keys'][:10]) or '-'}",
            f"- Parts never used in an effect: {', '.join(cov['unused_parts'][:10]) or '-'}",
            "- The owner LOVED:", *(["  " + ln for ln in (loved.group(1).strip().splitlines()[:6] if loved else [])]),
            "- The owner REJECTED:", *(["  " + ln for ln in (hated.group(1).strip().splitlines()[:6] if hated else [])]), ""]
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(body))
    return out("pass", f"director new: brief {path.replace(os.sep, '/')} (fill every section, then check it; an original needs REAL frames too:"
               f" a refs set beside the brief, \"scene\": {{\"original\": \"{name}\", \"set\": \"<refs set>\"}})", f"lune run kit vfx director check {name}",
               brief=path.replace(os.sep, "/"))


def sections(md):
    got, cur = {}, None
    for line in md.splitlines():
        m = re.match(r"^## (.+?)\s*$", line)
        if m:
            cur = m.group(1).strip()
            got[cur] = []
            continue
        if line.startswith("---"):
            cur = None
        if cur:
            got[cur].append(line)
    return {k: "\n".join(v).strip() for k, v in got.items()}


def palette_of(text):
    return [tuple(int(x) for x in m) for m in re.findall(r"\[\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\]", text)]


def pal_distance(a, b):  # the closest colour pairing between two palettes, averaged (0 = identical, 441 = opposite)
    if not a or not b:
        return 441.0
    return sum(min(math.dist(x, y) for y in b) for x in a) / len(a)


# ------------------------------------------------------------------ check: a design, not a wish
def check(name):
    path = os.path.join(BRIEFS, f"{name}.md")
    md = read(path)
    if not md:
        return out("fail", f"director check: no brief {path}", f"lune run kit vfx director new {name} --idea \"...\"")
    s = sections(md)
    problems = []
    for sec in SECTIONS:
        v = s.get(sec, "")
        if not v or "<" in v and ">" in v and len(re.sub(r"<[^>]*>", "", v).strip()) < 10:
            problems.append(f"section '{sec}' is empty or still the placeholder")
    beats = [ln for ln in s.get("Beats", "").splitlines() if re.match(r"^\|[^|]+\|\s*[\d.]+\s*-?\s*[\d.]*\s*s\s*\|\s*[^|\s]", ln)]
    if len(beats) < 3:
        problems.append(f"Beats: {len(beats)} filled timed row(s), needs >= 3 (anticipation, release / peak, dissipation)")
    pal = palette_of(s.get("Palette", ""))
    if len(pal) < 2:
        problems.append("Palette: needs >= 2 [r, g, b] colours")
    nearest, near_name = 441.0, None
    for other in glob.glob(os.path.join(BRIEFS, "*.md")):
        on = os.path.basename(other)[:-3]
        if on == name:
            continue
        d = pal_distance(pal, palette_of(sections(read(other)).get("Palette", "")))
        if d < nearest:
            nearest, near_name = d, on
    if pal and nearest < 40:
        problems.append(f"Palette: {round(nearest)} from {near_name}'s - the same colours again (originality: its OWN palette)")
    techs = [ln for ln in s.get("Techniques", "").splitlines() if ln.strip().startswith("-") and len(ln.strip()) > 3]
    if len(techs) < 3:
        problems.append(f"Techniques: {len(techs)}, needs >= 3")
    cov = coverage(quiet=True, exclude=name)
    fresh = [k for k in cov["never_or_rarely_used_keys"] + cov["unused_parts"] if re.search(r"\b%s\b" % re.escape(k), s.get("Techniques", ""))]
    if not fresh:
        problems.append("Techniques: none of them is new to the effects (use at least one rarely / never used key or part: director coverage)")
    style = s.get("Impact style", "")
    if not any(re.search(r"\b%s\b" % st, style) for st in IMPACT_STYLES):
        problems.append(f"Impact style: name one of {', '.join(IMPACT_STYLES)} (and why)")
    if re.search(r"\bfade(s|d)? out\b|\bjust fades?\b", s.get("Dissipation", ""), re.I):
        problems.append("Dissipation: a plain fade - break it down (baked dissolve flipbook, a sweep tail, shrink, scatter)")
    if problems:
        return out("fail", f"director check {name}: {len(problems)} problem(s): " + "; ".join(problems), "fill the brief, then check it again", problems=problems)
    return out("pass", f"director check {name}: a design - {len(beats)} beats, {len(pal)} colours ({round(nearest)} from the nearest other brief), "
               f"{len(techs)} techniques ({', '.join(fresh)} new to the effects)", f"build it: the preset declares \"scene\": {{\"original\": \"{name}\"}}",
               fresh=fresh)


# ------------------------------------------------------------------ review: the recording against the brief and the lessons
GENERIC_PUFFS = ("gpu_smoke", "gpu_dust_puff", "gpu_dust_puff2", "gpu_smoke_cel")


def craft_checks(preset, metrics, specs=None):
    """the owner's round-1 verdicts (2026-10-24: nine originals 4-7, "the quality degraded") as WARNINGS on every critique
    sheet - not gates: calibration showed each would condemn a loved piece (moonflower's frames span 0.33, nuke_v2 is
    308 generic puff cards). Returns plain-language lines."""
    out = []
    for view, d in ((metrics or {}).get("views") or {}).items():
        sf = sorted(f["sf"] for f in d.get("frames", []) if f.get("sf") is not None)
        if sf and sf[len(sf) // 2] < 0.35:
            out.append(f"[{view}] the impact frames' subject spans {sf[len(sf) // 2]} of the frame (the loved starblade's: 0.53-0.69) - "
                       "a speck on paper: camera \"subject\" (_frames.py subject_frames), a closer frame camera, or frames: false on what "
                       "crowds it")
    layers = (preset or {}).get("layers", [])
    cards, names = 0, []
    for l in layers:
        lit = l.get("lit") if isinstance(l.get("lit"), dict) else {}
        if lit.get("top") in GENERIC_PUFFS or l.get("texture") in GENERIC_PUFFS:
            cards += (l.get("count") or 0) + (l.get("rate") or 0) * (l.get("for") or 0)
            names.append(l.get("name"))
    if cards > 12:
        out.append(f"{cards:.0f} generic lit puff cards ({', '.join(names[:4])}) - the owner's cotton balls: simulate the event as ONE lit "
                   "flipbook (kit/vfx/gpusim.py surge / stem / swirl)")
    for l in layers:
        tex = l.get("texture") or ((l.get("lit") or {}).get("top") if isinstance(l.get("lit"), dict) else None) or ""
        if l.get("kind") == "sprite" and l.get("count") == 1 and l.get("flipbook") and l.get("orientation") == "FacingCameraWorldUp" and "_gpu" in tex:
            size = max_value(l.get("size", 1)) or 1
            y = (l.get("point") or [0, 0, 0])[1]
            if y - size / 2 < 0.15:
                out.append(f"{l.get('name')}: a standing sim card whose bottom is at y {y - size / 2:.1f} - the ground plane slices it along a "
                           f"straight line (a hard flat base): point y = size / 2 + 0.2 ({size / 2 + 0.2:.1f})")
    plain = [l.get("name") for l in layers if l.get("kind") == "mesh" and l.get("material") in ("SmoothPlastic", "Plastic")
             and not l.get("texture") and not l.get("reflectance") and not l.get("toon")]
    if plain:
        out.append(f"untextured plastic meshes ({', '.join(plain[:4])}) read as clay - a texture, `reflectance` for metal / liquid, or toon")
    # a texture on a shape CLOSED round its u (a ring, a torus, a sphere): fx finish fades every image's borders unless the
    # spec says post.border 0 (or "wrap": true - a beam strip's sides joined) - else a transparent column runs down the mesh at
    # u = 0 (skyfall r2: a straight dark line from the hole across the whole cloud deck)
    spec_of = specs or texture_spec
    seams = []
    for l in layers:
        tex = l.get("texture")
        planar = (l.get("params") or {}).get("planar")  # a planar-projected disc (a magic circle): UV = the plane, no u to close
        shape = l.get("shape") or "ring"  # the player's default shape
        if l.get("kind") == "mesh" and shape in WRAPPED_SHAPES and not planar and isinstance(tex, str) and tex:
            sp = spec_of(tex)
            border = (sp or {}).get("post", {}).get("border", 0.03) if isinstance((sp or {}).get("post"), dict) else 0.03
            if sp is not None and not sp.get("wrap") and (border is None or border > 0):
                seams.append(f"{l.get('name')} ({tex})")
    # frames that re-frame the shot (any camera but "none" - the player's default is a close-up) do not line up with the attack
    # on screen (the owner, 2026-10-25: "an impact frame doesn't line up with the attack itself. So it's very weird")
    reframed = sorted({l.get("name", "?").split(".")[0] for l in layers if l.get("kind") == "impact" and l.get("style") in ("frame", "comic", "anime")
                       and l.get("camera", "closeup") != "none"})
    if reframed:
        out.append(f"re-framed impact frames ({', '.join(reframed[:4])}) - they cut away from the shot on screen; camera \"none\" draws "
                   "the live view so the frame lines up with the attack - or drop them: not every hit needs frames")
    if seams:
        out.append(f"seams: {', '.join(seams[:4])} - a shape closed round its u with a border-faded texture draws a transparent "
                   "line down the mesh: post.border 0 in assets/textures/<key>.json (the texture fades its own ends; \"wrap\" is a beam strip's)")
    return out


# the runtime shapes whose u runs all the way round (u = 0 and u = 1 meet; a bolt's u runs round its tube, Ball / Cylinder
# are three's sphere / cylinder UVs): an arc, a spiral, a tongue, spikes, a corona, cards do not close
WRAPPED_SHAPES = ("ring", "disc", "tube", "crown", "cone", "torus", "sphere", "dome", "rock", "flame", "bolt", "Ball", "Cylinder")


def texture_spec(key):
    try:
        return json.load(open(os.path.join("assets", "textures", f"{key}.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None


def review(name):
    metrics = os.path.join("build", "vfx", "booth", f"{name}_play.metrics.json")
    try:
        m = json.load(open(metrics, encoding="utf-8"))
    except (OSError, ValueError):
        return out("fail", f"director review: no recording {metrics}", f"lune run kit vfx play {name} --record")
    brief = sections(read(os.path.join(BRIEFS, f"{name}.md")))
    failed = []
    for view, d in (m.get("views") or {}).items():
        for c in d.get("checks", []):
            if not c.get("ok"):
                failed.append(f"- [{view}] **{c['name']}** = {json.dumps(c.get('value'))[:120]} -> {c.get('fix', '')[:200]}")
    # strike_snap diagnosed from the curve (2026-10-24: quenchstrike spent 6 blind rounds on it): what is brightest in
    # the 0.35 s after the hit, and how much the scene drifts in the 0.4 s before it
    for view, d in (m.get("views") or {}).items():
        for c in d.get("checks", []):
            if c.get("name") != "strike_snap" or c.get("ok"):
                continue
            # the gate measures CALM frames: impact-frame windows ([at, at + life + 0.05]) are left out (review 2026-10-24:
            # with them in, the frame's own white-out was the "peak" and the diagnosis went blind)
            flash = [(l.get("at") or 0, (l.get("at") or 0) + (l.get("life") or 0.1) + 0.05) for l in (expanded(name) or {}).get("layers", []) if l.get("kind") == "impact"]
            fr = [f for f in (d.get("frames") or []) if not any(a <= f["t"] <= b for a, b in flash)]
            for item in c.get("value") or []:
                try:
                    h = float(str(item).split(":")[0])
                except ValueError:
                    continue
                pre = [f["mean"] for f in fr if h - 0.4 <= f["t"] <= h - 0.02]
                post = [f for f in fr if h <= f["t"] <= h + 0.35]
                if not pre or not post:
                    continue
                lo, peak = min(pre), max(post, key=lambda f: f["mean"])
                first = max((f for f in post if f["t"] <= h + 0.06), key=lambda f: f["mean"], default=post[0])
                drift = max(pre) - lo
                rise = peak["mean"] - lo
                why = []
                if peak["t"] > h + 0.1 and peak["mean"] > first["mean"] * 1.05:
                    why.append(f"something brighter than the strike arrives at {peak['t']:.2f} s (mean {peak['mean']:.1f} vs {first['mean']:.1f} at the hit): move it past {h + 0.35:.2f} s or dim it")
                if rise > 0 and drift / rise > 0.1:
                    why.append(f"the scene drifts {drift:.1f} into the hit (rise {rise:.1f}, {drift / rise:.0%} > 10 %): flatten what ramps in the 0.4 s before it, or make the strike bigger")
                failed.append(f"- [{view}] strike_snap at {h:.2f} s, read off the curve: " + ("; ".join(why) or "a genuinely slow rise into the hit"))
    _, broken = lint_findings(name)  # the taste rules too: lessons already paid for
    failed += [f"- [taste rule {f['rule']}] {f['problem']} -> {f['lesson']}" for f in broken]
    lessons =[ln for ln in read(os.path.join(VAULT, "director.md")).split("## The newest lessons")[-1].splitlines() if ln.startswith("- ")]
    beats = [ln for ln in brief.get("Beats", "").splitlines() if ln.startswith("|") and "---" not in ln and "Beat" not in ln]
    sheets = sorted(glob.glob(os.path.join("build", "vfx", "booth", f"{name}_play_*.png")))
    crafts = craft_checks(expanded(name), m)
    lines = [f"# Director's review - {name}", "", f"Recording: {metrics.replace(os.sep, '/')}; sheets: " + ", ".join(p.replace(os.sep, '/') for p in sheets), "",
             "## The gate", *(failed or ["- every check passes (a green gate is not quality: judge the sheet)"]), "",
             "## Each beat against the lifecycle sheet (answer: does the sheet show it? what is weak?)", *[f"- {b}" for b in beats], "",
             "## The questions every review answers",
             "- The silhouette at the PEAK: one clear shape? (focal)", "- Anticipation: is there tension BEFORE the release, or does it just start?",
             "- The impact: does the frame show THIS attack's shape? does it hit in a frame?", "- Dissipation: does it break down, or fade?",
             "- Is it its OWN look (the brief's 'It is NOT')?", "- What ONE change would most raise it?", "",
             "## Lessons that apply (from the taste profile)", *lessons[-8:], "",
             "## Craft checks (the owner's round-1 verdicts as warnings, not gates)", *([f"- {c}" for c in crafts] or ["- none"]), ""]
    os.makedirs(os.path.join("build", "vfx", "director"), exist_ok=True)
    dest = os.path.join("build", "vfx", "director", f"{name}.review.md")
    open(dest, "w", encoding="utf-8", newline="\n").write("\n".join(lines))
    tech_status = "pass" if not failed else "fail"
    return out(
        "pass" if not failed else "warn",
        f"director review {name}: {len(failed)} gate failure(s); critique sheet {dest.replace(os.sep, '/')}",
        "answer it on the sheets, fix the ONE thing that most raises it, record the lesson (kit lesson vfx ...)",
        technical_status=tech_status,
        visual_verdict="requires_human_eye_test",
        review=dest.replace(os.sep, "/"),
    )


# ------------------------------------------------------------------ lint: the taste rules (lessons a number can check)
RULES = os.path.join(VAULT, "director_rules.json")

BUILTIN_RULES = [
    {
        "id": "animation-craft-alive",
        "type": "animation_craft_alive",
        "severity": "warning",
        "piece": "v3.3_animation_engine",
        "lesson": "Hero mesh/beam layers should use non-linear eased keyframes (or VfxTech eases), animated rotate/orbit/beam paths or seq vertex deformation, and staggered beat arrivals rather than linear rigid statues.",
    },
    {
        "id": "multi-act-hierarchy-craft",
        "type": "multi_act_hierarchy_craft",
        "severity": "warning",
        "piece": "v4.0_complex_engine",
        "lesson": "Complex-tier presets should structure 4 distinct acts in beats, use hierarchical coupling (parent/#layer sockets), spline/chain, physics seq, or swarm.shell depth, and stagger multi-act pacing across the timeline.",
    },
    {
        "id": "causal-story-coherence",
        "type": "causal_story_coherence",
        "severity": "warning",
        "piece": "v4.5_creative_direction_v6",
        "lesson": "Complex-tier presets should declare a 4-act meta.storyboard (each act naming cause, motion_intent, and focal_subject) and avoid unmotivated orphan stationary hero mesh props.",
    },
    {
        "id": "shader-flow-and-depth",
        "type": "shader_flow_and_depth",
        "severity": "warning",
        "piece": "v5.0_creative_direction_v7",
        "lesson": "v5.0 complex presets should pair animated shader surfaces (uvDistort, colorRamp, alphaCutout, refract, or litSmoke) with soft depth integration (depthFade, refract, litSmoke, or rimLight) rather than flat unshaded cards.",
    },
    {
        "id": "secondary-motion-and-smear",
        "type": "secondary_motion_and_smear",
        "severity": "warning",
        "piece": "v5.0_creative_direction_v7",
        "lesson": "v5.0 complex presets should layer living secondary follow-through (spring, breathe, emitAlong, shape='links', or seq) with kinetic smear/streak motion (orientVelocity, stretch, subdivided trails, boltJitter, or dry-brush smear maps).",
    },
]


def load_rules():
    try:
        loaded = list(json.load(open(RULES, encoding="utf-8"))["rules"])
    except (OSError, ValueError, KeyError):
        loaded = []
    seen = {r.get("id") for r in loaded if isinstance(r, dict)}
    for br in BUILTIN_RULES:
        if br["id"] not in seen:
            loaded.append(dict(br))
    return loaded


def expanded(name, game=None):
    """The preset as the engine sees it (parts copied in, beats resolved): kit vfx expand prints it. game: "none" = the
    project root's preset whatever game is active (calibrate's loved / rejected sets are the root's presets)"""
    import subprocess
    r = subprocess.run(["lune", "run", "kit", "vfx", "expand", name] + (["--game", game] if game else []), capture_output=True, text=True,
                       encoding="utf-8", shell=os.name == "nt")
    txt = r.stdout[r.stdout.find("{"):]
    try:
        return json.loads(txt[:txt.rfind("}") + 1])
    except ValueError:
        return None


def hero_distance(p):
    views = (p.get("booth") or {}).get("viewDefs") or {}
    # a view may be path-only (katana_moveset's cine): take the first view WITH a pos (review 2026-10-24: it crashed)
    order = [views.get("hero")] + list(views.values())
    v = next((x for x in order if isinstance(x, dict) and isinstance(x.get("pos"), list)), None)
    if not v:
        return 30.0
    return max(math.dist(v["pos"], v.get("look", [0, 0, 0])), 1.0)


def is_keys(v):
    return isinstance(v, list) and v and isinstance(v[0], list) and len(v[0]) in (2, 3) and isinstance(v[0][0], (int, float))


def last_value(v):
    if is_keys(v):
        return last_value(v[-1][1])
    if isinstance(v, dict) and "to" in v:
        return v["to"]
    return v


def max_value(v):
    if is_keys(v):
        return max(max_value(kp[1]) for kp in v)
    if isinstance(v, list) and v and all(isinstance(x, (int, float)) for x in v):
        return max(v)
    return v if isinstance(v, (int, float)) else 0


def colour_of(c, pal):
    if isinstance(c, str):
        return pal.get(c)
    if isinstance(c, list) and len(c) == 3 and all(isinstance(x, (int, float)) for x in c):
        return c
    if is_keys(c):
        return colour_of(c[0][1], pal)
    return None


def lint_swarm_trails(p, rule):
    # hair = trails on particles that MEANDER (a swirl, or a strong curl); ballistic sparks with trails are streaks
    def meanders(l):
        return bool((l.get("attract") or {}).get("swirl")) or (l.get("curl") or {}).get("strength", 0) >= 15
    n = sum(l.get("count", 40) for l in p["layers"] if l.get("kind") == "swarm" and l.get("trail") and meanders(l))
    return [f"{n} meandering swarm particles carry trails (> {rule['max']})"] if n > rule["max"] else []


def lint_swarm_dot_size(p, rule):
    d, found = hero_distance(p), []
    for l in p["layers"]:
        # (calibrated: a swarm WITH trails reads as streaks at any size - nuke_v4's debris, loved at 8.7)
        if l.get("kind") == "swarm" and l.get("count", 40) >= 60 and not l.get("trail"):
            size = max_value(l.get("size", 0.3))
            if size / d < rule["min_ratio"]:
                found.append(f"{l['name']}: dots of {size} studs {round(d)} studs from the hero camera ({size / d:.4f} < {rule['min_ratio']})")
    return found


def lint_mesh_footprint(p, rule):
    d, found = hero_distance(p), []
    for l in p["layers"]:
        params = l.get("params")
        # a PLATE is a wide band (width >= 0.2 of the radius, or several strands); a thin ring rolling out is a travelling
        # wave (resonance's sound rings), not a plate
        # GROUND rings only: a flat (not vertical) arc of >= 270 degrees - a partial arc in the air (seam's 40-degree
        # thread on a 30-stud radius) shows a chord, not its radius (2026-10-24 false positive)
        if l.get("kind") == "mesh" and isinstance(params, dict) and isinstance(params.get("radius"), (int, float))                 and (l.get("shape") or "ring") in ("arc", "ring", "disc") and (params.get("arc") or 360) >= 270 and not params.get("vertical"):
            wide = (params.get("width") or 0) / max(params["radius"], 1e-3) >= rule.get("min_band", 0.2) or (params.get("strands") or 1) > 1
            sc = last_value(l.get("scale", 1))
            sx = max(sc[0], sc[2]) if isinstance(sc, list) and len(sc) == 3 else (sc if isinstance(sc, (int, float)) else 1)
            r = params["radius"] * sx
            # a wide band past ~0.6 of the camera distance is a plate; even a THIN ring past ~0.9 sweeps by the camera as a
            # fat band (resonance round 3)
            if r / d > (rule["max_ratio"] if wide else rule.get("max_ratio_thin", 0.9)):
                found.append(f"{l['name']}: reaches {round(r, 1)} studs, {r / d:.2f} of the hero camera's {round(d)} studs")
    return found


def lint_grey_smoke(p, rule):
    sky = (p.get("booth") or {}).get("sky", "night")
    if sky not in rule["skies"]:
        return []
    found, pal = [], p.get("palette") or {}
    for l in p["layers"]:
        if l.get("kind") == "sprite" and "smoke" in str(l.get("texture", "")) and (l.get("lightEmission") or 0) < 0.2:
            c = colour_of(l.get("color"), pal)
            if c:
                lum = 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2]
                sat = (max(c) - min(c)) / max(max(c), 1)
                if 110 <= lum <= rule.get("max_lum", 205) and sat < 0.16:
                    found.append(f"{l['name']}: grey smoke {c} (lum {round(lum)}, sat {sat:.2f}) under a {sky} sky")
    return found


def mesh_material(l):
    # the material a mesh layer renders with (VfxStage.luau: a toon mesh is SmoothPlastic whatever it says, else Neon)
    return "SmoothPlastic" if l.get("toon") else (l.get("material") or "Neon")  # (VfxStage: toon wins over material)


def lint_neon_untextured_mesh(p, rule):
    # calibrated 2026-10-24 on the golden set: starblade (9.5) and saiyan_ssj_3d (9.0) carry a few untextured Neon RINGS
    # (<= 10 % of their meshes); the rejected rasengan / all-mesh saiyans are 24-68 % untextured Neon with VOLUMES
    # (sphere, spikes, cone, spiral) - the plastic look is a share of the effect, or a volume, not one accent ring
    meshes = [l for l in p["layers"] if l.get("kind") == "mesh"]
    # (a mesh with no material IS Neon - the engine's default, VfxStage: 2026-11-10 an implicit Neon slipped by)
    bare = [l for l in meshes if mesh_material(l) == "Neon" and not l.get("texture")]
    vols = [l for l in bare if l.get("shape") in rule.get("volumes", ["sphere", "spikes", "cone", "spiral", "flame", "tongue", "tube", "crown", "dome"])]
    share = len(bare) / max(len(meshes), 1)
    found = []
    if share >= rule.get("max_share", 0.2):
        found.append(f"{len(bare)} of {len(meshes)} meshes ({share:.0%}) are untextured Neon")
    found += [f"{l['name']}: an untextured Neon {l.get('shape')} (a volume)" for l in vols]
    return found


def lint_glow_decal_light_ground(p, rule):
    ground = (p.get("booth") or {}).get("ground", "")
    if ground not in rule["grounds"]:
        return []
    found, pal = [], p.get("palette") or {}
    for l in p["layers"]:
        if l.get("kind") == "decal" and (l.get("glow") or 0):
            size = last_value(l.get("size", [0, 0, 0])) if is_keys(l.get("size")) else l.get("size", [0, 0, 0])
            span = max(size[0], size[2]) if isinstance(size, list) and len(size) == 3 else 0
            sizes = [(max(kp[1][0], kp[1][2]) if isinstance(kp[1], list) else kp[1]) for kp in l["size"]] if is_keys(l.get("size")) else [span]
            c = colour_of(l.get("color"), pal) or [255, 255, 255]
            sat = (max(c) - min(c)) / max(max(c), 1)
            if max(sizes) >= rule["min_size"] and sat > 0.35:
                found.append(f"{l['name']}: a glowing {c} decal {round(max(sizes), 1)} studs wide on {ground}")
    return found


def lint_few_big_puffs(p, rule):
    found = []
    for l in p["layers"]:
        # CEL smoke only: a lit, simulated smoke sprite IS a whole volume and may be huge (nuke_v4, 8.7, is ONE 140-stud
        # sprite) - the rule fired on quenchstrike's lit steam and would have condemned a loved piece (2026-10-24)
        tex = str(l.get("texture", ""))
        if l.get("kind") == "sprite" and "cel" in tex and any(w in tex for w in ("smoke", "puff", "dust")) and l.get("count") and not l.get("rate"):
            if l["count"] <= rule["max_count"] and max_value(l.get("size", 1)) >= rule["min_size"]:
                found.append(f"{l['name']}: {l['count']} puffs up to {max_value(l['size'])} studs")
    return found


def lint_lit_puff_swarm(p, rule):
    # the owner 2026-10-24 on quenchstrike: "The Effects like Smoke looks horrible" (27 lit gpu_smoke puffs); on nuke_v3 "the
    # smoke looks bad around" and on nuke_v2 (8) "the smoke around it" (4-6 lit gpu_dust_puff emitters round the mushroom)
    # vs nuke_v4 (8.7): the same mushroom with ONE simulated surge card. A `lit` sheet is lit per CARD (top / left / right /
    # back variants): one card is the whole event's volume, many cards are each lit on their own - lumps (cotton balls,
    # rocks). Unlit sim puffs blend into one mass (starblade's smoke_puff_sim walls, 9.5) and are not asked
    found = []
    for l in p["layers"]:
        if l.get("kind") != "sprite" or not l.get("lit"):
            continue
        rate, count = l.get("rate") or 0, l.get("count") or 0
        if rate > 0 or count > rule.get("max_cards", 2):
            sheet = l["lit"].get("top") if isinstance(l["lit"], dict) else l["lit"]
            found.append(f"{l['name']}: " + (f"{rate}/s" if rate > 0 else f"{count}") + f" lit puff cards of {sheet} (each lit on its own: lumps)")
    return found


def lint_untextured_solid_mesh(p, rule):
    # the owner 2026-10-24 on quicksilver: "Meshs ... very low quality" - its 8 meshes (beads, a crown wall, crown fingers,
    # a jet, ripples) were all untextured SmoothPlastic. untextured-neon-mesh asks Neon (the player's default material);
    # this asks every material that shades as a SOLID. Not asked: Glass (refraction) and ForceField (a fresnel rim) - the
    # engine's own effects; a mirror (reflectance >= 0.3 shows the world); a near-black VOID (gravity_lance's core) - no
    # surface to texture. Calibrated: starblade (9.5), saiyan_ssj_3d (9.0) and nuke_v4 (8.7) carry no untextured solid
    pal = p.get("palette") or {}
    meshes = [l for l in p["layers"] if l.get("kind") == "mesh"]

    def void(l):
        c = colour_of(l.get("color"), pal)
        return c is not None and 0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2] < rule.get("void_lum", 40)

    bare = [l for l in meshes if not l.get("texture") and not l.get("surface")
            and mesh_material(l) not in ("Neon", "Glass", "ForceField")
            and (l.get("reflectance") or 0) < 0.3 and not void(l)]
    vols = [l for l in bare if l.get("shape") in rule.get("volumes", ["sphere", "spikes", "cone", "spiral", "flame", "tongue", "tube", "crown", "dome"])]
    share = len(bare) / max(len(meshes), 1)
    found = []
    if bare and share >= rule.get("max_share", 0.2):
        mats = ", ".join(sorted({mesh_material(l) for l in bare}))
        found.append(f"{len(bare)} of {len(meshes)} meshes ({share:.0%}) are untextured solids ({mats})")
    found += [f"{l['name']}: an untextured {mesh_material(l)} {l.get('shape')} (a volume)" for l in vols]
    return found


def lint_coloured_light_light_ground(p, rule):
    ground = (p.get("booth") or {}).get("ground", "")
    if ground not in rule["grounds"]:
        return []
    found, pal, pts = [], p.get("palette") or {}, p.get("points") or {}
    for l in p["layers"]:
        if l.get("kind") != "light":
            continue
        pt = l.get("point", [0, 0, 0])
        pt = pts.get(pt) if isinstance(pt, str) else pt
        c = colour_of(l.get("color"), pal) or [255, 255, 255]
        sat = (max(c) - min(c)) / max(max(c), 1)
        if isinstance(pt, list) and pt[1] <= rule["max_height"] and max_value(l.get("brightness", 1)) >= rule["min_brightness"] and sat > 0.4:
            found.append(f"{l['name']}: a {c} light of {max_value(l.get('brightness', 1))} at {pt[1]} studs over {ground}")
    return found


def lint_echo_stack(p, rule):
    # the EXPANDED preset has no `echo` key any more: its copies are sibling layers "<name>_echo<k>" (review 2026-10-24:
    # the first version read the authored key and could never fire)
    copies = {}
    for l in p["layers"]:
        m = re.match(r"^(.*)_echo\d+$", str(l.get("name", "")))
        if m and l.get("kind") == "mesh" and l.get("shape") == "arc" and l.get("material") == "Neon":
            copies[m.group(1)] = copies.get(m.group(1), 0) + 1
    return [f"{n}: a Neon ring with {c} echoes" for n, c in copies.items() if c > rule["max_copies"]]


def lint_neon_band_light_ground(p, rule):
    ground = (p.get("booth") or {}).get("ground", "")
    if ground not in rule["grounds"]:
        return []
    found, pal = [], p.get("palette") or {}
    for l in p["layers"]:
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        if l.get("kind") == "mesh" and l.get("shape") == "arc" and l.get("material") == "Neon" and params.get("radius"):
            band = (params.get("width") or 0) / params["radius"]
            c = colour_of(l.get("color"), pal) or [255, 255, 255]
            sat = (max(c) - min(c)) / max(max(c), 1)
            if (band >= rule["min_band"] or (params.get("strands") or 1) > 1) and sat > 0.4:
                found.append(f"{l['name']}: a {c} Neon band ({band:.2f} of its radius) on {ground}")
    return found


def lint_strong_rim_small(p, rule):
    # rules read the EXPANDED preset: a `rim` is already its own ForceField shell layer ("<name>_rim") by then
    found = []
    for l in p["layers"]:
        if l.get("kind") == "mesh" and l.get("material") == "ForceField":
            tr = l.get("transparency", 0.35)
            tr = min(kp[1] for kp in tr) if is_keys(tr) else tr
            sc = max_value(l["scale"].get("to", 1)) if isinstance(l.get("scale"), dict) else max_value(l.get("scale", 1))
            pr = l.get("params") or {}
            dim = pr.get("radius") or pr.get("radiusBottom") or pr.get("outer") or pr.get("height") or 1  # the shape's own size (unit = 1)
            sc = sc * dim if sc else sc  # studs, not the multiplier (review 2026-10-24)
            if isinstance(tr, (int, float)) and tr < rule["min_transparency"] and sc and sc < rule["max_size"]:
                found.append(f"{l['name']}: a rim shell at {tr} on a {round(sc, 2)}-stud mesh")
    return found


def value_at(v, u):
    if is_keys(v):
        for a, b in zip(v, v[1:]):
            if u <= b[0]:
                k = (u - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0
                av, bv = a[1], b[1]
                if isinstance(av, list) != isinstance(bv, list):  # a number beside a vector key: the number on every axis
                    av, bv = (av if isinstance(av, list) else [av] * 3), (bv if isinstance(bv, list) else [bv] * 3)
                if isinstance(av, list):
                    return [x + (y - x) * k for x, y in zip(av, bv)]
                return av + (bv - av) * k
        return v[-1][1]
    if isinstance(v, dict) and "to" in v:  # an eased curve: its end (good enough for "is it grown")
        return v["to"]
    return v


def lint_frames_drawable(p, rule):
    hits = [h.get("at") for h in (p.get("hitstop") or []) if isinstance(h, dict)]
    frames = [l for l in p["layers"] if l.get("kind") == "impact" and l.get("style") in ("frame", "comic", "anime")]
    found = []
    for h in hits:
        here = [l for l in frames if abs((l.get("at") or 0) - h) <= 0.12]
        if not here:
            continue
        # frames that PAINT their own elements (a Kanada flare, a star, wedges, bolts, a slash stroke) need no scene shapes
        # (noctiluca's Kanada frames, 2026-10-24); draw.crack does not count - it drew nothing on its own (hoarfrost)
        if any(any((l.get("draw") or {}).get(k) for k in ("flare", "star", "wedge", "bolts", "slash")) for l in here):
            continue
        ok = []
        # draw.semantic (on unless false) takes EVERY mesh layer out of the frames' energy pass - only an aimed tube /
        # cone comes back, as a wedge (player.js frame pass: `l.native` is any mesh's bounding box). A flame shell, ring
        # or torus is erased from semantic frames (firewhirl r1-r2: the column vanished, the embers drew a starburst)
        semantic = any((l.get("draw") or {}).get("semantic") not in (False, 0) for l in here)
        wedges = any((l.get("draw") or {}).get("wedge", 1) for l in here)  # the player's frameDraw: wedge defaults to 1

        def erased(m):  # a mesh the semantic frame pass drops from the energy pass and draws no other way
            if m.get("shape") in ("tube", "cone") and m.get("aim") is not None and wedges:
                return False  # an aimed tube / cone comes back as a wedge from its axis (frameData)
            if m.get("shape") == "Block" and (m.get("material") or "Neon") not in ("Neon", "ForceField"):
                return False  # a lit Block is a Lambert box: the ink pass (sil), never the energy pass
            return True
        for l in p["layers"]:
            if l.get("frames") is False:
                continue  # kept out of the impact frames: draws nothing in them (review 2026-10-25)
            at, k = l.get("at") or 0, l.get("kind")
            life = l.get("life") or max_value(l.get("lifetime", 1)) or 1
            if not (at - 0.01 <= h + 0.06 and h <= at + life + (l.get("for") or 0)):
                continue  # not alive across the frames' first moments
            if k in ("debris", "swarm"):
                ok.append(l["name"])
            elif k == "mesh" and semantic and erased(l):
                continue
            elif k == "mesh":
                sc = value_at(l.get("scale", 1), max(0.0, min(1.0, (h + 0.06 - at) / max(life, 1e-3))))
                grown = (min(sc) if isinstance(sc, list) else sc) > 0.2
                lit = l.get("material") in (None, "SmoothPlastic", "Plastic", "Slate", "Rock", "Metal", "Neon")
                if grown and lit:
                    ok.append(l["name"])
            elif k == "sprite" and (l.get("lightEmission") if l.get("lightEmission") is not None else 1) >= 0.5 and max_value(l.get("size", 1)) >= 2:
                ok.append(l["name"])  # (specks do not hold a frame: hoarfrost's empty frames showed only its 0.35-stud diamond dust)
            elif k == "beam" and max_value(l.get("width", 1)) >= 0.5:
                ok.append(l["name"])
        if not ok:
            found.append(f"frames at {h:.2f} s: nothing the frame pass can draw is alive and grown there (no debris / swarm / lit grown mesh / bright layer)")
    return found


def lint_cut_frames_arc(p, rule):
    found = []
    for h in [x.get("at") for x in (p.get("hitstop") or []) if isinstance(x, dict)]:
        cut = [l for l in p["layers"] if l.get("kind") == "impact" and abs((l.get("at") or 0) - h) <= 0.12
               and ((l.get("draw") or {}).get("slash") or (l.get("draw") or {}).get("split") or l.get("lines") == "cut")]
        if not cut:
            continue
        ok = False
        for l in p["layers"]:
            if l.get("kind") != "mesh" or l.get("shape") != "arc":
                continue
            at, life = l.get("at") or 0, l.get("life") or 1
            if not (at <= h + 0.02 and h <= at + life):
                continue
            sw = l.get("sweep") or {}
            u = max(0.0, min(1.0, (h - at) / max(life, 1e-3)))  # AT the hit: the frames render there, not after
            head = value_at(sw["head"], u) if is_keys(sw.get("head")) else (sw.get("head") if sw.get("head") is not None else 1)
            tail = value_at(sw["tail"], u) if is_keys(sw.get("tail")) else (sw.get("tail") or 0)
            if head - tail >= rule["min_head"]:  # the DRAWN window (review 2026-10-24: an arc already erased counted)
                ok = True
        if not ok:
            found.append(f"slash frames at {h:.2f} s: no arc is alive and drawn there (a sweep from zero has no centreline)")
    return found


LINTS = {"cut_frames_arc": lint_cut_frames_arc, "frames_drawable": lint_frames_drawable, "strong_rim_small": lint_strong_rim_small, "echo_stack": lint_echo_stack, "neon_band_light_ground": lint_neon_band_light_ground, "coloured_light_light_ground": lint_coloured_light_light_ground, "glow_decal_light_ground": lint_glow_decal_light_ground, "few_big_puffs": lint_few_big_puffs, "swarm_trails": lint_swarm_trails, "swarm_dot_size": lint_swarm_dot_size, "mesh_footprint": lint_mesh_footprint,
         "grey_smoke": lint_grey_smoke, "neon_untextured_mesh": lint_neon_untextured_mesh,
         "lit_puff_swarm": lint_lit_puff_swarm, "untextured_solid_mesh": lint_untextured_solid_mesh}


def lint_thin_stack(p, rule):
    # the owner 2026-11-11 on flame_arc (REDO: "Does not look high quality ... genuine dookie") and 2026-11-10 on
    # flame_arc_keybeat (REDO): a whole technique built from a few kinds of layer, mostly flat sprites. Measured on
    # every loved piece (2026-11-11): 7-13 kinds, at most 67 % sprites (sumi_seal); starblade r6 (9.5) is 148 layers of 13
    # kinds - mesh shells, beams, lights, screen + fov + shake, decals, debris, a trail, a glow, sound. Asked only of a piece
    # built through the route (it declares a scene: set or original) - a muzzle flash is not a technique
    if not isinstance(p.get("scene"), dict):
        return []
    kinds = Counter(l.get("kind", "?") for l in p["layers"] if isinstance(l, dict))
    n = sum(kinds.values())
    if not n:
        return []
    share = kinds.get("sprite", 0) / n
    max_sprite_share = rule.get("max_sprite_share", 0.75)
    cat = str(p.get("vfx_category") or "").strip().lower()
    if cat in NON_EXPLOSION_CATEGORIES:
        # Clean, focused 2-5 kind non-explosion Mesh/Cloth/Water/Dissolve VFX should not be forced to pad with
        # debris/beam/crater boilerplate; still reject sprite-soup (> max_sprite_share) or single-kind flat stacks.
        if len(kinds) >= 2 and share <= max_sprite_share:
            return []
        return [f"a thin stack ({cat}): {n} layers of {len(kinds)} kind(s) ({', '.join(f'{k} {c}' for k, c in kinds.most_common())}), "
                f"{share:.0%} flat sprites - focused non-explosion VFX still need >= 2 kinds and <= {max_sprite_share:.0%} sprites"]
    thin = len(kinds) <= rule.get("max_kinds", 5)
    flat = share >= max_sprite_share
    if not (thin or flat):
        return []
    return [f"a thin stack: {n} layers of {len(kinds)} kinds ({', '.join(f'{k} {c}' for k, c in kinds.most_common())}), "
            f"{share:.0%} flat sprites - his loved pieces use 7-13 kinds and at most 67 % sprites"]


LINTS["thin_stack"] = lint_thin_stack


def lint_no_unwanted_explosion(p, rule=None):
    """Break the explosion habit: ban craters, shockwave domes, scorch/fissure/magic_circle textures, and (for pure
    slash/spatial/dissolve/liquid/strand categories) debris on non-explosion VFX categories."""
    cat = str(p.get("vfx_category") or "").strip().lower()
    if cat not in NON_EXPLOSION_CATEGORIES:
        return []
    found = []
    for l in p.get("layers") or []:
        if not isinstance(l, dict):
            continue
        lname = str(l.get("name") or "?")
        kind = str(l.get("kind") or "")
        if kind == "crater":
            found.append(f"{lname}: kind='crater' is disallowed on non-explosion vfx_category '{cat}'")
        if cat in NO_DEBRIS_CATEGORIES and kind == "debris":
            found.append(f"{lname}: kind='debris' is disallowed on non-explosion vfx_category '{cat}'")
        shell = str(l.get("shell") or "").strip().lower()
        shape = str(l.get("shape") or "").strip().lower()
        if shell == "shockwave_dome" or (shape == "dome" and "shockwave" in lname.lower()):
            found.append(f"{lname}: shockwave dome is disallowed on non-explosion vfx_category '{cat}'")
        texs = []
        if isinstance(l.get("texture"), str) and l["texture"]:
            texs.append(l["texture"])
        if isinstance(l.get("lit"), dict):
            texs.extend(str(v) for v in l["lit"].values() if isinstance(v, str) and v)
        if isinstance(l.get("views"), dict):
            texs.extend(str(v) for v in l["views"].values() if isinstance(v, str) and v)
        if isinstance(l.get("boil"), dict) and isinstance(l["boil"].get("texture"), str):
            texs.append(l["boil"]["texture"])
        for tex in texs:
            tl = tex.strip().lower()
            if tl.startswith("ground_fissure") or tl == "real_scorch_decal" or tl.startswith("magic_circle"):
                found.append(f"{lname}: texture '{tex}' is disallowed on non-explosion vfx_category '{cat}'")
                break
    return found


LINTS["no_unwanted_explosion"] = lint_no_unwanted_explosion


def _min_transparency(v):
    """Return the lowest numeric transparency value reached across a constant, curve, or {from, to} dict."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    if is_keys(v):
        vals = [float(kp[1]) for kp in v if isinstance(kp[1], (int, float)) and not isinstance(kp[1], bool)]
        return min(vals) if vals else 0.0
    if isinstance(v, dict):
        vals = [float(v[k]) for k in ("from", "to") if isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool)]
        return min(vals) if vals else 0.0
    return 0.0


def _max_scale_dim(v):
    """Return the largest scalar scale dimension reached across a number, vector, curve, or {from, to} dict."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return abs(float(v))
    if isinstance(v, list):
        if is_keys(v):
            return max((_max_scale_dim(kp[1]) for kp in v), default=1.0)
        vals = [abs(float(x)) for x in v if isinstance(x, (int, float)) and not isinstance(x, bool)]
        return max(vals) if vals else 1.0
    if isinstance(v, dict):
        vals = [_max_scale_dim(v[k]) for k in ("from", "to") if k in v]
        return max(vals) if vals else 1.0
    return 1.0


def _png_border_alpha(tex_key, grid=4):
    """Return mean outer-border alpha of cell 0 in build/textures/<tex_key>.png, or None if unavailable."""
    png_path = os.path.join("build", "textures", f"{tex_key}.png")
    if not os.path.isfile(png_path):
        return None
    try:
        from PIL import Image
        import numpy as np
        with Image.open(png_path) as im:
            rgba = np.asarray(im.convert("RGBA"), dtype=np.float64)
        h, w = rgba.shape[:2]
        g = max(1, int(grid or 1))
        ch, cw = max(1, h // g), max(1, w // g)
        cell0 = rgba[:ch, :cw, 3] / 255.0
        border = np.concatenate([cell0[0, :], cell0[-1, :], cell0[:, 0], cell0[:, -1]])
        return float(border.mean())
    except Exception:  # noqa: BLE001
        return None


def _seq_doc(seq_name):
    if not isinstance(seq_name, str) or not seq_name:
        return None
    p = os.path.join(EFFECTS, "seq", f"{seq_name}.json")
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def lint_plain_square_dissolve_card(p, rule=None):
    """Reject mesh cards/disc using a recipe='dissolve' texture baked from='plain' with no organic silhouette mask."""
    found = []
    for l in p.get("layers") or []:
        if not isinstance(l, dict) or l.get("kind") != "mesh":
            continue
        shape = str(l.get("shape") or "").strip().lower()
        if shape not in ("cards", "disc"):
            continue
        tex = l.get("texture")
        if not isinstance(tex, str) or not tex:
            continue
        sp = texture_spec(tex)
        if not isinstance(sp, dict) or sp.get("recipe") != "dissolve":
            continue
        diss = sp.get("dissolve") if isinstance(sp.get("dissolve"), dict) else {}
        src_from = str(sp.get("from") or "").strip().lower()
        mask = str(diss.get("mask") or "").strip().lower()
        has_mask = bool(mask) and mask != "none"
        if src_from == "plain" and not has_mask:
            found.append(
                f"{l.get('name', '?')}: mesh '{shape}' uses dissolve texture '{tex}' baked from 'plain' "
                "with no organic mask (draws a hard rectangular card box)"
            )
            continue
        if not has_mask:
            b_alpha = _png_border_alpha(tex, grid=sp.get("grid") or 4)
            if b_alpha is not None and b_alpha > 0.15:
                found.append(
                    f"{l.get('name', '?')}: mesh '{shape}' uses dissolve texture '{tex}' with opaque outer border "
                    f"(alpha={b_alpha:.2f} > 0.15) and no organic silhouette mask"
                )
    return found


def lint_opaque_haze_blob(p, rule=None):
    """Reject haze host layers with low transparency (< 0.82, or < 0.85 on large sphere/Ball/dome).

    Handles both authored presets (layer carries `haze`) and expanded presets (VfxTech strips `haze`
    from `<host>` and emits a sibling `<host>_haze` Glass refraction shell).
    """
    found = []
    min_default = float((rule or {}).get("min_transparency", 0.82))
    min_dome = float((rule or {}).get("min_dome_transparency", 0.85))
    min_dome_scale = float((rule or {}).get("min_dome_scale", 3.0))
    layers = [l for l in (p.get("layers") or []) if isinstance(l, dict)]
    by_name = {str(l.get("name") or ""): l for l in layers if l.get("name")}
    haze_hosts = []
    seen = set()
    for l in layers:
        lname = str(l.get("name") or "")
        if l.get("haze") and lname not in seen:
            seen.add(lname)
            haze_hosts.append(l)
        m = re.match(r"^(.*)_haze$", lname)
        if m:
            host = by_name.get(m.group(1))
            if host is not None and m.group(1) not in seen:
                seen.add(m.group(1))
                haze_hosts.append(host)
    for l in haze_hosts:
        lname = str(l.get("name") or "?")
        shape = str(l.get("shape") or "").strip().lower()
        min_tr = _min_transparency(l.get("transparency", 0.0))
        max_sc = _max_scale_dim(l.get("scale", 1.0))
        if shape in ("sphere", "ball", "dome") and max_sc >= min_dome_scale:
            if min_tr < min_dome:
                found.append(
                    f"{lname}: large haze '{l.get('shape')}' (scale {max_sc:.1f}) has min transparency {min_tr:.2f} "
                    f"< {min_dome:.2f} (reads as an opaque tinted egg instead of refractive shimmer)"
                )
        elif min_tr < min_default:
            found.append(
                f"{lname}: haze layer has min transparency {min_tr:.2f} < {min_default:.2f} "
                "(keep haze host shells near-invisible >= 0.85-0.94)"
            )
    return found


def _png_corner_alpha(tex_key, grid=1):
    """Return mean alpha of the 4 outer corners (r > 0.92 from cell center) of cell 0, or None if unavailable."""
    png_path = os.path.join("build", "textures", f"{tex_key}.png")
    if not os.path.isfile(png_path):
        return None
    try:
        from PIL import Image
        import numpy as np
        with Image.open(png_path) as im:
            rgba = np.asarray(im.convert("RGBA"), dtype=np.float64)
        h, w = rgba.shape[:2]
        g = max(1, int(grid or 1))
        ch, cw = max(1, h // g), max(1, w // g)
        cell0 = rgba[:ch, :cw, 3] / 255.0
        yy, xx = np.mgrid[0:ch, 0:cw].astype(np.float64)
        nx = (xx - (cw - 1) * 0.5) / max(cw * 0.5, 1.0)
        ny = (yy - (ch - 1) * 0.5) / max(ch * 0.5, 1.0)
        corners = (nx * nx + ny * ny) >= (0.92 * 0.92)
        return float(cell0[corners].mean()) if corners.any() else None
    except Exception:  # noqa: BLE001
        return None


def lint_square_water_tile(p, rule=None):
    """Reject square-grid water.py seq rendered opaque without --shape disc or radial-feathered alpha texture."""
    found = []
    for l in p.get("layers") or []:
        if not isinstance(l, dict) or l.get("kind") != "mesh" or l.get("shape") != "seq":
            continue
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        seq_name = params.get("seq")
        if not isinstance(seq_name, str) or not seq_name:
            continue
        sd = _seq_doc(seq_name)
        args = sd.get("args") if isinstance(sd, dict) and isinstance(sd.get("args"), dict) else {}
        is_water = (
            seq_name.startswith(("tidal_bore", "pond_rain"))
            or (isinstance(sd, dict) and (sd.get("sim") == "water" or sd.get("kind") == "water"
                or ("depth" in args and "damp" in args and "repose" not in args)))
        )
        if not is_water:
            continue
        if str(args.get("shape") or "").strip().lower() == "disc":
            continue
        mat = mesh_material(l)
        min_tr = _min_transparency(l.get("transparency", 0.0))
        if mat == "Glass" or min_tr >= 0.20:
            continue
        tex = str(l.get("texture") or "").strip()
        tex_l = tex.lower()
        sp = texture_spec(tex) if tex else None
        sp_meta = json.dumps(sp).lower() if isinstance(sp, dict) else ""
        has_radial_feather = (
            "disc" in tex_l
            or "radial" in tex_l
            or (isinstance(sp, dict) and (
                str((sp.get("post") or {}).get("mask") or "").lower() in ("radial", "disc", "vignette")
                or '"radial_feather": true' in sp_meta
            ))
        )
        if not has_radial_feather:
            found.append(
                f"{l.get('name', '?')}: square water seq '{seq_name}' rendered opaque ({mat}, min_tr={min_tr:.2f}) "
                "without --shape disc or radial-feathered alpha texture (reads as a hard floating tank)"
            )
    return found


def lint_mismatched_cloth_skin(p, rule=None):
    """Reject cloth.py seq layers skinned with hard-framed geometric/prism/HUD/magic-circle textures."""
    found = []
    for l in p.get("layers") or []:
        if not isinstance(l, dict) or l.get("kind") != "mesh" or l.get("shape") != "seq":
            continue
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        seq_name = params.get("seq")
        if not isinstance(seq_name, str) or not seq_name:
            continue
        sd = _seq_doc(seq_name)
        args = sd.get("args") if isinstance(sd, dict) and isinstance(sd.get("args"), dict) else {}
        sn_l = seq_name.lower()
        is_cloth = (
            any(tok in sn_l for tok in ("cloth", "banner", "veil", "flag"))
            or (isinstance(sd, dict) and (sd.get("sim") == "cloth" or ("pin" in args and "stiff" not in args)))
        )
        if not is_cloth:
            continue
        tex = str(l.get("texture") or "").strip()
        tl = tex.lower()
        if tl == "dimension_rift_mirror" or tl.startswith("cyber_") or tl.startswith("magic_circle"):
            found.append(
                f"{l.get('name', '?')}: cloth seq '{seq_name}' skinned with hard-framed geometric texture '{tex}' "
                "(use a woven or feathered cloth texture instead)"
            )
    return found


LINTS["plain_square_dissolve_card"] = lint_plain_square_dissolve_card
LINTS["opaque_haze_blob"] = lint_opaque_haze_blob
LINTS["square_water_tile"] = lint_square_water_tile
LINTS["mismatched_cloth_skin"] = lint_mismatched_cloth_skin


def _load_craft_gate_module():
    """Import sibling kit/vfx/craft_gate.py cleanly regardless of sys.path."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import craft_gate as cg_mod
    return cg_mod


def lint_light_palette_harmony(p, rule=None):
    """Flag bright point-light hue clashes against primary mesh/particle hues (Creative Director v4)."""
    cg = _load_craft_gate_module()
    _ok, problems, warnings, _info = cg.check_palette_clash(p)
    return list(problems) + list(warnings)


def lint_actor_choreography_match(p, rule=None):
    """Require booth.actorAnim (e.g. stealth_cloak, sandwich_vanish) on dissolve_stealth combat/duel presets."""
    cat = str((p or {}).get("vfx_category") or "").strip().lower()
    if cat not in ("dissolve_stealth", "stealth_dissolve"):
        return []
    booth = (p or {}).get("booth") if isinstance(p, dict) else None
    stage = str((booth or {}).get("stage") or "clean").strip().lower() if isinstance(booth, dict) else "clean"
    if stage not in ("combat", "duel"):
        return []
    anim = str((booth or {}).get("actorAnim") or "").strip() if isinstance(booth, dict) else ""
    if not anim or anim.lower() in ("none", "idle"):
        return [
            f"vfx_category='{cat}' on stage='{stage}' is missing booth.actorAnim "
            "(set e.g. 'stealth_cloak' or 'sandwich_vanish' so the actor animates with the dissolve FX)"
        ]
    return []


def lint_cloth_peel_nonflat(p, rule=None):
    """Flag cloth seq layers whose active vertical frames flatten to a stiff rigid card (PCA planarity < 0.035)."""
    cg = _load_craft_gate_module()
    _ok, problems, _info = cg.check_seq_flatness(p, seq_loader=_seq_doc)
    return list(problems)


def lint_prop_silhouette_craft(p, rule=None):
    """Flag primitive cone/Cylinder/tube hero prop stacks on vfx_category == 'environmental'."""
    cat = str((p or {}).get("vfx_category") or "").strip().lower()
    if cat != "environmental":
        return []
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    prim_shapes = ("cone", "cylinder", "tube")
    primitives = []
    low_seg_hits = []
    for l in layers:
        if l.get("kind") != "mesh":
            continue
        if l.get("shell"):
            continue
        shape = str(l.get("shape") or "").strip().lower()
        if shape not in prim_shapes:
            continue
        mat = mesh_material(l)
        if mat in ("Glass", "ForceField"):
            continue
        primitives.append(l)
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        segs = params.get("segments")
        if (isinstance(segs, (int, float)) and segs < 24) or (segs is None and not l.get("texture")):
            low_seg_hits.append(
                f"{l.get('name', '?')}: low-segment/unsculpted primitive '{l.get('shape')}' "
                f"(segments={segs if segs is not None else 'default'}) used as environmental prop without a sculpted shell"
            )
    found = list(low_seg_hits)
    if len(primitives) >= 2:
        names = ", ".join(str(l.get("name", "?")) for l in primitives[:4])
        found.append(
            f"environmental preset stacks {len(primitives)} primitive cone/Cylinder/tube meshes ({names}) "
            "as a hero prop instead of using a sculpted VfxShell (e.g. ornate_incense_censer)"
        )
    return found


def lint_dissolve_actor_anchor(p, rule=None):
    """Flag silhouette-masked dissolve layers misaligned to the 5.2-stud actor envelope on combat/duel."""
    cg = _load_craft_gate_module()
    _ok, problems, _info = cg.check_dissolve_alignment(p, tex_loader=texture_spec)
    return list(problems)


LINTS["light_palette_harmony"] = lint_light_palette_harmony
LINTS["actor_choreography_match"] = lint_actor_choreography_match
LINTS["cloth_peel_nonflat"] = lint_cloth_peel_nonflat
LINTS["prop_silhouette_craft"] = lint_prop_silhouette_craft
LINTS["dissolve_actor_anchor"] = lint_dissolve_actor_anchor


def _extract_visual_read(p):
    """Return (declared: bool, value: Any) from meta.visual_read, director.visual_read, or root visual_read."""
    if not isinstance(p, dict):
        return False, None
    for box_key in ("meta", "director"):
        box = p.get(box_key)
        if isinstance(box, dict) and "visual_read" in box:
            return True, box.get("visual_read")
    if "visual_read" in p:
        return True, p.get("visual_read")
    return False, None


def _layer_world_span(l):
    """Estimate maximum visual size/scale span (studs) of a mesh or flipbook sprite layer."""
    kind = l.get("kind")
    if kind == "sprite":
        return float(max_value(l.get("size", 1.0)) or 0.0)
    if kind == "mesh":
        sc = float(_max_scale_dim(l.get("scale", 1.0)))
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        pdim = 1.0
        for pk in ("height", "width", "radius", "outer", "radiusBottom", "radiusTop"):
            val = params.get(pk)
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                pdim = max(pdim, float(val) * (2.0 if "radius" in pk or pk == "outer" else 1.0))
        return sc * pdim
    return 0.0


COMPLEX_MAX_CURATED_LAYERS = 44
SIMPLE_RESTRAINED_LAYERS = 22


def lint_anti_method_clutter(p, rule=None):
    """Flag competing full-body focal overlays at origin within 0.5s (tier='complex' allows up to 44 curated layers & hierarchical assemblies)."""
    preset_tier = str((p or {}).get("tier") or "").strip().lower()
    is_complex = preset_tier == "complex"
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]

    # Complex tier allows up to 44 curated (non-expanded) layers across multi-act hierarchies
    if is_complex:
        curated = [
            l for l in layers
            if not re.search(r"(\.seg\d+|_(rim|outline|haze|echo\d+))$", str(l.get("name") or ""))
        ]
        if len(curated) > COMPLEX_MAX_CURATED_LAYERS:
            return [
                f"complex preset has {len(curated)} curated layers (> {COMPLEX_MAX_CURATED_LAYERS} cap) — "
                "restrain curated layers to <= 44 while preserving 4-act hierarchical clarity"
            ]

    if infer_scale_tier(p) not in ("small", "medium") and not is_complex:
        return []
    cg = _load_craft_gate_module()
    points_map = p.get("points") if isinstance(p.get("points"), dict) else {}
    base_max = int((rule or {}).get("max_overlays", 3))
    max_overlays = max(6, base_max * 2) if is_complex else base_max
    min_span = float((rule or {}).get("min_span", 2.5))
    window_s = float((rule or {}).get("window_s", 0.5))

    candidates = []
    for l in layers:
        lname = str(l.get("name") or "?")
        if re.search(r"_(rim|outline|haze|echo\d+)$", lname):
            continue
        if is_complex and (re.search(r"\.seg\d+$", lname) or l.get("parent")):
            continue
        kind = l.get("kind")
        if kind == "mesh":
            if l.get("haze") or _min_transparency(l.get("transparency", 0.0)) >= 0.85:
                continue
            shape = str(l.get("shape") or "").strip().lower()
            px, py, pz = cg._resolve_point(l.get("point"), points_map)
            if shape in ("disc", "ring") and py <= 0.25 and not (l.get("params") or {}).get("vertical"):
                continue
        elif kind == "sprite" and l.get("flipbook"):
            px, py, pz = cg._resolve_point(l.get("point"), points_map)
        else:
            continue

        if abs(px) > 1.5 or abs(pz) > 1.5:
            continue
        span = _layer_world_span(l)
        if span < min_span:
            continue
        at = float(l.get("at") or 0.0)
        life = float(l.get("life") or max_value(l.get("lifetime", 1.0)) or 1.0)
        end = at + max(life, 0.05) + float(l.get("for") or 0.0)
        candidates.append((at, end, lname, round(span, 2)))

    if len(candidates) <= max_overlays:
        return []

    sample_times = sorted({c[0] for c in candidates} | {max(0.0, c[1] - window_s) for c in candidates})
    worst = []
    worst_t = 0.0
    for t0 in sample_times:
        t1 = t0 + window_s
        active = [c for c in candidates if c[0] <= t1 and c[1] >= t0]
        if len(active) > len(worst):
            worst = active
            worst_t = t0

    if len(worst) > max_overlays:
        names = ", ".join(c[2] for c in worst[:6])
        return [
            f"method clutter at origin [0, y, 0] in [{worst_t:.2f}s..{worst_t + window_s:.2f}s]: "
            f"{len(worst)} competing full-body focal overlays (span >= {min_span} studs) stacked simultaneously "
            f"({names}) — restrain to <= {max_overlays} focused overlays for an instant visual read"
        ]
    return []


def lint_no_flat_sticker_dissolve(p, rule=None):
    """Flag dissolve_bayer_dither placed as a flat 2D card/sprite in front of a character."""
    cg = _load_craft_gate_module()
    booth = (p or {}).get("booth") if isinstance(p, dict) else None
    stage = str((booth or {}).get("stage") or "clean").strip().lower() if isinstance(booth, dict) else "clean"
    points_map = (p or {}).get("points") if isinstance(p, dict) else {}
    found = []
    for l in (p or {}).get("layers") or []:
        if not isinstance(l, dict):
            continue
        kind = l.get("kind")
        shape = str(l.get("shape") or "").strip().lower()
        is_flat_2d = (kind == "sprite") or (kind == "mesh" and shape in ("cards", "plane", "quad"))
        if not is_flat_2d:
            continue
        tex = str(l.get("texture") or "").strip()
        tl = tex.lower()
        if not tl:
            continue
        is_bayer_dissolve = tl == "dissolve_bayer_dither" or "bayer" in tl
        if not is_bayer_dissolve:
            sp = texture_spec(tex)
            if isinstance(sp, dict) and str(sp.get("recipe") or "").lower() == "dissolve":
                diss = sp.get("dissolve") if isinstance(sp.get("dissolve"), dict) else {}
                if str(diss.get("pattern") or "").strip().lower() == "dither":
                    is_bayer_dissolve = True
        if not is_bayer_dissolve:
            continue
        px, _py, pz = cg._resolve_point(l.get("point"), points_map)
        near_actor = stage in ("combat", "duel") or (abs(px) <= 2.5 and abs(pz) <= 2.5)
        if near_actor:
            found.append(
                f"{l.get('name', '?')}: flat 2D {kind}{'/' + shape if kind == 'mesh' else ''} uses '{tex}' "
                "directly in front of the character (reads like a flat sticker) — use a 3D shader-eroded mesh veil "
                "(shader_erode_* on a 3D tube/shell with tipFade/rootFade/fresnelFade) instead"
            )
    return found


def lint_visual_read_intent(p, rule=None):
    """Validate visual_read intent when declared (meta.visual_read / director.visual_read / visual_read)."""
    declared, val = _extract_visual_read(p)
    if not declared:
        return []
    min_chars = int((rule or {}).get("min_chars", 15))
    if not isinstance(val, str) or len(val.strip()) < min_chars:
        got = len(val.strip()) if isinstance(val, str) else 0
        return [
            f"visual_read intent is empty or too short ({got} < {min_chars} chars): "
            "write one plain-English sentence describing what a player should instantly recognize in 0.5s"
        ]
    return []


LINTS["anti_method_clutter"] = lint_anti_method_clutter
LINTS["no_flat_sticker_dissolve"] = lint_no_flat_sticker_dissolve
LINTS["visual_read_intent"] = lint_visual_read_intent


def lint_banned_cliche_respected(p, rule=None):
    """Strictly enforce per-preset meta.uniqueness_brief.banned_cliches tokens."""
    ub = _extract_uniqueness_brief(p)
    banned_raw = ub.get("banned_cliches")
    if not isinstance(banned_raw, list) or not banned_raw:
        return []
    banned = {str(tok).strip().lower() for tok in banned_raw if isinstance(tok, str)}
    cg = _load_craft_gate_module()
    points_map = (p or {}).get("points") if isinstance((p or {}).get("points"), dict) else {}
    booth = (p or {}).get("booth") if isinstance((p or {}).get("booth"), dict) else {}
    target_pos = booth.get("targetPos") if isinstance(booth.get("targetPos"), list) and len(booth.get("targetPos")) >= 3 else None
    centers = [(0.0, 0.0)]
    if target_pos:
        centers.append((float(target_pos[0]), float(target_pos[2])))
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    found = []

    for l in layers:
        lname = str(l.get("name") or "?")
        kind = str(l.get("kind") or "")
        shape = str(l.get("shape") or "").strip().lower()
        shell = str(l.get("shell") or "").strip().lower()
        tex = str(l.get("texture") or "").strip().lower()
        params = l.get("params") if isinstance(l.get("params"), dict) else {}
        px, py, pz = cg._resolve_point(l.get("point"), points_map)

        if "no_ground_decal" in banned:
            if kind == "decal" or (kind == "mesh" and shape in ("disc", "ring") and py <= 0.30 and not params.get("vertical")):
                found.append(f"{lname}: violates banned_cliches['no_ground_decal'] ({kind}/{shape or 'decal'} at y={py:.2f})")

        if "no_center_shell" in banned and kind == "mesh":
            near_center = any(abs(px - cx) <= 2.2 and abs(pz - cz) <= 2.2 for cx, cz in centers)
            if near_center and (shell or shape in ("tube", "cone", "crown", "dome", "sphere", "spiral")):
                if not (shape in ("disc", "ring") and py <= 0.30):
                    found.append(f"{lname}: violates banned_cliches['no_center_shell'] (centered mesh {shell or shape})")

        if "no_glow_sparks" in banned and kind == "sprite":
            sz = float(max_value(l.get("size", 1.0)) or 1.0)
            le = float(l.get("lightEmission") or 0.0)
            if ("spark" in tex or "ember" in tex) or (
                le >= 0.6 and sz <= 1.2 and not any(w in tex for w in ("smoke", "dust", "wisp", "petal", "mist", "foam"))
            ):
                found.append(f"{lname}: violates banned_cliches['no_glow_sparks'] (glowing spark sprite '{tex or 'default'}')")

        if "no_neon" in banned and kind == "mesh" and mesh_material(l) == "Neon":
            found.append(f"{lname}: violates banned_cliches['no_neon'] (mesh renders with Neon material)")

        if "no_radial_explosion" in banned:
            if kind == "crater" or shell in ("shockwave_dome", "shockwave_torus") or any(w in lname.lower() for w in ("explosion", "shockwave", "blast_dome")):
                found.append(f"{lname}: violates banned_cliches['no_radial_explosion']")

        if "no_magic_ring" in banned:
            if any(w in tex for w in ("magic_circle", "rune", "sigil", "golden_ratio_spiral")) or (
                kind == "mesh" and shape in ("ring", "torus") and py <= 0.5 and not params.get("vertical")
            ):
                found.append(f"{lname}: violates banned_cliches['no_magic_ring'] (texture='{tex or '-'}', shape='{shape or '-'}')")

    return found


LINTS["banned_cliche_respected"] = lint_banned_cliche_respected


def lint_realistic_pbr_style(p, rule=None):
    """Style-aware check for art_style == 'realistic_pbr': guard against excessive Neon meshes (>= 40%) or magic_circle_* textures."""
    if str(p.get("art_style") or "").lower() != "realistic_pbr":
        return []
    layers = [l for l in (p.get("layers") or []) if isinstance(l, dict)]
    problems = []
    meshes = [l for l in layers if l.get("kind") == "mesh"]
    if meshes:
        neon = [l for l in meshes if l.get("material") == "Neon"]
        share = len(neon) / len(meshes)
        max_neon = (rule or {}).get("max_neon_share", 0.4)
        if share >= max_neon:
            problems.append(
                f"realistic_pbr preset has {len(neon)}/{len(meshes)} ({share:.0%}) Neon mesh layers (>= {max_neon:.0%}): "
                "use SmoothPlastic/Metal/Glass + simulated smoke/fire/debris instead of glowing Neon shells"
            )
    for l in layers:
        texs = []
        if isinstance(l.get("texture"), str):
            texs.append(l["texture"])
        if isinstance(l.get("lit"), dict):
            texs.extend(str(v) for v in l["lit"].values())
        for tex in texs:
            if tex.startswith("magic_circle_"):
                problems.append(
                    f"realistic_pbr preset uses fantasy texture '{tex}' on layer '{l.get('name', '?')}': "
                    "magic_circle_* textures do not belong in realistic_pbr effects"
                )
                break
    return problems


LINTS["realistic_pbr_style"] = lint_realistic_pbr_style


def _track_has_nonlinear_ease(val):
    if not isinstance(val, list) or not val:
        return False
    for row in val:
        if isinstance(row, list) and len(row) >= 3 and isinstance(row[0], (int, float)):
            ease = row[2]
            if isinstance(ease, str) and ease.strip().lower() not in ("", "linear"):
                return True
    return False


def lint_animation_craft_alive(p, rule=None):
    """Rule #31 (advisory warning): audit hero mesh/beam layers for living non-linear animation craft.

    Checks three signals across hero `mesh` and `beam` layers:
      1. Non-linear eased curves (3-element `[u, val, easeName]` keyframes or `VfxTech` ease / `orbit` / `step`).
      2. Living orientation/paths (keyframed `rotate`, `orbit`, dynamic `beam` `curve`/`fromMove`/`toMove`,
         >=3-waypoint curved `move`) OR `seq` vertex deformation.
      3. Staggered beat arrival (`at` spread when >= 2 hero mesh/beam layers are present).
    """
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    hero_layers = [l for l in layers if l.get("kind") in ("mesh", "beam")]
    if not hero_layers:
        return []

    curve_keys = (
        "scale", "move", "rotate", "transparency", "color", "width",
        "curve", "fromMove", "toMove", "glow", "opacity", "brightness", "size",
    )
    has_nonlinear_ease = False
    has_living_motion = False
    arrival_times = set()

    for l in hero_layers:
        kind = str(l.get("kind") or "")
        at_val = round(float(l.get("at") or 0.0), 3)
        arrival_times.add(at_val)

        if kind == "mesh" and str(l.get("shape") or "").strip().lower() == "seq":
            has_living_motion = True
        if isinstance(l.get("orbit"), dict):
            has_living_motion = True
            has_nonlinear_ease = True
        if kind == "mesh" and is_keys(l.get("rotate")):
            has_living_motion = True
        if kind == "beam" and (is_keys(l.get("curve")) or is_keys(l.get("fromMove")) or is_keys(l.get("toMove"))):
            has_living_motion = True
        if is_keys(l.get("move")) and len(l.get("move")) >= 3:
            has_living_motion = True

        ease_prop = l.get("ease")
        if isinstance(ease_prop, str) and ease_prop.strip().lower() not in ("", "linear"):
            has_nonlinear_ease = True
        if isinstance(l.get("step"), (int, float)) and float(l["step"]) > 0:
            has_nonlinear_ease = True
        for k in curve_keys:
            if _track_has_nonlinear_ease(l.get(k)):
                has_nonlinear_ease = True
                break

    problems = []
    if not has_nonlinear_ease:
        problems.append(
            "hero mesh/beam layers lack non-linear eased keyframes (e.g. [u, val, 'expoOut']) or VfxTech eases"
        )
    if not has_living_motion:
        problems.append(
            "hero mesh/beam layers lack living orientation/path animation (keyframed rotate/orbit, dynamic beam curve/move) or seq vertex deformation"
        )
    if len(hero_layers) >= 2 and len(arrival_times) < 2:
        problems.append(
            f"all {len(hero_layers)} hero mesh/beam layers share identical arrival time at={next(iter(arrival_times)):.2f}s — stagger beat arrivals for anticipation -> climax -> follow-through"
        )
    return problems


LINTS["animation_craft_alive"] = lint_animation_craft_alive


def _layer_has_socket_ref(l):
    for key in ("point", "target", "from", "to"):
        val = l.get(key)
        if isinstance(val, str) and val.startswith("#") and len(val) > 1:
            return True
    return False


def lint_multi_act_hierarchy_craft(p, rule=None):
    """Rule #32 (advisory warning): audit `tier: 'complex'` presets for 4-act pacing & v4.0 hierarchical depth."""
    if str((p or {}).get("tier") or "").strip().lower() != "complex":
        return []

    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    if not layers:
        return ["complex preset has no layers"]

    problems = []

    # 1. Verify >= 4 distinct acts declared in `beats`
    beats = (p or {}).get("beats")
    if isinstance(beats, dict):
        act_count = len(beats)
    elif isinstance(beats, list):
        act_count = len([b for b in beats if isinstance(b, dict)])
    else:
        act_count = 0
    if act_count < 4:
        problems.append(
            f"complex preset declares {act_count} beat act(s) in 'beats' (needs >= 4 distinct acts: e.g. onset, escalation, climax, resolve)"
        )

    # 2. Verify hierarchical coupling (parent / #layer socket), spline/chain, physics seq, or swarm.shell depth
    has_hierarchy = False
    has_spline_chain = False
    has_physics_seq = False
    has_swarm_shell = False
    for l in layers:
        lname = str(l.get("name") or "")
        kind = str(l.get("kind") or "")
        if (isinstance(l.get("parent"), str) and l["parent"].strip()) or _layer_has_socket_ref(l):
            has_hierarchy = True
        if isinstance(l.get("spline"), dict) or isinstance(l.get("chain"), dict) or re.search(r"\.seg\d+$", lname):
            has_spline_chain = True
        if kind == "mesh" and str(l.get("shape") or "").strip().lower() == "seq":
            has_physics_seq = True
        if kind == "swarm" and isinstance(l.get("shell"), str) and l["shell"].strip():
            has_swarm_shell = True

    if not (has_hierarchy or has_spline_chain or has_physics_seq or has_swarm_shell):
        problems.append(
            "complex preset lacks v4.0 hierarchical/procedural depth — add parent/#layer sockets, spline/chain, physics seq, or instanced swarm.shell"
        )

    # 3. Verify staggered multi-act arrival pacing across the timeline
    dur = max(0.5, float((p or {}).get("duration") or 3.0))
    arrivals = sorted({round(float(l.get("at") or 0.0), 2) for l in layers})
    spread = (arrivals[-1] - arrivals[0]) if len(arrivals) >= 2 else 0.0
    if len(arrivals) < 4 or spread < dur * 0.45:
        problems.append(
            f"complex preset lacks staggered multi-act pacing ({len(arrivals)} distinct 'at' times spanning {spread:.2f}s of {dur:.2f}s duration; target >= 4 acts across >= 45% of duration)"
        )

    return problems


LINTS["multi_act_hierarchy_craft"] = lint_multi_act_hierarchy_craft


def lint_causal_story_coherence(p, rule=None):
    """Rule #33 (advisory warning): audit `tier: 'complex'` presets for 4-act causal storyboard & zero orphan hero props."""
    if str((p or {}).get("tier") or "").strip().lower() != "complex":
        return []

    problems = []

    # 1. Validate meta.storyboard (4 act entries, each declaring cause, motion_intent, focal_subject)
    meta = (p or {}).get("meta") if isinstance((p or {}).get("meta"), dict) else {}
    sb = meta.get("storyboard")
    acts = []
    if isinstance(sb, list):
        acts = [a for a in sb if isinstance(a, dict)]
    elif isinstance(sb, dict):
        acts = [a for a in sb.values() if isinstance(a, dict)]

    if len(acts) < 4:
        problems.append(
            f"complex preset meta.storyboard has {len(acts)} act(s) (needs >= 4 acts declaring cause, motion_intent, focal_subject — run `director.py motion-plan`)"
        )
    else:
        incomplete = []
        for idx, act in enumerate(acts[:4]):
            missing_keys = [
                k for k in ("cause", "motion_intent", "focal_subject")
                if not (isinstance(act.get(k), str) and len(act.get(k).strip()) >= 3)
            ]
            if missing_keys:
                incomplete.append(f"act#{idx + 1} missing {','.join(missing_keys)}")
        if incomplete:
            problems.append(f"complex preset meta.storyboard incomplete ({'; '.join(incomplete)})")

    # 2. Flag unmotivated orphan stationary hero mesh props
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    referenced_parents = set()
    for l in layers:
        par = l.get("parent")
        if isinstance(par, str) and par.strip():
            referenced_parents.add(par.strip())
        for sk in ("point", "target", "from", "to"):
            sv = l.get(sk)
            if isinstance(sv, str) and sv.startswith("#") and len(sv) > 1:
                referenced_parents.add(sv[1:].strip())

    env_tokens = ("ground", "floor", "pool", "rift", "portal", "sky", "aura", "backdrop", "plinth", "pedestal", "halo", "glow")
    orphans = []
    for l in layers:
        if l.get("kind") != "mesh":
            continue
        lname = str(l.get("name") or "")
        lname_l = lname.lower()
        if re.search(r"(\.seg\d+|_(rim|outline|haze|echo\d+))$", lname):
            continue
        shape = str(l.get("shape") or "").strip().lower()
        if shape in ("seq", "disc", "ring", "cards"):
            continue
        if any(tok in lname_l for tok in env_tokens):
            continue
        if _layer_world_span(l) < 1.8:
            continue
        has_parent = isinstance(l.get("parent"), str) and bool(l["parent"].strip())
        has_children = lname in referenced_parents
        has_path = isinstance(l.get("spline"), dict) or isinstance(l.get("chain"), dict) or isinstance(l.get("orbit"), dict)
        has_motion = is_keys(l.get("move")) or is_keys(l.get("rotate")) or bool(l.get("erodeEdge"))
        if not (has_parent or has_children or has_path or has_motion):
            orphans.append(lname or "?")

    if orphans:
        problems.append(
            f"unmotivated orphan stationary hero mesh prop(s): {', '.join(orphans[:5])} — attach via parent/#socket, animate along spline/move/rotate, or remove"
        )

    return problems


LINTS["causal_story_coherence"] = lint_causal_story_coherence


_V5_LAYER_KEYS = (
    "uvDistort", "colorRamp", "alphaCutout", "depthFade", "refract",
    "spring", "breathe", "litSmoke", "flowBlend", "emitAlong",
    "subdiv", "boltJitter", "orientVelocity", "stretch",
)


def _is_v5_complex_preset(p):
    """Return True when a preset is a v5.0 `tier: 'complex'` preset (explicit v5 meta or using any v5 feature)."""
    if not isinstance(p, dict):
        return False
    if str(p.get("tier") or "").strip().lower() != "complex":
        return False
    meta = p.get("meta") if isinstance(p.get("meta"), dict) else {}
    if bool(meta.get("v5")):
        return True
    for vk in ("engine_version", "version_target", "vfx_version"):
        v = str(meta.get(vk) or "").strip().lower()
        if v.startswith("5") or v.startswith("v5"):
            return True
    booth = p.get("booth") if isinstance(p.get("booth"), dict) else {}
    if isinstance(booth.get("shutter"), (int, float)):
        return True
    for vd in (booth.get("viewDefs") or {}).values() if isinstance(booth.get("viewDefs"), dict) else ():
        if isinstance(vd, dict) and any(k in vd for k in ("pathMode", "handheld", "rackFocus")):
            return True
    for l in (p.get("layers") or []):
        if not isinstance(l, dict):
            continue
        if str(l.get("shape") or "").strip().lower() == "links":
            return True
        if any(l.get(k) is not None for k in _V5_LAYER_KEYS):
            return True
    return False


def lint_shader_flow_and_depth(p, rule=None):
    """Rule #34 (Creative Director v7): audit v5.0 `tier: 'complex'` presets for animated shader flow + depth softening."""
    if not _is_v5_complex_preset(p):
        return []
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    if not layers:
        return ["v5.0 complex preset has no layers"]

    has_shader_flow = False
    has_depth_integration = False
    for l in layers:
        if (
            isinstance(l.get("uvDistort"), dict)
            or (isinstance(l.get("colorRamp"), list) and len(l["colorRamp"]) >= 2)
            or isinstance(l.get("alphaCutout"), dict)
            or isinstance(l.get("refract"), dict)
            or isinstance(l.get("litSmoke"), dict)
            or (isinstance(l.get("flowBlend"), (int, float)) and float(l["flowBlend"]) > 0)
        ):
            has_shader_flow = True
        if (
            (isinstance(l.get("depthFade"), (int, float)) and not isinstance(l.get("depthFade"), bool) and float(l["depthFade"]) > 0)
            or isinstance(l.get("refract"), dict)
            or isinstance(l.get("litSmoke"), dict)
            or isinstance(l.get("rimLight"), dict)
        ):
            has_depth_integration = True

    problems = []
    if not has_shader_flow:
        problems.append(
            "v5.0 complex preset lacks animated shader surfaces — add uvDistort, colorRamp, alphaCutout, refract, or litSmoke/flowBlend on hero layers"
        )
    if not has_depth_integration:
        problems.append(
            "v5.0 complex preset lacks depth/atmospheric integration — add depthFade on volumetric sprites/meshes, refract distortion, litSmoke, or Fresnel rimLight"
        )
    return problems


def lint_secondary_motion_and_smear(p, rule=None):
    """Rule #35 (Creative Director v7): audit v5.0 `tier: 'complex'` presets for secondary motion + kinetic smear/streaks."""
    if not _is_v5_complex_preset(p):
        return []
    layers = [l for l in ((p or {}).get("layers") or []) if isinstance(l, dict)]
    if not layers:
        return ["v5.0 complex preset has no layers"]

    has_secondary = False
    has_smear_or_streak = False
    for l in layers:
        kind = str(l.get("kind") or "").strip().lower()
        shape = str(l.get("shape") or "").strip().lower()
        tex = str(l.get("texture") or "").strip().lower()
        if (
            isinstance(l.get("spring"), dict)
            or isinstance(l.get("breathe"), dict)
            or isinstance(l.get("emitAlong"), dict)
            or (kind == "mesh" and shape in ("links", "seq"))
            or (isinstance(l.get("parent"), str) and bool(l["parent"].strip()))
            or _layer_has_socket_ref(l)
        ):
            has_secondary = True
        if (
            bool(l.get("orientVelocity"))
            or (isinstance(l.get("stretch"), (int, float)) and float(l["stretch"]) > 1.0)
            or (kind == "trail" and (isinstance(l.get("subdiv"), (int, float)) and float(l["subdiv"]) > 1))
            or (kind == "beam" and isinstance(l.get("boltJitter"), (int, float)) and float(l["boltJitter"]) > 0)
            or any(tok in tex for tok in ("sakuga_slash", "anisotropic_spark", "smear"))
        ):
            has_smear_or_streak = True

    problems = []
    if not has_secondary:
        problems.append(
            "v5.0 complex preset lacks secondary motion/follow-through — add spring/breathe dynamics, emitAlong wake emitters, shape='links', seq deformation, or parent/#socket followers"
        )
    if not has_smear_or_streak:
        problems.append(
            "v5.0 complex preset lacks kinetic smear or velocity streaks — add orientVelocity/stretch spark swarms, subdivided TrailLayer ribbons, boltJitter beams, or sakuga_slash_erosion/anisotropic_spark_streak maps"
        )
    return problems


LINTS["shader_flow_and_depth"] = lint_shader_flow_and_depth
LINTS["secondary_motion_and_smear"] = lint_secondary_motion_and_smear


def lint_all_with_advisories(name):
    """Evaluate all 35 rules (30 JSON + builtin Rules #31–#35), returning (preset, hard_findings, v4_warnings, advisories)."""
    # a .json path (selftest fixtures, ad-hoc files): load directly — no expand needed, no parts/beats
    if name.endswith(".json") and os.path.isfile(name):
        try:
            p = json.load(open(name, encoding="utf-8"))
        except (OSError, ValueError):
            return None, [], [], []
    else:
        p = expanded(name)
    if p is None:
        return None, [], [], []
    if p.get("version") != 3 or not isinstance(p.get("layers"), list):  # legacy presets (review: KeyError 'layers')
        return p, [], [], []
    hard, v4_warn, advisories = [], [], []
    for rule in load_rules():
        fn = LINTS.get(rule.get("type"))
        sev = str(rule.get("severity") or "error").strip().lower()
        if sev == "warning":
            target = advisories
        elif sev == "v4_warn":
            target = v4_warn
        else:
            target = hard
        if fn is None:
            hard.append({"rule": rule.get("id"), "problem": f"unknown rule type {rule.get('type')}", "lesson": ""})
            continue
        for problem in fn(p, rule):
            target.append({
                "rule": rule["id"],
                "problem": problem,
                "lesson": rule["lesson"],
                "piece": rule.get("piece"),
                "severity": sev,
            })
    for problem in lint_realistic_pbr_style(p):
        hard.append({
            "rule": "realistic-pbr-style",
            "problem": problem,
            "lesson": "realistic_pbr presets rely on physically grounded SmoothPlastic/Metal/Glass + simulated smoke/debris, not Neon shells or magic circles",
            "piece": "director_v2",
            "severity": "error",
        })
    return p, hard, v4_warn, advisories


def lint_all(name):
    """Evaluate all rules, returning backward-compatible 3-tuple (preset, hard_findings, v4_warnings)."""
    p, hard, v4_warn, _advisories = lint_all_with_advisories(name)
    return p, hard, v4_warn


def lint_findings(name, strict_v4=False):
    p, hard, v4_warn = lint_all(name)
    if strict_v4:
        return p, hard + v4_warn
    return p, hard


def lint(name, strict_v4=False):
    p, hard, v4_warn, advisories = lint_all_with_advisories(name)
    if p is None:
        return out("fail", f"director lint: cannot expand {name}", f"lune run kit vfx expand {name}")
    blocking = (hard + v4_warn) if strict_v4 else hard
    n_rules = len(load_rules())
    if not blocking:
        notes = []
        if v4_warn and not strict_v4:
            notes.append(f"{len(v4_warn)} v4 advisory warning(s)")
        if advisories:
            notes.append(f"{len(advisories)} animation warning(s)")
        suffix = f" ({', '.join(notes)})" if notes else ""
        return out(
            "pass",
            f"director lint {name}: all {n_rules} taste rules hold{suffix}",
            f"lune run kit vfx play {name} --record",
            rules_checked=n_rules,
            v4_warnings=v4_warn,
            warnings=advisories,
        )
    return out(
        "warn",
        f"director lint {name}: {len(blocking)} taste rule(s) broken: "
        + "; ".join(f"[{f['rule']}] {f['problem']}" for f in blocking),
        "each one is a lesson already paid for - fix it before recording",
        rules_checked=n_rules,
        findings=blocking,
        v4_warnings=[] if strict_v4 else v4_warn,
        warnings=advisories,
    )


# ------------------------------------------------------------------ calibrate: a rule must never condemn a loved piece
def taste_sets():
    """loved = golden.md rows + verdicts scored >= 7 + pieces the owner praised in words (director_rules.json
    "praised"); rejected = graveyard.md rows + verdicts scored <= 3 - only those that exist as presets."""
    exists = lambda n: os.path.isfile(os.path.join(EFFECTS, f"{n}.json"))
    first = lambda cell: re.split(r"[\s(]", cell.strip("*` "))[0]
    loved = {first(r[0]) for r in table_rows(read(os.path.join(VAULT, "golden.md")))}
    rejected = {first(r[0]) for r in table_rows(read(os.path.join(VAULT, "graveyard.md")))}
    try:
        for name, lst in json.load(open(os.path.join("library", "vfx", "verdicts.json"), encoding="utf-8")).items():
            for v in (lst if isinstance(lst, list) else [lst]):
                sc = v.get("score") if isinstance(v, dict) else None
                if isinstance(sc, (int, float)):
                    (loved if sc >= 7 else rejected if sc <= 3 else set()).add(name)
    except (OSError, ValueError):
        pass
    try:
        loved |= set(json.load(open(RULES, encoding="utf-8")).get("praised", {}))
    except (OSError, ValueError):
        pass
    return sorted(n for n in loved if exists(n)), sorted(n for n in rejected - loved if exists(n))


def calibrate(quiet=False, evidence_only=False):
    loved, rejected = taste_sets()
    rules = load_rules()
    fired = {r["id"]: {"loved": [], "rejected": []} for r in rules}
    skipped = []  # (review 2026-11-10: with a game active every expand missed the root's presets and calibrate "passed" on nothing)
    for group, names in (() if evidence_only else (("loved", loved), ("rejected", rejected))):
        for n in names:
            p = expanded(n, game="none")
            if p is None:
                skipped.append(n)
                continue
            for rule in rules:
                fn = LINTS.get(rule.get("type"))
                if fn and fn(p, rule):
                    fired[rule["id"]][group].append(n)
    # EVIDENCE (2026-11-10): a rule born from the owner's words names the pieces he said them about and the version he
    # JUDGED (a selftest fixture, never the reworked preset: reworks erase the evidence). It must fire on each - a rule
    # that misses its own evidence is HOLLOW (few-giant-puffs was narrowed on 2026-10-24 until it no longer fired on
    # quenchstrike, the piece he called "smoke looks horrible"). A loved piece he named THIS fault on (nuke_v2, 8: "the
    # smoke around it") is the rule working, not a blunt rule; and the 4-6 pieces count - <= 3 alone hid every round-1 fault
    hollow, named = {}, {}
    for rule in rules:
        fn = LINTS.get(rule.get("type"))
        for ev in rule.get("evidence") or []:
            pieces = named.setdefault(rule["id"], set())
            pieces.add(ev.get("piece"))
            try:
                p = json.load(open(ev.get("judged", ""), encoding="utf-8"))
            except (OSError, ValueError):
                p = None
            if fn is None or p is None or not fn(p, rule):
                hollow.setdefault(rule["id"], []).append(ev.get("piece"))
    blunt = {k: [n for n in v["loved"] if n not in named.get(k, set())] for k, v in fired.items()}
    blunt = {k: v for k, v in blunt.items() if v}
    res = {"loved": loved, "rejected": rejected, "fired": fired, "too_blunt": blunt, "hollow": hollow,
           "evidence": {k: sorted(v) for k, v in named.items()}, "skipped": skipped}
    if quiet:
        return res
    if evidence_only:  # kit selftest: every rule with evidence must catch it (a rule that misses its own evidence fails)
        n_ev = sum(len(v) for v in named.values())
        return out("fail" if hollow else "pass",
                   f"director calibrate --evidence-only: {len(named)} rule(s), {n_ev} judged piece(s) as evidence; "
                   + ("HOLLOW (miss their own evidence): " + "; ".join(f"{k} -> {', '.join(v)}" for k, v in hollow.items()) if hollow else "every rule catches its own evidence"),
                   "a hollow rule misses the very piece it was made from: fix the rule, never the evidence" if hollow else "none", **res)
    caught = sorted({n for v in fired.values() for n in v["rejected"]})
    bad = blunt or hollow or skipped
    return out("pass" if not bad else "warn",
               f"director calibrate: {len(rules)} rules on {len(loved)} loved + {len(rejected)} rejected pieces; "
               + (f"TOO BLUNT (fire on loved pieces): " + "; ".join(f"{k} -> {', '.join(v)}" for k, v in blunt.items()) if blunt else "no rule condemns a loved piece")
               + (f"; HOLLOW (miss their own evidence): " + "; ".join(f"{k} -> {', '.join(v)}" for k, v in hollow.items()) if hollow else "")
               + f"; rejected pieces caught: {', '.join(caught) or '-'}"
               + (f"; NOT CHECKED (no preset to expand): {', '.join(skipped)}" if skipped else ""),
               ("narrow every too-blunt rule until it holds on the loved set (evidence beats the rule)" if blunt else "")
               + (("; " if blunt else "") + "a hollow rule misses the very piece it was made from: fix the rule, never the evidence" if hollow else "")
               or "lune run kit vfx director learn", **res)


# ------------------------------------------------------------------ bisect: WHICH layer causes a gate failure
def check_fails(name, check, view):
    try:
        m = json.load(open(os.path.join("build", "vfx", "booth", f"{name}_play.metrics.json"), encoding="utf-8"))
    except (OSError, ValueError):
        return None
    d = (m.get("views") or {}).get(view) or {}
    for c in d.get("checks", []):
        if c.get("name") == check:
            return not c.get("ok")
    return None


def bisect(name, check, view="hero"):
    """Remove half of the candidate layers in a probe copy, record it headless, keep the half the failure follows -
    log2(layers) recordings (~30 s each) instead of guessing (2026-10-24: quenchstrike's strike_snap took 6 blind
    rounds). Probes are `_bisect_<name>` presets (skipped by the gate) and are cleaned out of the library afterwards."""
    import shutil
    import subprocess
    base = expanded(name)
    if base is None:
        return out("fail", f"director bisect: cannot expand {name}", f"lune run kit vfx expand {name}")
    probe = f"_bisect_{name}"
    keep_kinds = {"impact", "shake", "fov", "sound", "world"}  # the frame / feel layers are not suspects (they shape the measure)
    cand = [l["name"] for l in base["layers"] if l.get("kind") not in keep_kinds]
    fixed = [l for l in base["layers"] if l.get("kind") in keep_kinds]
    steps, t0 = [], time.time()

    def run_without(removed):
        pre = dict(base)
        pre["layers"] = fixed + [l for l in base["layers"] if l["name"] in cand and l["name"] not in removed]
        pre.pop("use", None)
        json.dump(pre, open(os.path.join(EFFECTS, f"{probe}.json"), "w", encoding="utf-8", newline="\n"), indent=1)
        r = subprocess.run([sys.executable, "-I", os.path.join("kit", "vfx", "autorec.py"), probe, "--views", view],
                           capture_output=True, text=True, encoding="utf-8")
        return check_fails(probe, check, view)

    try:
        if run_without(set()) is not True:
            return out("fail", f"director bisect {name}: {check} does not fail in the {view} view of the probe - nothing to find",
                       f"lune run kit vfx director round {name}")
        suspects = list(cand)
        while len(suspects) > 1:
            half = set(suspects[: len(suspects) // 2])
            fails = run_without(half)
            steps.append({"removed": sorted(half), "still_fails": fails})
            if fails is False:
                suspects = [s for s in suspects if s in half]  # removing that half cured it: the culprit is in it
            elif fails is True:
                suspects = [s for s in suspects if s not in half]
            else:
                break
        cured = run_without(set(suspects)) is False if suspects else False
    finally:
        os.remove(os.path.join(EFFECTS, f"{probe}.json")) if os.path.isfile(os.path.join(EFFECTS, f"{probe}.json")) else None
        shutil.rmtree(os.path.join("library", "vfx", "effects", probe), ignore_errors=True)
        for f in glob.glob(os.path.join("build", "vfx", "booth", f"{probe}_*")) + glob.glob(os.path.join("build", "vfx", "play", f"{probe}*")):
            os.remove(f) if os.path.isfile(f) else shutil.rmtree(f, ignore_errors=True)
    verdict = (f"{suspects[0]} alone causes it (removing it cures {check})" if len(suspects) == 1 and cured else
               f"no single layer: the narrowest set is {', '.join(suspects)}" + (" (removing them cures it)" if cured else " (several layers together)"))
    return out("pass", f"director bisect {name} {check} [{view}]: {verdict}; {len(steps) + 2} recordings in {round(time.time() - t0)} s",
               "change THAT layer (read its curve), then round again", suspects=suspects, steps=steps)


# ------------------------------------------------------------------ round: one whole iteration, no hands
def round_(name, force=False):
    """generator -> taste rules -> a HEADLESS recording (autorec.py: the player in a local headless browser) -> the
    gate's checks -> the critique sheet. One command per iteration of an original (2026-10-24: rounds used to need the
    agent to drive a browser pane by hand, and a recording started before the server was up silently never ran)."""
    import subprocess
    t0 = time.time()
    gen = os.path.join(EFFECTS, "generators", f"{name}.py")
    if os.path.isfile(gen):
        r = subprocess.run([sys.executable, "-I", gen], capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            return out("fail", f"director round {name}: the generator failed: {(r.stderr or r.stdout).strip()[-300:]}", f"fix {gen}")
    # the gate's own validator on this one preset first (a cut-off / bad key used to surface only after a whole gate run)
    v = subprocess.run(["lune", "run", "kit", "vfx", "expand", name, "--check"], capture_output=True, text=True, encoding="utf-8", shell=os.name == "nt")
    errs = [ln for ln in (v.stderr or "").splitlines() if ln.strip()]
    if v.returncode != 0 or errs:
        return out("fail", f"director round {name}: {len(errs)} validator error(s): " + "; ".join(errs[:4]), "fix the preset (its generator), then round again", errors=errs)
    p, broken = lint_findings(name)
    if p is None:
        return out("fail", f"director round {name}: cannot expand it", f"lune run kit vfx expand {name}")
    if broken and not force:
        return out("fail", f"director round {name}: {len(broken)} taste rule(s) broken (lessons already paid for): "
                   + "; ".join(f"[{f['rule']}] {f['problem']}" for f in broken), "fix them, or --force to record anyway", findings=broken)
    views = ",".join((p.get("booth") or {}).get("views") or ["hero", "cine", "combat"])
    r = subprocess.run([sys.executable, "-I", os.path.join("kit", "vfx", "autorec.py"), name, "--views", views],
                       capture_output=True, text=True, encoding="utf-8")
    line = next((ln for ln in reversed(r.stdout.splitlines()) if ln.startswith("{")), "")
    try:
        rec = json.loads(line)
    except ValueError:
        rec = {"status": "fail", "summary": (r.stdout + r.stderr).strip()[-300:]}
    if rec.get("status") != "pass":
        return out("fail", f"director round {name}: the recording failed: {rec.get('summary', '')[:300]}", "read the autorec output")
    try:
        m = json.load(open(os.path.join("build", "vfx", "booth", f"{name}_play.metrics.json"), encoding="utf-8"))
    except (OSError, ValueError):
        m = {}
    failed = sorted({f"{c['name']}" for d in (m.get("views") or {}).values() for c in d.get("checks", []) if not c.get("ok")})
    review(name)
    sheet = os.path.join("build", "vfx", "booth", f"{name}_play_{views.split(',')[0]}.png").replace(os.sep, "/")
    return out("pass" if not failed else "warn",
               f"director round {name}: recorded {views} in {round(time.time() - t0)} s; gate {'green' if not failed else 'fails: ' + ', '.join(failed)}; "
               f"taste rules {'hold' if not broken else str(len(broken)) + ' broken (forced)'}",
               f"LOOK at {sheet} (the lifecycle sheet), answer build/vfx/director/{name}.review.md, change ONE thing, round again",
               sheet=sheet, failed=failed)


def _find_craft_report(name, explicit_path=None):
    candidates = [explicit_path] if explicit_path else []
    candidates += [
        os.path.join("build", "vfx", "showcase", name, f"{name}_craft_report.json"),
        os.path.join("build", "vfx", name, f"{name}_craft_report.json"),
        os.path.join("build", "vfx", "booth", f"{name}_craft_report.json"),
    ]
    for cand in candidates:
        if cand and os.path.isfile(cand):
            try:
                return cand, json.load(open(cand, encoding="utf-8"))
            except (OSError, ValueError):
                pass
    return None, None


def review_v3(name, craft_report_path=None):
    """Creative Director v3 structured 5-axis visual craft summary + craft_report diagnostics."""
    p, broken = lint_findings(name)
    if p is None:
        return out("fail", f"director review --v3: cannot load/expand {name}", f"lune run kit vfx expand {name}")
    cr_path, cr = _find_craft_report(name, craft_report_path)
    broken_rules = {f["rule"]: f for f in broken}
    cr_checks = {c["name"]: c for c in ((cr or {}).get("checks") or [])}

    def _axis(axis_id, title, lint_ids, craft_ids, default_prompt):
        issues = [f"[lint:{rid}] {broken_rules[rid]['problem']}" for rid in lint_ids if rid in broken_rules]
        for cid in craft_ids:
            chk = cr_checks.get(cid)
            if chk and not chk.get("ok"):
                issues.append(f"[craft:{cid}] {json.dumps(chk)[:160]}")
            elif chk and chk.get("warnings"):
                issues.append(f"[craft:{cid}:warn] {chk['warnings'][0]}")
        status = "fail" if issues else ("pending_visual" if cr is None else "pass_auto_pending_eye")
        return {"id": axis_id, "title": title, "status": status, "issues": issues, "eye_check": default_prompt}

    rubric = [
        _axis(
            "silhouette_and_edge_feathering",
            "1. Silhouette & Edge Feathering",
            ("plain-square-dissolve-card", "square-water-tile", "ground-plate", "no-unwanted-explosion"),
            ("hard_rect_edge",),
            "Inspect 1:1 details PNG: zero hard rectangular card boxes, zero flat floating tank edges.",
        ),
        _axis(
            "material_and_shading_realism",
            "2. Material & Shading Realism",
            ("opaque-haze-blob", "mismatched-cloth-skin", "untextured-solid-mesh", "untextured-neon-mesh", "realistic-pbr-style"),
            ("opaque_smooth_blob",),
            "Inspect folds/Fresnel/specular: real fabric creases, clear refractive Glass/haze, zero opaque eggs.",
        ),
        _axis(
            "motion_and_beat_evolution",
            "3. Motion & Beat Evolution",
            ("thin-stack", "frames-need-shapes", "cut-frames-need-arc"),
            ("beat_evolution",),
            "Verify Beat 1 -> 2 -> 3 -> 4 silhouette transformation flows organically with zero frozen cards.",
        ),
        _axis(
            "subject_world_grounding",
            "4. Subject & World Grounding",
            ("glow-decal-light-ground", "light-paints-plate", "neon-band-light-ground"),
            ("floating_island_check",),
            "Confirm cloth drapes cleanly over body/floor, decals sit flush, and elements connect to anchor.",
        ),
        _axis(
            "concept_fidelity",
            "5. Concept Fidelity",
            ("no-unwanted-explosion",),
            (),
            "Confirm the render unmistakably reads as the intended phenomenon at a glance in Night & Daylight.",
        ),
    ]
    failed_axes = [ax["id"] for ax in rubric if ax["status"] == "fail"]
    os.makedirs(os.path.join("build", "vfx", "director"), exist_ok=True)
    critique_path = os.path.join("build", "vfx", "director", f"{name}.critique.json")
    critique_doc = {
        "schema": 1,
        "preset": name,
        "vfx_category": p.get("vfx_category"),
        "craft_report": cr_path.replace(os.sep, "/") if cr_path else None,
        "craft_metrics": (cr or {}).get("metrics"),
        "lint_findings": broken,
        "rubric": rubric,
        "failed_axes": failed_axes,
    }
    with open(critique_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(critique_doc, fh, indent=2)
        fh.write("\n")

    md_lines = [
        f"# Director v3 Visual Craft Critique — {name}",
        "",
        f"- Category: `{p.get('vfx_category') or 'unspecified'}`",
        f"- Craft report: `{cr_path.replace(os.sep, '/') if cr_path else 'none (run showcase.py first)'}`",
        f"- Taste lint findings: `{len(broken)}`",
        "",
        "## 5-Axis Visual Craft Rubric",
    ]
    for ax in rubric:
        md_lines.append(f"- **{ax['title']}** (`{ax['status']}`): {ax['eye_check']}")
        for iss in ax["issues"]:
            md_lines.append(f"  - DEFECT: {iss}")
    md_path = os.path.join("build", "vfx", "director", f"{name}.review.md")
    with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(md_lines) + "\n")

    ok = len(failed_axes) == 0 and (cr is None or cr.get("status") == "pass")
    return out(
        "pass" if ok else "warn",
        f"director review --v3 {name}: {len(failed_axes)}/5 failed axis(es), {len(broken)} lint finding(s)"
        + (f", craft_gate={cr.get('status')}" if cr else ", no craft_report yet"),
        "fix every failed axis, re-run showcase.py, and visually inspect <preset>_details_1to1.png" if not ok else f"visually inspect <preset>_details_1to1.png against {md_path.replace(os.sep, '/')}",
        technical_status="pass" if ok else "fail",
        visual_verdict="requires_human_eye_test",
        rubric=rubric,
        failed_axes=failed_axes,
        findings=broken,
        craft_report=cr,
        review=md_path.replace(os.sep, "/"),
        critique=critique_path.replace(os.sep, "/"),
    )


def _preset_label(name):
    base = os.path.basename(name)
    return base[:-5] if base.endswith(".json") else base


def _live_craft_v2_checks(p):
    """Run the 4 preset/mesh geometry checks from craft_gate v2 directly without requiring rendered frames."""
    cg = _load_craft_gate_module()
    ok_flat, prob_flat, info_flat = cg.check_seq_flatness(p, seq_loader=_seq_doc)
    ok_punc, prob_punc, info_punc = cg.check_mesh_actor_puncture(p, seq_loader=_seq_doc)
    ok_pal, prob_pal, warn_pal, info_pal = cg.check_palette_clash(p)
    ok_diss, prob_diss, info_diss = cg.check_dissolve_alignment(p, tex_loader=texture_spec)
    return {
        "seq_flatness_check": {"name": "seq_flatness_check", "ok": ok_flat, "problems": prob_flat, **info_flat},
        "mesh_actor_puncture_check": {"name": "mesh_actor_puncture_check", "ok": ok_punc, "problems": prob_punc, **info_punc},
        "palette_clash_check": {"name": "palette_clash_check", "ok": ok_pal, "problems": prob_pal, "warnings": warn_pal, **info_pal},
        "dissolve_alignment_check": {"name": "dissolve_alignment_check", "ok": ok_diss, "problems": prob_diss, **info_diss},
    }


def _score_to_grade(score):
    if score >= 93.0:
        return "S"
    if score >= 85.0:
        return "A"
    if score >= 75.0:
        return "B"
    if score >= 65.0:
        return "C"
    if score >= 50.0:
        return "D"
    return "F"


def critique_data(name, craft_report_path=None):
    """Compute Creative Director v4 6-pillar craft critique (0-100 each + grade + concrete fixes)."""
    p, hard, v4_warn = lint_all(name)
    if p is None:
        return None
    label = _preset_label(name)
    cr_path, cr = _find_craft_report(label, craft_report_path)
    all_findings = hard + v4_warn
    by_rule = {}
    for f in all_findings:
        by_rule.setdefault(f["rule"], []).append(f)

    live_checks = _live_craft_v2_checks(p)
    cr_checks = {c["name"]: c for c in ((cr or {}).get("checks") or [])}
    merged_checks = dict(live_checks)
    merged_checks.update(cr_checks)

    pillars = {
        "silhouette_craft": 100,
        "color_light_harmony": 100,
        "motion_pacing_arc": 100,
        "material_shading": 100,
        "actor_fx_integration": 100,
        "method_authenticity": 100,
    }
    fixes = []

    def _deduct(pillar, pts, source, issue, suggestion):
        pillars[pillar] = max(0, pillars[pillar] - int(pts))
        fixes.append({
            "pillar": pillar,
            "deduction": int(pts),
            "source": source,
            "issue": issue,
            "suggestion": suggestion,
        })

    # 1. silhouette_craft
    for f in by_rule.get("banned-cliche-respected", []):
        _deduct("silhouette_craft", 25, "lint:banned-cliche-respected", f["problem"],
                "Honor every self-declared token in meta.uniqueness_brief.banned_cliches to keep the concept structurally original.")
    for f in by_rule.get("anti-method-clutter", []):
        _deduct("silhouette_craft", 25, "lint:anti-method-clutter", f["problem"],
                "Remove competing full-body overlays and focus on 1-3 cohesive silhouette layers.")
    for f in by_rule.get("prop-silhouette-craft", []):
        _deduct("silhouette_craft", 30, "lint:prop-silhouette-craft", f["problem"],
                "Replace stacked primitive cone/Cylinder/tube meshes with a sculpted VfxShell (e.g. ornate_incense_censer).")
    for f in by_rule.get("plain-square-dissolve-card", []):
        _deduct("silhouette_craft", 30, "lint:plain-square-dissolve-card", f["problem"],
                "Re-bake the dissolve texture with an organic mask (--mask silhouette|wisp|aura) so borders feather to alpha 0.")
    for f in by_rule.get("square-water-tile", []):
        _deduct("silhouette_craft", 30, "lint:square-water-tile", f["problem"],
                "Re-bake water.py with --shape disc or add a radial-feathered shoreline alpha texture.")
    for f in by_rule.get("ground-plate", []):
        _deduct("silhouette_craft", 20, "lint:ground-plate", f["problem"],
                "Reduce ground ring footprint or narrow its band width below 0.2 of its radius.")
    for f in by_rule.get("no-unwanted-explosion", []):
        _deduct("silhouette_craft", 35, "lint:no-unwanted-explosion", f["problem"],
                "Remove crater/shockwave/debris explosion boilerplate and craft bespoke silhouette geometry.")
    if by_rule.get("cloth-peel-nonflat"):
        f = by_rule["cloth-peel-nonflat"][0]
        _deduct("silhouette_craft", 35, "lint:cloth-peel-nonflat", f["problem"],
                "Re-bake the cloth seq with curl/billow/wind fold curvature so vertical frames have PCA planarity >= 0.035.")
    elif not merged_checks["seq_flatness_check"].get("ok", True):
        prob = (merged_checks["seq_flatness_check"].get("problems") or ["flat vertical cloth"])[0]
        _deduct("silhouette_craft", 35, "craft:seq_flatness_check", prob,
                "Add curl/billow waves to cloth.py bake so active vertical frames are curved, not rigid cards.")
    if cr_checks.get("hard_rect_edge") and not cr_checks["hard_rect_edge"].get("ok", True):
        _deduct("silhouette_craft", 35, "craft:hard_rect_edge",
                f"hard_rect_edge failed (fill={cr_checks['hard_rect_edge'].get('max_bbox_fill')}, straight={cr_checks['hard_rect_edge'].get('max_straight_frac')})",
                "Mask card/dissolve/water borders organically and apply edgeFade so zero hard rectangular boxes render.")
    layers = [l for l in (p.get("layers") or []) if isinstance(l, dict)]
    if infer_scale_tier(p) != "micro" and not any(l.get("kind") == "mesh" for l in layers):
        _deduct("silhouette_craft", 15, "structure:no_meshes",
                "preset has zero 3D mesh layers (relies purely on sprites/lights)",
                "Add a sculpted 3D mesh shell, ribbon arc, or sim seq to anchor the silhouette.")

    # 2. color_light_harmony
    pal_chk = merged_checks["palette_clash_check"]
    if not pal_chk.get("ok", True):
        prob = (pal_chk.get("problems") or [f["problem"] for f in by_rule.get("light-palette-harmony", [])] or ["light palette clash"])[0]
        _deduct("color_light_harmony", 35, "craft:palette_clash_check", prob,
                "Shift PointLight color into the primary hue family or lower brightness so it accents instead of clashing.")
    elif by_rule.get("light-palette-harmony") or pal_chk.get("warnings"):
        prob = (pal_chk.get("warnings") or [f["problem"] for f in by_rule.get("light-palette-harmony", [])])[0]
        _deduct("color_light_harmony", 25, "lint:light-palette-harmony", prob,
                "Retint the contrasting PointLight to harmonize with the dominant cool/warm palette.")
    for f in by_rule.get("grey-smoke-rocks", []):
        _deduct("color_light_harmony", 25, "lint:grey-smoke-rocks", f["problem"],
                "Warm/tint the smoke or raise lightEmission under bright/warm skies.")
    for f in by_rule.get("glow-decal-light-ground", []):
        _deduct("color_light_harmony", 20, "lint:glow-decal-light-ground", f["problem"],
                "Mute decal glow or dark-ground contrast so it does not read as a flat neon plate.")
    for f in by_rule.get("light-paints-plate", []):
        _deduct("color_light_harmony", 25, "lint:light-paints-plate", f["problem"],
                "Raise hit light height, soften saturation, or reduce brightness over light grounds.")
    for f in by_rule.get("neon-band-light-ground", []):
        _deduct("color_light_harmony", 20, "lint:neon-band-light-ground", f["problem"],
                "Narrow Neon ring band or switch to opaque ink/textured crest on light ground.")
    if len(p.get("palette") or {}) < 3:
        _deduct("color_light_harmony", 15, "structure:small_palette",
                f"palette defines only {len(p.get('palette') or {})} named color(s)",
                "Define >= 3 cohesive shadow/midtone/highlight colors in preset.palette.")

    # 3. motion_pacing_arc
    if cr_checks.get("beat_evolution") and not cr_checks["beat_evolution"].get("ok", True):
        _deduct("motion_pacing_arc", 40, "craft:beat_evolution",
                f"beat_evolution failed (motion_energy={cr_checks['beat_evolution'].get('motion_energy')})",
                "Animate silhouette transforms, sweeps, and beat choreography so 20/45/70/90% beats evolve clearly.")
    for f in by_rule.get("thin-stack", []):
        _deduct("motion_pacing_arc", 25, "lint:thin-stack", f["problem"],
                "Combine complementary layer kinds (mesh, light, trail/beam, sprite, camera/world) instead of flat sprite stacking.")
    for f in by_rule.get("frames-need-shapes", []) + by_rule.get("cut-frames-need-arc", []):
        _deduct("motion_pacing_arc", 20, f"lint:{f['rule']}", f["problem"],
                "Ensure drawable lit/arc geometry is alive and grown at every impact-frame hitstop timestamp.")
    beats_obj = p.get("beats") if isinstance(p.get("beats"), dict) else {}
    if str(p.get("tier") or "").lower() != "simple" and float(p.get("duration") or 0) >= 1.2 and len(beats_obj) < 3:
        _deduct("motion_pacing_arc", 15, "structure:few_beats",
                f"preset declares only {len(beats_obj)} named beat(s) for a {p.get('duration')}s duration",
                "Structure >= 3 clear timed beats (anticipation, release/peak, dissipation) in preset.beats.")
    has_keyframes = any(
        any(is_keys(l.get(k)) for k in ("scale", "transparency", "size", "color", "brightness", "fov", "vignette"))
        for l in layers
    )
    if layers and not has_keyframes:
        _deduct("motion_pacing_arc", 25, "structure:static_curves",
                "no animated keyframe curves found across layers",
                "Add keyframed scale/transparency/color arcs so layers build tension and break down cleanly.")

    # 4. material_shading
    for f in by_rule.get("no-flat-sticker-dissolve", []):
        _deduct("material_shading", 30, "lint:no-flat-sticker-dissolve", f["problem"],
                "Replace flat 2D dissolve_bayer_dither card/sprite with a 3D shader-eroded mesh veil (shader_erode_* + tipFade/rootFade/fresnelFade).")
    for f in by_rule.get("opaque-haze-blob", []):
        _deduct("material_shading", 30, "lint:opaque-haze-blob", f["problem"],
                "Raise haze host transparency to >= 0.88-0.95 so air distortion shimmers without reading as an opaque egg.")
    for f in by_rule.get("mismatched-cloth-skin", []):
        _deduct("material_shading", 30, "lint:mismatched-cloth-skin", f["problem"],
                "Skin cloth seq meshes with woven or feathered fabric textures instead of hard-framed geometric plates.")
    for f in by_rule.get("untextured-solid-mesh", []) + by_rule.get("untextured-neon-mesh", []):
        _deduct("material_shading", 25, f"lint:{f['rule']}", f["problem"],
                "Apply UV-matched procedural textures, surface shading, or reflectance to avoid bare plastic meshes.")
    for f in by_rule.get("realistic-pbr-style", []):
        _deduct("material_shading", 25, "lint:realistic-pbr-style", f["problem"],
                "Keep realistic_pbr Neon mesh share < 40% and avoid magic_circle_* textures.")
    for f in by_rule.get("rim-pearls", []) + by_rule.get("echo-dish", []):
        _deduct("material_shading", 15, f"lint:{f['rule']}", f["problem"],
                "Soften rim transparency (>= 0.75) and cap Neon ring echoes to avoid solid glossy blobs.")
    if cr_checks.get("opaque_smooth_blob") and not cr_checks["opaque_smooth_blob"].get("ok", True):
        _deduct("material_shading", 35, "craft:opaque_smooth_blob",
                f"opaque_smooth_blob failed (detail={cr_checks['opaque_smooth_blob'].get('min_detail')}, bands={cr_checks['opaque_smooth_blob'].get('min_lum_bands')})",
                "Break up smooth monochrome silhouettes with multi-band texture energy, Fresnel transparency, and folds.")

    # 5. actor_fx_integration
    for f in by_rule.get("no-flat-sticker-dissolve", []):
        _deduct("actor_fx_integration", 20, "lint:no-flat-sticker-dissolve",
                "flat 2D dissolve card pasted over character silhouette",
                "Wrap the character with a true 3D shader-eroded mesh veil instead of a flat 2D card.")
    for f in by_rule.get("actor-choreography-match", []):
        _deduct("actor_fx_integration", 35, "lint:actor-choreography-match", f["problem"],
                "Set booth.actorAnim (e.g. 'stealth_cloak' or 'sandwich_vanish') so the actor animates in lockstep with the stealth/vanish FX.")
    punc_chk = merged_checks["mesh_actor_puncture_check"]
    if not punc_chk.get("ok", True):
        prob = (punc_chk.get("problems") or ["cloth punctures actor torso/head capsule"])[0]
        _deduct("actor_fx_integration", 40, "craft:mesh_actor_puncture_check", prob,
                "Increase cloth.py body capsule collision margin / substeps so draped silk clears the actor torso & head (r >= 0.55).")
    if by_rule.get("dissolve-actor-anchor"):
        f = by_rule["dissolve-actor-anchor"][0]
        _deduct("actor_fx_integration", 35, "lint:dissolve-actor-anchor", f["problem"],
                "Anchor silhouette dissolve layers at center Y in [1.8, 3.6] with vertical height in [3.6, 6.8] to match the 5.2-stud actor.")
    elif not merged_checks["dissolve_alignment_check"].get("ok", True):
        prob = (merged_checks["dissolve_alignment_check"].get("problems") or ["silhouette dissolve misaligned"])[0]
        _deduct("actor_fx_integration", 35, "craft:dissolve_alignment_check", prob,
                "Center silhouette dissolve height and Y anchor directly onto the 5.2-stud actor silhouette.")
    if cr_checks.get("floating_island_check") and cr_checks["floating_island_check"].get("warnings"):
        _deduct("actor_fx_integration", 15, "craft:floating_island_check",
                cr_checks["floating_island_check"]["warnings"][0],
                "Anchor disconnected floating elements back to the actor silhouette or floor contact.")

    # 6. method_authenticity
    for f in by_rule.get("lit-puff-swarm", []):
        _deduct("method_authenticity", 30, "lint:lit-puff-swarm", f["problem"],
                "Replace multiple lit puff cards with one simulated fluid/smoke flipbook (gpusim.py).")
    for f in by_rule.get("few-giant-puffs", []) + by_rule.get("swarm-trail-hair", []) + by_rule.get("swarm-dots-too-small", []):
        _deduct("method_authenticity", 20, f"lint:{f['rule']}", f["problem"],
                "Tune particle scale, count, and trail discipline to match the chosen simulation/sakuga method.")
    if by_rule.get("no-unwanted-explosion"):
        _deduct("method_authenticity", 25, "lint:no-unwanted-explosion",
                "explosion boilerplate contradicts non-explosion vfx_category",
                "Commit fully to the non-explosion category's native methods (cloth, dissolve, water, slash, volumetric).")
    if by_rule.get("prop-silhouette-craft"):
        _deduct("method_authenticity", 20, "lint:prop-silhouette-craft",
                "primitive geometry stack used in place of sculpted VfxShell",
                "Author or reference a bespoke sculpted VfxShell in kit/vfx/shell_library.py.")
    if by_rule.get("anti-method-clutter"):
        _deduct("method_authenticity", 20, "lint:anti-method-clutter",
                "method cramming (>= 4 competing full-body overlays at origin)",
                "Practice restraint: commit to one primary method + minimal support rather than stacking competing overlays.")
    for f in by_rule.get("visual-read-intent", []):
        _deduct("method_authenticity", 15, "lint:visual-read-intent", f["problem"],
                "Declare a concise plain-English meta.visual_read (>= 15 chars) describing what a player recognizes in 0.5s.")
    for f in by_rule.get("banned-cliche-respected", []):
        _deduct("method_authenticity", 35, "lint:banned-cliche-respected", f["problem"],
                "Remove layers violating meta.uniqueness_brief.banned_cliches so the piece breaks away from recycled templates.")
    for meta_key in ("vfx_category", "art_style", "scale_tier"):
        if not p.get(meta_key):
            _deduct("method_authenticity", 5, f"metadata:missing_{meta_key}",
                    f"preset omits '{meta_key}' metadata",
                    f"Declare '{meta_key}' explicitly on the preset root.")

    fixes.sort(key=lambda item: -item["deduction"])
    overall_score = round(sum(pillars.values()) / float(len(pillars)), 1)
    grade = _score_to_grade(overall_score)
    tech_pass = (
        len(hard) == 0
        and len(v4_warn) == 0
        and all(chk.get("ok", True) for chk in merged_checks.values())
        and (cr is None or cr.get("status") == "pass")
    )
    technical_status = "pass" if tech_pass else "fail"
    visual_verdict = "requires_human_eye_test"
    vr_declared, vr_raw = _extract_visual_read(p)
    visual_read = vr_raw.strip() if (vr_declared and isinstance(vr_raw, str) and vr_raw.strip()) else None
    ub = _extract_uniqueness_brief(p)
    fp = fingerprint(p)

    disclaimer = (
        "Technical gates passed — visual quality requires human eye test."
        if tech_pass
        else "Technical gates FAILED — fix technical defects; visual quality always requires human eye test."
    )
    lines = [
        f"Creative Director v4 Critique — {label} | Technical Score: {overall_score:.1f}/100 (Grade {grade}) | Visual Verdict: {visual_verdict}",
    ]
    if visual_read:
        lines.append(f"  Visual Read: {visual_read}")
    if ub:
        b_list = ", ".join(str(x) for x in (ub.get("banned_cliches") or [])) or "none"
        lines.append(
            f"  Uniqueness Brief: metaphor={ub.get('metaphor') or '-'} | origin={ub.get('spatial_origin') or fp['spatial_origin']} | "
            f"rhythm={ub.get('rhythm_mode') or fp['rhythm_mode']} | value={ub.get('value_strategy') or fp['value_strategy']} | "
            f"banned=[{b_list}]"
        )
    lines += [
        f"  Category: {p.get('vfx_category') or 'unspecified'} | Style: {p.get('art_style') or 'unspecified'} | Scale: {infer_scale_tier(p)}",
        f"  Verdict: {disclaimer}",
        "  Pillars (Technical):",
    ]
    for k, val in pillars.items():
        lines.append(f"    - {k:22s}: {val:3d}/100")
    if fixes:
        lines.append("  Actionable Fixes:")
        for fx in fixes[:8]:
            lines.append(f"    - [{fx['pillar']}] (-{fx['deduction']}) {fx['issue']} -> {fx['suggestion']}")
    else:
        lines.append("  Actionable Fixes: none — technical gates passed; verify visual clarity with human eye test.")

    return {
        "preset": label,
        "visual_read": visual_read,
        "uniqueness_brief": ub or None,
        "fingerprint": fp,
        "vfx_category": p.get("vfx_category"),
        "art_style": p.get("art_style"),
        "scale_tier": infer_scale_tier(p),
        "craft_report": cr_path.replace(os.sep, "/") if cr_path else None,
        "technical_status": technical_status,
        "visual_verdict": visual_verdict,
        "pillars": pillars,
        "overall_score": overall_score,
        "grade": grade,
        "hard_findings": hard,
        "v4_warnings": v4_warn,
        "live_checks": live_checks,
        "fixes": fixes,
        "text": "\n".join(lines),
    }


def critique(name, craft_report_path=None, as_text=False):
    """CLI handler for `director.py critique <preset>` (JSON + concise text summary)."""
    data = critique_data(name, craft_report_path=craft_report_path)
    if data is None:
        return out("fail", f"director critique: cannot load/expand {name}", f"lune run kit vfx expand {name}")
    if as_text:
        print(data["text"])
        return 0 if data["overall_score"] >= 75.0 and not data["hard_findings"] else 1
    ok = data["overall_score"] >= 75.0 and len(data["hard_findings"]) == 0 and len(data["v4_warnings"]) == 0
    top_fix = data["fixes"][0]["suggestion"] if data["fixes"] else "visually inspect 1:1 details PNG (human eye test required)"
    return out(
        "pass" if ok else "warn",
        f"director critique {data['preset']}: technical={data['technical_status']} ({data['overall_score']:.1f}/100, Grade {data['grade']}), visual={data['visual_verdict']}, {len(data['fixes'])} fix(es)",
        top_fix,
        **data,
    )


def review_v4(name, craft_report_path=None):
    """Creative Director v4 strict AAA review: enforces all 26 taste rules + craft_gate v2 checks + 6-pillar critique."""
    data = critique_data(name, craft_report_path=craft_report_path)
    if data is None:
        return out("fail", f"director review --v4: cannot load/expand {name}", f"lune run kit vfx expand {name}")
    label = data["preset"]
    cr_path, cr = _find_craft_report(label, craft_report_path)
    all_findings = data["hard_findings"] + data["v4_warnings"]
    broken_by_rule = {}
    for f in all_findings:
        broken_by_rule.setdefault(f["rule"], []).append(f)

    live_checks = data["live_checks"]
    cr_checks = {c["name"]: c for c in ((cr or {}).get("checks") or [])}
    merged_checks = dict(live_checks)
    merged_checks.update(cr_checks)

    def _axis(axis_id, title, lint_ids, craft_ids, eye_prompt):
        issues = []
        for rid in lint_ids:
            for f in broken_by_rule.get(rid, []):
                issues.append(f"[lint:{rid}] {f['problem']}")
        for cid in craft_ids:
            chk = merged_checks.get(cid)
            if chk and not chk.get("ok", True):
                probs = chk.get("problems")
                detail = probs[0] if isinstance(probs, list) and probs else json.dumps(chk)[:160]
                issues.append(f"[craft:{cid}] {detail}")
        status = "fail" if issues else ("pass_auto_pending_eye" if cr is not None else "pass_static_pending_render")
        return {"id": axis_id, "title": title, "status": status, "issues": issues, "eye_check": eye_prompt}

    rubric = [
        _axis(
            "silhouette_craft",
            "1. Silhouette Craft & Curvature",
            ("plain-square-dissolve-card", "square-water-tile", "ground-plate", "no-unwanted-explosion",
             "cloth-peel-nonflat", "prop-silhouette-craft", "anti-method-clutter"),
            ("hard_rect_edge", "seq_flatness_check"),
            "Inspect 1:1 details PNG: sculpted hero props, curved cloth folds, zero rectangular boxes or method clutter.",
        ),
        _axis(
            "color_light_harmony",
            "2. Color & Light Harmony",
            ("light-palette-harmony", "grey-smoke-rocks", "glow-decal-light-ground", "light-paints-plate", "neon-band-light-ground"),
            ("palette_clash_check",),
            "Confirm key/rim lights reinforce the dominant palette without unintended complementary color clashes.",
        ),
        _axis(
            "motion_pacing_arc",
            "3. Motion & Pacing Arc",
            ("thin-stack", "frames-need-shapes", "cut-frames-need-arc"),
            ("beat_evolution",),
            "Verify Beat 1 -> 2 -> 3 -> 4 silhouette transformation flows organically with zero frozen cards.",
        ),
        _axis(
            "material_shading",
            "4. Material & Shading Realism",
            ("opaque-haze-blob", "mismatched-cloth-skin", "untextured-solid-mesh", "untextured-neon-mesh",
             "realistic-pbr-style", "rim-pearls", "echo-dish", "no-flat-sticker-dissolve"),
            ("opaque_smooth_blob",),
            "Inspect folds/Fresnel/specular: 3D shader-eroded veils, woven fabric creases, clear Glass/haze, zero flat stickers.",
        ),
        _axis(
            "actor_fx_integration",
            "5. Actor & World Integration",
            ("actor-choreography-match", "dissolve-actor-anchor", "no-flat-sticker-dissolve"),
            ("mesh_actor_puncture_check", "dissolve_alignment_check", "floating_island_check"),
            "Confirm cloth clears the actor torso/head capsule, stealth animates the actor, and 3D veils frame the 5.2-stud actor cleanly.",
        ),
        _axis(
            "method_authenticity",
            "6. Method Authenticity",
            ("lit-puff-swarm", "few-giant-puffs", "swarm-trail-hair", "swarm-dots-too-small",
             "no-unwanted-explosion", "prop-silhouette-craft", "anti-method-clutter", "visual-read-intent",
             "banned-cliche-respected"),
            (),
            "Confirm every method matches the category authentically with restraint and zero boilerplate shortcuts.",
        ),
    ]
    failed_axes = [ax["id"] for ax in rubric if ax["status"] == "fail"]
    ok = len(failed_axes) == 0 and len(all_findings) == 0 and (cr is None or cr.get("status") == "pass")
    technical_status = "pass" if ok else "fail"
    visual_verdict = "requires_human_eye_test"
    os.makedirs(os.path.join("build", "vfx", "director"), exist_ok=True)
    critique_path = os.path.join("build", "vfx", "director", f"{label}.v4.critique.json")
    doc = {
        "schema": 1,
        "director_version": 4,
        "preset": label,
        "visual_read": data["visual_read"],
        "technical_status": technical_status,
        "visual_verdict": visual_verdict,
        "vfx_category": data["vfx_category"],
        "art_style": data["art_style"],
        "scale_tier": data["scale_tier"],
        "overall_score": data["overall_score"],
        "grade": data["grade"],
        "pillars": data["pillars"],
        "craft_report": cr_path.replace(os.sep, "/") if cr_path else None,
        "lint_findings": all_findings,
        "rubric": rubric,
        "failed_axes": failed_axes,
        "fixes": data["fixes"],
    }
    with open(critique_path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")

    md_lines = [
        f"# Director v4 Technical Craft Review — {label}",
        "",
    ]
    if data["visual_read"]:
        md_lines.append(f"- **Visual Read Intent:** {data['visual_read']}")
    md_lines += [
        f"- **Technical Status:** `{technical_status}` ({data['overall_score']:.1f}/100, Tech Grade {data['grade']})",
        f"- **Visual Verdict:** `{visual_verdict}` — {'Technical gates passed — visual quality requires human eye test.' if ok else 'Fix technical defects first; visual quality always requires human eye test.'}",
        f"- Category: `{data['vfx_category'] or 'unspecified'}` | Style: `{data['art_style'] or 'unspecified'}` | Scale: `{data['scale_tier']}`",
        f"- Rules enforced: `{len(load_rules())}` | Strict findings: `{len(all_findings)}`",
        f"- Craft report: `{cr_path.replace(os.sep, '/') if cr_path else 'none (static geometry checks ran live)'}`",
        "",
        "## 6-Pillar Technical Craft Rubric",
    ]
    for ax in rubric:
        score_val = data["pillars"].get(ax["id"], 100)
        md_lines.append(f"- **{ax['title']}** (`{ax['status']}`, {score_val}/100): {ax['eye_check']}")
        for iss in ax["issues"]:
            md_lines.append(f"  - DEFECT: {iss}")
    md_path = os.path.join("build", "vfx", "director", f"{label}.v4.review.md")
    with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(md_lines) + "\n")

    return out(
        "pass" if ok else "fail",
        f"director review --v4 {label}: technical={technical_status} ({data['overall_score']:.1f}/100, Grade {data['grade']}), "
        f"visual={visual_verdict}, {len(failed_axes)}/6 failed axis(es), {len(all_findings)} strict v4 finding(s)",
        data["fixes"][0]["suggestion"] if data["fixes"] else f"Technical gates passed — visually inspect 1:1 details PNG against {md_path.replace(os.sep, '/')}",
        director_version=4,
        visual_read=data["visual_read"],
        technical_status=technical_status,
        visual_verdict=visual_verdict,
        overall_score=data["overall_score"],
        grade=data["grade"],
        pillars=data["pillars"],
        rubric=rubric,
        failed_axes=failed_axes,
        findings=all_findings,
        fixes=data["fixes"],
        craft_report=cr,
        review=md_path.replace(os.sep, "/"),
        critique=critique_path.replace(os.sep, "/"),
    )


def main(argv):
    if not argv:
        return out("fail", "director: learn | coverage | families | originality | concept [--seed N] | motion-plan [--archetype <id>|--list] [--seed N] | suggest [--count N] | new <name> --idea \"...\" | check <name> | lint [--v4] <name> | critique <name> [--craft-report <json>] [--text] | calibrate | bisect <name> <check> [--view v] | round <name> [--force] | review [--v3|--v4] <name>", "lune run kit vfx director learn")
    cmd, rest = argv[0], argv[1:]
    if cmd == "learn":
        return learn()
    if cmd == "coverage":
        return coverage()
    if cmd == "families":
        return families()
    if cmd == "originality":
        return originality()
    if cmd == "concept":
        seed_val = int(rest[rest.index("--seed") + 1]) if "--seed" in rest and rest.index("--seed") + 1 < len(rest) else None
        return concept(seed=seed_val)
    if cmd == "motion-plan":
        arch = rest[rest.index("--archetype") + 1] if "--archetype" in rest and rest.index("--archetype") + 1 < len(rest) else None
        seed_val = int(rest[rest.index("--seed") + 1]) if "--seed" in rest and rest.index("--seed") + 1 < len(rest) else None
        list_flag = "--list" in rest
        return motion_plan(archetype=arch, seed=seed_val, list_all=list_flag)
    if cmd == "suggest":
        cnt = int(rest[rest.index("--count") + 1]) if "--count" in rest and rest.index("--count") + 1 < len(rest) else 5
        return suggest(count=cnt)
    if cmd == "new":
        idea = rest[rest.index("--idea") + 1] if "--idea" in rest and rest.index("--idea") + 1 < len(rest) else ""
        return new(rest[0] if rest else "", idea)
    if cmd == "check":
        return check(rest[0] if rest else "")
    if cmd == "lint":
        strict_v4 = "--v4" in rest
        pos = [a for a in rest if not a.startswith("--")]
        return lint(pos[0] if pos else "", strict_v4=strict_v4)
    if cmd == "critique":
        as_text = "--text" in rest
        cr_path = rest[rest.index("--craft-report") + 1] if "--craft-report" in rest and rest.index("--craft-report") + 1 < len(rest) else None
        skip_vals = {cr_path} if cr_path else set()
        pos = [a for a in rest if not a.startswith("--") and a not in skip_vals]
        return critique(pos[0] if pos else "", craft_report_path=cr_path, as_text=as_text)
    if cmd == "calibrate":
        return calibrate(evidence_only="--evidence-only" in rest)
    if cmd == "bisect":
        view = rest[rest.index("--view") + 1] if "--view" in rest and rest.index("--view") + 1 < len(rest) else "hero"
        return bisect(rest[0] if rest else "", rest[1] if len(rest) > 1 else "strike_snap", view)
    if cmd == "round":
        return round_(rest[0] if rest else "", "--force" in rest)
    if cmd == "review":
        v4 = "--v4" in rest
        v3 = "--v3" in rest
        cr_path = rest[rest.index("--craft-report") + 1] if "--craft-report" in rest and rest.index("--craft-report") + 1 < len(rest) else None
        skip_vals = {cr_path} if cr_path else set()
        pos = [a for a in rest if not a.startswith("--") and a not in skip_vals]
        target = pos[0] if pos else ""
        if v4:
            return review_v4(target, craft_report_path=cr_path)
        return review_v3(target, craft_report_path=cr_path) if v3 else review(target)
    return out("fail", f"director: unknown command {cmd}", "lune run kit vfx director learn")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
