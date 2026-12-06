--!strict
-- style_pack.luau — Pure Luau loader and validator for kit/world/style_packs/*.json.
-- Shares one source of truth with kit/world/arch_kit.py for architectural dimensions,
-- doorway/window clearances, roof styles, and 2-sheet PBR trim-sheet specs.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local StylePack = {}

StylePack.DIR = "kit/world/style_packs"
StylePack.DOOR_MIN = { width = 4.5, height = 8.5 }
StylePack.FLOOR_HEIGHT_MIN = 10.0
StylePack.WALL_THICKNESS_MIN = 0.2

export type DoorDims = {
	width: number,
	height: number,
	arch: string,
}

export type WindowDims = {
	width: number,
	height: number,
	sill: number,
	arch: string,
}

export type RoofDims = {
	kind: string,
	blueprintRoof: string,
	pitchDeg: number,
	overhang: number,
}

export type StyleDims = {
	name: string,
	description: string?,
	grid: number,
	floorHeight: number,
	thickness: number,
	door: DoorDims,
	window: WindowDims,
	roof: RoofDims,
}

local function isFinite(v: any): boolean
	return type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge
end

-- Return a sorted list of built-in style pack names in `dir` (default: kit/world/style_packs).
function StylePack.listStyles(dir: string?): { string }
	local root = dir or StylePack.DIR
	if not fs.isDir(root) then
		return {}
	end
	local names: { string } = {}
	for _, entry in fs.readDir(root) do
		if string.sub(entry, -5) == ".json" and string.sub(entry, 1, 1) ~= "_" then
			table.insert(names, string.sub(entry, 1, -6))
		end
	end
	table.sort(names)
	return names
end

-- Validate structural dimensions, R6/R15 doorway clearances, window bounds, roof params, and trim sheets.
-- Returns an empty array when valid, or a list of human-readable issue strings.
function StylePack.validate(pack: any): { string }
	local issues: { string } = {}
	if type(pack) ~= "table" then
		return { "pack must be a JSON object" }
	end
	if type(pack.name) ~= "string" or pack.name == "" then
		table.insert(issues, "missing pack name")
	end
	local grid = pack.grid
	if not isFinite(grid) or grid <= 0 then
		table.insert(issues, `grid must be > 0 (got {tostring(grid)})`)
	end
	local floorH = pack.floor_height
	if not isFinite(floorH) or floorH < StylePack.FLOOR_HEIGHT_MIN then
		table.insert(issues, `floor_height must be >= {StylePack.FLOOR_HEIGHT_MIN} studs (got {tostring(floorH)})`)
	end
	local wallT = pack.wall_thickness
	if not isFinite(wallT) or wallT <= StylePack.WALL_THICKNESS_MIN then
		table.insert(issues, `wall_thickness must be > {StylePack.WALL_THICKNESS_MIN} (got {tostring(wallT)})`)
	end
	local door = if type(pack.door) == "table" then pack.door else {}
	if not isFinite(door.width) or door.width < StylePack.DOOR_MIN.width then
		table.insert(issues, `door.width must be >= {StylePack.DOOR_MIN.width} studs for R6/R15 rigs`)
	end
	if not isFinite(door.height) or door.height < StylePack.DOOR_MIN.height then
		table.insert(issues, `door.height must be >= {StylePack.DOOR_MIN.height} studs for R6/R15 rigs`)
	end
	if pack.window ~= nil then
		if type(pack.window) ~= "table" then
			table.insert(issues, "window must be a JSON object")
		else
			if not isFinite(pack.window.width) or pack.window.width <= 0 then
				table.insert(issues, `window.width must be > 0 (got {tostring(pack.window.width)})`)
			end
			if not isFinite(pack.window.height) or pack.window.height <= 0 then
				table.insert(issues, `window.height must be > 0 (got {tostring(pack.window.height)})`)
			end
			if not isFinite(pack.window.sill) or pack.window.sill < 0 then
				table.insert(issues, `window.sill must be >= 0 (got {tostring(pack.window.sill)})`)
			end
		end
	end
	if pack.roof ~= nil then
		if type(pack.roof) ~= "table" then
			table.insert(issues, "roof must be a JSON object")
		else
			if pack.roof.kind ~= nil and (type(pack.roof.kind) ~= "string" or pack.roof.kind == "") then
				table.insert(issues, "roof.kind must be a non-empty string")
			end
			if
				pack.roof.pitch_deg ~= nil
				and (not isFinite(pack.roof.pitch_deg) or pack.roof.pitch_deg < 0 or pack.roof.pitch_deg >= 85)
			then
				table.insert(issues, `roof.pitch_deg must be in 0..85 (got {tostring(pack.roof.pitch_deg)})`)
			end
			if pack.roof.overhang ~= nil and (not isFinite(pack.roof.overhang) or pack.roof.overhang < 0) then
				table.insert(issues, `roof.overhang must be >= 0 (got {tostring(pack.roof.overhang)})`)
			end
		end
	end
	local sheets = if type(pack.trim_sheets) == "table" then pack.trim_sheets else {}
	local sheetCount = 0
	for _ in sheets do
		sheetCount += 1
	end
	if sheetCount < 1 or sheetCount > 3 then
		table.insert(issues, `trim_sheets must have 1..3 sheets (got {sheetCount})`)
	end
	for sname, sdef in sheets do
		local strips = if type(sdef) == "table" and type(sdef.strips) == "table" then sdef.strips else nil
		if not strips or #strips == 0 then
			table.insert(issues, `trim_sheets.{tostring(sname)} has no strips`)
		else
			local totalPx = 0
			for _, st in strips do
				if type(st) == "table" and isFinite(st.height_px) then
					totalPx += math.floor(st.height_px)
				end
			end
			if totalPx <= 0 then
				table.insert(issues, `trim_sheets.{tostring(sname)} strip heights sum to <= 0`)
			end
		end
	end
	return issues
end

-- Load and validate a style pack by built-in name (e.g. "japanese_timber") or explicit JSON file path.
-- Returns `(pack, nil)` on success, or `(nil, errorMessage)` on failure.
function StylePack.load(nameOrPath: string, dir: string?): (any?, string?)
	if type(nameOrPath) ~= "string" or nameOrPath == "" then
		return nil, "style pack name must be a non-empty string"
	end
	local path = nameOrPath
	if not fs.isFile(nameOrPath) and string.match(nameOrPath, "^[%w_%-]+$") then
		path = `{dir or StylePack.DIR}/{nameOrPath}.json`
	end
	if not fs.isFile(path) then
		local avail = table.concat(StylePack.listStyles(dir), ", ")
		return nil, `unknown style pack "{nameOrPath}" (available: {avail})`
	end
	local okRead, raw = pcall(fs.readFile, path)
	if not okRead then
		return nil, `failed to read style pack "{path}": {tostring(raw)}`
	end
	local okJson, pack = pcall(serde.decode, "json" :: any, raw)
	if not okJson or type(pack) ~= "table" then
		return nil, `invalid JSON in style pack "{path}"`
	end
	local issues = StylePack.validate(pack)
	if #issues > 0 then
		return nil, `invalid style pack "{nameOrPath}": {table.concat(issues, "; ")}`
	end
	return pack, nil
end

-- Extract normalized Luau architectural dimensions from a style pack name, file path, or loaded pack table.
-- Returns `(dims, nil)` on success, or `(nil, errorMessage)` on failure.
function StylePack.dims(packOrName: any, dir: string?): (StyleDims?, string?)
	local pack: any = nil
	if type(packOrName) == "string" then
		local loaded, errMsg = StylePack.load(packOrName, dir)
		if not loaded then
			return nil, errMsg
		end
		pack = loaded
	elseif type(packOrName) == "table" then
		local issues = StylePack.validate(packOrName)
		if #issues > 0 then
			return nil, `invalid style pack: {table.concat(issues, "; ")}`
		end
		pack = packOrName
	else
		return nil, "style pack must be a pack name, file path, or table"
	end

	local win = if type(pack.window) == "table" then pack.window else {}
	local roof = if type(pack.roof) == "table" then pack.roof else {}
	local roofKind = if type(roof.kind) == "string" and roof.kind ~= "" then roof.kind else "pitched"

	return {
		name = pack.name,
		description = if type(pack.description) == "string" then pack.description else nil,
		grid = pack.grid,
		floorHeight = pack.floor_height,
		thickness = pack.wall_thickness,
		door = {
			width = pack.door.width,
			height = pack.door.height,
			arch = if type(pack.door.arch) == "string" then pack.door.arch else "flat",
		},
		window = {
			width = if isFinite(win.width) then win.width else 3.0,
			height = if isFinite(win.height) then win.height else 5.0,
			sill = if isFinite(win.sill) then win.sill else 3.5,
			arch = if type(win.arch) == "string" then win.arch else "flat",
		},
		roof = {
			kind = roofKind,
			blueprintRoof = if roofKind == "flat" then "flat" else "gable",
			pitchDeg = if isFinite(roof.pitch_deg) then roof.pitch_deg else 30.0,
			overhang = if isFinite(roof.overhang) then roof.overhang else 1.0,
		},
	},
		nil
end

return StylePack
