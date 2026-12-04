--!strict
-- kit/core/anim/motion.luau — Engine-agnostic animation motion steps, metadata merging, and Anim v3.2 tool runners.
local Config = require("../../lib/config")
local Paths = require("./paths")
local Run = require("../../lib/run")

local Motion = {}

local function ensureParent(path: string)
	local dir = string.match(path, "^(.*)[/\\][^/\\]+$")
	if dir and #dir > 0 then
		Config.ensureDir(dir)
	end
end

function Motion.motionStep(name: string, clipPath: string, label: string?): Run.Step
	return Run.content(label or `motion {name}`, Run.tool("python"), { "kit/anim/metrics.py", clipPath })
end

local DEFAULT_META_KEYS = {
	"priority",
	"loop",
	"feel",
	"beats",
	"gate",
	"match",
	"upper",
	"finish",
	"target",
	"contact",
	"hands",
	"slides",
	"on_blade",
}

function Motion.applyMetaKey(clip: any, spec: any, k: string)
	local tiered = k == "feel" and (type(spec[k]) == "string" or (type(spec[k]) == "table" and spec[k].tier ~= nil))
	if spec[k] ~= nil and not (tiered and type(clip.feel) == "table") then
		clip[k] = spec[k]
	end
end

function Motion.finalizeMeta(clip: any, spec: any): any
	clip.finish = spec.finish
	if (clip.events == nil or #clip.events == 0) and type(spec.events) == "table" then
		clip.events = spec.events
	end
	return clip
end

function Motion.mergeMeta(clip: any, spec: any, keys: { string }?): any
	if type(spec) ~= "table" then
		return clip
	end
	for _, k in keys or DEFAULT_META_KEYS do
		Motion.applyMetaKey(clip, spec, k)
	end
	return Motion.finalizeMeta(clip, spec)
end

function Motion.quarantinedSource(src: any, excl: { [string]: boolean }): boolean
	for _, file in { src.spec, src.pose, src.move, src.gait, src.rearm, src.feel, src.warp, src.dossier } do
		if file then
			local ok, data = Paths.readJson(file :: string)
			if ok and type(data) == "table" and type(data.dossier) == "string" then
				return excl[data.dossier] == true
			end
		end
	end
	return excl[string.lower((string.gsub(src.name, "([%l%d])(%u)", "%1_%2")))] == true
end

function Motion.locoPackStep(
	rig: string,
	outDir: string,
	backend: string?,
	r6Backend: string?,
	clips: string?
): () -> Run.Step
	return function()
		Config.ensureDir(outDir)
		local argv = {
			"kit/anim/loco_pack.py",
			"--rig",
			rig,
			"--out",
			outDir,
			"--backend",
			backend or "auto",
			"--r6-backend",
			r6Backend or "auto",
		}
		if clips and #clips > 0 then
			table.insert(argv, "--clips")
			table.insert(argv, clips)
		end
		return Run.content(`loco-pack ({rig})`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.motionBricksStep(sub: string, args: { string }): () -> Run.Step
	return function()
		local argv = { "kit/anim/motionbricks_bridge.py", sub }
		for _, a in args do
			table.insert(argv, a)
		end
		return Run.content(`motionbricks {sub}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.directStep(prompt: string, outPath: string, extraArgs: { string }?): () -> Run.Step
	return function()
		ensureParent(outPath)
		local argv = { "kit/anim/action_director.py", prompt, "--out", outPath }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content("anim direct", Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.stylizeStep(inPath: string, outPath: string, preset: string?, rig: string?): () -> Run.Step
	return function()
		ensureParent(outPath)
		local argv = {
			"kit/anim/stylize_r6.py",
			inPath,
			"--out",
			outPath,
			"--preset",
			preset or "action",
		}
		if rig and #rig > 0 then
			table.insert(argv, "--rig")
			table.insert(argv, rig)
		end
		return Run.content("anim stylize", Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.visionStep(sub: string, args: { string }): () -> Run.Step
	return function()
		local argv = { "kit/anim/anim_vision.py", sub }
		for _, a in args do
			table.insert(argv, a)
		end
		return Run.content(`anim vision {sub}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.nativeStep(archetype: string, outPath: string, extraArgs: { string }?): () -> Run.Step
	return function()
		ensureParent(outPath)
		local argv = { "kit/anim/r6_native_synth.py", "--archetype", archetype, "--out", outPath }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content(`anim native ({archetype})`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.mocapStep(srcPath: string, outPath: string, extraArgs: { string }?): () -> Run.Step
	return function()
		ensureParent(outPath)
		local argv = { "kit/anim/video_mocap.py", srcPath, "--out", outPath }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content("anim mocap", Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.syncPairStep(specPath: string, outDir: string, extraArgs: { string }?): () -> Run.Step
	return function()
		Config.ensureDir(outDir)
		local argv = { "kit/anim/sync_pair.py", specPath, "--out-dir", outDir }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content("anim sync-pair", Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.secondaryStep(sub: string, inPath: string, outPath: string, extraArgs: { string }?): () -> Run.Step
	return function()
		ensureParent(outPath)
		local argv = { "kit/anim/secondary_layer.py", sub, inPath, "--out", outPath }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content(`anim secondary {sub}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.mirrorStep(blendPath: string, outPath: string, extraArgs: { string }?): () -> Run.Step
	return function()
		ensureParent(outPath)
		local argv = { "kit/anim/blend_mirror.py", blendPath, "--out", outPath }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content("anim mirror", Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.guardStep(name: string, extraArgs: { string }?): () -> Run.Step
	return function()
		local argv = { "kit/anim/pipeline_guard.py", name }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content(`anim guard {name}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.hymotionStep(sub: string, extraArgs: { string }?): () -> Run.Step
	return function()
		local argv = { "kit/anim/hymotion_bridge.py", sub }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content(`anim hymotion {sub}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

function Motion.gvhmrStep(sub: string, extraArgs: { string }?): () -> Run.Step
	return function()
		local argv = { "kit/anim/gvhmr_bridge.py", sub }
		if extraArgs then
			for _, a in extraArgs do
				table.insert(argv, a)
			end
		end
		return Run.content(`anim gvhmr {sub}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
	end
end

return Motion
