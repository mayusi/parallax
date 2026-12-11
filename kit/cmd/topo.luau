-- topo.luau — `kit topo`: Parallax v4/v5 3D topology audit, craft QA, 5-pass visual critic, optimization, benchmarking, and stress-testing.
--   kit topo audit <file.blend> [--unit-scale studs|meters] [--json <out>]
--   kit topo optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--out <file.blend>]
--   kit topo bench [--assets ...] [--render-dir <dir>]
--   kit topo stress <file.blend> [--unit-scale meters] [--out-dir <dir>]
--   kit topo craft <file.blend> [--unit-scale studs|meters] [--profile hardsurface|organic|hybrid] [--json <out>]
--   kit topo critic <file.blend> --out <strip.png> [--res 384] [--samples 16] [--title "..."]
local Run = require("../lib/run")

return function(Cli: any)
	Cli.command(
		"3d",
		"topo",
		'topo audit <file.blend> [--unit-scale studs|meters] [--json <out>] | topo optimize <file.blend> [--mode hard|organic|auto] [--holes] [--harmony] [--out <file.blend>] | topo bench [--assets ...] [--render-dir <dir>] | topo stress <file.blend> [--unit-scale meters] [--out-dir <dir>] | topo craft <file.blend> [--unit-scale studs|meters] [--profile hardsurface|organic|hybrid] [--json <out>] | topo critic <file.blend> --out <strip.png> [--res 384] [--samples 16] [--title "..."]',
		"v4/v5 3D topology & visual craft QA tools: audit mesh quad-flow/slivers/poles/seams, run Craft Audit v2, render 5-pass CPU diagnostic strips, run hard-surface/organic retopo + hole/harmony cleanup, execute the 5-asset benchmark suite, or run read-only assembly stress tests",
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
