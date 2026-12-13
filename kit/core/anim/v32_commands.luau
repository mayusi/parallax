--!strict
-- kit/core/anim/v32_commands.luau — Anim v3.2 CLI subcommand dispatcher (Slices 1–6).
-- Handles: loco-pack, motionbricks, direct, stylize, vision, native, mocap, sync-pair, secondary, probe-runtime.
local Config = require("../../lib/config")
local Motion = require("./motion")
local Run = require("../../lib/run")

local C = Run.CODES
local V32 = {}

local function forwardFlags(flags: { [string]: any }, keys: { string }): { string }
	local out: { string } = {}
	for _, k in keys do
		local v = flags[k]
		if v == true then
			table.insert(out, `--{k}`)
		elseif type(v) == "string" or type(v) == "number" then
			table.insert(out, `--{k}`)
			table.insert(out, tostring(v))
		end
	end
	return out
end

-- Returns an exit code if the subcommand was handled, or nil to fall through to legacy anim.luau commands.
function V32.dispatch(host: any, pos: { string }, flags: { [string]: any }): number?
	local sub = pos[1]
	if sub == "loco-pack" then
		local rigName = if flags.rig and string.upper(tostring(flags.rig)) == "R15" then "R15" else "R6"
		local outDir = if type(flags.out) == "string"
			then flags.out
			else Config.build("animations") .. `/loco_pack_{string.lower(rigName)}`
		local backend = if type(flags.backend) == "string" then flags.backend else "auto"
		local r6Backend = if type(flags["r6-backend"]) == "string" then flags["r6-backend"] else "auto"
		local clipsFlag = if type(flags.clips) == "string" then flags.clips else nil
		return Run.chain("anim", { Motion.locoPackStep(rigName, outDir, backend, r6Backend, clipsFlag) }, function()
			return C.CONTENT
		end, `anim loco-pack: generated {rigName} locomotion pack in {outDir}`)
	end

	if sub == "motionbricks" then
		local msub = pos[2] or "check"
		local fwdArgs: { string } = {}
		for i = 3, #pos do
			table.insert(fwdArgs, pos[i])
		end
		for k, v in flags do
			if v == true then
				table.insert(fwdArgs, `--{k}`)
			elseif type(v) == "string" or type(v) == "number" then
				table.insert(fwdArgs, `--{k}`)
				table.insert(fwdArgs, tostring(v))
			end
		end
		return Run.chain("anim", { Motion.motionBricksStep(msub, fwdArgs) }, function()
			return C.CONTENT
		end, `anim motionbricks {msub}`)
	end

	if sub == "direct" then
		local promptParts: { string } = {}
		for i = 2, #pos do
			table.insert(promptParts, pos[i])
		end
		local prompt = if #promptParts > 0 then table.concat(promptParts, " ") else "aggressive katana diagonal kesa"
		local outPath = if type(flags.out) == "string"
			then flags.out
			else Config.build("animations") .. "/directed.clip.json"
		local fwdArgs = forwardFlags(
			flags,
			{ "rig", "style", "pose-out", "blend-out", "blocking-out", "vision-sheet", "r6-backend", "cpu" }
		)
		return Run.chain("anim", { Motion.directStep(prompt, outPath, fwdArgs) }, function()
			return C.CONTENT
		end, `anim direct: generated {outPath}`)
	end

	if sub == "stylize" then
		local inPath = pos[2]
		if type(inPath) ~= "string" or #inPath == 0 then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim stylize <clip.json> [--out <out.clip.json>] [--preset action|anime|heavy|snappy|locomotion] [--rig R6|R15]",
				"lune run kit anim stylize walk.clip.json --preset locomotion"
			)
		end
		local replaced, count = string.gsub(inPath, "%.clip%.json$", ".styled.clip.json")
		local defaultOut = if count > 0 then replaced else `{inPath}.styled.clip.json`
		local outPath = if type(flags.out) == "string" then flags.out else defaultOut
		local preset = if type(flags.preset) == "string" then flags.preset else "action"
		local rigArg = if type(flags.rig) == "string" then flags.rig else nil
		return Run.chain("anim", { Motion.stylizeStep(inPath, outPath, preset, rigArg) }, function()
			return C.CONTENT
		end, `anim stylize ({preset}): wrote {outPath}`)
	end

	if sub == "vision" then
		local vsub = pos[2]
		local startIdx = 3
		if vsub ~= "score" and vsub ~= "compare" and vsub ~= "rank" then
			vsub = "score"
			startIdx = 2
		end
		if not pos[startIdx] then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim vision [score|compare|rank] <clip.json> [...] [--vs <ref.json>] [--sheet <out.png>] [--json <out.json>]",
				"lune run kit anim vision score build/animations/Slash.clip.json --sheet build/animations/Slash.vision.png"
			)
		end
		local fwdArgs: { string } = {}
		for i = startIdx, #pos do
			table.insert(fwdArgs, pos[i])
		end
		for _, a in forwardFlags(flags, { "vs", "sheet", "json" }) do
			table.insert(fwdArgs, a)
		end
		return Run.chain("anim", { Motion.visionStep(vsub, fwdArgs) }, function()
			return C.CONTENT
		end, `anim vision {vsub}`)
	end

	if sub == "native" then
		local arch = pos[2] or "overhead_cleave"
		local outPath = if type(flags.out) == "string"
			then flags.out
			else Config.build("animations") .. `/{arch}_native_r6.clip.json`
		local fwdArgs = forwardFlags(
			flags,
			{ "style", "from-ref", "r6-backend", "pose-out", "blend-out", "blocking-out", "vision-sheet", "cpu" }
		)
		return Run.chain("anim", { Motion.nativeStep(arch, outPath, fwdArgs) }, function()
			return C.CONTENT
		end, `anim native ({arch}): wrote {outPath}`)
	end

	if sub == "mocap" then
		local srcPath = pos[2]
		if type(srcPath) ~= "string" or #srcPath == 0 then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim mocap <video_or_landmarks> [--out <clip.json>] [--rig R6|R15] [--native-r6] [--pose-out <p>] [--blend-out <b>] [--cpu]",
				"lune run kit anim mocap ref.mp4 --out build/animations/Ref.clip.json --rig R6 --native-r6"
			)
		end
		local outPath = if type(flags.out) == "string"
			then flags.out
			else Config.build("animations") .. "/mocap.clip.json"
		local fwdArgs = forwardFlags(flags, { "rig", "pose-out", "blend-out", "blocking-out", "native-r6", "cpu" })
		return Run.chain("anim", { Motion.mocapStep(srcPath, outPath, fwdArgs) }, function()
			return C.CONTENT
		end, `anim mocap: wrote {outPath}`)
	end

	if sub == "sync-pair" then
		local specPath = pos[2]
		if type(specPath) ~= "string" or #specPath == 0 then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim sync-pair <pair.spec.json> [--out-dir <dir>]",
				"lune run kit anim sync-pair assets/animations/riposte.pair.json --out-dir build/animations/pairs"
			)
		end
		local outDir = if type(flags["out-dir"]) == "string"
			then flags["out-dir"]
			elseif type(flags.out) == "string" then flags.out
			else Config.build("animations") .. "/pairs"
		local fwdArgs = forwardFlags(flags, { "blender", "cpu" })
		return Run.chain("anim", { Motion.syncPairStep(specPath, outDir, fwdArgs) }, function()
			return C.CONTENT
		end, `anim sync-pair: wrote paired clips to {outDir}`)
	end

	if sub == "secondary" then
		local ssub = pos[2]
		local inPath = pos[3]
		if (ssub ~= "mask" and ssub ~= "additive" and ssub ~= "secondary") or type(inPath) ~= "string" then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim secondary <mask|additive|secondary> <clip.json> [--out <out.clip.json>] [--mask upper|arms|lower] [--kind cape|hair|chain]",
				"lune run kit anim secondary mask build/animations/Slash.clip.json --mask upper --out build/animations/SlashUpper.clip.json"
			)
		end
		local outPath = if type(flags.out) == "string" then flags.out else `{inPath}.{ssub}.clip.json`
		local fwdArgs = forwardFlags(flags, { "mask", "kind" })
		return Run.chain("anim", { Motion.secondaryStep(ssub, inPath, outPath, fwdArgs) }, function()
			return C.CONTENT
		end, `anim secondary ({ssub}): wrote {outPath}`)
	end

	if sub == "mirror" then
		local blendPath = pos[2]
		if type(blendPath) ~= "string" or #blendPath == 0 then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim mirror <ref.blend> [--out <clip.json>] [--name <Name>] [--enhance] [--recovery-frames 20] [--windup-frames 5] [--shoulder-slide 0.28]",
				"lune run kit anim mirror ref.blend --name MyPunch --out build/animations/MyPunch.clip.json --enhance"
			)
		end
		local clipName = if type(flags.name) == "string" then flags.name else "Mirrored"
		local outPath = if type(flags.out) == "string"
			then flags.out
			else Config.build("animations") .. `/{clipName}.clip.json`
		local fwdArgs = forwardFlags(
			flags,
			{ "name", "enhance", "recovery-frames", "windup-frames", "shoulder-slide", "start", "end" }
		)
		return Run.chain("anim", { Motion.mirrorStep(blendPath, outPath, fwdArgs) }, function()
			return C.CONTENT
		end, `anim mirror: wrote {outPath}`)
	end

	if sub == "guard" then
		local pieceName = pos[2]
		if type(pieceName) ~= "string" or #pieceName == 0 then
			return Run.report(
				"anim",
				{},
				C.USAGE,
				"usage: lune run kit anim guard <Name> [--clip <clip.json>] [--make <.verify/make/Name.json>] [--strict]",
				"lune run kit anim guard UserPunchMirrored"
			)
		end
		local fwdArgs = forwardFlags(flags, { "clip", "make", "strict" })
		return Run.chain("anim", { Motion.guardStep(pieceName, fwdArgs) }, function()
			return C.CONTENT
		end, `anim guard {pieceName}: provenance verified`)
	end

	if sub == "hymotion" then
		local hsub = pos[2] or "check"
		local fwdArgs: { string } = {}
		for i = 3, #pos do
			table.insert(fwdArgs, pos[i])
		end
		for _, a in
			forwardFlags(
				flags,
				{ "out", "duration", "seed", "rig", "preset", "cache-dir", "no-stylize", "skip-weights" }
			)
		do
			table.insert(fwdArgs, a)
		end
		return Run.chain("anim", { Motion.hymotionStep(hsub, fwdArgs) }, function()
			return C.CONTENT
		end, `anim hymotion {hsub}`)
	end

	if sub == "gvhmr" then
		local gsub = pos[2] or "check"
		local fwdArgs: { string } = {}
		for i = 3, #pos do
			table.insert(fwdArgs, pos[i])
		end
		for _, a in
			forwardFlags(flags, { "out", "rig", "fps", "preset", "cache-dir", "static-cam", "no-stylize", "cpu" })
		do
			table.insert(fwdArgs, a)
		end
		return Run.chain("anim", { Motion.gvhmrStep(gsub, fwdArgs) }, function()
			return C.CONTENT
		end, `anim gvhmr {gsub}`)
	end

	if sub == "probe-runtime" then
		local rigName = if flags.rig and string.upper(tostring(flags.rig)) == "R15" then "R15" else "R6"
		local out = host.runtimeBundle(rigName, tonumber(flags.fps))
		print(`bundled {out} (proves AnimWarp, AnimMatch, AnimLayers, AnimProp, root motion in Studio Edit mode)\n`)
		return Run.report(
			"anim",
			{},
			C.PASS,
			`anim probe-runtime: {out}`,
			`execute {out} via Studio MCP execute_luau datamodel_type="Edit"`
		)
	end

	return nil
end

return V32
