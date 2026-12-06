-- worldtown.luau — a TOWN PLAN by rules (pinwheel square, T-junction quarters, terraced lots).
-- The `city` generator is a regular grid of box buildings; a town here is planned the way old towns stand:
--   * a SQUARE entered at its corners, pinwheel-wise (Camillo Sitte's "turbine" square, 1889): each street leaves along
--     one edge, so no street crosses the square and every view across it ends on a house front, never on a gap;
--   * the LANDMARK stands against the square's wall where the main gate's street points - seen from the gate on;
--   * the quarters between are cut by lanes and alleys that END on another street (T-junctions: a closed view at the
--     end of every lane), never lined up across it into a grid;
--   * a street along the inside of the edge (the wall street) closes every lane into a loop: no dead ends;
--   * every block is built round its edge in TERRACED LOTS (narrow fronts, party walls, a yard inside), each house's
--     door on its own street, taller on the square and the main streets, no two neighbours the same height.
-- It is a MACRO generator: Town.plan lays the streets, blocks and lots out, Town.steps turns the plan into the steps
-- the compiler already knows (floor, building, wall, fit) - so the check, the look and the Studio stage read a town
-- like any other world. Town.measure reads the plan as a street graph (loops, dead ends, T / X junctions, the walk
-- from each gate to the square, the longest straight view): numbers to READ a layout by, never a gate on its look.
-- Pure: no Roblox APIs, no file access; same seed -> same town. kit/test/spec/worldtown.spec.luau.
local TownBend = require("../core/world/town_bend")
local TownGeom = require("../core/world/town_geom")
local TownMetrics = require("../core/world/town_metrics")
local TownSteps = require("../core/world/town_steps")

local Town = {}

export type Rect = TownGeom.Rect
export type Street = TownGeom.Street
export type Lot = {
	name: string,
	rect: Rect,
	front: string, -- the side its door is on
	rank: number, -- what it faces: 4 the square, 3 a main street, 2 a lane, 1 an alley
	block: number,
	corner: string?, -- the second street side of a corner lot
	floors: number,
	floorHeight: number,
	landmark: boolean?,
	through: string?, -- a through house: the side its back shows to another street
	type: string?, -- its house type: "<front>x<depth>_<floors>f<floor height>[_e | _w][_t]" (a corner's windowed flank; a through house)
}

Town.RANK = { square = 4, main = 3, lane = 2, alley = 1 }
Town.DEFAULTS = {
	area = { 320, 320 },
	grid = 4, -- every street edge, block and lot line lies on this grid (Roblox's terrain cell too)
	-- the r6 sheet wants a street >= 30 and an alley >= 8, MEASURED between the walls by kit world check: a house's
	-- wall faces stand on its lot's lines (Town.steps), so a street measures what it is planned at
	streets = { main = 32, lane = 12, alley = 8 },
	square = { 96, 72 }, -- (room on its far wall for the landmark beside a 32-stud street's mouth)
	-- a lot's front and depth are whole grid steps inside these ranges: a town's houses come in a FEW sizes, so a small
	-- kit of house meshes (one per type: Town.record's "types") can skin every one of them
	lots = { width = { 16, 24 }, depth = { 24, 24 }, yard = 12 },
	block = { 40, 88 }, -- a block's shortest worth cutting off / longest left uncut
	floors = { square = { 3, 4 }, main = { 3, 4 }, lane = { 2, 3 }, alley = { 2, 3 } },
	floorHeights = { 14, 15 },
	kerb = TownSteps.KERB_DEFAULT, -- a block's pavement over the street
	sill = TownSteps.SILL_DEFAULT, -- a house floor a hair over its pavement: in one plane the two would flicker inside every house
}

local lcg = TownGeom.lcg
local pair = TownGeom.pair
local touch = TownGeom.touch

-- Re-export all core module symbols through a live proxy so both reads and runtime overrides
-- (e.g. specs temporarily overriding Town.LAMP_LIGHT or Town.lotQuad) stay synchronized with the core modules.
local MODULE_OWNERS: { [string]: any } = {
	strip = TownGeom,
	touch = TownGeom,
	cut = TownGeom,
	turnPoint = TownGeom,
	quadOf = TownGeom,
	quadsApart = TownGeom,
	segmentHits = TownGeom,
	BEND_MAX = TownBend,
	BEND_PULL = TownBend,
	BEND_ROUNDS = TownBend,
	bendOf = TownBend,
	lotQuad = TownBend,
	SPEED = TownMetrics,
	graph = TownMetrics,
	streetLine = TownMetrics,
	straightRun = TownMetrics,
	landmarkSight = TownMetrics,
	measure = TownMetrics,
	summary = TownMetrics,
	SLOPE_MOST = TownSteps,
	YARD_WIDE = TownSteps,
	YARD_END = TownSteps,
	YARD_STEP = TownSteps,
	PILE_SIZE = TownSteps,
	LINE_MOST = TownSteps,
	STALL_SIZE = TownSteps,
	STALL_VIEW = TownSteps,
	STALL_MOUTH = TownSteps,
	STALL_EDGE = TownSteps,
	STALL_REACH = TownSteps,
	LAMP_APART = TownSteps,
	LAMP_REACH = TownSteps,
	INTO = TownSteps,
	LAMP_LIGHT = TownSteps,
	TURN = TownSteps,
	SKIN_SIDE = TownSteps,
	spawnSpots = TownSteps,
	groundAt = TownSteps,
	doorPoint = TownSteps,
	groundPlates = TownSteps,
	yardClear = TownSteps,
	yardThings = TownSteps,
	yardWays = TownSteps,
	yardThingsBuilt = TownSteps,
	viewLine = TownSteps,
	stallSpots = TownSteps,
	lampSpots = TownSteps,
	steps = TownSteps,
	record = TownSteps,
	kit = TownSteps,
}

setmetatable(Town, {
	__index = function(_self: any, key: string): any
		local owner = MODULE_OWNERS[key]
		if owner ~= nil then
			return owner[key]
		end
		return nil
	end,
	__newindex = function(self: any, key: string, value: any)
		local owner = MODULE_OWNERS[key]
		if owner ~= nil then
			owner[key] = value
			return
		end
		rawset(self, key, value)
	end,
})

function Town.plan(spec: any): any
	local D = Town.DEFAULTS
	local issues: { { severity: string, message: string } } = {}
	local function problem(severity: string, message: string)
		table.insert(issues, { severity = severity, message = message })
	end
	local rnd = lcg(spec.seed or 1)
	local c = if type(spec.center) == "table" then spec.center else { 0, 0, 0 }
	local area = pair(spec.area, D.area, "area", problem)
	local sw = spec.streets or {}
	local W =
		{ main = sw.main or D.streets.main, lane = sw.lane or D.streets.lane, alley = sw.alley or D.streets.alley }
	local lots = spec.lots or {}
	local lotW = pair(lots.width, D.lots.width, "lots.width", problem)
	local lotD = pair(lots.depth, D.lots.depth, "lots.depth", problem)
	local yard = lots.yard or D.lots.yard
	local houseSpec = if type(spec.house) == "table" then spec.house else {}
	local wallT = houseSpec.thickness or 1
	local gapT = spec.gap
		or (if houseSpec.trim or (type(spec.mats) == "table" and spec.mats.trim) then wallT + 1 else 0)
	-- a house's door stands in a BAY of its front: the building generator gives a wall floor((length - 4) / every)
	-- bays, so a front under every + 4 has none - no door, no window, a sealed box. A lot is never narrower than
	-- that front plus its wall and gap: the least width is raised to it when the blueprint did not type one, and a
	-- typed one too small is an error (with trim a 16-stud lot left a 13-stud front)
	local winEvery = (type(houseSpec.windows) == "table" and houseSpec.windows.every) or 10
	local needFront = winEvery + 4
	local needLot = needFront + wallT + gapT
	if lotW[1] < needLot then
		local fits = math.ceil(needLot / (spec.grid or D.grid) - 1e-9) * (spec.grid or D.grid)
		if type(lots.width) == "table" then
			problem(
				"error",
				`lots.width [{lotW[1]}, {lotW[2]}] leaves a house a {lotW[1] - wallT - gapT}-stud front: no bay for its door (a window every {winEvery} needs {needFront}; with a {wallT}-stud wall{if gapT
						> 0
					then ` and a {gapT}-stud gap`
					else ""} that is a lot of {fits})`
			)
		end
		lotW = { fits, math.max(lotW[2], fits) }
	end
	-- a row (or what a landmark leaves of one) shorter than this holds no house
	local leastRow = math.max(lotW[1] * 0.75, needLot)
	local blk = pair(spec.block, D.block, "block", problem)
	local ring = spec.ring ~= false
	local gates: { [string]: boolean } = {}
	local gateOrder: { string } = {}
	for _, g in if type(spec.gates) == "table" then spec.gates else { "S" } do
		if g == "N" or g == "E" or g == "S" or g == "W" then
			if not gates[g] then
				gates[g] = true
				table.insert(gateOrder, g)
			end
		else
			problem("error", `gates are sides "N" | "E" | "S" | "W" (got "{tostring(g)}")`)
		end
	end
	if spec.skins ~= nil and (type(spec.skins) ~= "string" or spec.skins == "") then
		problem("error", `"skins" is the name its house meshes start with (a word, got {tostring(spec.skins)})`)
	end
	-- "facade": true - the houses are put together from MODULES by a grammar (kit/lib/worldfacade.luau): 5 a storey
	-- height and 3 for the town, named "<skins>_<kind>...", in place of one whole mesh a house type; false - one
	-- whole mesh a type, meant
	if spec.facade ~= nil and type(spec.facade) ~= "boolean" then
		problem(
			"error",
			`"facade" is true (the houses are made of modules by rule: 5 meshes a storey height and 3 for the town) or false (one whole mesh a house type) (got {tostring(
				spec.facade
			)})`
		)
	elseif spec.facade == true and (type(spec.skins) ~= "string" or spec.skins == "") then
		problem("error", '"facade": true needs "skins": "<prefix>" (the name its modules start with)')
	end
	for _, need in { "street", "wall", "roof" } do
		if type(spec.mats) ~= "table" or type(spec.mats[need]) ~= "string" then
			problem(
				"error",
				`"mats" needs "{need}" (a palette entry; also: square, block, wallAlt, yard, trim, glass, landmark)`
			)
		end
	end
	if #gateOrder == 0 then
		problem("error", "a town needs at least one gate (the side its main street enters by)")
		gates.S = true
		gateOrder = { "S" }
	end
	local G = spec.grid or D.grid
	local function snap(v: number): number
		return math.floor(v / G + 0.5) * G
	end
	for name, v in { main = W.main, lane = W.lane, alley = W.alley, ["area width"] = area[1], ["area depth"] = area[2] } do
		if math.abs(v / G - math.floor(v / G + 0.5)) > 1e-6 then
			problem(
				"error",
				`{name} {v} is not a whole number of {G}-stud grid steps (every line of a town lies on its grid)`
			)
		end
	end
	local X0, X1 = snap(c[1] - area[1] / 2), snap(c[1] - area[1] / 2) + area[1]
	local Z0, Z1 = snap(c[3] - area[2] / 2), snap(c[3] - area[2] / 2) + area[2]
	local rw = if ring then W.lane else 0
	local I: Rect = { x0 = X0 + rw, x1 = X1 - rw, z0 = Z0 + rw, z1 = Z1 - rw } -- inside the wall street

	-- the square: where the blueprint says, or off the middle by the seed (a square dead centre is a diagram)
	local sq = spec.square or {}
	local ss = pair(sq.size, D.square, "square.size", problem)
	local scx, scz
	if type(sq.at) == "table" then
		scx, scz = sq.at[1], sq.at[2]
	else
		scx = c[1] + (rnd() - 0.5) * 0.24 * (I.x1 - I.x0)
		scz = c[3] + (rnd() - 0.5) * 0.24 * (I.z1 - I.z0)
	end
	-- its edges on the grid
	local sx0, sz0 = snap(scx - ss[1] / 2), snap(scz - ss[2] / 2)
	local S: Rect = { x0 = sx0, x1 = sx0 + snap(ss[1]), z0 = sz0, z1 = sz0 + snap(ss[2]) }
	-- room for a row of houses on every side of it
	local least = lotD[1]
	if S.x0 - I.x0 < least or I.x1 - S.x1 < least or S.z0 - I.z0 < least or I.z1 - S.z1 < least then
		if type(sq.at) == "table" then
			problem(
				"error",
				`the square at ({scx}, {scz}) leaves no room for a row of houses ({least} studs) on every side inside the {area[1]} x {area[2]} area`
			)
		end
		-- pull it back inside (an area too small for any square is said below)
		local dx = math.max(0, I.x0 + least - S.x0) - math.max(0, S.x1 - (I.x1 - least))
		local dz = math.max(0, I.z0 + least - S.z0) - math.max(0, S.z1 - (I.z1 - least))
		S = { x0 = S.x0 + dx, x1 = S.x1 + dx, z0 = S.z0 + dz, z1 = S.z1 + dz }
	end
	if I.x1 - I.x0 < ss[1] + 2 * least or I.z1 - I.z0 < ss[2] + 2 * least then
		problem(
			"error",
			`the area {area[1]} x {area[2]} is too small for a {ss[1]} x {ss[2]} square with houses round it (needs {math.ceil(
				ss[1] + 2 * (least + rw)
			)} x {math.ceil(ss[2] + 2 * (least + rw))})`
		)
		return {
			issues = issues,
			streets = {},
			blocks = {},
			lots = {},
			square = S,
			area = { x0 = X0, x1 = X1, z0 = Z0, z1 = Z1 },
		}
	end

	-- the four arms, pinwheel-wise: each leaves the square along one edge, a main street to a gate, a lane otherwise
	local function armWidth(side: string): (number, string)
		return if gates[side] then W.main else W.lane, if gates[side] then "main" else "lane"
	end
	local wN, rN = armWidth("N")
	local wE, rE = armWidth("E")
	local wS, rS = armWidth("S")
	local wW, rW = armWidth("W")
	local streets: { Street } = {
		{
			name = "North street",
			rank = rN,
			axis = "z",
			at = S.x0 + wN / 2,
			from = if gates.N then Z0 else I.z0,
			to = S.z0,
			width = wN,
			gate = if gates.N then "N" else nil,
		},
		{
			name = "East street",
			rank = rE,
			axis = "x",
			at = S.z0 + wE / 2,
			from = S.x1,
			to = if gates.E then X1 else I.x1,
			width = wE,
			gate = if gates.E then "E" else nil,
		},
		{
			name = "South street",
			rank = rS,
			axis = "z",
			at = S.x1 - wS / 2,
			from = S.z1,
			to = if gates.S then Z1 else I.z1,
			width = wS,
			gate = if gates.S then "S" else nil,
		},
		{
			name = "West street",
			rank = rW,
			axis = "x",
			at = S.z1 - wW / 2,
			from = if gates.W then X0 else I.x0,
			to = S.x0,
			width = wW,
			gate = if gates.W then "W" else nil,
		},
	}
	if ring then
		table.insert(
			streets,
			{ name = "Wall street N", rank = "lane", axis = "x", at = Z0 + rw / 2, from = X0, to = X1, width = rw }
		)
		table.insert(
			streets,
			{ name = "Wall street S", rank = "lane", axis = "x", at = Z1 - rw / 2, from = X0, to = X1, width = rw }
		)
		table.insert(
			streets,
			{ name = "Wall street W", rank = "lane", axis = "z", at = X0 + rw / 2, from = I.z0, to = I.z1, width = rw }
		)
		table.insert(
			streets,
			{ name = "Wall street E", rank = "lane", axis = "z", at = X1 - rw / 2, from = I.z0, to = I.z1, width = rw }
		)
	end
	-- the four quarters the arms leave
	local quarters: { Rect } = {
		{ x0 = I.x0, x1 = S.x0, z0 = I.z0, z1 = S.z1 - wW }, -- NW
		{ x0 = S.x0 + wN, x1 = I.x1, z0 = I.z0, z1 = S.z0 }, -- NE
		{ x0 = S.x1, x1 = I.x1, z0 = S.z0 + wE, z1 = I.z1 }, -- SE
		{ x0 = I.x0, x1 = S.x1 - wS, z0 = S.z1, z1 = I.z1 }, -- SW
	}

	-- a quarter is cut by a lane, each half by alleys, until no block is longer than blk[2]. A cut ends on the streets
	-- round its piece (a T at both ends); it never opens onto the square, and never lines up with a street that ends on
	-- the other side of the same street (that would be a crossing: the start of a grid)
	local blocks: { Rect } = {}
	local lanes, alleys = 0, 0
	local function opensOnSquare(axis: string, at: number, w: number, from: number, to: number): boolean
		local lo, hi = at - w / 2, at + w / 2
		if axis == "z" then
			return hi > S.x0 and lo < S.x1 and (math.abs(from - S.z1) < 0.01 or math.abs(to - S.z0) < 0.01)
		end
		return hi > S.z0 and lo < S.z1 and (math.abs(from - S.x1) < 0.01 or math.abs(to - S.x0) < 0.01)
	end
	local function linesUp(axis: string, at: number, w: number, from: number, to: number): boolean
		for _, o in streets do
			if o.axis == axis and math.abs(o.at - at) < (o.width + w) / 2 + 6 then
				-- beyond one of this cut's ends, across a street's width
				if (o.from > to and o.from - to < W.main + 2) or (o.to < from and from - o.to < W.main + 2) then
					return true
				end
			end
		end
		return false
	end
	local function cut(R: Rect, depth: number)
		local w, d = R.x1 - R.x0, R.z1 - R.z0
		local long = math.max(w, d)
		local width = if depth == 0 then W.lane else W.alley
		if long <= blk[2] or long - width < 2 * blk[1] or depth > 6 then
			table.insert(blocks, R)
			return
		end
		local acrossX = w >= d -- the long side is X: the cut runs along Z
		local lo = if acrossX then R.x0 else R.z0
		local axis = if acrossX then "z" else "x"
		local from, to = if acrossX then R.z0 else R.x0, if acrossX then R.z1 else R.x1
		local at: number? = nil
		-- a piece houses fill: one through row, two rows back to back, or rows round a yard worth the name
		local function fills(v: number): boolean
			return v <= lotD[2] + 1e-6 or (v >= 2 * lotD[1] and v <= 2 * lotD[2] + 1e-6) or v >= 2 * lotD[1] + yard
		end
		for _ = 1, 16 do
			local f = 0.36 + 0.28 * rnd()
			-- the street's near edge on the grid (so both blocks it parts are whole grid steps)
			local try = snap(lo + long * f - width / 2) + width / 2
			local before, after = try - width / 2 - lo, lo + long - (try + width / 2)
			if
				before >= blk[1]
				and after >= blk[1]
				and not opensOnSquare(axis, try, width, from, to)
				and not linesUp(axis, try, width, from, to)
			then
				if fills(before) and fills(after) then
					at = try
					break
				end
				at = at or try -- (the first place that works, should none leave both pieces well filled)
			end
		end
		if not at then
			table.insert(blocks, R)
			return
		end
		if depth == 0 then
			lanes += 1
		else
			alleys += 1
		end
		table.insert(streets, {
			name = if depth == 0 then `Lane {lanes}` else `Alley {alleys}`,
			rank = if depth == 0 then "lane" else "alley",
			axis = axis,
			at = at,
			from = from,
			to = to,
			width = width,
		})
		if acrossX then
			cut({ x0 = R.x0, x1 = at - width / 2, z0 = R.z0, z1 = R.z1 }, depth + 1)
			cut({ x0 = at + width / 2, x1 = R.x1, z0 = R.z0, z1 = R.z1 }, depth + 1)
		else
			cut({ x0 = R.x0, x1 = R.x1, z0 = R.z0, z1 = at - width / 2 }, depth + 1)
			cut({ x0 = R.x0, x1 = R.x1, z0 = at + width / 2, z1 = R.z1 }, depth + 1)
		end
	end
	for _, q in quarters do
		if q.x1 - q.x0 >= lotD[1] and q.z1 - q.z0 >= lotD[1] then
			cut(q, 0)
		end
	end

	-- what a block's side faces: the square (4), a main street (3), a lane (2), an alley (1), nothing (0: the edge)
	local strips: { Rect } = {}
	for k, s in streets do
		strips[k] = Town.strip(s)
	end
	local function facing(side: Rect): number
		local best = 0
		if touch(side, S, 1) then
			best = Town.RANK.square
		end
		for k, s in streets do
			if touch(side, strips[k], 1) then
				best = math.max(best, Town.RANK[s.rank])
			end
		end
		return best
	end
	local function sideRect(B: Rect, side: string): Rect
		if side == "N" then
			return { x0 = B.x0, x1 = B.x1, z0 = B.z0, z1 = B.z0 }
		elseif side == "S" then
			return { x0 = B.x0, x1 = B.x1, z0 = B.z1, z1 = B.z1 }
		elseif side == "W" then
			return { x0 = B.x0, x1 = B.x0, z0 = B.z0, z1 = B.z1 }
		end
		return { x0 = B.x1, x1 = B.x1, z0 = B.z0, z1 = B.z1 }
	end

	-- the LANDMARK's place: where the first gate's street, carried on across the square, meets the square's far wall.
	-- Its lot is set out FIRST, its middle on that line of sight; the row is cut into houses either side of it.
	local main = gateOrder[1]
	local px, pz, want
	if main == "S" then
		px, pz, want = S.x1 - wS / 2, S.z0, "S"
	elseif main == "N" then
		px, pz, want = S.x0 + wN / 2, S.z1, "N"
	elseif main == "E" then
		px, pz, want = S.x0, S.z0 + wE / 2, "E"
	else
		px, pz, want = S.x1, S.z1 - wW / 2, "W"
	end
	local lmSpec = if type(spec.landmark) == "table" then spec.landmark else {}
	local lmWide = snap(lmSpec.width or math.max(2 * lotW[1], 40))

	-- the lots: terraces round each block's edge
	local allLots: { Lot } = {}
	local yards: { any } = {} -- { block, rect, open = { side, ... } }: the ground inside a block's rows
	local frontage, built = 0, 0
	local function row(
		bi: number,
		side: string,
		a: number,
		b: number,
		edge: number,
		depth: number,
		B: Rect,
		corners: boolean
	)
		-- lots along [a, b] on the block's `side`, `depth` deep from the edge line `edge`
		local len = b - a
		if len < leastRow then
			return
		end
		local widths: { number } = {}
		local landmarkAt: number? = nil -- (which of `widths` is the landmark's lot)
		local sight = if side == "S" or side == "N" then px else pz
		local wall = if side == "S" or side == "N" then pz else px
		if side == want and math.abs(edge - wall) < 0.01 and sight >= a - 0.01 and sight <= b + 0.01 then
			local wide = math.min(lmWide, len)
			local lo = math.clamp(snap(sight - wide / 2), a, b - wide)
			local hi = lo + wide
			-- a leftover too narrow for a house joins the landmark
			if lo - a < leastRow then
				lo = a
			end
			if b - hi < leastRow then
				hi = b
			end
			if lo - a > 0 then
				for _, w in Town.cut(lo - a, lotW[1], lotW[2], rnd, G) do
					table.insert(widths, w)
				end
			end
			table.insert(widths, hi - lo)
			landmarkAt = #widths
			if b - hi > 0 then
				for _, w in Town.cut(b - hi, lotW[1], lotW[2], rnd, G) do
					table.insert(widths, w)
				end
			end
		else
			widths = Town.cut(len, lotW[1], lotW[2], rnd, G)
		end
		local at = a
		for k, w in widths do
			local r: Rect
			if side == "N" then
				r = { x0 = at, x1 = at + w, z0 = edge, z1 = edge + depth }
			elseif side == "S" then
				r = { x0 = at, x1 = at + w, z0 = edge - depth, z1 = edge }
			elseif side == "W" then
				r = { x0 = edge, x1 = edge + depth, z0 = at, z1 = at + w }
			else
				r = { x0 = edge - depth, x1 = edge, z0 = at, z1 = at + w }
			end
			local front = sideRect(r, side)
			local rank = facing(front)
			local corner: string? = nil
			if corners and (k == 1 or k == #widths) then
				-- the side street a corner lot also shows a face to
				local other = if side == "N" or side == "S"
					then (if k == 1 then "W" else "E")
					else (if k == 1 then "N" else "S")
				if #widths == 1 then
					-- one lot the whole row: both ends are corners; the better street gets the windows
					local alt = if side == "N" or side == "S" then "E" else "S"
					if facing(sideRect(B, alt)) > facing(sideRect(B, other)) then
						other = alt
					end
				end
				if facing(sideRect(B, other)) > 0 then
					corner = other
				end
			end
			if rank > 0 and corner then
				built += depth -- (its flank on the side street is frontage too)
			end
			if rank > 0 then
				table.insert(allLots, {
					name = if k == landmarkAt then (lmSpec.name or "Landmark") else `House {bi}.{#allLots + 1}`,
					rect = r,
					front = side,
					rank = rank,
					block = bi,
					corner = corner,
					floors = 0,
					floorHeight = 0,
					landmark = if k == landmarkAt then true else nil,
				})
				built += w
			end
			at += w
		end
	end
	local layout: (number, Rect, boolean) -> ()
	layout = function(bi: number, B: Rect, whole: boolean)
		local w, d = B.x1 - B.x0, B.z1 - B.z0
		local rank = {
			N = facing(sideRect(B, "N")),
			S = facing(sideRect(B, "S")),
			W = facing(sideRect(B, "W")),
			E = facing(sideRect(B, "E")),
		}
		if whole then
			for side, r in rank do
				if r > 0 then
					frontage += if side == "N" or side == "S" then w else d
				end
			end
		end
		local short = math.min(w, d)
		if short >= 2 * lotD[1] then
			-- rows round a yard, or back to back when the block is no deeper than two houses (a block one row could not
			-- fill would show a street an empty half). The pair of sides that holds the block's best street takes the
			-- corners (so a row on the square runs its whole side); a tie: the better pair, then the longer
			local depth = math.min(lotD[2], math.floor(short / 2 / G) * G)
			if short - 2 * depth > 0 and short - 2 * depth < yard and short >= 2 * lotD[1] + yard then
				depth = math.max(lotD[1], math.floor((short - yard) / 2 / G) * G) -- (a yard worth the name, not a slit)
			end
			local ns = rank.N + rank.S
			local we = rank.W + rank.E
			local nsBest, weBest = math.max(rank.N, rank.S), math.max(rank.W, rank.E)
			local nsCorners = if nsBest ~= weBest then nsBest > weBest elseif ns ~= we then ns > we else w >= d
			local open: { string } = {}
			if nsCorners then
				if rank.N > 0 then
					row(bi, "N", B.x0, B.x1, B.z0, depth, B, true)
				end
				if rank.S > 0 then
					row(bi, "S", B.x0, B.x1, B.z1, depth, B, true)
				end
				local z0 = if rank.N > 0 then B.z0 + depth else B.z0
				local z1 = if rank.S > 0 then B.z1 - depth else B.z1
				for _, side in { "W", "E" } do
					if rank[side] > 0 and z1 - z0 >= leastRow then
						row(bi, side, z0, z1, if side == "W" then B.x0 else B.x1, depth, B, false)
					else
						table.insert(open, side)
					end
				end
				table.insert(yards, {
					block = bi,
					rect = { x0 = B.x0, x1 = B.x1, z0 = z0, z1 = z1 },
					open = open,
				})
			else
				if rank.W > 0 then
					row(bi, "W", B.z0, B.z1, B.x0, depth, B, true)
				end
				if rank.E > 0 then
					row(bi, "E", B.z0, B.z1, B.x1, depth, B, true)
				end
				local x0 = if rank.W > 0 then B.x0 + depth else B.x0
				local x1 = if rank.E > 0 then B.x1 - depth else B.x1
				for _, side in { "N", "S" } do
					if rank[side] > 0 and x1 - x0 >= leastRow then
						row(bi, side, x0, x1, if side == "N" then B.z0 else B.z1, depth, B, false)
					else
						table.insert(open, side)
					end
				end
				table.insert(yards, {
					block = bi,
					rect = { x0 = x0, x1 = x1, z0 = B.z0, z1 = B.z1 },
					open = open,
				})
			end
		else
			-- too shallow for two rows: one row of THROUGH houses, the block's whole depth (a row with a walled yard behind
			-- it would turn a blank wall to the street at its back), their doors on the better long side and windows
			-- on both
			local alongX = w >= d
			local a, b = if alongX then "N" else "W", if alongX then "S" else "E"
			-- the block's best street on one of its short ENDS (the square, mostly): that end gets a row of its own,
			-- facing it, and what is left of the block is laid out again behind that row
			for _, e in if alongX then { "W", "E" } else { "N", "S" } do
				local long = if alongX then w else d
				if rank[e] > math.max(rank[a], rank[b]) and long - lotD[2] < lotD[1] then
					-- no room for a row behind this one: the end's houses run the block's whole length, their doors on
					-- the best street (found by a fresh reader, 2026-11-13: without this a square whose landmark block
					-- was 40-47 studs long got houses that faced away from it, and no landmark)
					local far = if e == "W" then "E" elseif e == "E" then "W" elseif e == "N" then "S" else "N"
					local first = #allLots + 1
					if e == "W" or e == "E" then
						row(bi, e, B.z0, B.z1, if e == "W" then B.x0 else B.x1, long, B, true)
					else
						row(bi, e, B.x0, B.x1, if e == "N" then B.z0 else B.z1, long, B, true)
					end
					if rank[far] > 0 then
						for k = first, #allLots do
							allLots[k].through = far
						end
						built += if alongX then d else w
					end
					return
				end
				if rank[e] > math.max(rank[a], rank[b]) then
					local rest: Rect = { x0 = B.x0, x1 = B.x1, z0 = B.z0, z1 = B.z1 }
					if e == "W" then
						row(bi, e, B.z0, B.z1, B.x0, lotD[2], B, true)
						rest.x0 = B.x0 + lotD[2]
					elseif e == "E" then
						row(bi, e, B.z0, B.z1, B.x1, lotD[2], B, true)
						rest.x1 = B.x1 - lotD[2]
					elseif e == "N" then
						row(bi, e, B.x0, B.x1, B.z0, lotD[2], B, true)
						rest.z0 = B.z0 + lotD[2]
					else
						row(bi, e, B.x0, B.x1, B.z1, lotD[2], B, true)
						rest.z1 = B.z1 - lotD[2]
					end
					layout(bi, rest, false)
					return
				end
			end
			local side = if rank[a] > rank[b] then a elseif rank[b] > rank[a] then b elseif rnd() < 0.5 then a else b
			local back = if side == a then b else a
			if rank[side] > 0 then
				local first = #allLots + 1
				if alongX then
					row(bi, side, B.x0, B.x1, if side == "N" then B.z0 else B.z1, d, B, true)
				else
					row(bi, side, B.z0, B.z1, if side == "W" then B.x0 else B.x1, w, B, true)
				end
				if rank[back] > 0 then
					for k = first, #allLots do
						allLots[k].through = back
					end
					built += if alongX then w else d
				end
			end
		end
	end
	for bi, B in blocks do
		layout(bi, B, true)
	end

	-- heights: taller on the square and the main streets, and never the same top as a house it touches (two roofs in
	-- one plane flicker where they overlap, and a street of equal eaves reads as one long box)
	local fl = spec.floors or {}
	local heights = if type(spec.floorHeights) == "table" and #spec.floorHeights > 0
		then spec.floorHeights
		else D.floorHeights
	local floorRange: { [string]: { number } } = {}
	local tallest = 0
	for _, key in { "square", "main", "lane", "alley" } do
		local r = pair(fl[key], D.floors[key], `floors.{key}`, problem)
		if r[1] < 1 or r[2] < r[1] or r[1] % 1 ~= 0 or r[2] % 1 ~= 0 then
			problem("error", `floors.{key} [{r[1]}, {r[2]}] is not a range of whole storeys (least first)`)
			r = { D.floors[key][1], D.floors[key][2] }
		end
		floorRange[key] = r
		-- two houses side by side need two tops to choose from, or their roofs share a plane
		if r[1] == r[2] and #heights < 2 then
			problem(
				"warn",
				`floors.{key} [{r[1]}, {r[2]}] with one storey height gives every {key} house the same top: houses side by side will share a roof plane (a second storey count, or a second "floorHeights")`
			)
		end
		for _, h in heights do
			tallest = math.max(tallest, r[2] * h)
		end
	end
	local function floorsFor(rank: number): { number }
		local key = if rank >= 4 then "square" elseif rank == 3 then "main" elseif rank == 2 then "lane" else "alley"
		return floorRange[key]
	end
	local function touching(a: Rect, b: Rect): boolean
		return math.min(a.x1, b.x1) - math.max(a.x0, b.x0) > -0.01
			and math.min(a.z1, b.z1) - math.max(a.z0, b.z0) > -0.01
	end
	local landmark: Lot? = nil
	for _, lot in allLots do
		if lot.landmark then
			landmark = lot
		end
	end
	if landmark then
		-- its height first (the houses beside it are then chosen against it): two storeys over the tallest house the
		-- square may have - the one roof every street can find. A landmark typed no taller than a house is refused
		landmark.floors = lmSpec.floors or (floorsFor(Town.RANK.square)[2] + 2)
		landmark.floorHeight = heights[1]
		if landmark.floors * landmark.floorHeight <= tallest then
			problem(
				"error",
				`the landmark at {landmark.floors} storeys of {landmark.floorHeight} ({landmark.floors * landmark.floorHeight} studs) is no taller than the tallest house the town may build ({tallest}): give "landmark": \{ "floors": ... \} more`
			)
		end
	else
		problem(
			"warn",
			"no row of houses stands on the square where the main gate's street points: the town has no landmark (say so on the board: the plan should always find one)"
		)
	end
	for k, lot in allLots do
		if lot.landmark then
			continue
		end
		local range = floorsFor(lot.rank)
		local options = {}
		for f = range[1], range[2] do
			for _, h in heights do
				table.insert(options, { f, h })
			end
		end
		-- first a height no house it touches has (side, back or corner); a block too tight for that still never gives
		-- two houses SIDE BY SIDE in a row the same top: there their roofs share a plane and would flicker
		local start = math.floor(rnd() * #options)
		local pick: { number }? = nil
		for pass = 1, 2 do
			for step = 0, #options - 1 do
				local o = options[(start + step) % #options + 1]
				local clash = false
				for j = 1, k - 1 do
					local other = allLots[j]
					if
						other.block == lot.block
						and (pass == 1 or other.front == lot.front)
						and touching(lot.rect, other.rect)
						and math.abs(other.floors * other.floorHeight - o[1] * o[2]) < 0.5
					then
						clash = true
						break
					end
				end
				if not clash then
					pick = o
					break
				end
			end
			if pick then
				break
			end
		end
		local chosen = pick or options[start + 1]
		lot.floors, lot.floorHeight = chosen[1], chosen[2]
	end

	-- every house's TYPE: front x depth, storeys, and (a corner) which flank shows windows, in the house's own frame
	-- (its front is its S side, as a skin mesh's is). Houses of one type are the same house: one mesh skins them all.
	local FLANK = {
		S = { W = "w", E = "e" },
		N = { E = "w", W = "e" },
		E = { S = "w", N = "e" },
		W = { N = "w", S = "e" },
	}
	for _, lot in allLots do
		local r = lot.rect
		local alongX = lot.front == "N" or lot.front == "S"
		local fw, dp = if alongX then r.x1 - r.x0 else r.z1 - r.z0, if alongX then r.z1 - r.z0 else r.x1 - r.x0
		local flank = if lot.corner then FLANK[lot.front][lot.corner] else nil
		lot.type = `{if lot.landmark then "landmark_" else ""}{fw}x{dp}_{lot.floors}f{lot.floorHeight}{if flank
			then "_" .. flank
			else ""}{if lot.through then "_t" else ""}`
	end

	-- A WAY INTO A SHUT YARD ("yards": true; card d6u3). Most yards are shut on all four sides by their block's
	-- rows: nobody enters them, so nothing is set out in them. Where such a yard is YARD_WIDE or wider, ONE house of
	-- its rows gives way to a walled court with a gate on the street (Town.steps builds the wall). Which house:
	--   * on the QUIETEST street (an alley before a lane before a main street: a back way in, never off the square),
	--     nearest the middle of the yard's side;
	--   * never the only house its block has on that street (the block keeps a front there), a corner house, the
	--     landmark or a through house;
	--   * never one a street ENDS on (this file's first rule: a house front closes the view at the end of every
	--     lane - a gate in a low wall there would open it);
	--   * only one whose whole back is on the yard's clear ground.
	-- A yard with no such house stays shut. It is done HERE, after every house has its storeys and its type: the
	-- houses that stay are the very houses of the same town with bare yards (each lot keeps its place in the seed's
	-- draws: `order`; Town.steps skips a missing one's draw). Before, 55 of a town's 100 kept houses changed height
	-- and 36 their wall when "yards" was turned on (a fresh reader, 2026-11-14).
	for k, lot in allLots do
		lot.order = k
	end
	local dressMats = type(spec.mats) == "table"
		and (spec.mats.wood ~= nil or spec.mats.stall ~= nil)
		and spec.mats.cloth ~= nil
	if spec.yards == true and dressMats then
		-- a street ends facing this lot's front (within the widest street's width and a pavement of it)
		local function closesView(lot: any): boolean
			local l: Rect = lot.rect
			for _, st in streets do
				if st.axis == "z" and st.at > l.x0 + 1e-6 and st.at < l.x1 - 1e-6 then
					if lot.front == "N" and l.z0 >= st.to - 1e-6 and l.z0 <= st.to + 36 then
						return true
					elseif lot.front == "S" and l.z1 <= st.from + 1e-6 and l.z1 >= st.from - 36 then
						return true
					end
				elseif st.axis == "x" and st.at > l.z0 + 1e-6 and st.at < l.z1 - 1e-6 then
					if lot.front == "W" and l.x0 >= st.to - 1e-6 and l.x0 <= st.to + 36 then
						return true
					elseif lot.front == "E" and l.x1 <= st.from + 1e-6 and l.x1 >= st.from - 36 then
						return true
					end
				end
			end
			return false
		end
		for _, yd in yards do
			local clear = if #yd.open == 0 then Town.yardClear({ lots = allLots }, yd) else nil
			if clear and math.min(clear.x1 - clear.x0, clear.z1 - clear.z0) >= Town.YARD_WIDE - 1e-6 then
				local fronts: { [string]: number } = {}
				for _, lot in allLots do
					if lot.block == yd.block then
						fronts[lot.front] = (fronts[lot.front] or 0) + 1
					end
				end
				local best, bestScore = nil, math.huge
				for i, lot in allLots do
					local l: Rect = lot.rect
					if
						lot.block == yd.block
						and not lot.corner
						and not lot.landmark
						and not lot.through
						and lot.rank < Town.RANK.square
						and fronts[lot.front] >= 2
						and not closesView(lot)
					then
						local onYard, off = false, 0
						if lot.front == "W" or lot.front == "E" then
							onYard = math.abs((if lot.front == "W" then l.x1 - clear.x0 else l.x0 - clear.x1)) < 1e-6
								and l.z0 >= clear.z0 - 1e-6
								and l.z1 <= clear.z1 + 1e-6
							off = math.abs((l.z0 + l.z1) / 2 - (clear.z0 + clear.z1) / 2)
						else
							onYard = math.abs((if lot.front == "N" then l.z1 - clear.z0 else l.z0 - clear.z1)) < 1e-6
								and l.x0 >= clear.x0 - 1e-6
								and l.x1 <= clear.x1 + 1e-6
							off = math.abs((l.x0 + l.x1) / 2 - (clear.x0 + clear.x1) / 2)
						end
						local score = lot.rank * 10000 + off
						if onYard and score < bestScore then
							best, bestScore = i, score
						end
					end
				end
				if best then
					local lot = table.remove(allLots, best)
					local l: Rect = lot.rect
					yd.way = { front = lot.front, rect = l, rank = lot.rank, name = lot.name }
					built -= if lot.front == "N" or lot.front == "S" then l.x1 - l.x0 else l.z1 - l.z0
				end
			end
		end
	end

	local plan = {
		issues = issues,
		seed = spec.seed or 1,
		area = { x0 = X0, x1 = X1, z0 = Z0, z1 = Z1 },
		inner = I,
		square = S,
		streets = streets,
		blocks = blocks,
		lots = allLots,
		yards = yards,
		gates = gateOrder,
		mainGate = main,
		ring = ring,
		y = c[2] or 0,
		frontage = { total = frontage, built = built },
		view = { from = main, at = { px, pz } }, -- where the main street's view lands on the square's wall
		-- a house's walls (their outer faces on the lot's lines) and, with trim, the gap between two houses: their
		-- ridge beams reach a wall and a half past the footprint (their corner posts and floor bands less), so a wall
		-- and a stud between two footprints lets the beams meet end to end and nothing share a plane. A skin mesh is
		-- cut for the lot less both
		wall = wallT,
		gap = gapT,
	}
	if #allLots == 0 then
		problem("error", "no lot fitted (area, square, block, lots)")
	end
	-- "spawns": <1 to 8> - the town sets that many spawn pads itself, inside its main gate (a bent town carries its
	-- gate away from any typed coordinate: a spawn typed where the gate WAS stands in a wall)
	local pads = spec.spawns
	if pads ~= nil then
		if type(pads) ~= "number" or pads ~= math.floor(pads) or pads < 1 or pads > 8 then
			problem(
				"error",
				`"spawns" is how many spawn pads the town sets inside its main gate: 1 to 8 (got {tostring(pads)})`
			)
			pads = nil
		elseif type(spec.mats) ~= "table" or spec.mats.spawn == nil then
			problem("error", '"spawns" needs mats.spawn (the pads\' palette entry)')
			pads = nil
		end
	end
	plan.spawns = pads or 0
	-- "lamps": true - the town sets its own lamps, each where it has a REASON (Town.lampSpots): never a row of them
	local lamps = spec.lamps
	if lamps ~= nil and type(lamps) ~= "boolean" then
		problem(
			"error",
			`"lamps" is true (the town sets a lamp at each gate, each mouth of the square and each crossing) or false (got {tostring(
				lamps
			)})`
		)
		lamps = nil
	elseif lamps == true and (type(spec.mats) ~= "table" or spec.mats.lamp == nil) then
		problem("error", '"lamps": true needs mats.lamp (the posts\' palette entry; mats.lampLight for the lit head)')
		lamps = nil
	end
	if lamps == true and spec.mats.lampLight == nil then
		problem(
			"warn",
			'"lamps": true with no mats.lampLight: each lamp\'s lit head wears mats.lamp (a dark head that still casts light)'
		)
	end
	plan.lamps = lamps == true
	plan.facade = spec.facade == true and type(spec.skins) == "string" and spec.skins ~= ""
	-- "market": true - stalls on the square, set out by rule (Town.stallSpots); mats.stall (timber), mats.cloth (awning)
	local market = spec.market
	if market ~= nil and type(market) ~= "boolean" then
		problem("error", `"market" is true (stalls on the square, set out by rule) or false (got {tostring(market)})`)
		market = nil
	elseif market == true and (type(spec.mats) ~= "table" or spec.mats.stall == nil or spec.mats.cloth == nil) then
		problem("error", '"market": true needs mats.stall (the stalls\' timber) and mats.cloth (their awnings)')
		market = nil
	end
	plan.market = market == true
	-- "yards": true - woodpiles and wash lines in the yards a walker can enter (Town.yardThings); mats.wood (or
	-- mats.stall: the same timber) and mats.cloth
	local dress = spec.yards
	if dress ~= nil and type(dress) ~= "boolean" then
		problem("error", `"yards" is true (things in the yards, set out by rule) or false (got {tostring(dress)})`)
		dress = nil
	elseif
		dress == true
		and (type(spec.mats) ~= "table" or (spec.mats.wood == nil and spec.mats.stall == nil) or spec.mats.cloth == nil)
	then
		problem(
			"error",
			'"yards": true needs mats.wood (the woodpiles; mats.stall serves too) and mats.cloth (the washing)'
		)
		dress = nil
	end
	plan.yardDress = dress == true
	-- "slope": { "rise": <studs in 100>, "toward": "N" | "E" | "S" | "W" } - the town lies on a hillside that rises
	-- toward that side (Town.SLOPE_MOST at most); "slope": false - level ground, meant
	local slope = spec.slope
	plan.slope = nil
	if slope ~= nil and slope ~= false then
		if
			type(slope) ~= "table"
			or type(slope.rise) ~= "number"
			or slope.rise ~= slope.rise
			or slope.rise <= 0
			or slope.rise > Town.SLOPE_MOST
			or not ({ N = true, E = true, S = true, W = true })[slope.toward]
		then
			problem(
				"error",
				`"slope" is false (level ground) or \{ "rise": over 0 to {Town.SLOPE_MOST} studs in 100, "toward": "N" | "E" | "S" | "W" } (got {if type(
						slope
					) == "table"
					then `rise {tostring(slope.rise)}, toward {tostring(slope.toward)}`
					else tostring(slope)})`
			)
		elseif type(spec.bend) == "number" and spec.bend > 0 then
			problem(
				"error",
				'"slope" with "bend": a bent town on a slope is not built yet - "bend": 0, or "slope": false'
			)
		else
			plan.slope = { rise = slope.rise, toward = slope.toward }
		end
	end
	local bend = spec.bend
	if bend ~= nil and (type(bend) ~= "number" or bend ~= bend or bend < 0 or bend > Town.BEND_MAX) then
		problem("error", `"bend" is 0 (streets on two axes, meant) to {Town.BEND_MAX} degrees (got {tostring(bend)})`)
		bend = nil
	end
	plan.bend = bend or 0
	local broken = false
	for _, issue in issues do
		broken = broken or issue.severity == "error"
	end
	if plan.bend > 0 and #allLots > 0 and not broken then -- (a plan with a fault of its own is not bent on top)
		plan.bent = Town.bendOf(plan, plan.bend, problem)
	end
	if plan.yardDress and not broken and #Town.yardThings(plan) == 0 then
		-- (said, never silent: a town whose yards are all slits or all shut gets nothing from "yards": true)
		problem(
			"error",
			`"yards": true, but this town has no yard {Town.YARD_WIDE} studs wide between the houses' backs to dress (a small town's blocks are one or two rows deep) - "yards": false, or a bigger "area"`
		)
		plan.yardDress = false
	end
	if plan.market and not broken then
		-- (80 of 80 towns with a 40 x 40 square built NO stall and said nothing: a market is two stalls or more;
		-- the default 96 x 72 square holds three or four, one of 64 x 56 none)
		local stalls = #Town.stallSpots(plan)
		if stalls < 2 then
			local on: Rect = plan.square
			problem(
				"error",
				`"market": true, but this square ({on.x1 - on.x0} x {on.z1 - on.z0} studs) has room for {stalls} stall(s) once the gate's view, the streets' mouths and its edge are kept clear - a bigger "square" or "market": false`
			)
			plan.market = false
		end
	end
	return plan
end

return Town
