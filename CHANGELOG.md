# Changelog

## [5.0.0] — AAA Shaders, 180° Cinema Motion Blur, Blender 5.2 Hero Shells, RTX 5070 Volumetrics & Director v7

### Added
- **AAA Custom Fragment Shaders, Soft Shadows, Screen-Space Refraction & Cinema Motion Blur (`kit/vfx/player/curves.js`, `post.js`, `player.js`, `layers/sprite.js`, `layers/world.js`, `parity_spec.json`, `parity_gate.py`, `src/kit/VfxTech.luau`, `VfxStage.luau`, `src/kit/vfx/StageMesh.luau`, `StageEmitter.luau`, `StageHelpers.luau`, `ValidateSchema.luau`, `ValidateMesh.luau`):**
  - **1:1 JS <-> Luau AAA Shader & Motion Contract (`< 1e-4` parity):** `uvDistort` (scrolling curl-noise UV distortion), 2–4 stop `colorRamp` LUT, `alphaCutout` (crisp hard-edge / burning-edge dissolve), opaque depth pre-pass `depthFade` (soft intersection against scene geometry), `refract` (half-res `HalfFloatType` screen-space distortion pass in Three.js; Roblox `Enum.Material.Glass` `Transparency=0.96`), studio PCF soft shadows (`PCFSoftShadowMap`), 2nd-order `spring` (`VfxTech.stepSpring` <-> `curves.js`) & `breathe` secondary motion, and `evalCatmullRom3` continuous camera splines (`pathMode: "catmull"`, waypoint `roll`, `handheld`, `rackFocus`).
  - **True 3D Interlocking Articulated Links (`shape: "links"`):** InstancedMesh (Three.js) / pooled `VfxShells` MeshPart assembly (`StageEmitter.buildLinksAssembly` + `VfxTech.chainLinks` in Luau) placing alternating 90°-twisted 3D forged links with Bishop frames along baked 3D Verlet spine polylines (`chain_whip_spine.json`).
  - **Upgraded Volumetric Sprites, Trails, Beams & Anisotropic Swarms:** `SpriteLayer` (`depthFade`, 3D hemisphere+rim `litSmoke`, `flowBlend` flipbook crossfade, `emitAlong` polyline wake emitters); `TrailLayer` v2 (per-vertex `aColor` color-over-length, Catmull-Rom `subdiv`, AAA shaders); `BeamLayer` v2 (color-over-length, 20 Hz `boltJitter`, AAA shaders); `SwarmLayerBase` v2 (velocity-stretched tapered anisotropic spark needles for `orientVelocity` + `stretch` and upgraded `floor.onBounce` sub-sparks).
  - **Cinema Shutter Sub-Frame Motion Blur (`--subframes`, `--shutter`):** linear-HDR sub-frame accumulation (`rtAccum` before bloom & ACES in `post.js`, wired through `showcase.py --subframes 6 --shutter 0.30..0.32`).
- **Blender 5.2 Headless Sculpt Pipeline (`kit/vfx/blender_sculpt.py` [NEW]) & Spline-Skinning v2 (`kit/vfx/spline_skin.py`):**
  - Sculpted, beveled, UV-clamped `[0, 1]`, and exported **8 museum-grade hero VFX shells** (`degenerate_tris == 0`, expanding `assets/effects/_shells.json` from `56` to **`64` shells**, with deterministic `--no-blender` fallback): `chain_link_forged`, `leviathan_head_v2`, `cathedral_rose_3d`, `dimensional_rift_jaws_a`/`b`/`c`, `sakuga_smear_arc_heavy`, and `sakuga_petal_shard`.
  - Upgraded `leviathan_continuous_body.json` v2 (sculpted dorsal ridge fin plates, ventral keel, pectoral crest flares + `leviathan_continuous_body_socket.json` locked to `leviathan_head_v2`) and added `leviathan_mane_ribbons.json` (dual flowing energy-mane ribbons) + `chain_whip_spine.json` (60-frame 28-node Verlet whip spine, `4.95x` tip whip amplification) — **`12`** living/physics/spline/spine caches across **`27`** `assets/effects/seq/*.json` files.
- **RTX 5070 CUDA Volumetric Flipbooks & Shader Utility Maps (`kit/vfx/v5_volumetrics.py` [NEW]):**
  - Baked **4 `1024×1024` (`8×8`, 64-frame) MacCormack GPU volumetric flipbooks** (`gpu_sumi_ink_plume`, `gpu_forge_fire_burst`, `gpu_shockwave_dust_ring`, `gpu_plasma_vortex_wisp`) and **4 `1024×1024` shader utility maps** (`flow_curl_seamless`, `sakuga_slash_erosion`, `refract_ripple_normal`, `anisotropic_spark_streak`) — all 8 verified by `textures.py --check` (`cell_border == 0.0`) and registered in `assets/effects/_textures.json` (**`229`** registered textures + 6 Sobel PBR `_n`/`_r` pairs).
- **Climax-Aware Studio Plates, Comparison Exporter, Craft Gate v4 & Creative Director v7 (`35/35` Rules):**
  - `studio_plate.py` adds `select_climax_hero_frame()` (weighting `meta.storyboard` Act III/IV climax beats + motion energy) and `studio_plate.py compare` for clean side-by-side **v4.5 vs v5.0** comparison plates.
  - `craft_gate.py` v4 reports non-breaking `color_temperature_richness`, `motion_flow_continuity`, and `silhouette_layering_depth` diagnostics; `director.py` v7 adds **Rule #34 (`shader-flow-and-depth`)** and **Rule #35 (`secondary-motion-and-smear`)** (**`35/35`** taste rules total).
- **4 Flagship v5.0 AAA Complex Masterworks (`100.0/100 Grade S`, `35/35` lint `0` warnings, `0%` Neon, zero R6 rig, `vcr` `2.801–6.805`):**
  - Re-forged `astral_leviathan_coil` v3, `crimson_chain_sovereign` v2, and `singularity_cathedral_collapse` v2, plus brand-new pure-sakuga showcase **`void_iaido_eclipse`** (`vcr=6.805`, `0` explosions/magic rings/decals).
  - Portfolio reaches **`73` verified presets**, **`40` distinct structural signatures**, **`64` registered static `VfxShells`** (`56/56` procedural + `8` Blender 5.2 hero shells, `0` degenerate tris), **`229` registered procedural/volumetric textures** (+ 6 PBR `_n`/`_r` pairs), **`9/9` Clean Reset families**, **`35/35` Director v7 rules**, and **`88/91` proven owner methods**.

## [4.5.0] — Cinema Rendering, Continuous Spline-Skinning, PBR Maps, Creative Direction v6 & 4-Act Masterworks

### Added
- **Cinema-Grade Browser Renderer & 1:1 Roblox Parity (`kit/vfx/player/post.js`, `player.js`, `layers/impact.js`, `src/kit/VfxTech.luau`, `src/kit/vfx/StageMesh.luau`, `StageHelpers.luau`, `Validate*.luau`, `parity_spec.json`, `parity_gate.py`):**
  - **3-level pyramid mipmap bloom** (`post.js`) producing silky exponential highlight falloff without blocky single-radius halo bands.
  - **Wet-obsidian planar floor reflections** (`post.js` + `player.js`) mirrored vertically across the studio ground plane on `studio_dark` / `studio_light` cycloramas.
  - **Colored Fresnel `rimLight`** (`{ color, intensity, power? }` on `mesh` layers) implemented in Three.js (`player.js`) and Roblox Luau (`StageMesh.evalRimLight`) with strict schema validation (`ValidateMesh.luau`).
  - **Radial chromatic dispersion (`chroma`)** on `impact` and `screen` layers (`impact.js` + `post.js` + `ValidateScreen.luau`) for kinetic hit-stop impact frames.
  - **Automatic PBR `normalMap` / `roughnessMap` binding** across Three.js (`showcase.py` bundling `normalUrl`/`roughnessUrl` -> `player.js` binding) and Roblox Luau (`StageHelpers.resolveCompanionMapIds` resolving companion `NormalMap` / `RoughnessMap` on `SurfaceAppearance`).
  - **Arc-length `VfxTech.spline` (`arcLength: true` 256-point LUT) & world-unit `VfxTech.chain` (`spacing` studs + `syncEnd: true`)** eliminating curve-speed bunching and chain-link clipping across JS and Luau (`kit/test/spec/vfx_v4_complex.spec.luau`, `kit/test/python/test_vfx_v4_complex_parity.py`).
- **Continuous Spline-Skinning & Sobel PBR Companion Maps (`kit/vfx/spline_skin.py`, `kit/vfx/pbr_maps.py`):**
  - `kit/vfx/spline_skin.py` bakes zero-NaN, zero-degenerate continuous tubular vertex-animated `seq` caches with parallel-transport Bishop frames and welded seam normals: `assets/effects/seq/leviathan_continuous_body.json` (plus companion head-socket track `leviathan_continuous_body_socket.json`) and `assets/effects/seq/calligraphy_brush_sweep.json` (bringing total living/physics/spline-skin caches to **10**, across **25** `assets/effects/seq/*.json` files).
  - `kit/vfx/pbr_maps.py` generates **6 Sobel normal + roughness PBR map pairs** (`*_n.png` + `*_r.png` for `basalt_volcanic_crust`, `forged_ember_chain`, `kintsugi_gold_veins`, `leviathan_scales_gold`, `orrery_brass_engravings`, `stained_shatter_glass`) registered in `assets/effects/_textures.json` (**222** registered procedural textures total).
- **Creative Direction v6 (`kit/vfx/director.py`):**
  - Adds 6 reusable `MOTION_ARCHETYPES` and `director.py motion-plan [--archetype <id>|--list] [--seed N]` generating structured 4-act causal storyboards.
  - Adds **Rule #33 (`causal-story-coherence`, `33/33` taste rules total, non-blocking `"warning"` severity)** auditing `tier: "complex"` presets for 4-act `meta.storyboard` causal metadata (`cause`, `motion_intent`, `focal_subject`) and flagging unmotivated stationary hero mesh props.
- **4 Flagship 4-Act Complex Masterworks (`100.0/100 Grade S`, `33/33` lint `0` warnings, `0%` Neon, zero R6 rig, 1-of-1 unique signatures):**
  - `astral_leviathan_coil` (re-directed with continuous spline-skinned serpent body + calligraphy brush awakening), `shattered_mirror_dimension` (re-lit with iridescent refracted prism shards + burn-edge void rift), `crimson_chain_sovereign` (new: 3 molten burn-edge spatial rifts unleashing continuous forged-iron chain whips + anvil spark cascade), and `singularity_cathedral_collapse` (new: Gothic stained-glass rose window collapsing into a pitch-black Gargantua singularity + orbiting stained-glass shards + twin relativistic polar jets).
  - Portfolio reaches **72 verified presets**, **39 distinct structural signatures**, **56/56 degenerate-free static `VfxShells`**, **222 registered procedural textures** (+ 6 Sobel PBR normal/roughness pairs), **9/9 Clean Reset families**, **33/33 Director rules**, and **88/91 proven owner methods**.

## [4.0.0] — Complex Multi-Act Engine: Hierarchy, Splines, 3D Swarms, Shaders & Physics Bakes

### Added
- **1:1 Hierarchical Rigging, Splines & Chains (`src/kit/VfxTech.luau`, `VfxStage.luau`, `kit/vfx/player/player.js`, `kit/vfx/player/curves.js`):**
  - Topological `parent` / `localOffset` attachment rigging plus `#<layer_name>` socket bindings for Beams, Lights, and Trails.
  - `VfxTech.spline` (Catmull-Rom with twist-free Bishop frames and banking) and `VfxTech.chain` (articulated multi-link sweeps).
  - `SwarmLayer` 3D sculpted `shell` instancing (`shell` + 3D `tumble` + `floor.onBounce` sub-bursts) and `SpriteLayer` vector `field` / `curl` advection.
  - Fragment-shader `erodeEdge` burn-edge dissolve (`{ width, color, boost }`) and thin-film `iridescence` (`{ strength, shift, fresnel }`) parity-validated across JS and Luau.
- **Physics `seq` Bakes, 56 Static `VfxShells` & 222 Procedural Textures:**
  - `kit/vfx/physics_bake.py` adds 3 baked physics `seq` caches (`leviathan_body_slither`, `mirror_monolith_shatter`, `chain_whip_lash`).
  - `kit/vfx/shell_library.py` expands to **56/56** degenerate-free static `VfxShells` (`leviathan_dragon_head`, `leviathan_spine_seg`, `chain_link_spiked`).
  - `kit/vfx/v4_bakers.py` adds 8 complex material textures (bringing `assets/effects/_textures.json` to **222** entries).
- **Complex Tier Gate, Dynamic Studio Camera Paths & Director Rule #32:**
  - `kit/cmd/content.luau` adds `isOriginalComplexTier` allowing original `tier: "complex"` multi-act creations up to 44 curated layers; `showcase.py` + `player.js` support cinematic `booth.viewDefs.hero.path` camera curves (auto-disabling turntable `orbit=0` when a hero path is active).
  - `kit/vfx/director.py` adds **Rule #32 (`multi-act-hierarchy-craft`)** and `kit/vfx/craft_gate.py` adds v4 hierarchy / shader / swarm / camera-path craft signals.

## [3.3.0] — Living-Motion Animation Engine, Baked Vertex-Deform `seq` & 33.3 fps Pro Studio

### Added
- **1:1 Cross-Engine Non-Linear Animation Engine (Luau `VfxStageMath.luau` / `VfxTech.luau` / `VfxStage.luau` <-> JS `curves.js` / `player.js` / `world.js` / `pov.js`):**
  - 18 shared easing curves (`evalEase`: `linear`, `quadIn/Out/InOut`, `cubicIn/Out/InOut`, `expoIn/Out/InOut`,
    `backIn/Out`, `elasticOut`, `bounceOut`, `snap`, `anticipate`, `settle`, `smooth`) verified within `1e-4` across
    JS and Luau (`kit/test/python/test_vfx_animation_parity.py`, `kit/test/spec/vfx_animation_curves.spec.luau`).
  - Per-keyframe easing (`[u, value, easeName]`, leaving-ease primary with arrival fallback) across `numAt`, `vecAt`,
    `vec2At`, and `colorAt`, preserving numeric 3rd entries on `numAt` as envelope jitter.
  - Animated 3D `mesh.rotate` keyframe curves, `VfxTech.orbit` (expanding `{ radius, height, turns, phase?, tilt?,
    bank?, ease?, keys? }` into tangent-banked 3D spiral paths), dynamic `Beam` (`color` over `u`, animated `curve`
    via `vec2At`, `fromMove`/`toMove` scaled endpoint motion before wall clamp), `Decal` `spin` (scalar, vec3, or
    eased speed curve integrated via `spinAngle`), and `stepSeqMesh` smooth seam-normal welding (`weldSeamNormals`)
    for crease-free closed living `seq` meshes.
- **Living Vertex-Deforming Mesh Sequence Baker (`kit/vfx/living_seq.py`):** bakes 5 smooth, zero-NaN,
  zero-degenerate multi-frame `30 fps` `shape: "seq"` vertex-animation caches under `assets/effects/seq/` compatible
  1:1 with both Three.js `pov.js` and Roblox `VfxMesh.luau` (`EditableMesh`): `kintsugi_shards_mend` (45f 10-shard
  radial shatter + magnetic snap mend), `butterfly_wing_flap` (36f `+48°/-30°` hinged swallowtail wingbeats with
  wingtip phase-lag flex), `ferrofluid_spikes_surge` (48f mirror-flat liquid pool -> capillary ripples -> 13 magnetic
  Rosensweig spikes -> flat collapse), `jelly_bell_swim` (42f peristaltic bell contraction + whipping oral skirt), and
  `aurora_curtain_billow` (48f multi-harmonic polar-wind billowing curtain drapery).
- **Zero-Stutter `33.3 fps` (`30 ms` Exact) Pro Studio Capture, 8-Beat Motion Strip, Craft Gate v3 & Director Rule #31:**
  - `kit/vfx/studio_plate.py` & `kit/vfx/showcase.py` upgrade Pro Studio Hero GIFs to exact `30 ms` per frame
    (`33.333 fps` via `33 fps` capture — zero GIF centisecond quantization stutter), `60 fps` H.264 `.mp4` export,
    `--studio-fps` CLI override (legacy non-studio `--fps 24` untouched), and `build_motion_strip` emitting an 8-frame
    sequential `<preset>_motion_strip.png` alongside every studio plate.
  - `kit/vfx/craft_gate.py` v3 adds `check_animation_dynamics` (`velocity_contrast_ratio`, `peak_motion_delta`,
    `onset_snap_energy`) flagging flat linear-statue motion (`ratio < 1.80`) when presets lack easing, `seq`
    deformation, or animated `rotate`/`orbit`.
  - `kit/vfx/director.py` adds Rule #31 (`animation-craft-alive`, **31/31** rules total, non-blocking `"warning"`
    severity for legacy CI compatibility) auditing hero mesh/beam layers for non-linear easing, living orientation/path
    or `seq` deformation, and staggered beat arrival.
- **6 Flagship Living-Motion Rebuilds (12 Principles of Animation, `100.0/100 Grade S`, `31/31` lint 0 warnings):**
  re-animated `kintsugi_porcelain_bloom`, `celestial_orrery_alignment`, `aurora_prism_ribbons`,
  `clockwork_monarch_metamorphosis`, `ferrofluid_crown_surge`, and `abyssal_jelly_bloom` (`velocity_contrast_ratio`
  `2.085`–`3.609`, `0%` Neon, zero R6 rig, `68` verified presets, `53/53` sculpted shells, `214` registered textures,
  `35` distinct signatures, `9/9` Clean Reset families, `88/91` proven owner methods).

## [3.2.0] — VFX Architecture, Parity, Pooling & GPU Volumetric Sims

### Added
- **Browser-to-Roblox parity contract & Studio parity runner:** `kit/vfx/parity_spec.json`, `kit/vfx/parity_gate.py`,
  `lune run parallax vfx parity`, and `lune run parallax vfx studio-parity` (`kit/vfx/studio_parity.py`) with paired
  frame SSIM/luminance/p95/clip checks, diff strips, looping side-by-side Browser-vs-Studio GIFs, and `--calibrate`
  ACES/Bloom adjustment advice. `kit/vfx/player/player.js` runs `strictParity` by default (suppressing mesh vertex
  alpha, MeshLayer `AdditiveBlending`, and untextured-surface `TextureID` alpha).
- **Pro Studio Presentation Mode v2 (`--studio`, `--orbit`, `--studio-gallery`) & ArtStation Plate Exporter (`kit/vfx/studio_plate.py`):**
  `kit/vfx/player/player.js` adds infinite obsidian `studio_dark` (ultra-subtle `0.024` radial hairline floor grid)
  and architectural warm-grey `studio_light` cycloramas, PBR satin reflective studio floors with zero horizon seam,
  dual cool-key + warm-fill studio softbox PMREM reflections, UV-seam-preserving `smoothShellNormals` (`vn` normal
  welding for smooth curved chrome, porcelain, brass, and glass), `antialias: true` on `?studio=1`, zero-rig pure-VFX
  capture (`?studio=1&noactor=1`), smooth ease-in-out horizontal turntable camera orbit (`?orbit=<deg>`), and
  `booth.stage: "studio"` + `booth.sky` (`night`, `day`, `overcast`, `sunset`, `studio_dark`, `studio_light`)
  parity-locked across `parity_spec.json`, `parity_gate.py`, and `src/kit/vfx/ValidateSchema.luau`.
  `kit/vfx/showcase.py --studio --orbit 14` and `kit/vfx/studio_plate.py gallery` / `showcase.py --studio-gallery`
  emit borderless full-bleed `960x540` `24fps` `loop=0` Hero GIFs, `2400x1350` matte `#090b10` ArtStation Breakdown
  Plates (pulling `meta.uniqueness_brief.metaphor` into the editorial header, 5 vivid non-background palette swatches
  with hex codes, pure-VFX 16:9 hero panel with zero overlays, and `01 · ONSET` / `02 · CLIMAX` / `03 · RESOLVE` /
  `04 · STUDIO LIGHT` captions strictly below each frame), `2400x1080` (3x2) and `2400x1500` (3x3) portfolio gallery
  contact sheets, and optional `1280x720` H.264 `.mp4`.
- **Multi-POV parity, stage arenas, fight reels & 1-command Night + Daylight showcase:** `edgeFade`, `povTilt`, and
  `groundLift` implemented identically across Three.js and Roblox Luau (`VfxStage`); cinema-clean showcase mode
  (`?clean=1` / `booth.hideMarkers`) with 6 `booth.stage` arenas (`clean`, `combat`, `duel`, `colossal_scale`,
  `wall_test` concrete obstacle wall with `raycast: true` beam clamping and vertical wall-normal decals, `studio`);
  `lune run parallax vfx showcase <preset> --clean --skies night,day` (`kit/vfx/showcase.py` + `gif_showcase.py`)
  automating gates, strict `seq`/`fields`/`points`/`fractures` bundling, 4-POV + Daylight recording, `look_gate`,
  looping GIFs, 4-beat collages, and Night-vs-Daylight plates; plus `kit/vfx/sequence_showcase.py` for continuous
  chained multi-skill combat fight reels with post-record state-leak auditing.
- **53 canonical degenerate-free sculpted static `VfxShells` with smooth welded `vn` normals (OBJ / GLB / binary FBX + Rojo & Open Cloud sync):**
  `kit/vfx/shell_library.py` exports all 53 double-sided UV-`[0, 1]` combat, environmental, and museum-grade
  sculptural shells with area-weighted UV-seam-welded `vn` normals (`--format obj|glb|fbx|all`, including
  `orrery_armillary_rings`, `kintsugi_vessel_shards`, `aurora_curtain_ribbon`, `clockwork_butterfly_wing`,
  `basalt_hex_pillars`, `mycelium_canopy_cluster`, `marionette_crossbar_3d`, `glitch_rift_shard`, `abyssal_jelly_bell`,
  `ferrofluid_spike_crown`, and `cathedral_rose_window`, with `degenerate_tris == 0` enforced in `verify_registry()` so
  lit `Glass`/`SmoothPlastic` domes never emit `NaN` pole normals), `kit/engines/roblox/vfx/manifest.py` emits Rojo
  7-valid `src/vfx/VfxShells.model.json` (mounted at `ReplicatedStorage.VfxShells` in `default.project.json`, with
  `--verify-ids` and `--strict-publish`), `kit/cmd/upload.luau` discovers `build/shells/*.fbx` and auto-syncs
  `assets/effects/_shells.json` + `VfxShells.model.json`, and `src/kit/Vfx.luau` / `kit/vfx/booth.luau` auto-bind
  `ReplicatedStorage.VfxShells`.
- **Zero-GC runtime pooling, 4-tier LOD, `VfxImpactV2`, `VfxInteract` & `VfxSequence`:** `src/kit/VfxPool.luau` +
  `VfxShells.luau` + `VfxStage.luau` pool `Part`, `Attachment`, `ParticleEmitter`, `PointLight`, `Beam`, and per-shell
  `MeshPart` clones with rolling FPS EMA + distance LOD (`hero` 60 Hz, `mid` 30 Hz, `low` 15 Hz, `culled` 0 Hz via
  `VfxPool.shouldStep`) and multi-caster stress tests (`kit/test/spec/vfxstress.spec.luau`). `VfxImpactV2` adds a single
  shared `PostStack`, anime/manga `impactMode` variants (`bw_ink`, `invert`, `flash`, `slash_split`), world-projected
  `speedLines`, and LOD-gated Glass `distortion`; `VfxInteract` wires `raycast`/`onHit` wall-clamping beams,
  `alignNormal` decals/craters, and `groundConform` meshes/trails; `StageDebris` adds toon-outlined Yutapon cubes
  (`debris.style: "yutapon"`); and `src/kit/VfxSequence.luau` (`Vfx.playSequence` + `kit/test/spec/vfxsequence.spec.luau`)
  chains timed multi-preset combat sequences with zero leaked handles/PostStack holders and `VfxPool` reuse tracking.
- **Creative Director v4, `craft_gate.py` v2, parity-safe `animepass.py`, `recipes.py` & 214 procedural textures:**
  `kit/vfx/director.py` runs 30 taste & discipline rules (including Rule #30 `banned-cliche-respected`), 6-pillar
  `review --v4` + `critique` scoring, `families` (`9/9` Clean Reset families covered), `originality` template-fatigue
  telemetry, `concept [--seed N]` divergent non-template brief generation, and `coverage`/`suggest` across 5 scale
  tiers, 5 art styles, and 14 gameplay roles; `kit/vfx/craft_gate.py` v2 runs 8 rendered-frame and structural checks
  (with artistic intent awareness for `digital_glitch`/`rgb_chromatic` and `negative_space_void`); `kit/vfx/animepass.py`
  emits stepped cel/outline stylization with zero banned `erode` keys; `kit/vfx/recipes.py` supplies restrained
  family builders; and `shader_bake.py`, `family_bakers.py`, `expanded_bakers.py`, `original_bakers.py`,
  `frontier_bakers.py`, `masterpiece_bakers.py`, `style_textures.py`, `magic_textures.py`, `archetype_textures.py`,
  and RTX CUDA `combat_sim_textures.py` register **214 procedural textures** in `assets/effects/_textures.json`.
- **GPU CUDA volumetric `sim_fx`, 3D water/liquid, baked physics/Geonodes caches & `look_gate`:** `kit/vfx/sim_fx.py`
  supports PyTorch CUDA (`--gpu` bridging to `gpusim.py`, proven on NVIDIA RTX GPUs) with deterministic CPU fallback,
  outputting normal maps plus 5-direction `lit_variant` flipbooks (`top`/`left`/`right`/`back`/`front`).
  `kit/vfx/water.py --v3` and `kit/vfx/liquid.py --v3` delegate to `sim_fx` for breakaway crest spray and 3D radial
  liquid crown meshes + 4-yaw Fresnel/specular impostors. Seven baked simulation/procedural caches (`sand.py`,
  `cloth.py`/`pbd.py`, `soft.py`, Blender 5.2.2 LTS `geonodes.py` ripple + scatter, `points.py` + `field.py`) and 2 real
  `fracture.py` Voronoi slabs ship under `assets/effects/{seq,points,fields,fractures}/`. `kit/vfx/look_gate.py` guards
  Night and Daylight recordings against whiteout, low contrast, and saturation-burn / pastel washout.
- **Simple Combat Fast-Track & per-preset VFX clocks:** declaring `"tier": "simple"` bypasses multi-beat `sceneGate`,
  `methodsGate`, and `stagesGate` in `kit/cmd/content.luau` while keeping `VfxValidate`, `parityGate`, caps, and
  `look_gate` active; `lanecheck.py --per-preset` keeps expired VFX clocks from blocking unrelated presets.
- **Engine-neutral VFX core seam:** `kit/core/vfx/ir.py` (`schema: 1` neutral IR with zero Roblox identifiers), cleanly
  separating core VFX validation/parity/shells from Roblox target emitters in `kit/engines/roblox/vfx/`.
- **68-preset multi-style, Clean Reset, Pro Studio & Masterpiece Collection VFX portfolio (100% original, MIT-safe):**
  spans **5/5 scale tiers**, **5/5 art styles**, **14/14 gameplay roles**, **18/18 layer kinds**, **9/9 Clean Reset
  families**, **88/91 proven owner methods**, and **35 distinct structural signatures** — including the 6-piece
  Masterpiece Collection (`celestial_orrery_alignment`, `kintsugi_porcelain_bloom`, `aurora_prism_ribbons`,
  `clockwork_monarch_metamorphosis`, `molten_obsidian_caldera`, `biolum_mycelium_network`), 9 pure-VFX Pro Studio
  Grade-S showcases (6 radically original non-template works: `skyward_marionette_threads`, `silent_void_implosion`,
  `reality_glitch_tear`, `acoustic_cymatic_pulse`, `stop_motion_time_fracture`, `living_origami_swarm`; plus 3 Final
  Frontier showcases: `abyssal_jelly_bloom`, `ferrofluid_crown_surge`, `cathedral_prism_chorus`) alongside the Clean
  Reset family showcases, hybrid `pulsar_star`, Arcane Sovereign 4-spell pack, Waves A/B and Waves 1–4.

### Changed
- **Modular Luau & JS decomposition:** decomposed `src/kit/VfxStage.luau` and `src/kit/VfxValidate3.luau` into cohesive
  submodules under `src/kit/vfx/`, and split `kit/vfx/player/player.js` into ES modules (`pov.js`, `post.js`,
  `layers/{sprite,impact,world}.js`) while preserving all public exports and runtime parity selftests.
- **Starter & vault hygiene:** cleared remaining legacy keys from `kit/starter/vfx/nuke_v4.json` and `techniques.json`
  (re-recorded in `kit/vfx/starters.json`), and scrubbed historical non-generic effect names from
  `kit/knowledge/vault/vfx/director_rules.json` and `kit/skills/parallax-vfx/SKILL.md`.

## [3.2.0] — 2026-12-06

### Added
- **Engine-agnostic world core & Roblox emitters.** Separated the world pipeline across `kit/core/world/` (13 pure
  engine-agnostic modules: `math`, `skin`, `terrain_field`, `town_geom`, `style_pack`, `street_dresser`, `steps_arch`,
  `steps_nature`, `steps_layout`, `lights_budget`, `town_bend`, `town_metrics`, `town_steps`) and thin Roblox emitters
  in `kit/engines/roblox/world/` (`rojo_emitter.luau`, `meshpart_emitter.luau`, `lighting_compiler.luau`).
- **Native `MeshPart` + `SurfaceAppearance` Rojo emitter & `LightingCompiler`.** `meshpart_emitter.luau` emits native
  `MeshPart` + `SurfaceAppearance` (or `TextureID`) with automatic perf flags for non-colliding decor and clean
  `KitMesh` offline fallback; `lighting_compiler.luau` compiles `Lighting`/`Atmosphere`/`Clouds`/`Sky`/`DepthOfField`
  Rojo trees plus smooth `LightingZone` crossfades wired into `src/kit/ZoneMood.luau` and `kit/world/studio_look.py`.
- **Data-driven 6-style architecture kits & hybrid PBR trims.** Added `kit/world/style_packs/` (`medieval_stone`,
  `japanese_timber`, `cyberpunk_concrete`, `desert_sandstone`, `modern_urban`, `scifi_industrial`) shared by
  `kit/core/world/style_pack.luau`, `kit/world/arch_kit.py`, `kit/world/arch_blender.py` (Blender hero kit baker +
  `arch_module` dispatch), and `kit/world/trims_pbr.py` (hybrid CC0 PBR 2-sheet trims), exposed via `world arch`.
- **Terrain SDF stamping, erosion protection & tiled >2,000-stud streaming.** Added `kit/world/terrain_stamp.py`
  (building pads, foundation skirts, retaining walls, roadbeds, erosion protection masks, seamless tiling via
  `world stamp`), `src/kit/TerrainStream.luau` + frame-budgeted voxel streaming in `src/kit/Environment.luau` and
  `src/kit/WorldStream.luau`, and offline Studio terrain baking via `kit/world/bake_terrain_studio.py`.
- **True 3D R6 + R15 navigation & performance audit.** Added `kit/world/nav_audit.py` (`world nav`) with triangle-exact
  `WedgePart` and `.mesh.json` raycasts, 3D R6+R15 capsule sweeps across stairs, ramps, and automatically detected
  doorway jamb pairs, and per-cell Roblox instance/shadow/light perf budgeting, plus `WedgePart`/mesh LOS refinement in
  `worldcheck.py`.
- **Unified interior & street dressing.** Added `kit/world/furnish_catalog.json` powering semantic style-aware room
  furnishing in `kit/world/interior_dresser.py` (`world dress`) and `kit/lib/interior.luau`, alongside 2-pass
  junction-safe, Z-fight-free clustered street vignettes in `kit/core/world/street_dresser.luau` preserving >= 7.5-stud
  clear footpaths and doorway aprons.
- **Silhouette-preserving HLOD baker & client swapper.** Added `kit/world/hlod_baker.py` (`world hlod`) baking per-cell
  merged HLOD proxy meshes (`<= 2000` tris/cell, `<= 2048` studs/axis) with shared color, normal, and roughness skyline
  atlases, paired with Rojo HLOD cell emission and the `src/kit/WorldHlod.luau` client distance swapper.
- **Three turnkey MIT-safe starter worlds & `world demo`.** Added `examples/worlds/{HarborKeep,KyotoShrine,NeonDistrict}.json`
  with [`examples/worlds/README.md`](examples/worlds/README.md) and `lune run parallax world demo` to compile, audit,
  HLOD-bake, build `.rbxlx` places, and generate a static gallery.
- **A documentation site** at https://mayusi.github.io/parallax/, built from `site/` and published by
  `.github/workflows/pages.yml`: an in-depth page for each of the eight pipelines (stages, gates, commands, inputs and
  outputs, tools, limits), the setup guide, the hardware tiers with every local model and its exact size, enforcement,
  the learning loop, the MCP server and AI clients, the full command reference and the roadmap.
- `CODE_OF_CONDUCT.md`.

### Changed
- **Public starter vault cleanup.** Trimmed `kit/knowledge/vault/` to 115 universal, MIT-safe notes with zero private
  project references.
- **World monolith decomposition.** Split `kit/lib/world.luau`, `kit/lib/worldtown.luau`, `kit/cmd/world.luau` (into
  `world_terrain.luau`, `world_look.luau`, `world_assets.luau`, `world_audit.luau`), and `kit/world/worldcheck.py` (into
  `check_voxels.py`, `check_lints.py`, `check_terrain_route.py`) into focused modules with backwards-compatible facades.
- **Preview & look parity upgrades.** Upgraded `kit/world/look_blender.py`, `kit/world/web.py`, and
  `kit/world/studio_look.py` for lighting, PBR trim, `DepthOfField`, `LightingZone`, and terrain look parity.
- A new logo: a black hole rendered with a Schwarzschild ray tracer (light bent around the hole, the photon ring,
  Doppler beaming of the disk), on a transparent background, with a separate version for light pages
  (`docs/assets/parallax-logo-dark.png`, `docs/assets/parallax-logo-light.png`).
- The README is rewritten in plain prose: one summary per pipeline (what it builds, its stages, gates and known
  limits), the hardware tiers in one table, and links into the site for the full detail.
- The documentation site has a calmer design: neutral greys with one warm accent, a full-width home page, framed
  tables, section links, and a menu that works on phones.

### Fixed
- SETUP.md never installed PyTorch: `vision setup` only downloads weights, so Tier 2 and up could not run when
  followed step by step. The hardware-tier step now installs PyTorch, transformers and safetensors first, says which
  models need the hand-built diffusers and TRELLIS.2 environments (`kit/gen/README.md`), and gives one Tier 4 figure.
- The pipeline and tier details (now on the documentation site) were checked against the code: wrong gate severities,
  commands missing required arguments, sizes in mixed units, and limits that are no longer true were corrected.

## 3.1.0 — 2026-11-25

### Added
- **Hardware tiers.** Every local model names its tier; `lune run parallax vision setup` fetches only the ~2.4 GB
  core by default (it used to fetch ~47 GB), `--tier vision|gen|all` adds the bigger tiers, `--list` shows each model's
  tier and size, and a gated model a tier would fetch (SAM 3 without `HF_TOKEN`) is skipped with a note instead of
  failing. `doctor` reports the tier the machine reaches (0 zero-GPU core .. 4 full 3D generation) and what the next one
  needs, and fails only on a Tier 0 gap (Blender is Tier 1, no longer a hard requirement).
- **`lune run parallax upgrade`** updates the kit in a game from a GitHub release: `--check` first, the SHA-256
  checked before anything is unpacked (a bare digest or `sha256sum`'s form), a release holding a link or a path out of
  its folder refused, a backup put back exactly on any error while the kit's files are replaced (`kit/`, `src/kit/`,
  `parallax.luau`, `rokit.toml`; the three newest backups are kept), and four zones (the kit's code replaced - only
  files a kit install or upgrade put there are removed, so a file you added under `kit/` stays through every upgrade;
  starter content and lessons only added to; the vault merged with your lessons, verdicts and rules kept; your game's
  code and content left alone). The new kit's `init` runs last; if it fails, `upgrade` fails and names the command that
  finishes it. `install` and `update` record `kit/UPSTREAM.json` for it (a kit from a local clone says so - an update
  from a clone replaces a release's record - and `sync` still updates from that clone). Maintainers build the two
  release files with `kit/scripts/release_archive.py`.
- **No local LLM required.** Where a local VLM would judge (a design review's bans and pillars, reading text in a
  reference, screening a design exploration against its bans) and none is installed, the kit hands your AI client a
  packet - the pictures and a `PROMPT.md` - and records its answer with `--record` (`kit design review ... --record
  <verdict.json>`, `kit design explore <Piece> --record <answers.json>`, `kit refs read --packet`). An exploration
  writes no direction sheet until its ban screen is answered; answers are refused for other pictures than the packet
  asked about (each plate is held by its SHA-256) and a review's for an asset rebuilt since; a review answer needs both
  lists. The local VLM is now part of the optional vision tier.
- **The engine seam**: `"engine": "roblox"` in `kit.config.json` (the default); `doctor` shows it, and a planned engine
  (godot, unreal, unity) is answered with the roadmap in [docs/ENGINES.md](docs/ENGINES.md).

### Changed
- **Parallax is an MCP tool.** The repository ships no AI-client files (no `AGENTS.md`, `CLAUDE.md`, `GEMINI.md`,
  Copilot / Cursor / Windsurf / Roo / Cline rules, skill copies or client configs). The MCP server sends the kit's
  rules to every client as its instructions and serves each lane's full recipe with its case table.
- **`lune run parallax connect <client>`** sets up only the client you use: its MCP config, plus the enforcement hooks
  for clients that run hooks (Claude Code, Gemini CLI). Codex, Windsurf, Cline and Claude Desktop get the block to
  paste into their global config. `connect` alone lists the clients; `--remove` takes the kit's entry out.
- **`install` writes no client files** (and now installs the git hooks, which it used to miss: `init` ran before
  `git init`). `harness` keeps the git hooks and the connected clients in step. The kit's entry in a client's config
  is always exactly the kit's own launch: one that already is - by a Python launcher that works on this machine - is
  left as it is (a config shared between machines is not rewritten on each, as long as both have that launcher), and
  any other is replaced whole, so nothing added to it is kept (an env var could switch the gate off or pick another
  program, a URL point the name elsewhere, `disabled` keep the server down); settings of your own go in your shell's
  environment or an entry under another name. The same holds for the guard hooks. Updating a 3.0.0 game (`update` from a
  clone, or `sync`; 3.0.0 has no `upgrade` yet), it removes what that version wrote for every client - instruction
  blocks, rule files, skill copies and the kit's entry in every client's MCP config - keeping your own text and files
  and the client running the update (Claude Code, Gemini CLI); the update says when no client is left connected, and
  `connect <client>` connects yours again.
- Gemini CLI's hooks find the guard from the project folder (a relative path run from another folder blocked every
  write).
- **Uploads need no API key.** `upload` screens every file and writes the exact `open_cloud_invoke` call for the
  Roblox Studio MCP; `upload --record <file> <assetId>` stores each id where the game reads it; `upload --pending`
  lists what is left; `--record` refuses a file whose SHA-256 changed since it was screened; an asset id is accepted
  only as digits or `rbxassetid://<digits>`; a name after a switch (`upload --studio <name>`) is the piece's name. An
  `ROBLOX_API_KEY` in the environment remains an optional headless route.

### Fixed
- `parallax_skill` and `parallax_help` returned only the last 160 lines of their output: a long lane recipe arrived
  without its opening stages. Both now return the whole text.
- A new game's first commit was refused by the lane fence (an install spans every lane); a repository's very first
  commit is no longer fenced - every commit after it is, an orphan branch's too. `install`, `update` and `upgrade` print
  the commit to make, with the fence's word for a commit across every lane (`cross`).
- A new game's `verify` failed on the kit's own starter effects: the scene-breakdown, method, stage and legacy-key
  gates and the VFX vault held them as if they were made in the game (and two tests asked for the author's 100+
  effect library, which is not shipped). A starter whose text is one the kit recorded (`kit/vfx/starters.json`: every
  text each starter shipped with, written in the kit's home only) is now the kit's piece - the validator's own errors
  still hold it, and the making gates and the vault hold it from its first edit; the tests check every effect a
  project has, however few.
- The local VLM counts as installed only when all its files are there at their sizes (a cut-short download handed out
  a crash instead of the packet).
- CI could never fail on a vault that is behind the kit's records (the dry run always exits 0):
  `vault_migrate.py --check` exits 1 when anything is unfiled, and CI runs it and `vault check`; the migrator prints one
  `pending` count that verify and `upgrade` read too.
- The grading record a game grows in `kit/` when it has no kit home (`kit/grades.json`, `pairs.json`, `weights.json`,
  `kit/anchors/`) is your data: `kit status` no longer reports it as an edited kit file, and `upgrade` never
  replaces it (a release's copy is added only where the game has none). `update` / `sync` from a kit home refreshes a
  linked game's copy of the home's record, as before; when it links a game that graded on its own, that game's own
  record - and any anchor render the home's copy would write over - is first kept in `board/grading-kept-<time>/`
  (it used to be replaced without a trace).
- `kit status`: a file the kit did not install among its own files (`kit/`, `src/kit/`) is named with the remedy that
  clears it (move it out or delete it - `sync` never could), after any failing gate. The files the kit writes there
  itself that change nothing it decides (a selftest's parts sheet, Blender's backups, a custom rig named after the rig
  it holds) are not named; one that feeds a gate is (a saliency calibration, a rig claiming a shipped rig's name). An
  edited kit file is restored from what put the kit's files there last: `upgrade --force --allow-dirty --tag <the
  installed one>` after a release (even in a game first installed from a clone; `--from <the file>` after one
  installed from a release file), `sync` with a kit home, `update` from a clone for a kit from a clone whose home has
  moved (never the release route).
- `install`, `update` and `sync` never take a game back: a game holding a later kit than the one it is updated from
  (upgraded to a newer release since) is refused, and `--force` installs the older kit anyway. `sync` in a game whose
  kit came from a clone and whose kit home is gone says so and names the clone route (it called the kit a GitHub
  release); a refused update reaches `sync` with its own reason and next step.
- `harness` also takes the kit's server off a client's list of servers kept off (Claude Code's
  `disabledMcpjsonServers`, Gemini CLI's exclusions) and removes Claude Code's `disableAllHooks`: the kit's server and
  its guard cannot be switched off beside an entry that looks right.
- Linux and macOS: Blender is found the same way by every command and tool (`KIT_BLENDER`, `BLENDER`, the usual
  install folders of each OS with the newest version first, then `PATH` - an old Blender on the PATH no longer wins
  over an installed one); COLMAP and Instant Meshes are found by their names on each OS; client hooks and the MCP launch
  use the Python that exists on the machine (`python3` where there is no `python`); `doctor` reports the Studio MCP per
  OS; the Windows-only `sd-cpp` runner is skipped elsewhere with a note.
- The removed `geocalib-pinhole` model (no caller) is no longer downloaded; stale `roblox-*` skill names in pages and
  messages now read `parallax-*` (the old names still resolve).

### Docs
- A new README (every pipeline's capabilities, stages, gates and limits; enforcement; the learning loop; a roadmap),
  [SETUP.md](SETUP.md) (step by step, written so an AI agent can follow it), [CONTRIBUTING.md](CONTRIBUTING.md),
  [SECURITY.md](SECURITY.md) and a logo.

## 3.0.0 — 2026-11-24

- First public release.
