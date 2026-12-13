-- colab.luau — `kit colab`: Optional Google Colab MCP GPU offload front door (kit/tools/colab_cli.py).
-- Tier 0-1 CPU PCs run 100% of core Parallax 3D locally with zero mandatory GPU or cloud account; this command
-- checks optional Colab MCP configuration, packages/verifies SHA-256 job bundles, and runs local CPU fallbacks
-- for 4K Cycles baking and multi-view PBR texture projection.
--   kit colab status
--   kit colab bundle <task_kind> --in <files...> --out <job.zip>
--   kit colab ingest <result.zip> --job-id <id> --dest <dir>
--   kit colab bake4k <file.blend> --out <dir> [--res 2048] [--samples 64] [--local-fallback]
--   kit colab project-pbr <file.blend> --views-dir <dir> --out <dir> [--prompt "..."] [--res 512] [--local-fallback]
--   kit colab generate-mesh --prompt "..." [--image ref.png] [--backend auto] [--out job.zip]
local Run = require("../lib/run")

return function(Cli: any)
	Cli.command(
		"3d",
		"colab",
		"colab status | colab bundle <task_kind> --in <files...> --out <job.zip> | colab ingest <result.zip> --job-id <id> --dest <dir> | colab bake4k <file.blend> --out <dir> [--res 2048] [--samples 64] [--local-fallback] | colab project-pbr <file.blend> --views-dir <dir> --out <dir> [--prompt '...'] [--res 512] [--local-fallback] | colab generate-mesh --prompt '...' [--image ref.png] [--backend auto] [--out job.zip]",
		"optional Google Colab MCP GPU offload bridge: check Tier 0-1 CPU readiness & Colab MCP config, package SHA-256 job bundles, run local CPU fallback or Colab 4K Cycles PBR bakes, back-project multi-view PBR textures, and synthesize opt-in Colab T4 generative 3D meshes",
		function(rawArgs)
			local step = Run.content("colab", Run.tool("python"), { "kit/tools/colab_cli.py", table.unpack(rawArgs) })
			local r = step.result or {}
			local code = if step.ok then Run.CODES.PASS elseif r.usage then Run.CODES.USAGE else Run.CODES.CONTENT
			return Run.report(
				"colab",
				{ step },
				code,
				r.summary or "colab: failed",
				r.next_action or "lune run kit colab status"
			)
		end
	)
end
