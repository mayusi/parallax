--!strict
-- kit/core/anim/pipeline.luau — Engine-agnostic animation source discovery, build steps, dossier gates, finish & upper masking.
local DateTime = require("@lune/datetime")
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local Anim = require("../../lib/anim")
local Config = require("../../lib/config")
local Motion = require("./motion")
local Paths = require("./paths")
local Probe = require("../../engines/roblox/anim/probe")
local Run = require("../../lib/run")

local Pipeline = {}

local blenderArgs = Paths.blenderArgs
local readJson = Paths.readJson
local OWNER_RIG = Paths.OWNER_RIG
local rigBlend = Paths.rigBlend
local rigOfSpec = Paths.rigOfSpec
local quarantinedSource = Motion.quarantinedSource
local isRobloxModel = Probe.isRobloxModel

local function normPath(p: string): string
	return string.lower((string.gsub(p, "\\", "/")))
end

function Pipeline.setAside(
	sources: { any },
	untracked: { [string]: boolean },
	touched: { [string]: boolean },
	startedAt: number,
	mtimeOf: (string) -> number?
): { [string]: string }
	local out: { [string]: string } = {}
	for _, src in sources do
		local files = {}
		for _, key in { "spec", "blend", "gait", "move", "import", "rearm", "feel", "pose", "warp", "dossier" } do
			if type(src[key]) == "string" then
				table.insert(files, src[key])
			end
		end
		local theirs = #files > 0
		for _, f in files do
			local k, t = normPath(f), mtimeOf(f)
			if not untracked[k] or touched[k] or t == nil or t >= startedAt then
				theirs = false
				break
			end
		end
		if theirs then
			out[src.name] = `{table.concat(files, ", ")} untracked, touched by no record of this session and written `
				.. "(changed or copied in) before it first started: someone else's uncommitted work, set aside (not built "
				.. "or checked here; kit prove checks the committed tree; a build that names it takes it: lune run kit "
				.. `anim {src.name})`
		end
	end
	return out
end

local asideMemo: any, asideAt = nil, 0
local function asideInputs(): any
	if asideMemo ~= nil and os.time() - asideAt < 30 then
		return asideMemo
	end
	asideMemo, asideAt = false, os.time()
	local Enforcer = require("../../lib/enforcer")
	local okS, s = readJson(Enforcer.sessionPath())
	if not okS or type(s) ~= "table" or type(s.started_at) ~= "string" then
		return false
	end
	local id = Enforcer.harnessId()
	if id and s.session_id ~= id then
		return false
	end
	local first = if type(s.first_started_at) == "string" then s.first_started_at else s.started_at
	local okD, started = pcall(DateTime.fromIsoDate, first)
	if not okD or not started then
		return false
	end
	local res = process.exec("git", { "ls-files", "--others", "--exclude-standard", "-z", "--", Config.path("anims") })
	if not res.ok then
		return false
	end
	local untracked: { [string]: boolean } = {}
	for _, p in string.split(res.stdout, "\0") do
		if p ~= "" then
			untracked[normPath(p)] = true
		end
	end
	local touched: { [string]: boolean } = {}
	for _, list in { s.touched_pipeline_files, s.touched_before } do
		if type(list) == "table" then
			for _, p in list do
				if type(p) == "string" then
					touched[normPath(p)] = true
				end
			end
		end
	end
	asideMemo = { untracked = untracked, touched = touched, startedAt = started.unixTimestamp }
	return asideMemo
end

Pipeline.aside = {} :: { [string]: string }
function Pipeline.writtenAt(f: string): number?
	local ok, meta = pcall(fs.metadata, f)
	if not ok or not meta or not meta.exists then
		return nil
	end
	local m = if meta.modifiedAt then meta.modifiedAt.unixTimestamp else nil
	local c = if meta.createdAt then meta.createdAt.unixTimestamp else nil
	return if m and c then math.max(m, c) else (m or c)
end

function Pipeline.asideNow(all: { any }): { [string]: string }
	local inputs = asideInputs()
	if not inputs or next(inputs.untracked) == nil then
		return {}
	end
	return Pipeline.setAside(all, inputs.untracked, inputs.touched, inputs.startedAt, Pipeline.writtenAt)
end

export type Source = {
	name: string,
	spec: string?,
	blend: string?,
	gait: string?,
	move: string?,
	import: string?,
	rearm: string?,
	feel: string?,
	pose: string?,
	warp: string?,
	dossier: string?,
}

function Pipeline.sources(only: { string }?): { Source }
	local dir = Config.path("anims")
	local byName: { [string]: Source } = {}
	if fs.isDir(dir) then
		for _, file in fs.readDir(dir) do
			if
				string.match(file, "%.derive%.json$")
				or string.match(file, "%.prop%.json$")
				or file == "verdicts.json"
			then
				continue
			end
			local gaitStem = string.match(file, "^(.+)%.gait%.json$")
			local moveStem = string.match(file, "^(.+)%.move%.json$")
			local importStem = string.match(file, "^(.+)%.import%.json$")
			local rearmStem = string.match(file, "^(.+)%.rearm%.json$")
			local feelStem = string.match(file, "^(.+)%.feel%.json$")
			local poseStem = string.match(file, "^(.+)%.pose%.json$")
			local warpStem = string.match(file, "^(.+)%.warp%.json$")
			local dossierStem = string.match(file, "^(.+)%.dossier%.json$")
			local stem, ext = string.match(file, "^(.+)%.(%a+)$")
			if gaitStem then
				stem, ext = gaitStem, "gait"
			elseif moveStem then
				stem, ext = moveStem, "move"
			elseif importStem then
				stem, ext = importStem, "import"
			elseif rearmStem then
				stem, ext = rearmStem, "rearm"
			elseif feelStem then
				stem, ext = feelStem, "feel"
			elseif poseStem then
				stem, ext = poseStem, "pose"
			elseif warpStem then
				stem, ext = warpStem, "warp"
			elseif dossierStem then
				stem, ext = dossierStem, "dossier"
			end
			if
				not stem
				or (ext ~= "json" and ext ~= "blend" and ext ~= "gait" and ext ~= "move" and ext ~= "import" and ext ~= "rearm" and ext ~= "feel" and ext ~= "pose" and ext ~= "warp" and ext ~= "dossier")
				or string.sub(stem, 1, 1) == "_"
			then
				continue
			end
			if only and not table.find(only, stem) then
				continue
			end
			local s = byName[stem] or { name = stem }
			byName[stem] = s
			if ext == "json" then
				s.spec = `{dir}/{file}`
			elseif ext == "gait" then
				s.gait = `{dir}/{file}`
			elseif ext == "move" then
				s.move = `{dir}/{file}`
			elseif ext == "import" then
				s.import = `{dir}/{file}`
			elseif ext == "rearm" then
				s.rearm = `{dir}/{file}`
			elseif ext == "feel" then
				s.feel = `{dir}/{file}`
			elseif ext == "pose" then
				s.pose = `{dir}/{file}`
			elseif ext == "warp" then
				s.warp = `{dir}/{file}`
			elseif ext == "dossier" then
				s.dossier = `{dir}/{file}`
			else
				s.blend = `{dir}/{file}`
			end
		end
	end
	local out = {}
	for _, s in byName do
		table.insert(out, s)
	end
	if not only then
		local aside = Pipeline.asideNow(out)
		Pipeline.aside = aside
		if next(aside) ~= nil then
			local kept = {}
			for _, s in out do
				if not aside[s.name] then
					table.insert(kept, s)
				end
			end
			out = kept
		end
	end
	table.sort(out, function(a, b)
		local function rank(x: Source): number
			return if x.feel then 2 elseif x.rearm or x.warp or x.dossier then 1 else 0
		end
		local ra, rb = rank(a), rank(b)
		if ra ~= rb then
			return ra < rb
		end
		return a.name < b.name
	end)
	return out
end

function Pipeline.rigBlendStep(rigName: string, force: boolean?): () -> Run.Step
	return function()
		local out = rigBlend(rigName)
		if fs.isFile(out) and not force then
			return Run.step(`rig {rigName}`, true, "", { summary = `{out} (kept)` })
		end
		if not Anim.RIGS[rigName] then
			return Run.step(`rig {rigName}`, false, "", {
				next_action = `no rig data for {rigName}: lune run kit anim rig --probe, then --from <file>`,
			})
		end
		Config.ensureDir(Config.build("animations/rigs"))
		return Run.content(
			`rig {rigName}`,
			Run.tool("blender"),
			blenderArgs("kit/anim/rig_blender.py", { rigName, out }),
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.bakeStep(name: string, opts: any?): () -> Run.Step
	return function()
		local o = opts or {}
		local dir = Config.path("anims")
		local specPath = o.spec or `{dir}/{name}.json`
		local blendPath = `{dir}/{name}.blend`
		local okSpec, spec = false, nil
		if fs.isFile(specPath) then
			okSpec, spec = readJson(specPath)
		end
		local rigName = o.rig or (if okSpec then rigOfSpec(spec) else "R15")
		local rigStep = Pipeline.rigBlendStep(rigName)()
		if not rigStep.ok then
			return rigStep
		end
		local out = o.out or (Config.build("animations") .. `/{name}.clip.json`)
		Config.ensureDir(Config.build("animations"))
		local args = { name, "--rig", rigBlend(rigName), "--out", out }
		local savePath = if type(o.save) == "string" then o.save else blendPath
		if o.clip then
			table.insert(args, "--clip")
			table.insert(args, o.clip)
			if o.save then
				table.insert(args, "--save")
				table.insert(args, savePath)
			end
		elseif o.spec or not fs.isFile(blendPath) then
			if not okSpec then
				return Run.step(`bake {name}`, false, "", {
					next_action = `no {blendPath} and no spec to bake from — lune run kit new anim {name}`,
				})
			end
			table.insert(args, "--spec")
			table.insert(args, specPath)
			if o.save then
				table.insert(args, "--save")
				table.insert(args, savePath)
			end
		else
			table.insert(args, "--blend")
			table.insert(args, blendPath)
		end
		return Run.content(
			`bake {name}`,
			Run.tool("blender"),
			blenderArgs("kit/anim/bake.py", args),
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.gaitTool(gaitPath: string): string
	local ok, g = readJson(gaitPath)
	if ok and type(g) == "table" and g.rig == "R6" then
		return "kit/anim/gait_r6.py"
	end
	return "kit/anim/gait.py"
end

function Pipeline.gaitStep(name: string, gaitPath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		return Run.content(
			`gait {name}`,
			Run.tool("python"),
			{ Pipeline.gaitTool(gaitPath), gaitPath, "--out", out },
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.importTool(importPath: string): string
	local ok, spec = readJson(importPath)
	if ok and type(spec) == "table" and isRobloxModel(spec.file) then
		return "kit/anim/kfs_import.py"
	end
	return "kit/anim/retarget.py"
end

function Pipeline.importStep(name: string, importPath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		local ok, spec = readJson(importPath)
		if ok and type(spec) == "table" and isRobloxModel(spec.file) then
			return Run.content(
				`import {name}`,
				Run.tool("python"),
				{ "kit/anim/kfs_import.py", tostring(spec.file), "--spec", importPath, "--out", out },
				{ KIT_BUILD = Config.path("build") }
			)
		end
		return Run.content(
			`import {name}`,
			Run.tool("blender"),
			blenderArgs("kit/anim/retarget.py", { importPath, "--out", out }),
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.rearmStep(name: string, rearmPath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		return Run.content(
			`rearm {name}`,
			Run.tool("python"),
			{ "kit/anim/rearm.py", rearmPath, "--out", out },
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.dossierStep(name: string, specPath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		return Run.content(
			`dossier {name}`,
			Run.tool("python"),
			{ "kit/anim/proc_candidates.py", "emit", specPath, "--out", out },
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.warpStep(name: string, warpPath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		return Run.content(
			`warp {name}`,
			Run.tool("python"),
			{ "kit/anim/warp.py", warpPath, "--out", out },
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.poseStep(name: string, posePath: string): () -> Run.Step
	return function()
		if not fs.isFile(OWNER_RIG) then
			return Run.step(`pose {name}`, false, "", {
				next_action = `no {OWNER_RIG}: the owner's R6 rig is the pose source's body (copy it there)`,
			})
		end
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		local blend = Config.build("animations") .. `/{name}.r6.blend`
		return Run.content(`pose {name}`, Run.tool("blender"), {
			"-b",
			OWNER_RIG,
			"--disable-autoexec",
			"--python-exit-code",
			"2",
			"-P",
			"kit/anim/pose_r6.py",
			"--",
			posePath,
			"--out",
			out,
			"--save",
			blend,
		}, { KIT_BUILD = Config.path("build") })
	end
end

function Pipeline.feelStep(name: string, feelPath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		return Run.content(
			`feel {name}`,
			Run.tool("python"),
			{ "kit/anim/feel.py", feelPath, "--out", out },
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

function Pipeline.moveStep(name: string, movePath: string): () -> Run.Step
	return function()
		Config.ensureDir(Config.build("animations"))
		local out = Config.build("animations") .. `/{name}.clip.json`
		return Run.content(
			`move {name}`,
			Run.tool("python"),
			{ "kit/anim/strike.py", movePath, "--out", out },
			{ KIT_BUILD = Config.path("build") }
		)
	end
end

Pipeline.ASKS = { "match", "hands", "slides", "contact", "on_blade", "target", "upper" }
function Pipeline.blendAsks(clip: any, pose: any): any
	if type(pose) ~= "table" or type(clip) ~= "table" then
		return clip
	end
	for _, k in Pipeline.ASKS do
		if pose[k] ~= nil and clip[k] == nil then
			clip[k] = pose[k]
		end
	end
	return clip
end

function Pipeline.mergeMeta(clip: any, spec: any): any
	if type(spec) ~= "table" then
		return clip
	end
	for _, k in
		{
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
	do
		Motion.applyMetaKey(clip, spec, k)
	end
	return Motion.finalizeMeta(clip, spec)
end

function Pipeline.cutscenesStale(text: string, metas: { [string]: any }): { string }
	local out = {}
	local eqs = string.match(text, "JSONDecode%(%[(=+)%[")
	local body = eqs and string.match(text, "JSONDecode%(%[" .. eqs .. "%[(.*)%]" .. eqs .. "%]%)")
	local ok, all = pcall(serde.decode, "json", body or "")
	if not ok or type(all) ~= "table" then
		return {
			"Cutscenes.luau cannot be read - re-plan every cutscene: lune run kit anim cutscene <script> --timeline",
		}
	end
	local names = {}
	for name in all do
		table.insert(names, name)
	end
	table.sort(names)
	for _, name in names do
		local src = (all[name] :: any).sources
		local script = type(src) == "table" and type(src.script) == "table" and src.script.path or nil
		local redo = `lune run kit anim cutscene {script or `assets/animations/cutscenes/{name}.json`} --timeline`
		local why: string? = nil
		if type(src) ~= "table" then
			why = "it names no sources (made before the staleness check)"
		elseif script and not fs.isFile(script) then
			why = `its script {script} is gone`
		elseif script then
			local now = serde.hash("sha256", (string.gsub(fs.readFile(script), "\r\n", "\n")))
			if now ~= src.script.sha256 then
				why = `its script {script} changed`
			end
		end
		if not why and type(src) == "table" and type(src.clips) == "table" then
			for clip, fp in src.clips do
				local m = metas[clip]
				if not m then
					why = `it plays {clip}, which the game no longer has`
					break
				end
				local evs = m.events or {}
				local same = math.abs((tonumber(m.duration) or 0) - (tonumber(fp.duration) or 0)) < 1e-3
					and #evs == #(fp.events or {})
				if same then
					for i, e in evs do
						local f = fp.events[i]
						if e.name ~= f[1] or math.abs((tonumber(e.t) or 0) - (tonumber(f[2]) or 0)) >= 1e-3 then
							same = false
							break
						end
					end
				end
				if not same then
					why = `{clip} changed since it was planned (its length or its events)`
					break
				end
			end
		end
		if why then
			table.insert(out, `Cutscenes.luau: {name} is stale - {why} - run: {redo}`)
		end
	end
	return out
end

function Pipeline.quarantined(name: string): boolean
	local excl = Config.excludedDossiers()
	if next(excl) == nil then
		return false
	end
	for _, src in Pipeline.sources({ name }) do
		return quarantinedSource(src, excl)
	end
	return false
end

function Pipeline.dossierGate(only: { string }?): ({ [string]: string }, { [string]: string })
	local dir = Config.path("anims")
	local okL, legacyFile = readJson(`{dir}/dossiers/_legacy.json`)
	local legacy: { [string]: boolean } = {}
	if okL and type(legacyFile) == "table" and type(legacyFile.sources) == "table" then
		for _, n in legacyFile.sources do
			legacy[n] = true
		end
	end
	local pairs_: { string } = {}
	for _, src in Pipeline.sources(only) do
		if src.import or legacy[src.name] then
			continue
		end
		local dossier: string? = nil
		for _, file in { src.spec, src.pose, src.move, src.gait, src.rearm, src.feel, src.warp, src.dossier } do
			local ok, data = readJson(file :: string)
			if file and ok and type(data) == "table" and type(data.dossier) == "string" then
				dossier = data.dossier
				break
			end
		end
		local snake = string.lower((string.gsub(src.name, "([%l%d])(%u)", "%1_%2")))
		if Config.excludedDossiers()[dossier or snake] then
			continue
		end
		table.insert(pairs_, `{src.name}={dossier or snake}={src.move or ""}`)
	end
	local out: { [string]: string } = {}
	local coverage: { [string]: string } = {}
	if #pairs_ == 0 then
		return out, coverage
	end
	local args = { "kit/anim/proc_dossier.py", "gate" }
	for _, p in pairs_ do
		table.insert(args, p)
	end
	local step = Run.spawn("anim dossiers", Run.tool("python"), args, true)
	if step.result and type(step.result.missing) == "table" then
		for name, why in step.result.missing do
			out[name] = tostring(why)
		end
	elseif not step.ok then
		for _, p in pairs_ do
			out[string.match(p, "^([^=]+)") :: string] = `the dossier check crashed: {step.tail}`
		end
	end
	if step.result and type(step.result.coverage) == "table" then
		for name, said in step.result.coverage do
			coverage[name] = tostring(said)
		end
	end
	return out, coverage
end

function Pipeline.propsStale(): { string }
	local keep = Config.build("animations") .. "/props"
	if not fs.isDir(keep) then
		return {}
	end
	local step = Run.spawn(
		"anim props",
		Run.tool("python"),
		{ "kit/anim/prop_rig.py", "stale-all", keep, Config.build("models") },
		true
	)
	if step.ok then
		return {}
	end
	local r = step.result
	if type(r) == "table" and type(r.stale) == "table" then
		return r.stale
	end
	return { `the props' check crashed: {step.tail}` }
end

function Pipeline.matchTables(name: string, clip: any): (any?, string?)
	local dir = Config.build("animations") .. "/_match"
	Config.ensureDir(dir)
	local tag = string.format("%d_%d", math.floor(os.clock() * 1e6), math.random(1, 1e9))
	local inPath, outPath = `{dir}/{name}.{tag}.clip.json`, `{dir}/{name}.{tag}.match.json`
	fs.writeFile(inPath, serde.encode("json", clip))
	local step = Run.spawn(
		`match tables {name}`,
		Run.tool("python"),
		{ "kit/anim/match_tables.py", "for", inPath, "--out", outPath },
		true
	)
	local tables: any = nil
	if step.ok and fs.isFile(outPath) then
		local okT, decoded = pcall(serde.decode, "json" :: any, fs.readFile(outPath))
		if okT and type(decoded) == "table" then
			tables = decoded
		end
	end
	for _, p in { inPath, outPath } do
		if fs.isFile(p) then
			fs.removeFile(p)
		end
	end
	if tables then
		return tables, nil
	end
	local r = step.result
	return nil, if type(r) == "table" and type(r.summary) == "string" then r.summary else step.tail
end

function Pipeline.finish(name: string, clip: any): (any?, string?)
	local dir = Config.build("animations") .. "/_finish"
	Config.ensureDir(dir)
	local tag = string.format("%d_%d", math.floor(os.clock() * 1e6), math.random(1, 1e9))
	local inPath, outPath = `{dir}/{name}.{tag}.clip.json`, `{dir}/{name}.{tag}.finished.json`
	fs.writeFile(inPath, serde.encode("json", clip))
	local step = Run.spawn(
		`finish {name}`,
		Run.tool("python"),
		{ "kit/anim/finish.py", "apply", inPath, "--out", outPath },
		true
	)
	local done: any = nil
	if step.ok and fs.isFile(outPath) then
		local okT, decoded = pcall(serde.decode, "json" :: any, fs.readFile(outPath))
		if okT and type(decoded) == "table" and type(decoded.joints) == "table" then
			done = decoded
		end
	end
	for _, p in { inPath, outPath } do
		if fs.isFile(p) then
			fs.removeFile(p)
		end
	end
	if done then
		return done, nil
	end
	local r = step.result
	return nil, if type(r) == "table" and type(r.summary) == "string" then r.summary else step.tail
end

Pipeline.LEGS = { "Right Leg", "Left Leg" }
Pipeline.UPPER_TORSO_DEG = 15
Pipeline.UPPER_TORSO_STUDS = 0.1

function Pipeline.upperClip(clip: any): (any?, string?)
	if type(clip) ~= "table" or clip.upper ~= true then
		return nil, `"upper" is true (the move is also built legs-free), false, or left out`
	end
	if clip.rig ~= "R6" then
		return nil, `an upper-body version is made of an R6 clip (this one is {tostring(clip.rig)})`
	end
	if clip.mask == "upper" then
		return nil, `it is an upper-body move already ("mask": "upper"): it needs no second version`
	end
	local travel = 0
	for _, f in if type(clip.root) == "table" then clip.root else {} do
		travel = math.max(travel, math.sqrt((f[5] or 0) ^ 2 + (f[7] or 0) ^ 2))
	end
	if travel > 0.05 then
		return nil,
			string.format(
				"it travels %.2f studs (a root track): a move that moves the whole body cannot be played over the walk",
				travel
			)
	end
	local torso = if type(clip.joints) == "table" and type(clip.joints.Torso) == "table"
		then clip.joints.Torso.frames
		else nil
	if type(torso) == "table" and #torso > 0 then
		local f0 = torso[1]
		local turn, move = 0, 0
		for _, f in torso do
			local dot = math.abs(f[1] * f0[1] + f[2] * f0[2] + f[3] * f0[3] + f[4] * f0[4])
			turn = math.max(turn, math.deg(2 * math.acos(math.min(1, dot))))
			move = math.max(move, math.sqrt((f[5] - f0[5]) ^ 2 + (f[6] - f0[6]) ^ 2 + (f[7] - f0[7]) ^ 2))
		end
		if turn > Pipeline.UPPER_TORSO_DEG or move > Pipeline.UPPER_TORSO_STUDS then
			return nil,
				string.format(
					"its torso turns %.0f degrees and moves %.2f studs (at most %d and %.1f): R6 has no waist, so the walking "
						.. "legs would be carried with it",
					turn,
					move,
					Pipeline.UPPER_TORSO_DEG,
					Pipeline.UPPER_TORSO_STUDS
				)
		end
	end
	local joints: { [string]: any } = {}
	local dropped, kept = 0, 0
	for name, track in if type(clip.joints) == "table" then clip.joints else {} do
		if table.find(Pipeline.LEGS, name) then
			dropped += 1
		else
			joints[name] = track
			kept += 1
		end
	end
	if dropped == 0 or kept == 0 then
		return nil, "it keys no leg (nothing to leave out) or nothing but legs (nothing left)"
	end
	local up = table.clone(clip)
	up.name = tostring(clip.name) .. "Upper"
	up.joints = joints
	up.mask = "upper"
	up.root, up.warp, up.upper, up.match, up.additive = nil, nil, nil, nil, nil
	return up, nil
end

function Pipeline.motionDb(setPath: string, clipsByName: { [string]: any }): (any?, string?)
	local okS, spec = pcall(serde.decode, "json" :: any, fs.readFile(setPath))
	if not okS or type(spec) ~= "table" then
		return nil, `{setPath} is not valid JSON`
	end
	local dir = Config.build("animations")
		.. string.format("/_match/set_%d_%d", math.floor(os.clock() * 1e6), math.random(1, 1e9))
	Config.ensureDir(dir)
	local okW, whyW = pcall(function()
		for _, name in if type(spec.clips) == "table" then spec.clips else {} do
			local plain = type(name) == "string" and not string.find(name, "[/\\:]") and string.sub(name, 1, 1) ~= "."
			local clip = if plain then clipsByName[name] else nil
			if clip then
				fs.writeFile(`{dir}/{name}.clip.json`, serde.encode("json", clip))
			end
		end
	end)
	if not okW then
		pcall(fs.removeDir, dir)
		return nil, `a clip of the set could not be handed to the database ({tostring(whyW)})`
	end
	local outPath = `{dir}/db.json`
	local step = Run.spawn(
		"motion set",
		Run.tool("python"),
		{ "kit/anim/match_tables.py", "set", setPath, "--clips", dir, "--out", outPath },
		true
	)
	local db: any = nil
	if step.ok and fs.isFile(outPath) then
		local okD, decoded = pcall(serde.decode, "json" :: any, fs.readFile(outPath))
		if okD and type(decoded) == "table" then
			db = decoded
		end
	end
	pcall(fs.removeDir, dir)
	if db then
		return db, nil
	end
	local r = step.result
	return nil, if type(r) == "table" and type(r.summary) == "string" then r.summary else step.tail
end

function Pipeline.jsonModule(comment: string, value: any, pretty: boolean?): string
	local json = serde.encode("json", value, pretty == true)
	local eq = "=="
	while string.find(json, "]" .. eq .. "]", 1, true) do
		eq ..= "="
	end
	return `-- {comment}\nreturn game:GetService("HttpService"):JSONDecode([{eq}[` .. json .. `]{eq}])\n`
end

return Pipeline
