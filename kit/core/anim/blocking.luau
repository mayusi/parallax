--!strict
-- kit/core/anim/blocking.luau — Engine-agnostic blocking locks, pose sheets, stage approvals, and render looks.
local fs = require("@lune/fs")

local Config = require("../../lib/config")
local Paths = require("./paths")
local Run = require("../../lib/run")

local Blocking = {}

Blocking.BUILD_LOOKS = 4
Blocking.STAGES = { "blocking", "design" }

local readJson = Paths.readJson
local sha256Of = Paths.sha256Of
local OWNER_RIG = Paths.OWNER_RIG
local sheetClip = Paths.sheetClip

function Blocking.sheetDir(name: string): string
	return Config.build("animations") .. `/{name}.sheet`
end

function Blocking.sheetSteps(
	name: string,
	opts: {
		dossier: string?,
		strips: boolean?,
		clip: string?,
		dir: string?,
		move: string?,
		blocking: string?,
	}?
): { () -> Run.Step }
	local dir = (opts and opts.dir) or Blocking.sheetDir(name)
	local clipPath = (opts and opts.clip) or sheetClip(name)
	local env = { KIT_BUILD = Config.path("build") }
	return {
		function()
			local argv = {
				"kit/anim/pose_sheet.py",
				"plan",
				name,
				"--out",
				dir,
				"--clip",
				clipPath,
				"--anims",
				Config.path("anims"),
			}
			if opts and type(opts.dossier) == "string" then
				table.insert(argv, "--dossier")
				table.insert(argv, opts.dossier)
			end
			if opts and opts.strips == false then
				table.insert(argv, "--no-strips")
			end
			if opts and type(opts.move) == "string" then
				table.insert(argv, "--move")
				table.insert(argv, opts.move)
			end
			if opts and type(opts.blocking) == "string" then
				table.insert(argv, "--blocking")
				table.insert(argv, opts.blocking)
			end
			return Run.content(`sheet plan {name}`, Run.tool("python"), argv, env)
		end,
		function()
			local posedBlend: string? = nil
			local okC, c = readJson(clipPath)
			if
				okC
				and type(c) == "table"
				and type(c.source) == "table"
				and (c.source.kind == "pose" or c.source.posed == true)
				and type(c.source.blend) == "string"
				and fs.isFile(c.source.blend)
			then
				posedBlend = c.source.blend
			end
			local argv = {
				"-b",
				posedBlend or OWNER_RIG,
				"--disable-autoexec",
				"--python-exit-code",
				"2",
				"-P",
				"kit/anim/look_r6.py",
				"--",
				`{name}.r6`,
				"--clip",
				clipPath,
				"--out",
				dir,
				"--sheet",
				`{dir}/plan.json`,
			}
			if posedBlend then
				table.insert(argv, "--posed")
			end
			return Run.content(`sheet render {name}`, Run.tool("blender"), argv, env)
		end,
		function()
			return Run.content(`sheet {name}`, Run.tool("python"), { "-I", "kit/anim/pose_sheet.py", "pages", dir })
		end,
	}
end

function Blocking.keptStep(name: string, clipPath: string?): Run.Step?
	local anims = Config.path("anims")
	local clip = clipPath or sheetClip(name)
	if not fs.isFile(`{anims}/blocks/{name}.blocking.json`) or not fs.isFile(clip) then
		return nil
	end
	return Run.content(
		`kept {name}`,
		Run.tool("python"),
		{ "kit/anim/blocking.py", "kept", name, "--clip", clip, "--anims", anims },
		{ KIT_BUILD = Config.path("build") }
	)
end

function Blocking.beforeBlocking(posed: boolean?): { [string]: boolean }
	local out: { [string]: boolean } = {}
	local file = if posed then "_before_blocking_posed.json" else "_before_blocking.json"
	local okB, list = readJson(Config.path("anims") .. "/blocks/" .. file)
	if okB and type(list) == "table" and type(list.moves) == "table" then
		for _, n in list.moves do
			if type(n) == "string" then
				out[n] = true
			end
		end
	end
	return out
end

function Blocking.lockPairs(sources: { any }): { string }
	local out: { string } = {}
	local before, posedBefore = Blocking.beforeBlocking(), Blocking.beforeBlocking(true)
	for _, src in sources do
		if before[src.name] and (src.move or src.dossier) then
			continue
		end
		if src.move then
			table.insert(out, `{src.name}=move={src.move}`)
		elseif src.dossier then
			local okD, spec = readJson(src.dossier)
			if okD and type(spec) == "table" and type(spec.dossier) == "string" then
				table.insert(out, `{src.name}=blade={spec.dossier}`)
			end
		elseif src.pose and not src.blend and not posedBefore[src.name] then
			table.insert(out, `{src.name}=pose={src.pose}`)
		end
	end
	return out
end

function Blocking.stageApprove(stage: string, name: string, words: string, by: string?, id: string?): Run.Step
	local argv: { string }
	if stage == "blocking" then
		argv = { "kit/anim/blocking.py", "approve", name, words }
		for _, a in { "--out", Config.build("animations") .. `/{name}.blocking`, "--anims", Config.path("anims") } do
			table.insert(argv, a)
		end
	else
		argv = { "kit/anim/set_design.py", "approve", name, words }
	end
	if by then
		table.insert(argv, "--by")
		table.insert(argv, by)
	end
	if id then
		table.insert(argv, "--id")
		table.insert(argv, id)
	end
	if stage == "design" then
		for _, a in
			{
				"--page",
				Config.build("animations") .. `/{name}.design.png`,
				"--designs",
				Config.path("anims") .. "/designs",
			}
		do
			table.insert(argv, a)
		end
	end
	return Run.content(`anim {stage} {name}`, Run.tool("python"), argv, { KIT_BUILD = Config.path("build") })
end

function Blocking.blockingLock(pairs: { string }): { summary: string, next_action: string }?
	if #pairs == 0 then
		return nil
	end
	local argv = { "kit/anim/blocking.py", "lock" }
	for _, p in pairs do
		table.insert(argv, p)
	end
	table.insert(argv, "--anims")
	table.insert(argv, Config.path("anims"))
	local step = Run.spawn("anim blocking lock", Run.tool("python"), argv, true)
	if step.ok then
		return nil
	end
	local r = step.result
	if type(r) == "table" and type(r.summary) == "string" then
		return { summary = r.summary, next_action = tostring(r.next_action) }
	end
	return {
		summary = `anim: STOP - the blocking lock could not be read ({step.tail}): a new move is not made on a check that crashed`,
		next_action = `python {table.concat(argv, " ")}`,
	}
end

function Blocking.designLock(pairs: { string }): { summary: string, next_action: string }?
	local designs = Config.path("anims") .. "/designs"
	local styles: { string } = {}
	local game = Config.game()
	if game then
		if fs.isFile(`{Config.GAMES}/{game}/anim_style.json`) then
			table.insert(styles, `{Config.GAMES}/{game}/anim_style.json`)
		end
	elseif fs.isDir(Config.GAMES) then
		for _, g in fs.readDir(Config.GAMES) do
			if fs.isFile(`{Config.GAMES}/{g}/anim_style.json`) then
				table.insert(styles, `{Config.GAMES}/{g}/anim_style.json`)
			end
		end
		table.sort(styles)
	end
	if #pairs == 0 or (not fs.isDir(designs) and #styles == 0) then
		return nil
	end
	local argv = { "kit/anim/set_design.py", "lock" }
	for _, p in pairs do
		table.insert(argv, (string.match(p, "^([^=]+)") or p))
	end
	for _, kv in { { "--designs", designs }, { "--anims", Config.path("anims") } } do
		table.insert(argv, kv[1])
		table.insert(argv, kv[2])
	end
	for _, st in styles do
		table.insert(argv, "--style")
		table.insert(argv, st)
	end
	local step = Run.spawn("anim design lock", Run.tool("python"), argv, true)
	if step.ok then
		return nil
	end
	local r = step.result
	if type(r) == "table" and type(r.summary) == "string" then
		return { summary = r.summary, next_action = tostring(r.next_action) }
	end
	return {
		summary = `anim: STOP - the design lock could not be read ({step.tail}): a new move is not made on a check that crashed`,
		next_action = `python {table.concat(argv, " ")}`,
	}
end

function Blocking.sheet(
	name: string,
	opts: { dossier: string?, strips: boolean?, clip: string?, dir: string? }?
): (boolean, any, { Run.Step })
	local steps: { Run.Step } = {}
	for _, make in Blocking.sheetSteps(name, opts) do
		local step = make()
		table.insert(steps, step)
		if not step.ok then
			return false, step.result or {}, steps
		end
	end
	return true, steps[#steps].result or {}, steps
end

function Blocking.sheetState(name: string, dir: string?): (string, string?)
	local okL, look = readJson((dir or Blocking.sheetDir(name)) .. "/look.json")
	if not okL or type(look) ~= "table" or type(look.look) ~= "string" then
		return "none", nil
	end
	if type(look.inputs) ~= "table" or type(look.inputs_sha256) ~= "string" then
		return "stale", look.look
	end
	for _, path in look.inputs do
		if type(path) ~= "string" or not fs.isFile(path) then
			return "stale", look.look
		end
	end
	if type(look.reference_files) == "table" then
		for path, existed in look.reference_files do
			if type(path) == "string" and fs.isFile(path) ~= (existed == true) then
				return "stale", look.look
			end
		end
	end
	return if sha256Of(look.inputs) == look.inputs_sha256 then "fresh" else "stale", look.look
end

function Blocking.buildLooks(names: { string }, named: boolean, skip: boolean?, rig: string?): { string }
	local build = Config.build("animations")
	if not fs.isFile(rig or OWNER_RIG) then
		return {
			`LOOK: {build}/ - only the box strips (<Name>.png): this project has no {rig or OWNER_RIG}, the rig a move's sheet is rendered on`,
		}
	end
	local sorted = {}
	for _, n in names do
		if string.sub(n, -4) ~= "_R15" and not table.find(sorted, n) then
			table.insert(sorted, n)
		end
	end
	table.sort(sorted)
	local lines = {}
	if not named then
		local fresh, stale = 0, {}
		for _, n in sorted do
			local state = Blocking.sheetState(n)
			if state == "fresh" then
				fresh += 1
			elseif state == "stale" then
				table.insert(stale, n)
			end
		end
		for i = 1, math.min(#stale, 3) do
			table.insert(
				lines,
				`LOOK: {Blocking.sheetDir(stale[i])}/ - {stale[i]} changed since its sheet was made: lune run kit anim sheet {stale[i]}`
			)
		end
		if #stale > 3 then
			table.insert(lines, `LOOK: {build}/ - and {#stale - 3} more move(s) changed since their sheets`)
		end
		table.insert(
			lines,
			`LOOK: {build}/ - {#sorted} clip(s) built, each with its box strip <Name>.png; {fresh} have a current sheet (<Name>.sheet/pose_sheet.png). A move you are working on: lune run kit anim sheet <Name> (or build it by name: the build then renders it)`
		)
		return lines
	end
	local rendered = 0
	for _, n in sorted do
		local dir = Blocking.sheetDir(n)
		local state, kept = Blocking.sheetState(n)
		if state == "fresh" and kept then
			table.insert(lines, `{kept} [{n}: unchanged since this sheet]`)
		elseif skip then
			local was = if state == "stale" then "from BEFORE this build" else "not made"
			table.insert(
				lines,
				`LOOK: {dir}/ - {n} was built and its sheet is {was} (--no-look): lune run kit anim sheet {n}`
			)
		elseif rendered >= Blocking.BUILD_LOOKS then
			table.insert(
				lines,
				`LOOK: {dir}/ - {n} is not rendered (this build rendered {Blocking.BUILD_LOOKS} sheets already): lune run kit anim sheet {n}`
			)
		else
			rendered += 1
			local ok, r = Blocking.sheet(n)
			if ok and type(r.look) == "string" then
				table.insert(lines, `{r.look} [{n}: rendered by this build]`)
			else
				table.insert(
					lines,
					`LOOK: {dir}/ - NOT rendered for {n} ({r.summary or "the sheet failed"}): lune run kit anim sheet {n}`
				)
			end
		end
	end
	if #lines == 0 then
		table.insert(lines, `LOOK: {build}/ - nothing was built that a sheet can show`)
	end
	return lines
end

return Blocking
