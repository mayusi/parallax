# World — the department's page

**The rule:** push ONE active world to high quality beside its references; **every custom 3D model** in the world is
crafted with the integrated Parallax 3D pipeline (`lune run kit world prop ...`, self-contained in `kit/world/prop3d/`
using copied `rbx.Asset` / CAD / pure-quad retopo / 5-channel PBR — never raw one-shot AI dumps or primitive box hero
props), paired with CC0 photogrammetry rocks (`world rockpack`), compiled Roblox lighting, and verified R6+R15 traversal.

**The route:** refs (≥ 6 real stills measured -> world identity) -> terrain (stream-carved / SDF-stamped elevation;
design anchors kept) -> materials (MaterialVariants from scans) -> 3D assets (`world prop manifest <World> --init` ->
`world prop new/build/optimize/look sheet/publish` + `world rockpack` + `world arch`; ≤ 20k tris per mesh, inspected on
its 6-panel look sheet before placement) -> dressing (roads first) -> check & nav (`world check` + `world nav` R6+R15
capsule sweeps & per-cell perf budgets) -> look (1080p eye-level Cycles beside references) -> studio (walked through MCP
with 0 console errors; the OWNER walks it).

**Read next:** [[world/golden]] · [[world/graveyard]] · [[shared/reference-tools]] · [[shared/studio-mcp]] ·
`kit/skills/parallax-world/SKILL.md`.

<!-- kit:auto -->
Lessons: 5 ([[world/lessons|folder]]) · Verdicts: 0 · Golden: 0 ([[world/golden]]) · Graveyard: 0 ([[world/graveyard]])
Refreshed 2026-11-25 by `kit vault index`.
<!-- /kit:auto -->
