-- world_audit.luau — world playability checks, navigation/perf audits, world bible, refs, lessons, plan, and direction.
local fs = require("@lune/fs")

local Config = require("../lib/config")
local Run = require("../lib/run")

local WorldAudit = {}

-- THE WORLD'S ROUTE STAGES: W1 the bible and the walked greybox, W2 one 40 x 40 corner — what the owner
-- approves before a world is dressed in meshes and before it is scaled to whole streets
-- (kit approve world <Name> "<his words>" --by owner --stage greybox | corner; the lock: LaneLocks.worldStages)
local function bibleCmd(args: { string }): number
	local name = args[1]
	if not name then
		return Run.report(
			"world-bible",
			{},
			Run.CODES.USAGE,
			"world bible: which world?",
			"lune run kit world bible <Name>"
		)
	end
	local call = { "kit/world/bible.py", name, "--worlds", Config.path("worlds"), "--build", Config.build("worlds") }
	if table.find(args, "--write") then
		table.insert(call, "--write")
	end
	local step = Run.content("world bible", Run.tool("python"), call)
	local r = step.result or {}
	for _, problem in r.problems or {} do
		print("  " .. problem)
	end
	return Run.report(
		"world-bible",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world bible: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

-- the world's REFERENCES measured (kit/world/refs.py): <worlds>/refs/<Name>/*.png|jpg -> REFS.md + the identity
-- <worlds>/identities/<name>.json; --vs <render> = one difference + one edit against it (no score)
local function refsCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-refs",
			{},
			Run.CODES.USAGE,
			"world refs: which world?",
			"lune run kit world refs <Name> [--vs <render.png>]"
		)
	end
	local dir = `{Config.path("worlds")}/refs/{name}`
	local ident = `{Config.path("worlds")}/identities/{string.lower(name)}.json`
	local argv = { "kit/world/refs.py", dir, ident, "--name", name }
	for i, a in args do
		if a == "--vs" and args[i + 1] then
			argv = { "kit/world/refs.py", "--vs", Config.resolve(args[i + 1]), ident }
		end
	end
	local step = Run.content("world refs", Run.tool("python"), argv)
	local r = step.result or {}
	return Run.report(
		"world-refs",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world refs: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

-- the world's lessons ANSWERED before it is built: <worlds>/<Name>.lessons.md holds the lessons ranked for
-- the world (kit/lib/answers.luau); each of the first five is applied (how) or skipped (why); answered, the
-- applied ones are recorded on the world as named citations.
local function lessonsCmd(args: { string }): number
	local Answers = require("../lib/answers")
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-lessons",
			{},
			Run.CODES.USAGE,
			"world lessons: which world?",
			"lune run kit world lessons <Name> [--show]"
		)
	end
	local command = `lune run kit world lessons {name}`
	local path = `{Config.path("worlds")}/{name}.lessons.md`
	local show = table.find(args, "--show") ~= nil
	if show or not fs.isFile(path) then
		local text, ids, must = Answers.sheet("world", name, command)
		for line in string.gmatch(text, "[^\n]+") do
			if string.find(line, "<!-- ANSWER", 1, true) or (show and string.find(line, "<!-- optional", 1, true)) then
				print("  " .. string.gsub(string.gsub(line, "^<!%-%- ", ""), " %-%->$", ""))
			end
		end
		if show then
			return Run.report(
				"world-lessons",
				{},
				Run.CODES.PASS,
				`world lessons {name}: {#ids} lesson(s) ranked for it (shown; nothing written)`,
				command
			)
		end
		fs.writeFile(path, text)
		Answers.start(path, "world", name, must)
		return Run.report(
			"world-lessons",
			{},
			Run.CODES.PASS,
			`world lessons {name}: the sheet of {#ids} ranked lesson(s), {#must} to answer -> {path}`,
			if #must > 0
				then `answer each of the {#must} ANSWER lessons in {path} ("- <id>: how this world applies it" or "- skip <id>: why not", 6+ words), then: {command}`
				else `no lesson shares two words with this world: apply an optional one or write "- none: <why>" in {path}, then: {command}`
		)
	end
	-- a sheet with no record (written by hand, before the record, or its record lost): its lessons to answer are
	-- ranked again now and kept - never only what the sheet's own comments still say
	if not Answers.entry(path) then
		local _, _, must = Answers.sheet("world", name, command)
		Answers.start(path, "world", name, must)
		print(`  no record of this sheet's lessons: {#must} ranked again now and kept in board/answers.json`)
	end
	local sheet = fs.readFile(path)
	local r = Answers.check(sheet, "world", path)
	if #r.problems > 0 then
		for _, p in r.problems do
			print(`  {p}`)
		end
		return Run.report(
			"world-lessons",
			{},
			Run.CODES.CONTENT,
			`world lessons {name}: {#r.problems} to answer before building`,
			`answer them in {path}, then: {command}`
		)
	end
	local recorded = Answers.record("world", name, r.applied)
	Answers.passed(path, "world", name, sheet, r)
	return Run.report(
		"world-lessons",
		{},
		Run.CODES.PASS,
		`world lessons {name}: {#r.applied} applied, {#r.skipped} skipped{if recorded
			then ` - the applied ones recorded on {name} (the owner's verdict on it credits or flags each)`
			else ""}`,
		`build the world (lune run kit world plan {name}); commit {path}, board/answers.json and board/citations.json`
	)
end

-- ONE world's route, stage by stage, from the game's own files (kit/world/plan.py): refs -> terrain -> materials ->
-- meshes -> dressing -> check -> look -> studio -> verdict; the first stage not done gets its commands
local function planCmd(args: { string }): number
	local name = args[1]
	if not name then
		return Run.report(
			"world-plan",
			{},
			Run.CODES.USAGE,
			"world plan: which world?",
			"lune run kit world plan <Name>"
		)
	end
	-- the world's family (kit/lib/families.luau) decides whether past house layouts are examples for it
	local family = require("../lib/families").ofPiece("world", name)
	local argv = { "kit/world/plan.py", name }
	if family then
		table.insert(argv, "--family")
		table.insert(argv, family)
	end
	local step = Run.content("world plan", Run.tool("python"), argv)
	local r = step.result or {}
	for i, st in r.stages or {} do
		print(
			string.format(
				"  %d %-36s %-8s %s",
				i,
				st.title,
				string.upper(st.status),
				if #(st.missing or {}) > 0 then "- " .. table.concat(st.missing, "; ") else ""
			)
		)
	end
	for _, st in r.stages or {} do
		if st.key == r.next then
			print("")
			print(`  next: {st.title}`)
			for _, c in st.commands do
				print(`    {c}`)
			end
		end
	end
	-- the past house layouts that share this world's words (examples, never a template)
	if type(r.examples) == "table" and #r.examples > 0 then
		print("")
		print("  past layouts to read before planning interiors (the world lane's own; its own plan stays its own):")
		for _, e in r.examples do
			print(`    {e}`)
		end
	end
	return Run.report(
		"world-plan",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`{r.summary or "world plan: crashed"}`,
		r.next_action or "read the error above"
	)
end

-- DIRECTION before an original piece of the world (kit/direction.py): <worlds>/direction/<Piece>.md with its frames
local function directionCmd(args: { string }): number
	local name = args[1]
	if not name or string.sub(name, 1, 2) == "--" then
		return Run.report(
			"world-direction",
			{},
			Run.CODES.USAGE,
			"world direction: which piece?",
			"lune run kit world direction <Piece> [--new]"
		)
	end
	local doc = `{Config.path("worlds")}/direction/{name}.md`
	local step = Run.content("world direction", Run.tool("python"), {
		"kit/direction.py",
		if table.find(args, "--new") then "new" else "check",
		doc,
		"--lane",
		"world",
		"--name",
		name,
	})
	local r = step.result or {}
	return Run.report(
		"world-direction",
		{ step },
		if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
		`world direction: {r.summary or "crashed"}`,
		r.next_action or "read the error above"
	)
end

function WorldAudit.register(ctx: any)
	-- flatten + check as ONE step (selftest fixtures and kit verify use it)
	local function checkStep(target: string): Run.Step
		local flat, out = ctx.flatten(target)
		if not out then
			return flat
		end
		return Run.content(`world check {target}`, Run.tool("python"), { "kit/world/worldcheck.py", out :: string })
	end
	ctx.WorldCmd.checkStep = checkStep

	ctx.add("check", {
		usage = "world check <Name|blueprint.json>",
		about = "prove it PLAYS: R6 reachability (walk / climb / drop / gap-jump), traps, spawn fairness, exposure, sightlines, camera clearance, knockback room -> build/worlds/checks/<name>.png",
		run = function(args: { string }): number
			local target = args[1]
			if not target then
				return Run.report(
					"world-check",
					{},
					Run.CODES.USAGE,
					"world check: which world?",
					"lune run kit world check <Name>"
				)
			end
			local flat, out = ctx.flatten(target)
			if not out then
				return Run.report(
					"world-check",
					{ flat },
					Run.CODES.CONTENT,
					`world check: {flat.tail}`,
					flat.result and flat.result.next_action or "fix the blueprint"
				)
			end
			local step = Run.content("world check", Run.tool("python"), { "kit/world/worldcheck.py", out :: string })
			local r = step.result or {}
			for _, e in r.errors or {} do
				print("  ERROR " .. e)
			end
			for _, w in r.warnings or {} do
				print("  warn  " .. w)
			end
			return Run.report(
				"world-check",
				{ flat, step },
				if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
				`world check: {r.summary or "crashed"}`,
				r.next_action or "read the error above"
			)
		end,
	})
	ctx.add("nav", {
		usage = "world nav <Name|blueprint.json> [--cell 256] [--rigs r6,r15]",
		about = "triangle-exact WedgePart raycasts, 3D R6+R15 capsule sweeps (stairs/ramps/doorways), and per-cell Roblox perf budgeting via kit/world/nav_audit.py",
		run = function(args: { string }): number
			return ctx.runPythonSub(
				"nav",
				"kit/world/nav_audit.py",
				args,
				"lune run kit world nav <Name|blueprint.json> [--cell 256]",
				true
			)
		end,
	})
	ctx.add("bible", {
		usage = "world bible <Name> [--write]",
		about = "the world's BIBLE (<worlds>/<Name>.bible.json: 1 stud = 0.28 m, its region cards - area, lamp rule, fixtures in words - and its landmarks) checked, each landmark SEEN from every spawn; --write: a starter from the blueprint",
		run = bibleCmd,
	})
	ctx.add("refs", {
		usage = "world refs <Name> [--vs <render.png>]",
		about = "measure the world's reference stills (assets/worlds/refs/<Name>/: horizon line, value structure, haze, saturation, palette) -> REFS.md + the world identity; --vs a render = ONE difference + ONE edit against it (no score)",
		run = refsCmd,
	})
	ctx.add("lessons", {
		usage = "world lessons <Name> [--show]",
		about = "the world's lessons ANSWERED before building: a sheet of the lessons ranked for it (<worlds>/<Name>.lessons.md); apply or skip each of the first five with a reason; answered, the applied ones are recorded on the world (the owner's verdict credits or flags each). --show prints the ranking only",
		run = lessonsCmd,
	})
	ctx.add("plan", {
		usage = "world plan <Name>",
		about = "ONE world's route stage by stage from its own files - refs, terrain (real land), materials, meshes, dressing, check, look, studio, the owner's verdict: done / partly / to do, what is missing, the next stage's commands (<= 5)",
		run = planCmd,
	})
	ctx.add("direction", {
		usage = "world direction <Piece> [--new]",
		about = "DIRECTION before an original piece (a castle, a region, a landmark): intent, the one idea, >= 6 references from more than one medium (take / leave), 3 pillars, bans, 3 directions each with a rendered frame -> <worlds>/direction/<Piece>.md; draft -> ready (show the owner the frames) -> picked (build to it)",
		run = directionCmd,
	})
end

return WorldAudit
