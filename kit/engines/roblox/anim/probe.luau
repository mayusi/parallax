--!strict
-- kit/engines/roblox/anim/probe.luau — Roblox-specific animation model checks and Studio Edit-mode probes.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local Config = require("../../../lib/config")
local Paths = require("../../../core/anim/paths")

local Probe = {}

function Probe.isRobloxModel(file: string?): boolean
	local f = string.lower(tostring(file))
	return string.match(f, "%.rbxmx?$") ~= nil
		or string.match(f, "%.rbxlx?$") ~= nil
		or string.match(f, "%.kfs%.json$") ~= nil
end

function Probe.runtimeBundle(rigName: string?, fps: number?): string
	local rig = if string.upper(tostring(rigName or "R6")) == "R15" then "R15" else "R6"
	local rate = fps or 30
	local src = fs.readFile("kit/anim/runtime_probe.luau")
	local function set(tag: string, kitTag: string, value: string)
		local found = false
		src = string.gsub(src, `local {tag} = [^\n]* %-%- @kit:{kitTag}`, function()
			found = true
			return `local {tag} = {value} -- @kit:{kitTag}`
		end)
		assert(found, `kit/anim/runtime_probe.luau has no "@kit:{kitTag}" line`)
	end
	set("RIG", "rig", `"{rig}"`)
	set("FPS", "fps", tostring(rate))
	Config.ensureDir(Config.build("animations"))
	local out = Config.build("animations") .. `/runtime_probe_{string.lower(rig)}.luau`
	fs.writeFile(out, src)
	return out
end

function Probe.lookBundle(name: string, rigName: string, spot: { number }?): (string?, string?)
	local modelPath = `{Config.path("animOut")}/{if rigName == "R6" then name else `{name}_{rigName}`}.model.json`
	if not fs.isFile(modelPath) then
		return nil, `no {modelPath} — run: lune run kit anim {name}`
	end
	local okModel, model = Paths.readJson(modelPath)
	if not okModel or type(model) ~= "table" then
		return nil, `{modelPath} is not JSON`
	end
	local function r4(v: number): number
		return math.floor(v * 1e4 + 0.5) / 1e4
	end
	local keyframes = {}
	for _, child in model.Children or {} do
		if child.ClassName == "Keyframe" then
			table.insert(keyframes, child)
		end
	end
	table.sort(keyframes, function(x, y)
		return (x.Properties.Time or 0) < (y.Properties.Time or 0)
	end)
	local data = {
		root = nil :: string?,
		parent = {} :: { [string]: string },
		times = {} :: { number },
		poses = {} :: { [string]: { { number } } },
		loop = if model.Properties then model.Properties.Loop else true,
		priority = if model.Properties then model.Properties.Priority else "Movement",
	}
	local n = #keyframes
	local function walk(node: any, parent: string?, i: number)
		local pname = node.Name
		if parent then
			data.parent[pname] = parent
		else
			data.root = pname
		end
		local props = node.Properties or {}
		if (props.Weight or 0) > 0 and props.CFrame and props.CFrame.CFrame then
			local cf = props.CFrame.CFrame
			local row = {}
			for _, v in cf.position do
				table.insert(row, r4(v))
			end
			for _, o in cf.orientation do
				for _, v in o do
					table.insert(row, r4(v))
				end
			end
			if not data.poses[pname] then
				data.poses[pname] = table.create(n, { 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1 })
			end
			data.poses[pname][i] = row
		end
		for _, c in node.Children or {} do
			if c.ClassName == "Pose" then
				walk(c, pname, i)
			end
		end
	end
	for i, kf in keyframes do
		table.insert(data.times, r4(kf.Properties.Time or 0))
		for _, c in kf.Children or {} do
			if c.ClassName == "Pose" then
				walk(c, nil, i)
			end
		end
	end
	if not data.root or n == 0 then
		return nil, `{modelPath} holds no keyframes`
	end
	local json = serde.encode("json", data, false)
	if string.find(json, "]==]", 1, true) then
		return nil, "the pose data contains ]==] (cannot be embedded)"
	end
	local src = fs.readFile("kit/anim/look_probe.luau")
	local function set(tag: string, kitTag: string, value: string)
		local found = false
		src = string.gsub(src, `local {tag} = [^\n]* %-%- @kit:{kitTag}`, function()
			found = true
			return `local {tag} = {value} -- @kit:{kitTag}`
		end)
		assert(found, `kit/anim/look_probe.luau has no "@kit:{kitTag}" line`)
	end
	local at = spot or { -60, 0, 60 }
	set("NAME", "name", `"{name}"`)
	set("RIG", "rig", `"{rigName}"`)
	set("SPOT", "spot", `\{ {at[1]}, {at[2]}, {at[3]} \}`)
	set("DATA_JSON", "data", `[==[{json}]==]`)
	local out = Config.build("animations") .. `/{name}.look.luau`
	fs.writeFile(out, src)
	return out, nil
end

function Probe.playBundle(name: string, rigName: string): (string?, string?)
	local clipPath = if rigName == "R6" and fs.isFile(`{Config.build("animations")}/{name}_R6.clip.json`)
		then `{Config.build("animations")}/{name}_R6.clip.json`
		else Config.build("animations") .. `/{name}.clip.json`
	local modelPath = `{Config.path("animOut")}/{if rigName == "R6" then name else `{name}_{rigName}`}.model.json`
	if not fs.isFile(clipPath) or not fs.isFile(modelPath) then
		return nil, `no {clipPath} / {modelPath} — run: lune run kit anim {name}`
	end
	local okClip, clip = Paths.readJson(clipPath)
	if not okClip then
		return nil, `{clipPath} is not JSON`
	end
	local events = {}
	for _, ev in clip.events or {} do
		if type(ev.name) == "string" and not table.find(events, ev.name) then
			table.insert(events, ev.name)
		end
	end
	local eventsLuau = {}
	for _, e in events do
		table.insert(eventsLuau, `"{e}"`)
	end
	local okModel, decodedModel = Paths.readJson(modelPath)
	if not okModel then
		return nil, `{modelPath} is not JSON`
	end
	local model = serde.encode("json", decodedModel, false)
	if string.find(model, "]==]", 1, true) then
		return nil, "the model JSON contains ]==] (cannot be embedded)"
	end
	local src = fs.readFile("kit/anim/play_probe.luau")
	local function set(tag: string, kitTag: string, value: string)
		local found = false
		src = string.gsub(src, `local {tag} = [^\n]* %-%- @kit:{kitTag}`, function()
			found = true
			return `local {tag} = {value} -- @kit:{kitTag}`
		end)
		assert(found, `kit/anim/play_probe.luau has no "@kit:{kitTag}" line`)
	end
	set("NAME", "name", `"{name}"`)
	set("RIG", "rig", `"{rigName}"`)
	set("FPS", "fps", tostring(clip.fps or 30))
	set("FRAMES", "frames", tostring(#(clip.times or {})))
	set("EVENTS", "events", `\{ {table.concat(eventsLuau, ", ")} \}`)
	set("MODEL_JSON", "model", `[==[{model}]==]`)
	local out = Config.build("animations") .. `/{name}.play.luau`
	fs.writeFile(out, src)
	return out, nil
end

return Probe
