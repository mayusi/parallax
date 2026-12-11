-- preview.luau — `kit preview`: Zero-dependency local HTML/Three.js 3D turntable viewer (kit/tools/preview_viewer.py).
-- Accepts .glb, .gltf, .obj, or .blend (exports .blend via headless Blender 5.2+ CPU) and produces a
-- self-contained dark-studio preview.html with Drag-to-Orbit, Auto-Spin, Wireframe, Matcap Clay,
-- UV Checker, Studio Lighting Azimuth slider, Tri & Mesh HUD, and offline canvas fallback.
--   kit preview <asset.glb|.gltf|.obj|.blend> [--out preview.html] [--no-open]
local Run = require("../lib/run")

return function(Cli: any)
	Cli.command(
		"3d",
		"preview",
		"preview <asset.glb|.gltf|.obj|.blend> [--out <preview.html>] [--no-open] [--title '...']",
		"generate a self-contained dark-studio local HTML/Three.js 3D turntable viewer with Drag-to-Orbit, Auto-Spin, Wireframe, Matcap Clay, UV Checker, Studio Lighting Azimuth, Tri & Mesh HUD, and offline canvas fallback",
		function(rawArgs)
			local step =
				Run.content("preview", Run.tool("python"), { "kit/tools/preview_viewer.py", table.unpack(rawArgs) })
			local r = step.result or {}
			local code = if step.ok then Run.CODES.PASS elseif r.usage then Run.CODES.USAGE else Run.CODES.CONTENT
			return Run.report(
				"preview",
				{ step },
				code,
				r.summary or "preview: failed",
				r.next_action or "lune run kit preview --help"
			)
		end
	)
end
