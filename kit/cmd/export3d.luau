-- export3d.luau — `kit export3d`: Unified multi-engine 3D export front door (kit/tools/export3d_cli.py).
-- Exports one master .blend asset to Roblox Studio, Godot 4, Unreal Engine 5, Unity, or all four engines at once,
-- with optional LOD chain generation, engine-named collision hulls, and CPU Cycles lit PBR parity verification.
--   kit export3d <file.blend> --name <Asset> --engine roblox|godot4|unreal5|unity|all [--lods] [--collision] [--pbr-parity] [--out <dir>]
local Run = require("../lib/run")

return function(Cli: any)
	Cli.command(
		"3d",
		"export3d",
		"export3d <file.blend> --name <Asset> --engine roblox|godot4|unreal5|unity|all [--lods] [--collision] [--pbr-parity] [--out <dir>]",
		"multi-engine 3D export for Roblox, Godot 4, Unreal 5, Unity, or all engines at once — with optional LOD chain, collision hulls, and lit PBR parity check",
		function(rawArgs)
			local step =
				Run.content("export3d", Run.tool("python"), { "kit/tools/export3d_cli.py", table.unpack(rawArgs) })
			local r = step.result or {}
			local code = if step.ok then Run.CODES.PASS elseif r.usage then Run.CODES.USAGE else Run.CODES.CONTENT
			return Run.report(
				"export3d",
				{ step },
				code,
				r.summary or "export3d: failed",
				r.next_action or "lune run kit export3d --help"
			)
		end
	)
end
