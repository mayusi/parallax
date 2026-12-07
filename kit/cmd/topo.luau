-- topo.luau — `kit topo`: Parallax v4 3D topology audit, optimization, benchmarking, and assembly stress-testing.
--   kit topo audit <file.blend> [--unit-scale studs|meters] [--json <out>]
--   kit topo optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--out <file.blend>]
--   kit topo bench [--assets ...] [--render-dir <dir>]
--   kit topo stress <file.blend> [--unit-scale meters] [--out-dir <dir>]
local Run = require("../lib/run")

return function(Cli: any)
	Cli.command(
		"3d",
		"topo",
		"topo audit <file.blend> [--unit-scale studs|meters] [--json <out>] | topo optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--out <file.blend>] | topo bench [--assets ...] [--render-dir <dir>] | topo stress <file.blend> [--unit-scale meters] [--out-dir <dir>]",
		"v4 3D topology tools: audit mesh quad-flow/slivers/poles/seams, run hard-surface/organic retopo + hole/harmony cleanup, execute the 5-asset benchmark suite, or run read-only multi-part assembly stress tests",
		function(rawArgs)
			local step = Run.content("topo", Run.tool("python"), { "kit/tools/topo_cli.py", table.unpack(rawArgs) })
			local r = step.result or {}
			local code = if step.ok then Run.CODES.PASS elseif r.usage then Run.CODES.USAGE else Run.CODES.CONTENT
			return Run.report(
				"topo",
				{ step },
				code,
				r.summary or "topo: failed",
				r.next_action or "lune run kit topo --help"
			)
		end
	)
end
