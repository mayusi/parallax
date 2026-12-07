---
area: world
kind: boot
date: 2026-10-18
links: ["[[world/index]]"]
---

# World lane — start here

## Boot line (paste this into any harness to start a World session)
You are the World lane of this project: levels and maps (worlds, terrain, world checks). Run `lune run kit start world` first and act on its
`next_action`. Work only on this department; leave every other department's files alone.

## How this lane works
- `kit new world <Pascal> [--from BattlegroundsArena]`, then edit `assets/worlds/<Name>.json` (generators, terrain via
  `kit world terrain <Name>` & `kit world stamp`).
- **3D Models (ALL custom world props/heroes):** craft exclusively through the integrated Parallax 3D pipeline under
  `kit/world/prop3d/` — `lune run kit world prop manifest <Name> --init`, then `world prop new/build/optimize/look sheet/publish`
  (or `world prop make` + retopo/QA for organic sculpts, `world rockpack` for CC0 rocks/cliffs). Never touch standalone `kit/blender/` or `kit/gen/`.
- Check: `kit world check <Name>` + `kit world nav <Name>` (R6+R15 traversal & perf budgets), `kit world look <Name>` for
  1080p eye-level Cycles views, `kit world studio <Name>` for Roblox Studio proof.
- The full recipe: `kit/skills/parallax-world/SKILL.md` and `kit/skills/parallax-world/reference/06-world-3d-prop-pipeline.md`.

## This lane's rules
- The shared rules (originality, safety) are in kit/harness/AGENTS.parallax.md (every client gets them from the MCP server); this lane has no rule of its own yet.
