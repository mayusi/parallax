--!strict
-- kit/engines/roblox/anim/studio.luau — Roblox-specific Studio inspection, playtest recording, selftest fixtures, and rig probe commands.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local Anim = require("../../../lib/anim")
local Config = require("../../../lib/config")
local Paths = require("../../../core/anim/paths")
local Pipeline = require("../../../core/anim/pipeline")
local Run = require("../../../lib/run")

local Studio = {}

local C = Run.CODES
local readJson = Paths.readJson
local clipPathOf = Paths.clipPathOf
local rigBlend = Paths.rigBlend

local function usage(message: string, example: string): number
	return Run.report("anim", {}, C.USAGE, message, example)
end

function Studio.inspect(names: { string }, place: string): Run.Step
	local roblox = require("@lune/roblox")
	local missing = {}
	local ok, err = pcall(function()
		local game = roblox.deserializePlace(fs.readFile(place))
		local folder = game.ReplicatedStorage:FindFirstChild("KitAnimations")
		for _, name in names do
			local seq = folder and folder:FindFirstChild(name)
			if not seq or seq.ClassName ~= "KeyframeSequence" then
				table.insert(missing, `ReplicatedStorage.KitAnimations.{name} (run kit init so it is mapped)`)
				continue
			end
			local keys = 0
			for _, d in seq:GetDescendants() do
				if d.ClassName == "Keyframe" then
					keys += 1
				end
			end
			if keys < 2 then
				table.insert(missing, `{name}: only {keys} keyframe(s) in the place`)
			end
		end
	end)
	local good = ok and #missing == 0
	return Run.step(`anim inspect {place}`, good, if ok then table.concat(missing, "\n") else tostring(err), {
		summary = if good then `{#names} KeyframeSequence(s) present` else nil,
		next_action = if good then nil else (missing[1] or tostring(err)),
	})
end

function Studio.fixtureStep(name: string): () -> Run.Step
	return function()
		local file = `kit/selftest/anim/{name}.json`
		local ok, spec = readJson(file)
		if not ok then
			return Run.step(`anim fixture {name}`, false, `{file}: {spec}`, { next_action = `fix {file}` })
		end
		local clip, issues = Anim.clipFromSpec(spec, { source = { kind = "selftest", file = file } })
		if not clip then
			return Run.step(`anim fixture {name}`, false, issues[1] and issues[1].message or "no clip", {
				next_action = `fix {file}: {issues[1] and issues[1].message or "?"}`,
			})
		end
		local dir = Config.build("selftest/anim")
		Config.ensureDir(dir)
		local clipPath = `{dir}/{name}.clip.json`
		fs.writeFile(clipPath, serde.encode("json", clip, true))
		return Run.content(`motion {name}`, Run.tool("python"), { "kit/anim/metrics.py", clipPath })
	end
end

function Studio.roundTripStep(): () -> Run.Step
	return function()
		local dir = Config.build("selftest/anim")
		Config.ensureDir(dir)
		local spec = `{dir}/_selftest_roundtrip.json`
		fs.writeFile(spec, (string.gsub(fs.readFile("kit/templates/anim.json"), "__NAME__", "_selftest_roundtrip")))
		return Pipeline.bakeStep("_selftest_roundtrip", { spec = spec, out = `{dir}/_selftest_roundtrip.clip.json` })()
	end
end

-- the next step after the engine played a clip as built (B7)
function Studio.playedNext(name: string): string
	return `show the owner {name} playing in the engine, then record his verdict at once: lune run kit verdict anim {name} <0-10> "<his words>" (an upload only when he asks for it)`
end

function Studio.record(name: string, file: string): number
	local raw = string.gsub(fs.readFile(file), "^%s+", "")
	if string.sub(raw, 1, 1) == '"' then
		local okUnq, unq = pcall(serde.decode, "json" :: any, raw)
		raw = if okUnq then unq else raw
	end
	local ok, played = pcall(serde.decode, "json" :: any, raw)
	if not ok or type(played) ~= "table" or type(played.frames) ~= "table" then
		return usage("anim record: the file is not the probe's JSON", "save exactly the string execute_luau returned")
	end
	if played.error then
		return Run.report(
			`anim-play-{name}`,
			{},
			C.PLAYTEST,
			`anim play {name}: the probe failed in Studio: {played.error}`,
			"read the error; the probe needs Edit mode and an R6/R15 humanoid"
		)
	end
	local rigName = played.rig or "R15"
	local rig = Anim.RIGS[rigName]
	if not rig then
		return usage(`anim record: unknown rig {rigName}`, "lune run kit anim rig --probe")
	end
	local cpath = clipPathOf(name, if rigName == "R6" then "R6" else nil)
	if not fs.isFile(cpath) then
		cpath = clipPathOf(name)
	end
	local okClip, clip = false, nil
	if fs.isFile(cpath) then
		okClip, clip = readJson(cpath)
	end
	if not okClip or clip.rig ~= rigName then
		return usage(`anim record: no {rigName} clip for {name}`, `lune run kit anim {name}`)
	end
	local sources: { [string]: { string } } = {}
	for jn in clip.joints do
		if rig.joints[jn] then
			sources[jn] = { jn }
		end
	end
	local worst, worstAt, worstPos = 0, "", 0
	local compared = 0
	for _, rec in played.frames do
		local idx = nil
		for i, t in clip.times do
			if math.abs(t - rec.t) < 1e-3 then
				idx = i
				break
			end
		end
		if not idx then
			continue
		end
		for part, names in sources do
			local m, p = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }, { 0, 0, 0 }
			for _, jn in names do
				local r, q = Anim.frameValue(clip.joints[jn], idx)
				m = Anim.CF.rot(Anim.CF.mul(Anim.CF.fromRot(m), Anim.CF.fromRot(r)))
				p = { p[1] + q[1], p[2] + q[2], p[3] + q[3] }
			end
			local jt, jp = Anim.toJointM(rig.joints[part].c0, m, p)
			local got = rec.joints and rec.joints[part]
			local gotRot = if got
				then { { got[4], got[5], got[6] }, { got[7], got[8], got[9] }, { got[10], got[11], got[12] } }
				else { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }
			local gotPos = if got then { got[1], got[2], got[3] } else { 0, 0, 0 }
			local a = Anim.Q.angle(Anim.Q.fromMatrix(jt), Anim.Q.fromMatrix(gotRot))
			local d = math.sqrt((jp[1] - gotPos[1]) ^ 2 + (jp[2] - gotPos[2]) ^ 2 + (jp[3] - gotPos[3]) ^ 2)
			compared += 1
			if a > worst then
				worst, worstAt = a, `{part} at {string.format("%.2f", rec.t)} s`
			end
			worstPos = math.max(worstPos, d)
		end
	end
	local markerLines, markerBad = {}, false
	for _, ev in clip.events or {} do
		local hit = nil
		for _, m in played.markers or {} do
			if m.name == ev.name and (hit == nil or math.abs(m.t - ev.t) < math.abs(hit.t - ev.t)) then
				hit = m
			end
		end
		if not hit then
			markerBad = true
			table.insert(markerLines, `{ev.name} never fired`)
		else
			local delta = (hit.t - ev.t) * (clip.fps or 30)
			if math.abs(delta) > 1 then
				markerBad = true
			end
			table.insert(
				markerLines,
				`{ev.name} fired at {string.format("%.3f", hit.t)} s ({string.format("%+.1f", delta)} frames)`
			)
		end
	end
	local expected = #(clip.times or {})
	local covered = 0
	for _, rec in played.frames do
		for _, t in clip.times do
			if math.abs(t - rec.t) < 1e-3 then
				covered += 1
				break
			end
		end
	end
	local enough = covered >= math.floor(0.8 * expected)
	local good = compared > 0 and enough and worst <= 2 and worstPos <= 0.05 and not markerBad
	local summary =
		`{name} in the engine: {compared} joint-frames compared, worst {string.format("%.2f", worst)} deg ({worstAt}), {string.format(
			"%.3f",
			worstPos
		)} studs; {if #markerLines > 0 then table.concat(markerLines, "; ") else "no markers"}`
	local step = Run.step(`anim play {name}`, good, "", {
		summary = summary,
		next_action = if good
			then nil
			elseif
				compared == 0 or not enough
			then `only {covered} of {expected} clip frames were played — did the probe step at the clip's fps?`
			elseif markerBad then "a marker is off its event time by more than a frame (or never fired)"
			else "the engine's pose differs from the clip: the Pose easing words or the joint maths (kit/lib/anim.luau)",
	})
	return Run.report(
		`anim-play-{name}`,
		{ step },
		if good then C.PASS else C.PLAYTEST,
		summary,
		if good then Studio.playedNext(name) else step.result.next_action :: string
	)
end

function Studio.rigCommand(pos: { string }, flags: any): number
	if flags.probe then
		print(fs.readFile("kit/anim/rig_probe.luau"))
		return Run.report(
			"anim",
			{},
			C.PASS,
			"rig probe: the Luau above reads R15 + R6 (or TARGET, a custom model) inside Studio",
			'Studio MCP: execute_luau datamodel_type="Edit" code=<the Luau above>; save the string it returns to a file; then: lune run kit anim rig --from <file>'
		)
	end
	if flags.blend then
		local rigName = pos[2] or "R15"
		if not Anim.RIGS[rigName] then
			return usage(
				`anim rig: no rig data for "{rigName}" ({table.concat(Anim.rigs(), " | ")})`,
				"lune run kit anim rig r15 --blend"
			)
		end
		return Run.chain("anim", { Pipeline.rigBlendStep(Anim.RIGS[rigName].rig, true) }, function()
			return C.CONTENT
		end, `anim rig: {rigBlend(rigName)}`)
	end
	if type(flags.from) ~= "string" then
		return usage(
			"anim rig: --probe (print the Studio Luau), --from <probe json>, or <rig> --blend",
			"lune run kit anim rig --probe"
		)
	end
	if not fs.isFile(flags.from) then
		return usage(`anim rig: no file {flags.from}`, "lune run kit anim rig --from _artifacts/anim/rig_probe.json")
	end
	local raw = string.gsub(fs.readFile(flags.from), "^%s+", "")
	if string.sub(raw, 1, 1) == '"' then
		local okUnq, unq = pcall(serde.decode, "json" :: any, raw)
		raw = if okUnq then unq else raw
	end
	local ok, dump = pcall(serde.decode, "json" :: any, raw)
	if not ok or type(dump) ~= "table" then
		return usage("anim rig: the file is not the probe's JSON", "save exactly the string execute_luau returned")
	end
	local rigs = {}
	if dump.rig and dump.parts then
		table.insert(rigs, dump)
	else
		for _, key in { "r6", "r15", "custom" } do
			if type(dump[key]) == "table" and dump[key].parts then
				table.insert(rigs, dump[key])
			end
		end
	end
	local written, problems = {}, {}
	local source = { probe = dump.probe or "kit anim rig --probe", date = dump.date, file = flags.from }
	for _, d in rigs do
		local rig, why = Anim.ingestRig(d, source)
		if not rig then
			table.insert(problems, `{tostring(d.rig)}: {why}`)
			continue
		end
		Config.ensureDir(Anim.RIG_DIR)
		local path = `{Anim.RIG_DIR}/{string.lower(rig.rig)}.json`
		fs.writeFile(path, serde.encode("json", rig, true))
		table.insert(written, `{rig.rig} ({#rig.order} joints, {rig.jointType}) -> {path}`)
	end
	Anim.forgetRigs()
	local good = #written > 0 and #problems == 0
	local step = Run.step("rig ingest", good, table.concat(problems, "\n"), {
		summary = if #written > 0 then table.concat(written, "; ") else "no rig in the file",
		next_action = if good
			then nil
			else (problems[1] or "the file holds no rig (r15 / r6 / custom / a single dump)"),
	})
	return Run.chain("anim", {
		function()
			return step
		end,
	}, function()
		return C.CONTENT
	end, `anim rig: {#written} rig(s) written from the engine`)
end

return Studio
