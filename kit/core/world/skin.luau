-- skin.luau — engine-agnostic building skin fit validation and season expansion.
local Season = require("../../lib/worldseason")

local WorldSkin = {}

WorldSkin.SKIN_YAW = { S = 0, E = 90, N = 180, W = 270 }
WorldSkin.QUOIN_OUT = 0.05
WorldSkin.QUOIN_BUTT = 0.6

local SKIN_TURN = {
	[0] = { S = "S", E = "E", N = "N", W = "W" },
	[90] = { S = "E", E = "N", N = "W", W = "S" },
	[180] = { S = "N", E = "W", N = "S", W = "E" },
	[270] = { S = "W", E = "S", N = "E", W = "N" },
}

-- the building side a skin's own side lands on when the skin is turned `yaw` degrees
function WorldSkin.skinSide(yaw: number, side: string): string
	return (SKIN_TURN[yaw % 360] or SKIN_TURN[0])[side] or side
end

-- why this skin cannot wrap this building (nil = it fits)
function WorldSkin.skinProblem(
	reg: any,
	name: string,
	size: { number },
	floors: number,
	fh: number,
	door: any,
	win: any,
	yaw: number
): string?
	if type(reg) ~= "table" then
		return `no world mesh "{name}" - make it: lune run kit world meshes`
	end
	local fp = reg.footprint
	if type(fp) ~= "table" then
		return `world mesh "{name}" is not a building skin (no footprint: kit world meshes kind "gothic_house")`
	end
	local w, d = size[1], size[2]
	if yaw % 180 ~= 0 then
		w, d = size[2], size[1]
	end
	if math.abs(fp[1] - w) > 0.01 or math.abs(fp[2] - d) > 0.01 then
		return `the skin "{name}" is cut for a {fp[1]} x {fp[2]} front x depth, the building is {w} x {d} (its door and windows would miss the building's)`
	end
	if reg.floors ~= floors or math.abs((reg.floorHeight or 14) - fh) > 0.01 then
		return `the skin "{name}" has {tostring(reg.floors)} floors of {tostring(reg.floorHeight)}, the building {floors} of {fh}`
	end
	local rd = reg.door
	if type(door) == "table" and type(rd) == "table" then
		if
			math.abs((rd.width or 6) - (door.width or 6)) > 0.01
			or math.abs((rd.height or 8.5) - (door.height or 8.5)) > 0.01
		then
			return `the skin "{name}"'s door is {tostring(rd.width)} x {tostring(rd.height)}, the building's {door.width or 6} x {door.height or 8.5}`
		end
	elseif (type(door) == "table") ~= (type(rd) == "table") then
		return `the skin "{name}" and its building disagree on having a door`
	end
	local rw = reg.windows or {}
	for _, k in { "every", "width", "height", "sill" } do
		if type(rw[k]) == "number" and type(win[k]) == "number" and math.abs(rw[k] - win[k]) > 0.01 then
			return `the skin "{name}"'s windows have {k} {rw[k]}, the building's {win[k]}`
		end
	end
	local want, have = {}, {}
	for _, sd in (if type(win.sides) == "table" then win.sides else { "N", "E", "S", "W" }) do
		want[sd] = true
	end
	for _, sd in (if type(rw.sides) == "table" then rw.sides else { "N", "E", "S", "W" }) do
		have[WorldSkin.skinSide(yaw, sd)] = true
	end
	for _, sd in { "N", "E", "S", "W" } do
		if (want[sd] or false) ~= (have[sd] or false) then
			return `the skin "{name}" has windows on {if have[sd] then "" else "no "}{sd} side, the building {if want[sd]
				then ""
				else "none "}there (a gap behind stone, or stone over a gap)`
		end
	end
	return nil
end

function WorldSkin.inSeason(bp: any): any
	if type(bp) ~= "table" or type(bp.build) ~= "table" then
		return bp
	end
	return Season.apply(bp, bp.season)
end

return WorldSkin
