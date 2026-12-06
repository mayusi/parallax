-- world_look.luau — world visual preview, Blender station looks, Studio scratch captures, web viewer,
-- contact sheets, gallery, starter demo pipeline, lighting passes, sky cubes, direction frames, and review boards.
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local Config = require("../lib/config")
local LightingCompiler = require("../engines/roblox/world/lighting_compiler")
local Run = require("../lib/run")
local World = require("../lib/world")

local WorldLook = {}

export type DemoBlueprint = {
	name: string,
	slug: string,
	file: string,
	path: string,
	style: string,
	description: string,
	valid: boolean,
	error: string?,
	blueprint: any?,
}

export type DemoGalleryEntry = {
	name: string,
	slug: string,
	style: string,
	description: string?,
	parts: number,
	navPassed: boolean?,
	navErrors: number?,
	navWarnings: number?,
	hlodSourceTris: number?,
	hlodProxyTris: number?,
	hlodReduction: number?,
	hlodCells: number?,
	rbxlx: string?,
	compiledJson: string?,
	hlodManifest: string?,
}

local function escapeHtml(text: string): string
	local s = string.gsub(text, "&", "&amp;")
	s = string.gsub(s, "<", "&lt;")
	s = string.gsub(s, ">", "&gt;")
	s = string.gsub(s, '"', "&quot;")
	s = string.gsub(s, "'", "&#39;")
	return s
end

local function inferStyle(bp: any): string
	if type(bp) ~= "table" then
		return "default"
	end
	for _, key in { "style", "archStyle", "theme" } do
		if type(bp[key]) == "string" and bp[key] ~= "" then
			return bp[key]
		end
	end
	if type(bp.meta) == "table" and type(bp.meta.style) == "string" and bp.meta.style ~= "" then
		return bp.meta.style
	end
	if type(bp.build) == "table" then
		for _, step in bp.build do
			if type(step) == "table" then
				for _, spec in step do
					if type(spec) == "table" and type(spec.style) == "string" and spec.style ~= "" then
						return spec.style
					end
				end
			end
		end
	end
	if type(bp.lighting) == "string" and bp.lighting ~= "" then
		return bp.lighting
	elseif type(bp.lighting) == "table" and type(bp.lighting.preset) == "string" and bp.lighting.preset ~= "" then
		return bp.lighting.preset
	end
	return "default"
end

-- Discover starter world blueprints under `dir` (default: `examples/worlds`), sorted deterministically by filename.
-- Handles missing or empty directories gracefully by returning `{}`.
function WorldLook.discoverBlueprints(dir: string?): { DemoBlueprint }
	local root = dir or "examples/worlds"
	if not fs.isDir(root) then
		return {}
	end
	local files = fs.readDir(root)
	table.sort(files)
	local out: { DemoBlueprint } = {}
	for _, f in files do
		if string.sub(f, -5) == ".json" then
			local path = `{root}/{f}`
			if fs.isFile(path) then
				local slug = string.sub(f, 1, -6)
				local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(path))
				if ok and type(bp) == "table" then
					local name = if type(bp.name) == "string" and bp.name ~= "" then bp.name else slug
					local desc = if type(bp.description) == "string"
						then bp.description
						elseif type(bp.pitch) == "string" then bp.pitch
						elseif type(bp._note) == "string" then bp._note
						else ""
					table.insert(out, {
						name = name,
						slug = slug,
						file = f,
						path = path,
						style = inferStyle(bp),
						description = desc,
						valid = true,
						blueprint = bp,
					})
				else
					table.insert(out, {
						name = slug,
						slug = slug,
						file = f,
						path = path,
						style = "invalid",
						description = "",
						valid = false,
						error = `{path}: invalid JSON`,
					})
				end
			end
		end
	end
	return out
end

-- Build a deterministic list of planned pipeline steps for `--dry-run` reporting and tests.
function WorldLook.planDemo(entries: { DemoBlueprint }, outDir: string?): { { world: string, steps: { string } } }
	local galleryDir = outDir or (Config.build("worlds") .. "/gallery")
	local plans = {}
	for _, e in entries do
		local worldDir = `{galleryDir}/{e.slug}`
		table.insert(plans, {
			world = e.name,
			steps = {
				`compile blueprint ({e.path}) -> {worldDir}/{e.slug}.json`,
				`nav audit (kit/world/nav_audit.py) -> {worldDir}/nav/{e.name}.nav_audit.json`,
				`hlod bake (kit/world/hlod_baker.py) -> {worldDir}/hlod/hlod_manifest.json`,
				`rojo build (when available) -> {worldDir}/{e.slug}.rbxlx`,
			},
		})
	end
	return plans
end

-- Pure deterministic static HTML gallery index builder summarizing part counts, styles, nav pass/fail, and HLOD stats.
function WorldLook.renderGalleryHtml(entries: { DemoGalleryEntry }, opts: { title: string? }?): string
	local title = if opts
			and type(opts.title) == "string"
			and opts.title ~= ""
		then opts.title
		else "Parallax Starter Worlds Gallery"
	local totalParts = 0
	local navPassedCount = 0
	local totalSourceTris = 0
	local totalProxyTris = 0
	for _, e in entries do
		totalParts += e.parts or 0
		if e.navPassed == true then
			navPassedCount += 1
		end
		totalSourceTris += e.hlodSourceTris or 0
		totalProxyTris += e.hlodProxyTris or 0
	end
	local overallReduction = if totalProxyTris > 0
		then string.format("%.2fx", totalSourceTris / totalProxyTris)
		else "n/a"

	local cards = {}
	for _, e in entries do
		local navBadgeClass, navLabel
		if e.navPassed == true then
			navBadgeClass = "badge pass"
			navLabel = "NAV PASS"
		elseif e.navPassed == false then
			navBadgeClass = "badge fail"
			navLabel = `NAV FAIL ({e.navErrors or 0} err)`
		else
			navBadgeClass = "badge neutral"
			navLabel = "NAV SKIPPED"
		end
		local hlodText = if e.hlodSourceTris ~= nil and e.hlodProxyTris ~= nil
			then `{e.hlodSourceTris} &rarr; {e.hlodProxyTris} tris ({if e.hlodReduction
				then string.format("%.2fx", e.hlodReduction)
				else "n/a"}, {e.hlodCells or 0} cells)`
			else "not baked"
		local links = {}
		if type(e.compiledJson) == "string" and e.compiledJson ~= "" then
			table.insert(links, `<a href="{escapeHtml(e.compiledJson)}">Compiled JSON</a>`)
		end
		if type(e.hlodManifest) == "string" and e.hlodManifest ~= "" then
			table.insert(links, `<a href="{escapeHtml(e.hlodManifest)}">HLOD Manifest</a>`)
		end
		if type(e.rbxlx) == "string" and e.rbxlx ~= "" then
			table.insert(links, `<a href="{escapeHtml(e.rbxlx)}">Place (.rbxlx)</a>`)
		end
		local descHtml = if type(e.description) == "string" and e.description ~= ""
			then `<p class="desc">{escapeHtml(e.description)}</p>`
			else ""
		local linksHtml = if #links > 0 then `<div class="links">{table.concat(links, " &middot; ")}</div>` else ""
		table.insert(
			cards,
			table.concat({
				`    <article class="card" data-world="{escapeHtml(e.slug)}">`,
				`      <div class="card-head">`,
				`        <h2>{escapeHtml(e.name)}</h2>`,
				`        <span class="badge style">{escapeHtml(e.style)}</span>`,
				`      </div>`,
				if descHtml ~= "" then `      {descHtml}` else "",
				`      <dl class="stats">`,
				`        <div><dt>Parts</dt><dd>{e.parts}</dd></div>`,
				`        <div><dt>Nav Audit</dt><dd><span class="{navBadgeClass}">{navLabel}</span></dd></div>`,
				`        <div><dt>HLOD Triangles</dt><dd>{hlodText}</dd></div>`,
				`      </dl>`,
				if linksHtml ~= "" then `      {linksHtml}` else "",
				`    </article>`,
			}, "\n")
		)
	end

	local bodyContent = if #cards > 0
		then `<section class="grid">\n{table.concat(cards, "\n")}\n  </section>`
		else `<p class="empty">No starter worlds built yet. Run <code>lune run kit world demo</code>.</p>`

	return table.concat({
		"<!DOCTYPE html>",
		'<html lang="en">',
		"<head>",
		'  <meta charset="utf-8">',
		'  <meta name="viewport" content="width=device-width, initial-scale=1">',
		`  <title>{escapeHtml(title)}</title>`,
		"  <style>",
		"    :root { --bg:#0f172a; --card:#1e293b; --border:#334155; --fg:#f1f5f9; --muted:#94a3b8; --accent:#38bdf8; --pass:#22c55e; --fail:#ef4444; }",
		"    body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--fg); padding:2rem; }",
		"    header { max-width:1100px; margin:0 auto 2rem; border-bottom:1px solid var(--border); padding-bottom:1rem; }",
		"    h1 { margin:0 0 0.5rem; font-size:1.75rem; }",
		"    .summary { display:flex; flex-wrap:wrap; gap:1.5rem; color:var(--muted); font-size:0.95rem; }",
		"    .summary strong { color:var(--fg); }",
		"    .grid { max-width:1100px; margin:0 auto; display:grid; grid-template-columns:repeat(auto-fill,minmax(310px,1fr)); gap:1.25rem; }",
		"    .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:1.25rem; }",
		"    .card-head { display:flex; justify-content:space-between; align-items:center; gap:0.75rem; margin-bottom:0.5rem; }",
		"    .card h2 { margin:0; font-size:1.15rem; }",
		"    .desc { margin:0.25rem 0 0.75rem; color:var(--muted); font-size:0.9rem; line-height:1.4; }",
		"    .badge { display:inline-block; font-size:0.75rem; font-weight:600; padding:0.2rem 0.55rem; border-radius:999px; }",
		"    .badge.style { background:#0c4a6e; color:#bae6fd; }",
		"    .badge.pass { background:#14532d; color:#bbf7d0; }",
		"    .badge.fail { background:#7f1d1d; color:#fecaca; }",
		"    .badge.neutral { background:#334155; color:#cbd5e1; }",
		"    .stats { margin:0.75rem 0; display:grid; gap:0.5rem; }",
		"    .stats div { display:flex; justify-content:space-between; border-top:1px solid var(--border); padding-top:0.4rem; font-size:0.9rem; }",
		"    .stats dt { color:var(--muted); }",
		"    .stats dd { margin:0; font-weight:500; }",
		"    .links { margin-top:0.75rem; font-size:0.85rem; }",
		"    .links a { color:var(--accent); text-decoration:none; }",
		"    .links a:hover { text-decoration:underline; }",
		"    .empty { max-width:1100px; margin:2rem auto; color:var(--muted); }",
		"  </style>",
		"</head>",
		"<body>",
		"  <header>",
		`    <h1>{escapeHtml(title)}</h1>`,
		'    <div class="summary">',
		`      <span>Worlds: <strong>{#entries}</strong></span>`,
		`      <span>Total Parts: <strong>{totalParts}</strong></span>`,
		`      <span>Nav Passed: <strong>{navPassedCount}/{#entries}</strong></span>`,
		`      <span>HLOD Triangles: <strong>{totalSourceTris} &rarr; {totalProxyTris}</strong> ({overallReduction})</span>`,
		"    </div>",
		"  </header>",
		`  {bodyContent}`,
		"</body>",
		"</html>",
		"",
	}, "\n")
end

-- where a world's reference stills (and their pairing with its stations: stations.json) live
function WorldLook.refsDir(name: string): string
	return `{Config.path("worlds")}/refs/{name}`
end

-- when a file was last written (ms; 0: no such file)
function WorldLook.mtime(path: string): number
	local ok, meta = pcall(fs.metadata, path)
	if ok and meta and meta.exists and meta.modifiedAt then
		return meta.modifiedAt.unixTimestampMillis
	end
	return 0
end

-- `file` was written before `than` was (both there): pictures older than the blueprint they show
function WorldLook.olderThan(file: string, than: string): boolean
	return fs.isFile(file) and fs.isFile(than) and WorldLook.mtime(file) < WorldLook.mtime(than)
end

function WorldLook.hasTown(path: string): boolean
	local ok, bp = pcall(function()
		return serde.decode("json" :: any, fs.readFile(path))
	end)
	if not ok or type(bp) ~= "table" or type(bp.build) ~= "table" then
		return false
	end
	for _, step in bp.build do
		if type(step) == "table" and type(step.town) == "table" then
			return true
		end
	end
	return false
end

-- what a Studio capture is OF: the scratch world and its stations as they stood when it was taken (<shots>/of.txt,
-- written after a capture). A capture of anything else is thrown away - an old Studio pane under a new Blender shot
-- would be a false pair, and nothing on the page could tell. -> how many old pictures went
function WorldLook.dropStaleCapture(shots: string, key: string): number
	if not fs.isDir(shots) then
		return 0
	end
	local had = if fs.isFile(`{shots}/of.txt`) then fs.readFile(`{shots}/of.txt`) else ""
	if had == key then
		return 0
	end
	local gone = 0
	for _, f in fs.readDir(shots) do
		if string.sub(f, -4) == ".png" then
			fs.removeFile(`{shots}/{f}`)
			gone += 1
		elseif f == "capture.json" or f == "of.txt" then
			fs.removeFile(`{shots}/{f}`)
		end
	end
	return gone
end

local function isRojoAvailable(): boolean
	local ok, res = pcall(process.exec, Run.tool("rojo"), { "--version" })
	return ok and res ~= nil and res.ok == true
end

function WorldLook.register(ctx: any)
	local WorldCmd = ctx.WorldCmd

	WorldCmd.refsDir = WorldLook.refsDir
	WorldCmd.mtime = WorldLook.mtime
	WorldCmd.olderThan = WorldLook.olderThan
	WorldCmd.hasTown = WorldLook.hasTown
	WorldCmd.dropStaleCapture = WorldLook.dropStaleCapture
	WorldCmd.discoverDemoBlueprints = WorldLook.discoverBlueprints
	WorldCmd.renderDemoGalleryHtml = WorldLook.renderGalleryHtml

	-- the world's STATIONS rendered in Blender (kit/world/look_blender.py: every spawn behind the rig, the blueprint's
	-- views, at each objective, from above - and stations.json, their cameras in Roblox's axes), labelled, and laid out
	-- (kit/world/worldlook.py: ONE PAGE PER STATION beside its reference still + the index sheet).
	-- -> (the steps, ok, the layout's verdict { summary, next_action, look, pages, ... }, the look folder, the name)
	local function look(target: string, opts: any?): ({ Run.Step }, boolean, any, string?, string?)
		local flat, out = ctx.flatten(target, opts)
		if not out then
			return { flat }, false, { summary = flat.tail, next_action = "fix the blueprint" }, nil, nil
		end
		local name = string.match(out :: string, "([^/]+)%.json$") :: string
		local dir = Config.build("worlds") .. "/look/" .. name
		local render = Run.content("world look (Blender)", Run.tool("blender"), {
			"-b",
			"--factory-startup",
			"--python-exit-code",
			"2",
			"-P",
			"kit/world/look_blender.py",
			"--",
			out :: string,
			dir,
			"--res",
			WorldCmd.LOOK_RES,
		})
		if not render.ok then
			return { flat, render },
				false,
				{ summary = "the render failed", next_action = "read the Blender output above" },
				dir,
				name
		end
		-- the blueprint's plain-word labels drawn on every shot (kit/world/frame_labels.py; the unlabelled one stays as
		-- <shot>.raw.png)
		local steps = { flat, render }
		for _, f in fs.readDir(dir) do
			local shot = string.match(f, "^(.+)%.labels%.json$") -- (every shot: the eyes and the establishing view)
			if shot then
				table.insert(
					steps,
					Run.content(
						`world look labels {shot}`,
						Run.tool("python"),
						{ "kit/world/frame_labels.py", `{dir}/{shot}.png`, `{dir}/{f}` }
					)
				)
			end
		end
		local sheet = Run.content("world look pages + sheet", Run.tool("python"), {
			"kit/world/worldlook.py",
			dir,
			name,
			"--refs",
			WorldLook.refsDir(if opts and opts.base then opts.base else name),
		})
		table.insert(steps, sheet)
		return steps, sheet.ok, sheet.result or {}, dir, name
	end
	WorldCmd.look = look

	-- a world with a "town" step ends its build on the town's PLAN PAGE too (kit/world/townplan.py): the streets, lots,
	-- landmark and the walk from every gate, from above - the page a layout is read by, drawn at every build so no session
	-- dresses a town it has not seen laid out. Read from the BLUEPRINT (a town step in its build list).
	-- `targets`: world names or blueprint paths. At most TOWN_LOOKS pages a build; the rest are named.
	local function townLooks(targets: { string }): { string }
		local lines, more = {}, {}
		local drawn = 0
		for _, t in targets do
			local path = if fs.isFile(t) then t else `{Config.path("worlds")}/{t}.json`
			if not fs.isFile(path) or not WorldLook.hasTown(path) then
				continue
			end
			if drawn >= WorldCmd.TOWN_LOOKS then
				table.insert(more, t)
				continue
			end
			drawn += 1
			local was = Run.expectingFailure
			Run.expectingFailure = true -- (its steps are not the build's: only the LOOK line is printed)
			local okTown, steps, _, summary = pcall(WorldCmd.town, t)
			Run.expectingFailure = was
			local last = if okTown and type(steps) == "table" then steps[#steps] else nil
			local r = if last then last.result or {} else {}
			if last and last.ok and type(r.pages) == "table" and #r.pages > 0 then
				table.insert(
					lines,
					`LOOK: {r.pages[1]} - the plan of {t}'s town from above ({r.summary or "streets, lots, the landmark, the walk from every gate"}): read it before dressing`
				)
			else
				table.insert(
					lines,
					`LOOK: the plan page of {t}'s town was NOT drawn ({if okTown
						then tostring(summary)
						else tostring(steps)}): lune run kit world town {t}`
				)
			end
		end
		if #more > 0 then
			table.insert(
				lines,
				`LOOK: {#more} more town(s) have no plan page from this build ({table.concat(more, ", ")}): lune run kit world town <Name>`
			)
		end
		return lines
	end
	WorldCmd.townLooks = townLooks

	-- the lines a world build ends with (kit world): `LOOK: <folder> - what is in it`, one per world. A world this build
	-- CHANGED is rendered here and now (the first BUILD_LOOKS of them: its stations beside their references, full size),
	-- so no session builds a world and reads only its gates; an unchanged world's line points at the pictures it has,
	-- or says it has none. A look that fails never fails the build: its line says why.
	-- `changed`: the worlds whose compiled model this build wrote differently; `skip`: no render (--no-look).
	local function buildLooks(names: { string }, changed: { string }, skip: boolean?): { string }
		local lines, kept = {}, {}
		local isChanged = {}
		for _, n in changed do
			isChanged[n] = true
		end
		-- a blueprint newer than its pictures is a change too: its views, labels and objectives are not in the compiled
		-- model, so the build itself cannot see them move
		for _, n in names do
			if
				WorldLook.olderThan(
					`{Config.build("worlds")}/look/{n}/stations.json`,
					`{Config.path("worlds")}/{n}.json`
				)
			then
				isChanged[n] = true
			end
		end
		local rendered = 0
		local sorted = table.clone(names)
		table.sort(sorted)
		for _, n in sorted do
			local dir = Config.build("worlds") .. "/look/" .. n
			local pages = dir .. "/pages"
			local have = 0
			if fs.isDir(pages) then
				for _, f in fs.readDir(pages) do
					if string.sub(f, -4) == ".png" then
						have += 1
					end
				end
			end
			if isChanged[n] and not skip and rendered < WorldCmd.BUILD_LOOKS then
				rendered += 1
				local _, ok, r = look(n)
				if ok and type(r.look) == "string" then
					table.insert(lines, `{r.look} [{n}: rendered by this build]`)
				else
					table.insert(
						lines,
						`LOOK: {dir}/ - NOT rendered for {n} ({r.summary or "the look failed"}): lune run kit world look {n}`
					)
				end
			elseif isChanged[n] then
				local state = if have > 0 then "from BEFORE the change" else "not made"
				table.insert(
					lines,
					`LOOK: {dir}/ - {n} changed since its pictures were made (they are {state}): lune run kit world look {n}`
				)
			elseif have > 0 then
				table.insert(
					kept,
					`LOOK: {pages}/ - {have} station page(s) of {n} (unchanged in this build), each its reference still above ours at full size`
				)
			end
		end
		for i = 1, math.min(#kept, 3) do -- (a project of thirty worlds: the changed ones first, three of the rest)
			table.insert(lines, kept[i])
		end
		for _, line in townLooks(sorted) do
			table.insert(lines, line)
		end
		if #kept > 3 then
			table.insert(
				lines,
				`LOOK: {Config.build("worlds")}/look/ - and {#kept - 3} more world(s) with station pages`
			)
		end
		if #lines == 0 then
			table.insert(
				lines,
				`LOOK: {Config.build("worlds")}/ - only the top-down maps (<name>.png) of {#names} world(s); no eye-level look yet: lune run kit world look <Name>`
			)
		end
		return lines
	end
	WorldCmd.buildLooks = buildLooks

	-- a world's SCRATCH PLACE for Roblox Studio (kit/lib/world.luau World.scratchModel / scratchProject): the world alone,
	-- its hidden blockout shown as plain parts where a mesh skin would stand (nothing is uploaded), the kit's runtime
	-- and a marker; built by rojo -> build/worlds/studio/<Name>/KitWorldScratch_<Name>.rbxlx. Never saved back, never
	-- uploaded. `stationsPath`: the look's stations.json - the place's BUILD KEY is a digest of the world and those
	-- stations (what a Studio capture is OF). -> (the step, the place file, the folder, the build key)
	local function scratchPlace(bpPath: string, name: string, stationsPath: string?): (Run.Step, string, string, string)
		local dir = Config.build("worlds") .. "/studio/" .. name
		local place = `{dir}/{World.scratchName(name)}.rbxlx`
		local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(bpPath))
		if not ok then
			return Run.step("world scratch place", false, `{bpPath}: invalid JSON`, {
				next_action = `fix the JSON in {bpPath}`,
			}),
				place,
				dir,
				""
		end
		local model = World.compile(bp)
		if not model then
			return Run.step("world scratch place", false, `{bpPath} does not compile`, {
				next_action = `lune run kit world check {name}`,
			}),
				place,
				dir,
				""
		end
		Config.ensureDir(dir)
		local scratch, shown, skins = World.scratchModel(model)
		local modelText = serde.encode("json", scratch, true)
		fs.writeFile(`{dir}/{name}.model.json`, modelText)
		local key = serde.hash(
			"sha256",
			modelText .. (if stationsPath and fs.isFile(stationsPath) then fs.readFile(stationsPath) else "")
		)
		-- the kit's runtime as the project file sees it (a game carries its own copy; else the kit home's)
		local kitDir = if fs.isDir(Config.root() .. "src/kit")
			then Config.root() .. "src/kit"
			else (if fs.isDir("src/kit") then "src/kit" else nil)
		local up = string.rep("../", #string.split(dir, "/"))
		local identPath = `{Config.path("worlds")}/identities/{string.lower(name)}.json`
		local refsMdPath = `{WorldLook.refsDir(name)}/REFS.md`
		local refsData: any = nil
		if fs.isFile(identPath) then
			local okId, decoded = pcall(serde.decode, "json" :: any, fs.readFile(identPath))
			if okId and type(decoded) == "table" then
				refsData = decoded
			end
		elseif fs.isFile(refsMdPath) then
			refsData = fs.readFile(refsMdPath)
		end
		local compiledLighting = if bp.lighting ~= nil
				or refsData ~= nil
				or bp.sky ~= nil
				or bp.dof ~= nil
			then LightingCompiler.compile({
				lighting = bp.lighting,
				refs = refsData,
				sky = bp.sky,
				dof = bp.dof,
				clouds = bp.clouds,
				colorscript = bp.colorscript,
				zones = bp.zones,
			})
			else nil
		fs.writeFile(
			`{dir}/scratch.project.json`,
			serde.encode(
				"json",
				World.scratchProject(name, if kitDir then up .. kitDir else nil, key, compiledLighting),
				true
			)
		)
		local build = Run.spawn(
			"rojo build (the scratch place)",
			Run.tool("rojo"),
			{ "build", `{dir}/scratch.project.json`, "-o", place },
			true
		)
		if not build.ok then
			build.result = { next_action = "read the rojo output above (lune run kit doctor checks the tool)" }
			return build, place, dir, key
		end
		return Run.step("world scratch place", true, place, {
			summary = `{place}: {shown} hidden blockout part(s) shown as plain parts, {skins} mesh skin(s) not shown (nothing is uploaded)`,
			shown = shown,
			skins = skins,
		}),
			place,
			dir,
			key
	end
	WorldCmd.scratchPlace = scratchPlace

	-- kit world studio <Name>: the SAME stations as the Blender look, captured in Roblox Studio in the world's scratch
	-- place, each laid under its reference still and its Blender shot: three panes a station (kit/world/lookpages.py).
	local function studio(args: { string }): ({ Run.Step }, number, string, string, any)
		local target = args[1]
		if not target or string.sub(target, 1, 2) == "--" then
			return {},
				Run.CODES.USAGE,
				"world studio: which world?",
				"lune run kit world studio <Name> [--capture] [--render] [--wait <seconds>]",
				nil
		end
		local wait: string? = nil
		local flags = {}
		for i = 2, #args do
			if args[i] == "--wait" and args[i + 1] then
				wait = args[i + 1]
			else
				flags[args[i]] = true
			end
		end
		local flat, out = ctx.flatten(target)
		if not out then
			return { flat }, Run.CODES.CONTENT, `world studio: {flat.tail}`, "fix the blueprint", nil
		end
		local name = string.match(out :: string, "([^/]+)%.json$") :: string
		local bpPath = if fs.isFile(target) then target else `{Config.path("worlds")}/{target}.json`
		local lookDir = Config.build("worlds") .. "/look/" .. name
		local stationsPath = lookDir .. "/stations.json"
		local steps: { Run.Step } = { flat }
		-- 1. the stations: the Blender look, rendered again when the blueprint is newer than it (or --render)
		local fresh = not flags["--render"]
			and fs.isFile(stationsPath)
			and WorldLook.mtime(stationsPath) >= WorldLook.mtime(bpPath)
		if fresh then
			local okS, st = pcall(serde.decode, "json" :: any, fs.readFile(stationsPath))
			local res = if okS
					and type(st) == "table"
					and type(st.res) == "table"
				then `{st.res[1]}x{st.res[2]}`
				else ""
			fresh = res == WorldCmd.LOOK_RES
		end
		if fresh then
			print(`-- the Blender look in {lookDir} is newer than the blueprint: kept (--render makes it again)`)
		else
			local lookSteps, ok, r = look(target)
			for i = 2, #lookSteps do -- (its first step is the flatten above)
				table.insert(steps, lookSteps[i])
			end
			if not ok then
				return steps,
					Run.CODES.CONTENT,
					`world studio: the Blender look failed ({r.summary or "no stations"})`,
					r.next_action or "read the error above",
					nil
			end
		end
		local okS, st = pcall(serde.decode, "json" :: any, fs.readFile(stationsPath))
		local stationNames = {}
		if okS and type(st) == "table" then
			for _, s in st.stations or {} do
				table.insert(stationNames, tostring(s.name))
			end
		end
		-- 2. the scratch place, and the script that walks it
		local placeStep, place, dir, key = scratchPlace(bpPath, name, stationsPath)
		table.insert(steps, placeStep)
		if not placeStep.ok then
			return steps,
				Run.CODES.BUILD,
				"world studio: the scratch place did not build",
				(placeStep.result and placeStep.result.next_action) or "read the output above",
				nil
		end
		local script = `{dir}/capture.luau`
		local identPath = `{Config.path("worlds")}/identities/{string.lower(name)}.json`
		local snippetArgs = {
			"kit/world/studio_look.py",
			"snippet",
			stationsPath,
			script,
			"--world",
			name,
			"--build",
			key,
			"--blueprint",
			bpPath,
		}
		if fs.isFile(identPath) then
			table.insert(snippetArgs, "--refs")
			table.insert(snippetArgs, identPath)
		end
		local snippet = Run.content("world studio capture script", Run.tool("python"), snippetArgs)
		table.insert(steps, snippet)
		if not snippet.ok then
			return steps,
				Run.CODES.CONTENT,
				"world studio: no capture script",
				(snippet.result and snippet.result.next_action) or "read the error above",
				nil
		end
		local shots = `{dir}/shots`
		local match = World.scratchName(name)
		-- a capture of the world as it WAS is thrown away before anything is laid out
		local stale = WorldLook.dropStaleCapture(shots, key)
		local howTo =
			`open {place} in Roblox Studio as its own window (RobloxStudioBeta.exe "<its full path>"; another place's Studio is never touched) and wait until the Studio tools list it, start \`lune run kit world studio {name} --capture\` in the background, then run {script} ONCE through the Studio tools (execute_luau, the Edit datamodel, that window's studio_id); close that window afterwards without saving`
		-- 3. the capture: wait for the script's walk (the session runs it in Studio while this waits)
		local why: string? = nil
		if flags["--capture"] then
			-- (as long as the walk takes - what the script itself says - and three minutes for the session to start it)
			local walk = if snippet.result and type(snippet.result.seconds) == "number"
				then snippet.result.seconds
				else 60
			wait = wait or tostring(walk + 180)
			print(
				`-- watching the scratch place's window for up to {wait} s (the walk takes about {walk} s): run {script} ONCE through the Studio tools there NOW`
			)
			local capture = Run.content("world studio capture (Roblox Studio)", Run.tool("python"), {
				"kit/world/studio_look.py",
				"watch",
				shots,
				"--match",
				match,
				"--world",
				name,
				"--stations",
				table.concat(stationNames, ","),
				"--wait",
				wait :: string,
			})
			capture.ok = true -- (a walk that did not happen is not a failed command: the pages say why, in words)
			table.insert(steps, capture)
			why = capture.result and capture.result.why
			if fs.isFile(`{shots}/capture.json`) then
				fs.writeFile(`{shots}/of.txt`, key)
				if fs.isFile(identPath) then
					local cmp = Run.content(
						"world studio vs refs",
						Run.tool("python"),
						{ "kit/world/studio_look.py", "compare", shots, identPath }
					)
					table.insert(steps, cmp)
				end
			end
		else
			-- no capture asked: say what Studio is doing, so an empty pane gives its real reason
			local seen = Run.spawn(
				"studio windows",
				Run.tool("python"),
				{ "kit/world/studio_shots.py", "windows", "--match", match },
				true
			)
			local r = seen.result or {}
			if not fs.isFile(`{shots}/capture.json`) then
				why = if r.open
					then "the scratch place is open in Roblox Studio but no capture was run"
					else (if type(r.why) == "string" then r.why else "no capture was run")
				if stale > 0 then
					why =
						`the world or its stations changed after the last Studio capture ({stale} old picture(s) thrown away); {why}`
				end
			end
		end
		-- 4. the pages: reference, Blender, Studio
		local argv = { "kit/world/lookpages.py", lookDir, name, "--refs", WorldLook.refsDir(name), "--studio", dir }
		if why then
			table.insert(argv, "--studio-why")
			table.insert(argv, why)
		end
		local pages = Run.content("world studio pages", Run.tool("python"), argv)
		table.insert(steps, pages)
		local r = pages.result or {}
		local captured = if type(r.captured) == "number" then r.captured else 0
		local all = pages.ok and captured == #stationNames and #stationNames > 0
		return steps,
			if pages.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world studio: {r.summary or "no pages"}{if why then ` - Studio pane: {why}` else ""}`,
			if not pages.ok
				then (r.next_action or "read the error above")
				elseif all then tostring(r.look)
				else `{tostring(r.look)}; to capture Studio: {howTo}`,
			r
	end
	WorldCmd.studio = studio

	-- `kit world studio` on a fixture as ONE step (kit selftest)
	local function studioStep(target: string, plant: boolean?, stations: number?): Run.Step
		local planted = 0
		if plant then
			local name = string.match(target, "([^/]+)%.json$") or target
			local okB, bp = pcall(serde.decode, "json" :: any, fs.readFile(target))
			if okB and type(bp) == "table" and type(bp.name) == "string" then
				name = bp.name
			end
			local shots = Config.build("worlds") .. "/studio/" .. name .. "/shots"
			Config.ensureDir(shots)
			fs.writeFile(shots .. "/eye_1.png", "a capture of another build")
			fs.writeFile(shots .. "/capture.json", "{}")
			fs.writeFile(shots .. "/of.txt", "another build")
			planted = 1
		end
		local steps, code, summary, nextAction, r = studio({ target })
		local problems = {}
		if code ~= Run.CODES.PASS then
			table.insert(problems, summary)
		else
			if type(r) ~= "table" or type(r.pages) ~= "table" or #r.pages == 0 then
				table.insert(problems, "no pages")
			else
				for _, p in r.pages do
					if not fs.isFile(p) then
						table.insert(problems, `{p} is missing`)
					end
				end
				if stations and #r.pages ~= stations then
					table.insert(problems, `{#r.pages} station page(s), the fixture has {stations} stations`)
				end
				if r.captured ~= 0 then
					table.insert(problems, `{tostring(r.captured)} Studio pane(s) shown with no capture of this build`)
				end
				if type(r.look) ~= "string" or string.sub(r.look, 1, 6) ~= "LOOK: " then
					table.insert(problems, "no LOOK line")
				end
			end
			if not string.find(summary, "Studio pane: ", 1, true) then
				table.insert(problems, "an empty Studio pane gives no reason")
			end
			if planted > 0 and not string.find(summary, "changed after the last Studio capture", 1, true) then
				table.insert(problems, "a capture of another build was not thrown away")
			end
		end
		local ok = #problems == 0
		return {
			name = `world studio {target}`,
			cmd = "(in-process)",
			exit = if ok then 0 else 1,
			ok = ok,
			tail = if ok then summary else table.concat(problems, "; "),
			result = {
				status = if ok then "pass" else "fail",
				summary = if ok then summary else table.concat(problems, "; "),
				next_action = if ok
					then nextAction
					else "fix kit world studio (kit/cmd/world_look.luau), never the fixture",
				steps = #steps,
			},
		}
	end
	WorldCmd.studioStep = studioStep

	local function greyboxCmd(args: { string }): number
		local name = args[1]
		if not name then
			return Run.report(
				"world-greybox",
				{},
				Run.CODES.USAGE,
				"world greybox: which world?",
				"lune run kit world greybox <Name>"
			)
		end
		-- the world WITH its meshes first (the bible's sightlines are read on it), then with none
		local built = ctx.flatten(name)
		local bible = Run.content(
			"world bible",
			Run.tool("python"),
			{ "kit/world/bible.py", name, "--worlds", Config.path("worlds"), "--build", Config.build("worlds") }
		)
		if not built.ok then
			return Run.report(
				"world-greybox",
				{ built },
				Run.CODES.CONTENT,
				`world greybox: {name} does not compile - {built.tail}`,
				(built.result and built.result.next_action) or "fix the blueprint"
			)
		end
		local steps, ok, r = look(name, { greybox = true, suffix = ".greybox", base = name })
		table.insert(steps, 1, built)
		table.insert(steps, 2, bible)
		local dir = `{Config.build("worlds")}/look/{name}.greybox`
		return Run.report(
			"world-greybox",
			steps,
			if ok and bible.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			if bible.ok
				then `world greybox: {name} with no mesh, at its stations - {r.summary or "rendered"}`
				else `world greybox: rendered, but the bible does not pass - {(bible.result or {}).summary or bible.tail}`,
			if bible.ok
				then `LOOK at {dir}/pages (the R6 rig in each frame), walk it in Studio with the owner (kit world studio {name}); his yes: lune run kit approve world {name} "<his words>" --by owner --stage greybox`
				else ((bible.result or {}).next_action or `lune run kit world bible {name}`)
		)
	end

	local function cornerCmd(args: { string }): number
		local name, at = args[1], nil
		for i, a in args do
			if a == "--at" then
				at = args[i + 1]
			end
		end
		if not name or not at then
			return Run.report(
				"world-corner",
				{},
				Run.CODES.USAGE,
				"world corner: which world, and at which station?",
				"lune run kit world corner <Name> --at <station> (the station names: build/worlds/look/<Name>/stations.json)"
			)
		end
		local step = Run.content("world corner (Blender)", Run.tool("python"), {
			"kit/world/corner.py",
			name,
			"--at",
			at,
			"--blender",
			Run.tool("blender"),
			"--build",
			Config.build("worlds"),
		})
		local r = step.result or {}
		return Run.report(
			"world-corner",
			{ step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world corner: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	local function lookCmd(args: { string }): number
		local target = args[1]
		if not target then
			return Run.report(
				"world-look",
				{},
				Run.CODES.USAGE,
				"world look: which world?",
				"lune run kit world look <Name>"
			)
		end
		local steps, ok, r = look(target)
		return Run.report(
			"world-look",
			steps,
			if ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world look: {r.summary or "no sheet"}`,
			r.next_action or "read the error above"
		)
	end

	local function studioCmd(args: { string }): number
		local steps, code, summary, nextAction = studio(args)
		return Run.report("world-studio", steps, code, summary, nextAction)
	end

	local function webCmd(args: { string }): number
		local target = args[1]
		if not target then
			return Run.report(
				"world-web",
				{},
				Run.CODES.USAGE,
				"world web: which world?",
				"lune run kit world web <Name>"
			)
		end
		local flat, out = ctx.flatten(target)
		if not out then
			return Run.report("world-web", { flat }, Run.CODES.CONTENT, `world web: {flat.tail}`, "fix the blueprint")
		end
		local name = string.match(out :: string, "([^/]+)%.json$") :: string
		local page = Config.build("worlds") .. `/web/{name}.html`
		local step = Run.content("world web", Run.tool("python"), { "kit/world/web.py", out :: string, page })
		local r = step.result or {}
		return Run.report(
			"world-web",
			{ flat, step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world web: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	local function shotsCmd(args: { string }): number
		local target = args[1]
		if not target then
			return Run.report(
				"world-shots",
				{},
				Run.CODES.USAGE,
				"world shots: which world?",
				"lune run kit world shots <Name>"
			)
		end
		local flat, out = ctx.flatten(target)
		if not out then
			return Run.report(
				"world-shots",
				{ flat },
				Run.CODES.CONTENT,
				`world shots: {flat.tail}`,
				"fix the blueprint"
			)
		end
		local name = string.match(out :: string, "([^/]+)%.json$") :: string
		local page = Config.build("worlds") .. `/web/{name}.html`
		local web = Run.content("world web", Run.tool("python"), { "kit/world/web.py", out :: string, page })
		if not web.ok then
			return Run.report(
				"world-shots",
				{ flat, web },
				Run.CODES.CONTENT,
				"world shots: the page failed",
				"read the output above"
			)
		end
		local shots = Run.content(
			"world shots",
			Run.tool("python"),
			{ "kit/world/shots.py", page, Config.build("worlds") .. `/shots/{name}` }
		)
		local r = shots.result or {}
		return Run.report(
			"world-shots",
			{ flat, web, shots },
			if shots.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world shots: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	local function galleryCmd(_args: { string }): number
		local step =
			Run.content("world gallery", Run.tool("python"), { "kit/world/gallery.py", "build/worlds/gallery" })
		local r = step.result or {}
		return Run.report(
			"world-gallery",
			{ step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world gallery: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	-- kit world demo [--list] [--world <name>] [--dry-run] [--dir <path>] [--out <dir>]:
	-- Discovers starter blueprints in examples/worlds/*.json, compiles each via World.compile under
	-- build/worlds/gallery/<name>/, runs nav_audit.py + hlod_baker.py (+ rojo build when available),
	-- and emits build/worlds/gallery/index.html.
	local function demoCmd(args: { string }): number
		local USAGE = "lune run kit world demo [--list] [--world <name>] [--dry-run]"
		local wantList = false
		local dryRun = false
		local onlyWorld: string? = nil
		local examplesDir = "examples/worlds"
		local galleryDir = Config.build("worlds") .. "/gallery"

		local i = 1
		while i <= #args do
			local a = args[i]
			if a == "--list" then
				wantList = true
				i += 1
			elseif a == "--dry-run" then
				dryRun = true
				i += 1
			elseif a == "--world" then
				local val = args[i + 1]
				if not val or string.sub(val, 1, 2) == "--" then
					return Run.report(
						"world-demo",
						{},
						Run.CODES.USAGE,
						"world demo: --world requires a starter world name",
						USAGE
					)
				end
				onlyWorld = val
				i += 2
			elseif a == "--dir" then
				local val = args[i + 1]
				if not val or string.sub(val, 1, 2) == "--" then
					return Run.report(
						"world-demo",
						{},
						Run.CODES.USAGE,
						"world demo: --dir requires a folder path",
						USAGE
					)
				end
				examplesDir = val
				i += 2
			elseif a == "--out" then
				local val = args[i + 1]
				if not val or string.sub(val, 1, 2) == "--" then
					return Run.report(
						"world-demo",
						{},
						Run.CODES.USAGE,
						"world demo: --out requires a folder path",
						USAGE
					)
				end
				galleryDir = val
				i += 2
			else
				return Run.report("world-demo", {}, Run.CODES.USAGE, `world demo: unknown argument "{a}"`, USAGE)
			end
		end

		local all = WorldLook.discoverBlueprints(examplesDir)
		if #all == 0 then
			local reason = if not fs.isDir(examplesDir)
				then `starter worlds directory "{examplesDir}" does not exist`
				else `no starter world blueprints (*.json) found in "{examplesDir}"`
			Run.out(`  {reason}. Add starter blueprints under {examplesDir}/<Name>.json to build the demo gallery.`)
			return Run.report(
				"world-demo",
				{},
				if wantList then Run.CODES.PASS else Run.CODES.USAGE,
				`world demo: 0 starter world(s) ({reason})`,
				`add starter blueprints under {examplesDir}/<Name>.json, then run: lune run kit world demo --list`
			)
		end

		local selected: { DemoBlueprint } = {}
		if onlyWorld then
			local needle = string.lower(onlyWorld)
			for _, entry in all do
				if
					string.lower(entry.name) == needle
					or string.lower(entry.slug) == needle
					or string.lower(entry.file) == needle
				then
					table.insert(selected, entry)
				end
			end
			if #selected == 0 then
				local names = {}
				for _, entry in all do
					table.insert(names, entry.name)
				end
				return Run.report(
					"world-demo",
					{},
					Run.CODES.USAGE,
					`world demo: no starter world named "{onlyWorld}" in {examplesDir} (available: {table.concat(
						names,
						", "
					)})`,
					"lune run kit world demo --list"
				)
			end
		else
			selected = all
		end

		if wantList then
			Run.out(`Starter worlds in {examplesDir}/ ({#selected}):`)
			for _, entry in selected do
				local status = if entry.valid then entry.style else "INVALID JSON"
				Run.out(string.format("  - %-24s [%-18s] %s", entry.name, status, entry.path))
			end
			return Run.report(
				"world-demo",
				{},
				Run.CODES.PASS,
				`world demo: {#selected} starter world(s) listed from {examplesDir}`,
				"lune run kit world demo [--world <name>] [--dry-run]"
			)
		end

		if dryRun then
			local steps: { Run.Step } = {}
			local plans = WorldLook.planDemo(selected, galleryDir)
			local failed = 0
			for idx, entry in selected do
				local plan = plans[idx]
				if not entry.valid or not entry.blueprint then
					failed += 1
					table.insert(
						steps,
						Run.step(`demo validate {entry.name}`, false, entry.error or "invalid JSON", {})
					)
					continue
				end
				local _, parts, issues = World.compile(entry.blueprint)
				local errs = {}
				for _, issue in issues do
					if issue.severity == "error" then
						table.insert(errs, `{issue.path}: {issue.message}`)
					end
				end
				if #errs > 0 then
					failed += 1
					table.insert(steps, Run.step(`demo validate {entry.name}`, false, table.concat(errs, "; "), {}))
				else
					table.insert(
						steps,
						Run.step(
							`demo validate {entry.name}`,
							true,
							`{#parts} part(s), style={entry.style}`,
							{ parts = #parts, style = entry.style }
						)
					)
					Run.out(`  [dry-run] {entry.name} ({entry.style}, {#parts} parts):`)
					for _, s in plan.steps do
						Run.out(`    -> {s}`)
					end
				end
			end
			Run.out(`  [dry-run] gallery index -> {galleryDir}/index.html`)
			return Run.report(
				"world-demo",
				steps,
				if failed == 0 then Run.CODES.PASS else Run.CODES.CONTENT,
				`world demo --dry-run: {#selected - failed}/{#selected} starter world(s) validated`,
				if failed == 0
					then "lune run kit world demo (without --dry-run) to build gallery artifacts"
					else "fix the blueprint validation errors above"
			)
		end

		-- Normal build mode: compile each selected starter world, run nav_audit + hlod_baker (+ rojo when available),
		-- and emit build/worlds/gallery/index.html.
		Config.ensureDir(galleryDir)
		local hasRojo = isRojoAvailable()
		local steps: { Run.Step } = {}
		local galleryEntries: { DemoGalleryEntry } = {}
		local failed = 0

		for _, entry in selected do
			local worldDir = `{galleryDir}/{entry.slug}`
			Config.ensureDir(worldDir)
			if not entry.valid or not entry.blueprint then
				failed += 1
				table.insert(steps, Run.step(`demo compile {entry.name}`, false, entry.error or "invalid JSON", {}))
				continue
			end

			local bp = entry.blueprint
			local model, parts, issues, extras = World.compile(bp)
			local errs = {}
			for _, issue in issues do
				if issue.severity == "error" then
					table.insert(errs, `{issue.path}: {issue.message}`)
				end
			end
			if not model or #errs > 0 then
				failed += 1
				table.insert(
					steps,
					Run.step(
						`demo compile {entry.name}`,
						false,
						if #errs > 0 then table.concat(errs, "; ") else "World.compile returned nil",
						{}
					)
				)
				continue
			end

			local compiledPath = `{worldDir}/{entry.slug}.json`
			local payload = WorldCmd.buildFlatPayload(bp, entry.path, parts, extras)
			fs.writeFile(compiledPath, serde.encode("json", payload))
			table.insert(
				steps,
				Run.step(`demo compile {entry.name}`, true, compiledPath, { parts = #parts, style = entry.style })
			)

			-- nav_audit.py
			local navDir = `{worldDir}/nav`
			local navStep = Run.content(
				`demo nav {entry.name}`,
				Run.tool("python"),
				{ "kit/world/nav_audit.py", compiledPath, "--out", navDir }
			)
			table.insert(steps, navStep)
			local navRes = navStep.result or {}
			local navPassed = navStep.ok and (navRes.status == nil or navRes.status == "pass")
			if not navPassed then
				failed += 1
			end

			-- hlod_baker.py
			local hlodDir = `{worldDir}/hlod`
			local hlodStep = Run.content(
				`demo hlod {entry.name}`,
				Run.tool("python"),
				{ "kit/world/hlod_baker.py", compiledPath, "--out", hlodDir }
			)
			table.insert(steps, hlodStep)
			local hlodRes = hlodStep.result or {}
			if not hlodStep.ok then
				failed += 1
			end

			-- rojo build when available
			local rbxlxRel: string? = nil
			if hasRojo then
				local scratch = World.scratchModel(model)
				local modelText = serde.encode("json", scratch, true)
				fs.writeFile(`{worldDir}/{entry.name}.model.json`, modelText)
				local compiledLighting = if bp.lighting ~= nil
						or bp.sky ~= nil
						or bp.dof ~= nil
					then LightingCompiler.compile({
						lighting = bp.lighting,
						sky = bp.sky,
						dof = bp.dof,
						clouds = bp.clouds,
						colorscript = bp.colorscript,
						zones = bp.zones,
					})
					else nil
				local projPath = `{worldDir}/demo.project.json`
				local rbxlxPath = `{worldDir}/{entry.slug}.rbxlx`
				fs.writeFile(
					projPath,
					serde.encode("json", World.scratchProject(entry.name, nil, entry.slug, compiledLighting), true)
				)
				local rojoStep =
					Run.spawn(`demo rojo {entry.name}`, Run.tool("rojo"), { "build", projPath, "-o", rbxlxPath }, true)
				table.insert(steps, rojoStep)
				if rojoStep.ok then
					rbxlxRel = `{entry.slug}/{entry.slug}.rbxlx`
				end
			end

			table.insert(galleryEntries, {
				name = entry.name,
				slug = entry.slug,
				style = entry.style,
				description = entry.description,
				parts = #parts,
				navPassed = navPassed,
				navErrors = if type(navRes.errors) == "table" then #navRes.errors else 0,
				navWarnings = if type(navRes.warnings) == "table" then #navRes.warnings else 0,
				hlodSourceTris = if type(hlodRes.source_tris) == "number" then hlodRes.source_tris else nil,
				hlodProxyTris = if type(hlodRes.proxy_tris) == "number" then hlodRes.proxy_tris else nil,
				hlodReduction = if type(hlodRes.reduction_ratio) == "number" then hlodRes.reduction_ratio else nil,
				hlodCells = if type(hlodRes.proxy_cells) == "number" then hlodRes.proxy_cells else nil,
				rbxlx = rbxlxRel,
				compiledJson = `{entry.slug}/{entry.slug}.json`,
				hlodManifest = `{entry.slug}/hlod/hlod_manifest.json`,
			})
		end

		local indexPath = `{galleryDir}/index.html`
		fs.writeFile(indexPath, WorldLook.renderGalleryHtml(galleryEntries))
		table.insert(
			steps,
			Run.step("demo gallery index", true, indexPath, { worlds = #galleryEntries, file = indexPath })
		)

		return Run.report(
			"world-demo",
			steps,
			if failed == 0 then Run.CODES.PASS else Run.CODES.CONTENT,
			`world demo: {#galleryEntries} starter world(s) built -> {indexPath}{if failed > 0
				then ` ({failed} issue(s))`
				else ""}`,
			if failed == 0 then `open {indexPath}` else "inspect failing nav/hlod/compile steps above"
		)
	end
	WorldCmd.demo = demoCmd

	-- A SKY OF THE KIT'S OWN: six square pictures rendered in Blender (kit/world/sky_blender.py) -> build/skies/
	local function skyCmd(args: { string }): number
		local USE =
			"lune run kit world sky <Name> [--sun <elevation>,<azimuth>] [--clouds 0..1] [--seed n] [--size 256|512|1024] [--ridges 0..3] [--ridge-height 2..25]"
		local name = args[1]
		if not name or not string.match(name, "^[%w_]+$") then
			return Run.report(
				"world-sky",
				{},
				Run.CODES.USAGE,
				"world sky: which sky? (its name: letters, digits, _)",
				USE
			)
		end
		local out = Config.build("skies")
		Config.ensureDir(out)
		local run: { string } = {
			"-b",
			"--factory-startup",
			"--python-exit-code",
			"2",
			"-P",
			"kit/world/sky_blender.py",
			"--",
			out,
			"--name",
			name,
		}
		for i = 2, #args do
			if args[i] == "--name" then -- (the sky's name is the first word: a second one would make another sky)
				return Run.report(
					"world-sky",
					{},
					Run.CODES.USAGE,
					"world sky: the sky's name is the first word, not --name",
					USE
				)
			end
			table.insert(run, args[i])
		end
		local step = Run.content(`sky {name}`, Run.tool("blender"), run)
		return Run.report(
			"world-sky",
			{ step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			if step.ok then `world sky: {name}: six pictures -> {out}` else `world sky: {name} was not made`,
			if step.ok
				then `LOOK at {out}/{name}_ft.png and the five others; name it in the world's lighting: "sky": "{name}" - it is in a game only once the six are uploaded`
				else "read the step's last line above"
		)
	end

	-- a DIRECTION / MOOD frame from the kit's real pieces (kit/world/frame_blender.py): a scene JSON -> a GPU render
	local function frameCmd(args: { string }): number
		local scenePath = args[1]
		if not scenePath or not fs.isFile(scenePath) then
			return Run.report(
				"world-frame",
				{},
				Run.CODES.USAGE,
				"world frame: which scene?",
				"lune run kit world frame <worlds>/direction/<Piece>_<X>.frame.json [--out <png>] [--samples 96]"
			)
		end
		local out = string.gsub(scenePath, "%.frame%.json$", ".png")
		local outIx = table.find(args, "--out")
		if outIx and args[outIx + 1] then
			out = args[outIx + 1]
		end
		local sIx = table.find(args, "--samples")
		local samples = if sIx and args[sIx + 1] then args[sIx + 1] else "96"
		local step = Run.content("world frame", Run.tool("blender"), {
			"-b",
			"--factory-startup",
			"--python-exit-code",
			"2",
			"-P",
			"kit/world/frame_blender.py",
			"--",
			scenePath,
			out,
			samples,
		})
		local r = step.result or {}
		local labelsPath = string.gsub(out, "%.png$", "") .. ".labels.json"
		if step.ok and fs.isFile(labelsPath) then
			local tags =
				Run.content("world frame labels", Run.tool("python"), { "kit/world/frame_labels.py", out, labelsPath })
			local t = tags.result or {}
			return Run.report(
				"world-frame",
				{ step, tags },
				if tags.ok then Run.CODES.PASS else Run.CODES.CONTENT,
				`world frame: {r.summary or "crashed"}; {t.summary or "the labels failed"}`,
				t.next_action or "read the error above"
			)
		end
		return Run.report(
			"world-frame",
			{ step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world frame: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	-- the world's COLOUR SCRIPT (kit/world/colorscript.py): every place's mood in journey order (value, warmth, palette)
	local function colorscriptCmd(args: { string }): number
		local game = Config.game()
		if not game then
			return Run.report(
				"world-colorscript",
				{},
				Run.CODES.USAGE,
				"world colorscript: which game?",
				"lune run kit world colorscript --game <Name> [--order A,B,C]"
			)
		end
		local argv = { "kit/world/colorscript.py", game :: string }
		for _, a in args do
			table.insert(argv, a)
		end
		local step = Run.content("world colorscript", Run.tool("python"), argv)
		local r = step.result or {}
		return Run.report(
			"world-colorscript",
			{ step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world colorscript: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	-- the owner's REVIEW BOARD of this game's world directions (kit/direction_page.py): one page, frames side by side
	local function boardCmd(_args: { string }): number
		local game = Config.game()
		if not game then
			return Run.report(
				"world-board",
				{},
				Run.CODES.USAGE,
				"world board: which game?",
				"lune run kit world board --game <Name>"
			)
		end
		local step = Run.content(
			"world board",
			Run.tool("python"),
			{ "kit/direction_page.py", game :: string, "--lane", "world" }
		)
		local r = step.result or {}
		return Run.report(
			"world-board",
			{ step },
			if step.ok then Run.CODES.PASS else Run.CODES.CONTENT,
			`world board: {r.summary or "crashed"}`,
			r.next_action or "read the error above"
		)
	end

	-- W5 LIGHT PASS: a world in one of the five Realistic night-city presets with its shadow lamps picked under
	-- the budget (kit/lib/worldlight.luau) -> build/worlds/<Name>_light.json; the blueprint itself is never written
	local function lightCmd(args: { string }): number
		local WorldLight = require("../lib/worldlight")
		local name = args[1]
		local preset, most = "gothic_moonlit", WorldLight.MOST
		for i = 2, #args do
			if args[i] == "--preset" and args[i + 1] then
				preset = args[i + 1]
			elseif args[i] == "--most" and args[i + 1] then
				most = tonumber(args[i + 1]) or -1
			end
		end
		local usage = `lune run kit world light <Name> [--preset {table.concat(WorldLight.NAMES, "|")}] [--most 16]`
		if not name or string.sub(name, 1, 2) == "--" then
			return Run.report("world-light", {}, Run.CODES.USAGE, "world light: which world?", usage)
		end
		if not WorldLight.PRESETS[preset] then
			return Run.report("world-light", {}, Run.CODES.USAGE, `world light: no preset "{preset}"`, usage)
		end
		local src = if fs.isFile(name) then name else `{Config.path("worlds")}/{name}.json`
		if not fs.isFile(src) then
			return Run.report("world-light", {}, Run.CODES.USAGE, `world light: no blueprint {src}`, usage)
		end
		local ok, bp = pcall(serde.decode, "json" :: any, fs.readFile(src))
		if not ok or type(bp) ~= "table" then
			return Run.report("world-light", {}, Run.CODES.USAGE, `world light: {src} is not JSON`, `fix {src}`)
		end
		-- (the world's own overrides of its light - a sky, a clock - give way to the preset's whole look)
		bp.lighting = if type(bp.lighting) == "table" and bp.lighting.sky
			then { preset = preset, sky = bp.lighting.sky }
			else preset
		bp.shadows = { most = most }
		local dir = Config.build("worlds/light")
		if not fs.isDir(dir) then
			fs.writeDir(dir)
		end
		local copy = `{dir}/{bp.name or "World"}.{preset}.json`
		fs.writeFile(copy, serde.encode("json", bp, true))
		local step, out = ctx.flatten(copy, { suffix = "_light" })
		if not step.ok or not out then
			local sr = step.result or {}
			return Run.report(
				"world-light",
				{ step },
				Run.CODES.CONTENT,
				`world light: {sr.summary or step.tail}`,
				sr.next_action or "read the error above"
			)
		end
		local flat = serde.decode("json", fs.readFile(out))
		local lamps, chosen = {}, {}
		for _, p in flat.parts or {} do
			for _, c in p.children or {} do
				if c.kind == "light" and type(c.spec) == "table" then
					table.insert(
						lamps,
						{ x = p.pos[1], z = p.pos[3], range = c.spec.range or 16, brightness = c.spec.brightness or 2 }
					)
					if c.spec.shadows == true then
						table.insert(chosen, #lamps)
					end
				end
			end
		end
		local worst = WorldLight.worst(lamps, chosen, World.SHADOW_REACH)
		local good = worst <= most and (#lamps == 0 or #chosen > 0)
		return Run.report(
			"world-light",
			{ step },
			if good then Run.CODES.PASS else Run.CODES.CONTENT,
			`world light: {bp.name} in {preset} (LightingStyle Realistic): {#chosen} of {#lamps} lamps cast shadows, at most {worst} within {World.SHADOW_REACH} studs of one (the budget {most}) -> {out}`,
			if good
				then `LOOK in Studio (the owner judges the light): load {out}'s world in a scratch place with the preset, walk it at night; the other presets: {table.concat(
					WorldLight.NAMES,
					", "
				)}`
				else 'lower --most or give lamps "shadows": false'
		)
	end

	ctx.add("look", {
		usage = "world look <Name|blueprint.json>",
		about = "the world's STATIONS at 1920 x 1080: Blender renders what the player sees at every spawn (Roblox's camera behind the R6 rig), the blueprint's views, the view back from each objective and an establishing shot, lit by the world's lighting and labelled -> ONE PAGE PER STATION, its reference still above ours at the same framing (build/worlds/look/<name>/pages/; which still: <worlds>/refs/<Name>/stations.json) + the index sheet build/worlds/look/<name>.png",
		run = lookCmd,
	})
	ctx.add("studio", {
		usage = "world studio <Name|blueprint.json> [--capture] [--render] [--wait <seconds>]",
		about = "the SAME stations in ROBLOX STUDIO, in Roblox's own light: makes the world's scratch place (build/worlds/studio/<Name>/KitWorldScratch_<Name>.rbxlx, built by rojo: the world alone, nothing saved, nothing uploaded - so plain parts and light, no meshes) and the capture script (capture.luau, run through the Studio tools in that place only); --capture waits for the script's walk and takes each picture from that place's own window -> three panes a station: reference, Blender, Studio (build/worlds/studio/<Name>/pages/). A pane with no capture says why",
		run = studioCmd,
	})
	ctx.add("web", {
		usage = "world web <Name|blueprint.json>",
		about = "the world as ONE self-contained web page: three.js + the kit's own shaders (terrain layers, materials, water, sky, fog, shadows, bloom, grass, particles), orbit / fly / walk, a map and the places -> build/worlds/web/<name>.html (publishable as an Artifact)",
		run = webCmd,
	})
	ctx.add("shots", {
		usage = "world shots <Name|blueprint.json>",
		about = "the web viewer rendered headless (Edge / Chrome): overview, from above, eye level at every grace / spawn, close to every objective -> build/worlds/shots/<name>.png (a contact sheet) in about a minute",
		run = shotsCmd,
	})
	ctx.add("gallery", {
		usage = "world gallery",
		about = "every world (each game's, and the project's own) in one page: a card per world — its eye-level shot, its pitch, its parts — opening its web viewer -> build/worlds/gallery/ (publish index.html as an Artifact with its files)",
		run = galleryCmd,
	})
	ctx.add("demo", {
		usage = "world demo [--list] [--world <name>] [--dry-run]",
		about = "discover and build starter world blueprints under examples/worlds/*.json: compiles each into build/worlds/gallery/<name>/, runs nav_audit.py + hlod_baker.py (+ rojo build when available), and emits a static HTML gallery at build/worlds/gallery/index.html",
		run = demoCmd,
	})
	ctx.add("greybox", {
		usage = "world greybox <Name>",
		about = "the world with NO mesh (skins and facades not worn, every mesh a grey box of its size) at its stations with the R6 rig -> build/worlds/look/<Name>.greybox/; walked with the owner, his yes is --stage greybox: a new world is dressed in meshes only after it",
		run = greyboxCmd,
	})
	ctx.add("corner", {
		usage = "world corner <Name> --at <station>",
		about = "the world framed on ONE 40 x 40 stud corner at a station, at full size (from the station's eye, and three-quarter from above; the rest of the built world stays in frame as it is) -> build/worlds/corner/<Name>/; the owner's 7+ is --stage corner: a new town / street of houses is built out only after it",
		run = cornerCmd,
	})
	ctx.add("frame", {
		usage = "world frame <scene.frame.json> [--out <png>] [--samples 96]",
		about = "a DIRECTION / MOOD frame from the kit's REAL pieces (wall / tower / roof / root recipes + props) with the direction's light: designed sky, key + bounce, haze, a horizon landmark, motes, the camera low on the approach -> a GPU render beside the direction doc",
		run = frameCmd,
	})
	ctx.add("light", {
		usage = "world light <Name> [--preset gothic_moonlit|gothic_dusk|gothic_fog|gothic_storm|gothic_dawn] [--most 16]",
		about = "W5 LIGHT PASS: the world in one of five night-city presets for Roblox's Realistic lighting style (Future, moon or low sun as the floor of light) with its shadow lamps PICKED under the budget (the brightest, widest first, none a pace from another, at most --most within 120 studs of one) -> a scratch copy compiled to build/worlds/<Name>_light.json; the blueprint is never written. The owner judges it in Studio",
		run = lightCmd,
	})
	ctx.add("colorscript", {
		usage = "world colorscript [--game <Name>] [--order A,B,C]",
		about = "the world's COLOUR SCRIPT (an art director's tool): each place's picked (or recommended) frame in journey order with its palette, value and warmth curves; names neighbours with no change of mood",
		run = colorscriptCmd,
	})
	ctx.add("board", {
		usage = "world board [--game <Name>]",
		about = "the owner's REVIEW BOARD: every world direction doc of the game as one page (the one idea, three frames side by side, axes, pillars, bans, the pick) -> games/<Name>/build/direction/; publish it and record the owner's picks",
		run = boardCmd,
	})
	ctx.add("sky", {
		usage = "world sky <Name> [--sun <elevation>,<azimuth>] [--clouds 0..1] [--seed n] [--size 256|512|1024]",
		about = 'a sky of the kit\'s own: six square pictures of one physical sky (the sun where asked, clouds by noise) rendered in Blender, one for each face of Roblox\'s sky cube as measured in Studio -> build/skies/<Name>_ft.png ... + <Name>.sky.json; a world\'s lighting names it ("sky": "<Name>"); in a game once uploaded',
		run = skyCmd,
	})
end

return WorldLook
