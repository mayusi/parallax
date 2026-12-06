-- town_steps.luau — town step emission, plan record, house mesh kit, sloped ground plates,
-- yard/market/lamp placement, and optional StreetDresser vignette integration.
local Facade = require("../../lib/worldfacade")
local StreetDresser = require("./street_dresser")
local TownBend = require("./town_bend")
local TownGeom = require("./town_geom")
local TownMetrics = require("./town_metrics")

local TownSteps = {}

export type Rect = TownGeom.Rect

local lcg = TownGeom.lcg
local pointSeg = TownGeom.pointSeg

TownSteps.SLOPE_MOST = 6
TownSteps.YARD_WIDE = 10
TownSteps.YARD_END = 8
TownSteps.YARD_STEP = 12
TownSteps.PILE_SIZE = { 5, 2 }
TownSteps.LINE_MOST = 24
TownSteps.STALL_SIZE = { 8, 5 }
TownSteps.STALL_VIEW = 10
TownSteps.STALL_MOUTH = 16
TownSteps.STALL_EDGE = 10
TownSteps.STALL_REACH = 5
TownSteps.LAMP_APART = 24
TownSteps.LAMP_REACH = 40
TownSteps.INTO = 0.08
TownSteps.LAMP_LIGHT = 22
TownSteps.KERB_DEFAULT = 0.4
TownSteps.SILL_DEFAULT = 0.1

-- a house's own side (its front is S) as the side of the world it lands on when its door faces `front`
local TURN = {
	S = { S = "S", E = "E", N = "N", W = "W" },
	E = { S = "E", E = "N", N = "W", W = "S" },
	N = { S = "N", E = "W", N = "S", W = "E" },
	W = { S = "W", E = "S", N = "E", W = "N" },
}
TownSteps.TURN = TURN

-- a skin mesh's own side (its front is S) for each side of a house whose door faces `front`
local SKIN_SIDE = {
	S = { S = "S", E = "E", N = "N", W = "W" },
	E = { E = "S", N = "E", W = "N", S = "W" },
	N = { N = "S", W = "E", S = "N", E = "W" },
	W = { W = "S", S = "E", E = "N", N = "W" },
}
TownSteps.SKIN_SIDE = SKIN_SIDE

-- where the town's own spawn pads stand: inside the main gate, in pairs across the main street's middle line
function TownSteps.spawnSpots(plan: any, count: number): { { number } }
	local street = nil
	for _, st in plan.streets do
		if st.gate == plan.mainGate and st.rank == "main" then
			street = st
		end
	end
	if not street or count < 1 then
		return {}
	end
	local n = math.max(2, math.ceil((street.to - street.from) / 2))
	local line = {}
	for i = 0, n do
		local t = street.from + (street.to - street.from) * i / n
		local x, z = if street.axis == "z" then street.at else t, if street.axis == "z" then t else street.at
		if plan.bent then
			x, z = plan.bent.warp(x, z)
		end
		table.insert(line, { x, z })
	end
	local S: Rect = plan.square
	local sx, sz = (S.x0 + S.x1) / 2, (S.z0 + S.z1) / 2
	if (line[1][1] - sx) ^ 2 + (line[1][2] - sz) ^ 2 < (line[#line][1] - sx) ^ 2 + (line[#line][2] - sz) ^ 2 then
		local flipped = {}
		for i = #line, 1, -1 do
			table.insert(flipped, line[i])
		end
		line = flipped
	end
	local out = {}
	for k = 1, count do
		local row = math.floor((k - 1) / 2)
		local at = math.min(#line - 1, 1 + math.floor((10 + 8 * row) / 2 + 0.5))
		local a, b = line[at], line[at + 1]
		local dx, dz = b[1] - a[1], b[2] - a[2]
		local len = math.max(math.sqrt(dx * dx + dz * dz), 1e-9)
		local side = if count == 1 then 0 elseif k % 2 == 1 then -4 else 4
		table.insert(out, { a[1] - dz / len * side, a[2] + dx / len * side })
	end
	return out
end

-- the ground's height over the town's own level at (x, z): 0 at the middle of the area
function TownSteps.groundAt(plan: any, x: number, z: number): number
	local sl = plan.slope
	if not sl then
		return 0
	end
	local A: Rect = plan.area
	local cx, cz = (A.x0 + A.x1) / 2, (A.z0 + A.z1) / 2
	local g = sl.rise / 100
	if sl.toward == "N" then
		return -g * (z - cz)
	elseif sl.toward == "S" then
		return g * (z - cz)
	elseif sl.toward == "E" then
		return g * (x - cx)
	end
	return -g * (x - cx)
end

-- where a house's front door meets the street: the middle of its lot's front line
function TownSteps.doorPoint(lot: any): (number, number)
	local r: Rect = lot.rect
	if lot.front == "N" then
		return (r.x0 + r.x1) / 2, r.z0
	elseif lot.front == "S" then
		return (r.x0 + r.x1) / 2, r.z1
	elseif lot.front == "W" then
		return r.x0, (r.z0 + r.z1) / 2
	end
	return r.x1, (r.z0 + r.z1) / 2
end

-- the ground of a town on a slope, cut round the houses: { { rect, class = "street" | "square" | "block" } }
function TownSteps.groundPlates(plan: any): { any }
	local A: Rect, S: Rect = plan.area, plan.square
	local xs: { number }, zs: { number } = {}, {}
	local seenX: { [number]: boolean }, seenZ: { [number]: boolean } = {}, {}
	local function edges(r: Rect)
		for _, x in { r.x0, r.x1 } do
			if not seenX[x] and x >= A.x0 and x <= A.x1 then
				seenX[x] = true
				table.insert(xs, x)
			end
		end
		for _, z in { r.z0, r.z1 } do
			if not seenZ[z] and z >= A.z0 and z <= A.z1 then
				seenZ[z] = true
				table.insert(zs, z)
			end
		end
	end
	local slabs: { Rect } = {}
	local inset = ((plan.gap or 0) + (plan.wall or 1)) / 2
	for _, lot in plan.lots do
		local r: Rect = lot.rect
		table.insert(slabs, { x0 = r.x0 + inset, x1 = r.x1 - inset, z0 = r.z0 + inset, z1 = r.z1 - inset })
	end
	edges(A)
	edges(S)
	for _, B in plan.blocks do
		edges(B)
	end
	for _, slab in slabs do
		edges(slab)
	end
	table.sort(xs)
	table.sort(zs)
	local function inside(r: Rect, x: number, z: number): boolean
		return x > r.x0 and x < r.x1 and z > r.z0 and z < r.z1
	end
	local function classAt(x: number, z: number): string?
		for _, slab in slabs do
			if inside(slab, x, z) then
				return nil
			end
		end
		for _, B in plan.blocks do
			if inside(B, x, z) then
				return "block"
			end
		end
		if inside(S, x, z) then
			return "square"
		end
		return "street"
	end
	local out: { any } = {}
	local open: { [string]: any } = {}
	for j = 1, #zs - 1 do
		local z0, z1 = zs[j], zs[j + 1]
		local nextOpen: { [string]: any } = {}
		local i = 1
		while i < #xs do
			local class = classAt((xs[i] + xs[i + 1]) / 2, (z0 + z1) / 2)
			local k = i
			while k + 1 < #xs and classAt((xs[k + 1] + xs[k + 2]) / 2, (z0 + z1) / 2) == class do
				k += 1
			end
			if class then
				local key = `{xs[i]}:{xs[k + 1]}:{class}`
				local plate = open[key]
				if plate and plate.rect.z1 == z0 then
					plate.rect.z1 = z1
				else
					plate = { rect = { x0 = xs[i], x1 = xs[k + 1], z0 = z0, z1 = z1 }, class = class }
					table.insert(out, plate)
				end
				nextOpen[key] = plate
			end
			i = k + 1
		end
		open = nextOpen
	end
	local half = (plan.wall or 1) / 2
	for _, plate in out do
		local r: Rect = plate.rect
		local w0, w1, n0, n1 = false, false, false, false
		for _, f in slabs do
			local g = { x0 = f.x0 - half, x1 = f.x1 + half, z0 = f.z0 - half, z1 = f.z1 + half }
			local acrossZ = r.z0 < g.z1 - 1e-6 and g.z0 < r.z1 - 1e-6
			local acrossX = r.x0 < g.x1 - 1e-6 and g.x0 < r.x1 - 1e-6
			w0 = w0 or (acrossZ and math.abs(r.x0 - g.x0) < 1e-6)
			w1 = w1 or (acrossZ and math.abs(r.x1 - g.x1) < 1e-6)
			n0 = n0 or (acrossX and math.abs(r.z0 - g.z0) < 1e-6)
			n1 = n1 or (acrossX and math.abs(r.z1 - g.z1) < 1e-6)
		end
		r.x0 += if w0 then TownSteps.INTO else 0
		r.x1 -= if w1 then TownSteps.INTO else 0
		r.z0 += if n0 then TownSteps.INTO else 0
		r.z1 -= if n1 then TownSteps.INTO else 0
	end
	return out
end

-- a yard's clear ground: its rect less the strips its own block's houses stand on
function TownSteps.yardClear(plan: any, yd: any): Rect?
	local r: Rect = yd.rect
	local c = { x0 = r.x0, x1 = r.x1, z0 = r.z0, z1 = r.z1 }
	for _, lot in plan.lots do
		local l: Rect = lot.rect
		if
			lot.block == yd.block
			and l.x0 < r.x1 - 1e-6
			and l.x1 > r.x0 + 1e-6
			and l.z0 < r.z1 - 1e-6
			and l.z1 > r.z0 + 1e-6
		then
			if lot.front == "W" then
				c.x0 = math.max(c.x0, l.x1)
			elseif lot.front == "E" then
				c.x1 = math.min(c.x1, l.x0)
			elseif lot.front == "N" then
				c.z0 = math.max(c.z0, l.z1)
			else
				c.z1 = math.min(c.z1, l.z0)
			end
		end
	end
	if c.x1 - c.x0 < 1e-6 or c.z1 - c.z0 < 1e-6 then
		return nil
	end
	return c
end

function TownSteps.yardThings(plan: any): { any }
	local out = {}
	local inset = (plan.gap or 0) / 2
	local post = if inset > 0 then 1.5 else 0
	for yi, yd in plan.yards do
		local c = TownSteps.yardClear(plan, yd)
		if not c or (#yd.open == 0 and not yd.way) then
			continue
		end
		local alongX = (c.x1 - c.x0) >= (c.z1 - c.z0)
		local lo, hi = if alongX then c.x0 else c.z0, if alongX then c.x1 else c.z1
		local lineA, lineB = if alongX then c.z0 else c.x0, if alongX then c.z1 else c.x1
		local a, b = lineA - inset, lineB + inset
		if b - a < TownSteps.YARD_WIDE - 1e-6 then
			continue
		end
		local function backed(line: number, t0: number, t1: number, tall: number): boolean
			for _, lot in plan.lots do
				local l: Rect = lot.rect
				if lot.block == yd.block then
					local l0, l1 = if alongX then l.x0 else l.z0, if alongX then l.x1 else l.z1
					local n0, n1 = if alongX then l.z0 else l.x0, if alongX then l.z1 else l.x1
					if
						(math.abs(n1 - line) < 1e-6 or math.abs(n0 - line) < 1e-6)
						and l0 + inset + post <= t0 + 1e-6
						and l1 - inset - post >= t1 - 1e-6
						and (lot.floors or 0) * (lot.floorHeight or 0) >= tall - 1e-6
					then
						return true
					end
				end
			end
			return false
		end
		local rnd = lcg((plan.seed or 1) + 7331 + yi * 131)
		local k = 0
		local t = lo + TownSteps.YARD_END + TownSteps.PILE_SIZE[1] / 2
		while t <= hi - TownSteps.YARD_END - TownSteps.PILE_SIZE[1] / 2 + 1e-6 do
			k += 1
			local gap = rnd() <= 0.33
			local shift = (rnd() - 0.5) * 3
			local hang = { 0.2 + rnd() * 0.12, 0.62 + rnd() * 0.12 }
			local at = math.clamp(t + shift, lo + TownSteps.YARD_END + 2.5, hi - TownSteps.YARD_END - 2.5)
			if not gap then
				if k % 2 == 1 then
					local side = if k % 4 == 1 then "a" else "b"
					if
						backed(
							if side == "a" then lineA else lineB,
							at - TownSteps.PILE_SIZE[1] / 2,
							at + TownSteps.PILE_SIZE[1] / 2,
							3
						)
					then
						local off = if side == "a"
							then a + 0.2 + TownSteps.PILE_SIZE[2] / 2
							else b - 0.2 - TownSteps.PILE_SIZE[2] / 2
						table.insert(out, {
							kind = "pile",
							yard = yi,
							block = yd.block,
							x = if alongX then at else off,
							z = if alongX then off else at,
							alongX = alongX,
							side = side,
						})
					end
				elseif
					b - a <= TownSteps.LINE_MOST + 1e-6
					and backed(lineA, at - 0.5, at + 0.5, 11)
					and backed(lineB, at - 0.5, at + 0.5, 11)
				then
					table.insert(out, {
						kind = "line",
						yard = yi,
						block = yd.block,
						x = if alongX then at else (a + b) / 2,
						z = if alongX then (a + b) / 2 else at,
						alongX = alongX,
						span = b - a,
						hang = hang,
					})
				end
			end
			t += TownSteps.YARD_STEP
		end
	end
	return out
end

-- the shut yards the plan opened: { { yard, block, front, rect, gate = { x, z } } } - the gate's middle AS BUILT
function TownSteps.yardWays(plan: any): { any }
	local out = {}
	for yi, yd in plan.yards do
		local way = yd.way
		if way then
			local r: Rect = way.rect
			local gx, gz
			if way.front == "W" or way.front == "E" then
				gx, gz = if way.front == "W" then r.x0 + 0.5 else r.x1 - 0.5, (r.z0 + r.z1) / 2
			else
				gx, gz = (r.x0 + r.x1) / 2, if way.front == "N" then r.z0 + 0.5 else r.z1 - 0.5
			end
			if plan.bent then
				gx, gz = plan.bent.place(yd.block, gx, gz)
			end
			table.insert(out, { yard = yi, block = yd.block, front = way.front, rect = r, gate = { x = gx, z = gz } })
		end
	end
	return out
end

-- ... as BUILT: where each thing stands and how it is turned (a bent town moves a yard with its block)
function TownSteps.yardThingsBuilt(plan: any): { any }
	local out = {}
	for _, th in TownSteps.yardThings(plan) do
		local copy = table.clone(th)
		copy.turn = 0
		if plan.bent then
			copy.x, copy.z = plan.bent.place(th.block, th.x, th.z)
			copy.turn = plan.bent.blocks[th.block].turn
		end
		table.insert(out, copy)
	end
	return out
end

-- the line a walker looks along from the main gate: from the main street's end on the square to the landmark's
-- front AS BUILT
function TownSteps.viewLine(plan: any): { { number } }?
	if type(plan.view) ~= "table" or type(plan.view.at) ~= "table" then
		return nil
	end
	local S: Rect = plan.square
	local sx, sz = (S.x0 + S.x1) / 2, (S.z0 + S.z1) / 2
	local best, from = math.huge, nil
	for _, st in plan.streets do
		if st.gate == plan.mainGate and st.rank == "main" then
			for _, t in { st.from, st.to } do
				local x, z = if st.axis == "z" then st.at else t, if st.axis == "z" then t else st.at
				local d = (x - sx) ^ 2 + (z - sz) ^ 2
				if d < best then
					best, from = d, { x, z }
				end
			end
		end
	end
	if not from then
		return nil
	end
	local at = { plan.view.at[1], plan.view.at[2] }
	if plan.bent then
		at = { plan.bent.warp(at[1], at[2]) }
	end
	return { from, at }
end

function TownSteps.stallSpots(plan: any): { any }
	local S: Rect = plan.square
	local g = TownMetrics.graph(plan)
	local mouths = {}
	local function mouth(nd: any)
		local half = 0
		for _, st in plan.streets do
			local r = TownGeom.strip(st)
			if nd.x >= r.x0 - 1 and nd.x <= r.x1 + 1 and nd.z >= r.z0 - 1 and nd.z <= r.z1 + 1 then
				half = math.max(half, st.width / 2)
			end
		end
		table.insert(mouths, { x = nd.px, z = nd.pz, half = half })
	end
	for _, ed in g.edges do
		if ed.a == g.square then
			mouth(g.nodes[ed.b])
		elseif ed.b == g.square then
			mouth(g.nodes[ed.a])
		end
	end
	local view = TownSteps.viewLine(plan)
	local rnd = lcg((plan.seed or 1) + 6151)
	local out = {}
	local places = {}
	local x0, x1 = S.x0 + TownSteps.STALL_EDGE + 4.25, S.x1 - TownSteps.STALL_EDGE - 4.25
	local z0, z1 = S.z0 + TownSteps.STALL_EDGE + 2.95, S.z1 - TownSteps.STALL_EDGE - 2.95
	local z = z0
	while z <= z1 + 1e-6 do
		local x = x0
		while x <= x1 + 1e-6 do
			local gap = rnd() <= 0.33
			local keep = true
			local turn = (rnd() - 0.5) * 12
			local reach = TownSteps.STALL_REACH
			if view and pointSeg(x, z, view[1], view[2]) < TownSteps.STALL_VIEW + reach then
				keep = false
			end
			for _, nd in mouths do
				if (nd.x - x) ^ 2 + (nd.z - z) ^ 2 < (TownSteps.STALL_MOUTH + reach + nd.half) ^ 2 then
					keep = false
				end
			end
			if keep then
				table.insert(places, { x = x, z = z, turn = turn, gap = gap })
			end
			x += 14
		end
		z += 16
	end
	for _, place in places do
		if not place.gap then
			table.insert(out, { x = place.x, z = place.z, turn = place.turn })
		end
	end
	if #out < 2 then
		out = {}
		for _, place in places do
			table.insert(out, { x = place.x, z = place.z, turn = place.turn })
		end
	end
	return out
end

function TownSteps.lampSpots(plan: any): { any }
	local g = TownMetrics.graph(plan)
	local onSquare: { [number]: boolean } = {}
	for _, ed in g.edges do
		if ed.a == g.square then
			onSquare[ed.b] = true
		elseif ed.b == g.square then
			onSquare[ed.a] = true
		end
	end
	local corners = {}
	for _, lot in plan.lots do
		for _, c in TownBend.lotQuad(plan, lot) do
			table.insert(corners, c)
		end
	end
	local out = {}
	local order = {}
	for _, want in { "gate", "mouth", "crossing" } do
		for i, nd in g.nodes do
			local why = if nd.kind == "gate"
				then "gate"
				elseif onSquare[i] and i ~= g.square then "mouth"
				elseif nd.kind == "junction" and nd.degree >= 4 then "crossing"
				else nil
			if why == want then
				table.insert(order, { nd = nd, why = why })
			end
		end
	end
	for _, entry in order do
		local nd, why = entry.nd, entry.why
		local lit = false
		if why == "crossing" then
			for _, other in out do
				lit = lit or (other.x - nd.px) ^ 2 + (other.z - nd.pz) ^ 2 < TownSteps.LAMP_LIGHT ^ 2
			end
		end
		local near = {}
		for _, c in corners do
			local d = math.sqrt((c[1] - nd.px) ^ 2 + (c[2] - nd.pz) ^ 2)
			if d > 0.01 and d < TownSteps.LAMP_REACH then
				table.insert(near, { d, c[1], c[2] })
			end
		end
		table.sort(near, function(p, q)
			return if p[1] ~= q[1] then p[1] < q[1] elseif p[2] ~= q[2] then p[2] < q[2] else p[3] < q[3]
		end)
		for _, c in if lit then {} else near do
			local ux, uz = (nd.px - c[2]) / c[1], (nd.pz - c[3]) / c[1]
			local x, z = c[2] + ux * 1.5, c[3] + uz * 1.5
			local taken = false
			for _, other in out do
				taken = taken or (other.x - x) ^ 2 + (other.z - z) ^ 2 < TownSteps.LAMP_APART ^ 2
			end
			if not taken then
				table.insert(out, { x = x, z = z, toX = ux, toZ = uz, why = why, nodeX = nd.px, nodeZ = nd.pz })
				break
			end
		end
	end
	local function crowded(): boolean
		if #out < 6 then
			return false
		end
		local counts = {}
		for i, p1 in out do
			local n = 0
			for j, p2 in out do
				if i ~= j and (p1.x - p2.x) ^ 2 + (p1.z - p2.z) ^ 2 <= 80 * 80 then
					n += 1
				end
			end
			table.insert(counts, n)
		end
		table.sort(counts)
		local mid = if #counts % 2 == 1
			then counts[(#counts + 1) / 2]
			else (counts[#counts / 2] + counts[#counts / 2 + 1]) / 2
		return mid >= 3
	end
	while crowded() do
		local drop = nil
		for i = #out, 1, -1 do
			if out[i].why ~= "gate" then
				drop = i
				break
			end
		end
		if not drop then
			break
		end
		table.remove(out, drop)
	end
	return out
end

-- optional StreetDresser vignette steps along a town's streets (only invoked when spec.dressing is truthy)
local function appendStreetDressing(plan: any, spec: any, y: number, out: { any })
	local cfg = if type(spec.dressing) == "table" then spec.dressing else {}
	local segments: { StreetDresser.StreetSegment } = {}
	local doors: { StreetDresser.StreetDoor } = {}
	for _, lot in plan.lots do
		local dx, dz = TownSteps.doorPoint(lot)
		if plan.bent then
			dx, dz = plan.bent.place(lot.block, dx, dz)
		end
		table.insert(doors, { pos = { dx, dz }, width = 5 })
	end
	for _, st in plan.streets do
		if st.name:sub(1, 11) == "Wall street" then
			continue
		end
		if plan.bent then
			local line = TownMetrics.streetLine(plan, st, 24)
			for i = 1, #line - 1 do
				table.insert(segments, {
					name = `{st.name}_{i}`,
					from = { line[i][1], line[i][2] },
					to = { line[i + 1][1], line[i + 1][2] },
					width = st.width,
					y = y,
					doors = doors,
				})
			end
		else
			local p0 = if st.axis == "z" then { st.at, st.from } else { st.from, st.at }
			local p1 = if st.axis == "z" then { st.at, st.to } else { st.to, st.at }
			table.insert(segments, {
				name = st.name,
				from = p0,
				to = p1,
				width = st.width,
				y = y,
				doors = doors,
			})
		end
	end
	if #segments == 0 then
		return
	end
	local dressed = StreetDresser.dress(segments, {
		style = cfg.style or spec.style,
		seed = cfg.seed or plan.seed or spec.seed,
		footpathWidth = cfg.footpathWidth,
	})
	for _, sp in dressed.parts do
		local yaw = math.deg(math.atan2(sp.rot[1][3], sp.rot[1][1]))
		table.insert(out, {
			part = {
				name = sp.name,
				size = sp.size,
				pos = sp.pos,
				rot = { 0, yaw, 0 },
				material = sp.material,
				color = sp.color,
				collide = sp.collide,
				query = sp.canQuery,
				touch = sp.canTouch,
				castShadow = sp.castShadow,
				attributes = {
					KitRole = sp.role,
					KitCluster = sp.cluster,
					KitStyle = sp.style,
					KitPropMesh = sp.propMesh,
					KitComposite = sp.composite,
				},
			},
		})
	end
end

-- the plan as steps the compiler knows
function TownSteps.steps(plan: any, spec: any): { any }
	local out: { any } = {}
	if #plan.lots == 0 then
		return out
	end
	local mats = spec.mats or {}
	local y = plan.y
	local kerb, sill = spec.kerb or TownSteps.KERB_DEFAULT, spec.sill or TownSteps.SILL_DEFAULT
	local A: Rect, S: Rect = plan.area, plan.square
	local rnd = lcg((plan.seed or 1) + 7919)
	local bent = plan.bent
	local G = { x0 = A.x0, x1 = A.x1, z0 = A.z0, z1 = A.z1 }
	if bent then
		local function reach(x: number, z: number)
			G.x0, G.x1 = math.min(G.x0, x), math.max(G.x1, x)
			G.z0, G.z1 = math.min(G.z0, z), math.max(G.z1, z)
		end
		for _, b in bent.blocks do
			for _, c in b.quad do
				reach(c[1], c[2])
			end
		end
		for _, c in { { A.x0, A.z0 }, { A.x1, A.z0 }, { A.x1, A.z1 }, { A.x0, A.z1 } } do
			reach(bent.warp(c[1], c[2]))
		end
		local edge = 0
		for _, st in plan.streets do
			if st.name:sub(1, 11) == "Wall street" then
				edge = math.max(edge, st.width)
			end
		end
		G = { x0 = G.x0 - edge, x1 = G.x1 + edge, z0 = G.z0 - edge, z1 = G.z1 + edge }
	end
	local slope = plan.slope
	local lotOf: { [any]: any } = {}
	if not slope then
		table.insert(out, {
			floor = {
				name = "Streets",
				center = { (G.x0 + G.x1) / 2, y, (G.z0 + G.z1) / 2 },
				size = { G.x1 - G.x0, G.z1 - G.z0 },
				mat = mats.street,
			},
		})
	end
	if not slope and mats.square and mats.square ~= mats.street then
		local grow = if bent then 1.1 else 1
		table.insert(out, {
			floor = {
				name = "Square",
				center = { (S.x0 + S.x1) / 2, y + 0.1, (S.z0 + S.z1) / 2 },
				size = { (S.x1 - S.x0) * grow, (S.z1 - S.z0) * grow },
				thickness = 0.5,
				mat = mats.square,
			},
		})
	end
	for bi, B in if slope then {} else plan.blocks do
		local at = if bent then bent.blocks[bi] else nil
		table.insert(out, {
			floor = {
				name = `Block {bi}`,
				center = { if at then at.x else (B.x0 + B.x1) / 2, y + kerb, if at then at.z else (B.z0 + B.z1) / 2 },
				size = { B.x1 - B.x0, B.z1 - B.z0 },
				thickness = kerb + 0.7,
				mat = mats.block or mats.street,
				turn = if at then at.turn else nil,
			},
		})
	end
	local house = if type(spec.house) == "table" then spec.house else {}
	local gap = plan.gap
	local nextOrder = 1
	for _, lot in plan.lots do
		while lot.order and nextOrder < lot.order do
			if mats.wallAlt then
				rnd()
			end
			nextOrder += 1
		end
		nextOrder = (lot.order or nextOrder) + 1
		local r: Rect = lot.rect
		local w, d = r.x1 - r.x0, r.z1 - r.z0
		local b = table.clone(house)
		b.name = lot.name
		b.center = { (r.x0 + r.x1) / 2, y + kerb + sill, (r.z0 + r.z1) / 2 }
		if bent then
			local hx, hz = bent.place(lot.block, b.center[1], b.center[3])
			b.center = { hx, b.center[2], hz }
			b.turn = bent.blocks[lot.block].turn
		end
		local t = plan.wall
		b.size = { w - gap - t, d - gap - t }
		b.floors = lot.floors
		b.floorHeight = lot.floorHeight
		b.mat = if lot.landmark and mats.landmark
			then mats.landmark
			elseif mats.wallAlt and rnd() < 0.35 then mats.wallAlt
			else (house.mat or mats.wall)
		b.roof = house.roof or "gable"
		b.roofMat = house.roofMat or mats.roof
		b.roofCollide = if house.roofCollide ~= nil then house.roofCollide else false
		b.trim = house.trim or mats.trim
		b.glass = house.glass or mats.glass
		local door = if type(house.door) == "table" then table.clone(house.door) else {}
		door.width = door.width or 5
		door.height = door.height or 8.5
		door.side = lot.front
		b.door = door
		local win = if type(house.windows) == "table" then table.clone(house.windows) else {}
		win.every = win.every or 10
		win.width = win.width or 4
		win.height = win.height or 7
		win.sill = win.sill or 3.5
		if type(win.sides) == "table" then
			local turned = {}
			for _, own in win.sides do
				table.insert(turned, TURN[lot.front][own] or own)
			end
			win.sides = turned
		else
			win.sides = if lot.corner then { lot.front, lot.corner } else { lot.front }
			if lot.through then
				table.insert(win.sides, lot.through)
			end
		end
		b.windows = win
		b.landmark = lot.landmark == true
		if b.stairs == true then
			local fh = lot.floorHeight
			if math.ceil(fh) * 1.6 > b.size[2] - 2 * (b.thickness or 1) - 2 then
				b.stairs = nil
			end
			local flights = (b.floors or 2) - (if b.roof == "gable" then 1 else 0)
			if flights >= 2 and b.size[1] - 2 * (b.thickness or 1) < 2 * 4 + 3 then
				b.stairs = nil
			end
		end
		if type(spec.skins) == "string" and spec.skins ~= "" and spec.facade == true then
			b.facade = spec.skins
			b.seed = (lot.order or #out + 1) * 100003
				+ (spec.seed or 1) * 7919
				+ math.floor(math.abs(b.center[1]) * 3 + math.abs(b.center[3]) * 5)
		elseif type(spec.skins) == "string" then
			b.skin = `{spec.skins}_{lot.type}`
		end
		lotOf[b] = lot
		table.insert(out, { building = b })
	end
	for _, yd in plan.yards do
		local r: Rect = yd.rect
		local n = if table.find(yd.open, "N") then 1 else 0
		local s2 = if table.find(yd.open, "S") then 1 else 0
		for _, side in yd.open do
			local from, to
			if side == "W" then
				from, to = { r.x0 + 0.5, r.z0 + n }, { r.x0 + 0.5, r.z1 - s2 }
			elseif side == "E" then
				from, to = { r.x1 - 0.5, r.z0 + n }, { r.x1 - 0.5, r.z1 - s2 }
			elseif side == "N" then
				from, to = { r.x0, r.z0 + 0.5 }, { r.x1, r.z0 + 0.5 }
			else
				from, to = { r.x0, r.z1 - 0.5 }, { r.x1, r.z1 - 0.5 }
			end
			local len = math.abs(to[1] - from[1]) + math.abs(to[2] - from[2])
			if bent then
				from = { bent.place(yd.block, from[1], from[2]) }
				to = { bent.place(yd.block, to[1], to[2]) }
			end
			if len >= 2 then
				table.insert(out, {
					wall = {
						name = `Yard wall {yd.block}{side}`,
						from = from,
						to = to,
						y = y + kerb,
						height = 10,
						thickness = 1,
						mat = mats.yard or mats.wall,
						gaps = if len >= 9 then { { at = len / 2, width = 5, height = 8.5 } } else nil,
					},
				})
			end
		end
	end
	for _, yd in plan.yards do
		local way = yd.way
		if way then
			local r: Rect = way.rect
			local from, to
			if way.front == "W" then
				from, to = { r.x0 + 0.5, r.z0 }, { r.x0 + 0.5, r.z1 }
			elseif way.front == "E" then
				from, to = { r.x1 - 0.5, r.z0 }, { r.x1 - 0.5, r.z1 }
			elseif way.front == "N" then
				from, to = { r.x0, r.z0 + 0.5 }, { r.x1, r.z0 + 0.5 }
			else
				from, to = { r.x0, r.z1 - 0.5 }, { r.x1, r.z1 - 0.5 }
			end
			local len = math.abs(to[1] - from[1]) + math.abs(to[2] - from[2])
			if bent then
				from = { bent.place(yd.block, from[1], from[2]) }
				to = { bent.place(yd.block, to[1], to[2]) }
			end
			table.insert(out, {
				wall = {
					name = `Yard way {yd.block}{way.front}`,
					from = from,
					to = to,
					y = y + kerb,
					height = 10,
					thickness = 1,
					mat = mats.yard or mats.wall,
					gaps = { { at = len / 2, width = 5, height = 8.5 } },
				},
			})
		end
	end
	if plan.yardDress then
		local wood = mats.wood or mats.stall
		for k, th in TownSteps.yardThingsBuilt(plan) do
			local about = { th.x, th.z }
			local function piece(
				name: string,
				along: number,
				high: number,
				across: number,
				dAlong: number,
				dy: number,
				dAcross: number,
				mat: any,
				more: any?
			)
				local part: any = {
					name = name,
					size = if th.alongX then { along, high, across } else { across, high, along },
					pos = if th.alongX
						then { th.x + dAlong, y + kerb + dy, th.z + dAcross }
						else { th.x + dAcross, y + kerb + dy, th.z + dAlong },
					mat = mat,
					turn = th.turn,
					about = about,
				}
				for key, v in more or {} do
					part[key] = v
				end
				table.insert(out, { part = part })
			end
			if th.kind == "pile" then
				piece(`Yard {k} woodpile`, TownSteps.PILE_SIZE[1], 2.6, TownSteps.PILE_SIZE[2], 0, 1.3, 0, wood)
				piece(
					`Yard {k} woodpile cover`,
					TownSteps.PILE_SIZE[1] + 0.4,
					0.2,
					TownSteps.PILE_SIZE[2] + 0.3,
					0,
					2.7,
					0,
					wood
				)
			else
				piece(`Yard {k} wash line`, 0.15, 0.15, th.span, 0, 10, 0, wood, { collide = false })
				for i, f in th.hang do
					piece(
						`Yard {k} washing {i}`,
						0.1,
						1.9,
						2.2,
						0,
						9,
						(f - 0.5) * th.span,
						mats.cloth,
						{ collide = false }
					)
				end
			end
		end
	end
	if plan.market then
		local w, d = TownSteps.STALL_SIZE[1], TownSteps.STALL_SIZE[2]
		for k, stall in TownSteps.stallSpots(plan) do
			local about = { stall.x, stall.z }
			local function piece(
				name: string,
				size: { number },
				dx: number,
				dy: number,
				dz: number,
				mat: any,
				more: any?
			)
				local part: any = {
					name = name,
					size = size,
					pos = { stall.x + dx, y + dy, stall.z + dz },
					mat = mat,
					turn = stall.turn,
					about = about,
				}
				for key, v in more or {} do
					part[key] = v
				end
				table.insert(out, { part = part })
			end
			piece(`Stall {k} counter`, { w - 1.4, 3, 2.2 }, 0, 1.5, d / 2 - 1.8, mats.stall)
			for _, c in { { -1, -1 }, { 1, -1 }, { 1, 1 }, { -1, 1 } } do
				piece(`Stall {k} post`, { 0.5, 8, 0.5 }, c[1] * (w / 2 - 0.3), 4, c[2] * (d / 2 - 0.3), mats.stall)
			end
			piece(`Stall {k} awning`, { w + 1, 0.3, d + 1 }, 0, 8.15, 0, mats.cloth, { collide = false })
		end
	end
	if plan.lamps then
		for k, lamp in TownSteps.lampSpots(plan) do
			table.insert(out, {
				row = {
					name = `Lamp {k} ({lamp.why})`,
					points = { { lamp.x, lamp.z }, { lamp.x - lamp.toZ, lamp.z + lamp.toX } },
					every = 100000,
					item = "lamp",
					y = y,
					mat = mats.lamp,
					light = mats.lampLight,
					curve = false,
				},
			})
		end
	end
	if spec.dressing == true or type(spec.dressing) == "table" then
		appendStreetDressing(plan, spec, y, out)
	end
	for k, spot in TownSteps.spawnSpots(plan, plan.spawns or 0) do
		table.insert(out, { spawn = { name = `Spawn {k}`, pos = { spot[1], y, spot[2] }, mat = mats.spawn } })
	end
	if spec.claims ~= false then
		for _, s in plan.streets do
			if s.name:sub(1, 11) ~= "Wall street" then
				local mid = (s.from + s.to) / 2
				local a, b = s.from + 4, s.to - 4
				if bent and b - a >= 8 then
					local n = math.max(1, math.ceil((b - a) / 24))
					local prev: { number }? = nil
					for i = 0, n do
						local t = a + (b - a) * i / n
						local px, pz = bent.warp(if s.axis == "z" then s.at else t, if s.axis == "z" then t else s.at)
						if prev then
							table.insert(out, {
								fit = {
									kind = if s.rank == "main" then "street" else "alley",
									name = if n > 1 then `{s.name} ({i} of {n})` else s.name,
									pos = { (prev[1] + px) / 2, y, (prev[2] + pz) / 2 },
									from = prev,
									to = { px, pz },
								},
							})
						end
						prev = { px, pz }
					end
				elseif b - a >= 8 then
					table.insert(out, {
						fit = {
							kind = if s.rank == "main" then "street" else "alley",
							name = s.name,
							pos = if s.axis == "z" then { s.at, y, mid } else { mid, y, s.at },
							from = if s.axis == "z" then { s.at, a } else { a, s.at },
							to = if s.axis == "z" then { s.at, b } else { b, s.at },
						},
					})
				end
			end
		end
	end
	if slope then
		local g = slope.rise / 100
		local function H(x: number, z: number): number
			return TownSteps.groundAt(plan, x, z)
		end
		local onHill: { any } = {}
		for _, st in out do
			local kind, v = next(st)
			if kind == "building" then
				local lot = lotOf[v]
				local dx, dz = TownSteps.doorPoint(lot)
				local base = H(dx, dz)
				local r: Rect = lot.rect
				local low = math.min(H(r.x0, r.z0), H(r.x1, r.z0), H(r.x0, r.z1), H(r.x1, r.z1))
				v.center = { v.center[1], v.center[2] + base, v.center[3] }
				if base - low > 0.05 then
					local top, bottom = v.center[2] - 1, y + low - 0.6
					if top - bottom > 0.05 then
						table.insert(onHill, {
							part = {
								name = `{v.name} plinth`,
								size = { v.size[1] + plan.wall, top - bottom, v.size[2] + plan.wall },
								pos = { v.center[1], (top + bottom) / 2, v.center[3] },
								mat = mats.yard or v.mat,
							},
						})
					end
				end
			elseif kind == "wall" then
				local a, b = H(v.from[1], v.from[2]), H(v.to[1], v.to[2])
				local lo = math.min(a, b)
				local len = math.sqrt((v.to[1] - v.from[1]) ^ 2 + (v.to[2] - v.from[2]) ^ 2)
				v.y += lo
				v.height += math.abs(a - b)
				for _, gate in v.gaps or {} do
					gate.height += a + (b - a) * (if len > 0 then gate.at / len else 0) - lo
				end
			elseif kind == "part" then
				if v.about then
					local dh = H(v.about[1], v.about[2]) - g * 5
					v.pos = { v.pos[1], v.pos[2] + dh, v.pos[3] }
				else
					v.pos = { v.pos[1], v.pos[2] + H(v.pos[1], v.pos[3]), v.pos[3] }
				end
			elseif kind == "row" then
				v.y += H(v.points[1][1], v.points[1][2])
			elseif kind == "spawn" then
				v.pos = { v.pos[1], v.pos[2] + H(v.pos[1], v.pos[3]) - g * 3 - 0.05, v.pos[3] }
			elseif kind == "fit" then
				if v.from and v.to then
					v.ground = { v.pos[2] + H(v.from[1], v.from[2]), v.pos[2] + H(v.to[1], v.to[2]) }
					local dx, dz = v.to[1] - v.from[1], v.to[2] - v.from[2]
					local len = math.sqrt(dx * dx + dz * dz)
					if len > 0 then
						local mx, mz = (v.from[1] + v.to[1]) / 2, (v.from[2] + v.to[2]) / 2
						v.cross = H(mx - dz / len, mz + dx / len) - H(mx, mz)
					end
				end
				v.pos = { v.pos[1], v.pos[2] + H(v.pos[1], v.pos[3]), v.pos[3] }
			end
			table.insert(onHill, st)
		end
		local angle = math.atan(g)
		local deg = math.deg(angle)
		local alongZ = slope.toward == "N" or slope.toward == "S"
		local rot = if slope.toward == "N"
			then { deg, 0, 0 }
			elseif slope.toward == "S" then { -deg, 0, 0 }
			elseif slope.toward == "E" then { 0, 0, deg }
			else { 0, 0, -deg }
		local ground: { any } = {}
		for _, plate in TownSteps.groundPlates(plan) do
			local r: Rect = plate.rect
			local th = if plate.class == "block" then kerb + 0.7 else 1
			local top = if plate.class == "block" then kerb else 0
			local cx, cz = (r.x0 + r.x1) / 2, (r.z0 + r.z1) / 2
			local w, d = r.x1 - r.x0, r.z1 - r.z0
			table.insert(ground, {
				part = {
					name = "Floor",
					size = if alongZ then { w, th, d / math.cos(angle) } else { w / math.cos(angle), th, d },
					pos = { cx, y + top + H(cx, cz) - th / 2 / math.cos(angle), cz },
					rot = rot,
					mat = if plate.class == "block"
						then (mats.block or mats.street)
						elseif plate.class == "square" then (mats.square or mats.street)
						else mats.street,
				},
			})
		end
		for _, st in onHill do
			table.insert(ground, st)
		end
		return ground
	end
	return out
end

-- what the build keeps of a town for the plan page (kit/world/townplan.py) and the look's labels
function TownSteps.record(name: string, plan: any): any
	local storeyHeights, seenHeight = 0, {}
	for _, lot in plan.lots do
		if lot.floorHeight and not seenHeight[lot.floorHeight] then
			seenHeight[lot.floorHeight] = true
			storeyHeights += 1
		end
	end
	local m = TownMetrics.measure(plan)
	local nodes = {}
	for _, nd in m.graph.nodes do
		table.insert(nodes, { x = nd.px, z = nd.pz, kind = nd.kind, name = nd.name, degree = nd.degree })
	end
	local lots = {}
	local types: { [string]: number } = {}
	local footprints: { [string]: { number } } = {}
	for _, lot in plan.lots do
		table.insert(lots, {
			name = lot.name,
			rect = lot.rect,
			front = lot.front,
			rank = lot.rank,
			floors = lot.floors,
			height = lot.floors * lot.floorHeight,
			landmark = lot.landmark,
			through = lot.through,
			type = lot.type,
			quad = if plan.bent then TownBend.lotQuad(plan, lot) else nil,
			turn = if plan.bent then plan.bent.blocks[lot.block].turn else nil,
		})
		types[lot.type] = (types[lot.type] or 0) + 1
		local r = lot.rect
		local alongX = lot.front == "N" or lot.front == "S"
		local fw, dp = if alongX then r.x1 - r.x0 else r.z1 - r.z0, if alongX then r.z1 - r.z0 else r.x1 - r.x0
		footprints[lot.type] = { fw - plan.gap - plan.wall, dp - plan.gap - plan.wall, lot.floors, lot.floorHeight }
	end
	local typeList = {}
	for t, count in types do
		local f = footprints[t]
		table.insert(
			typeList,
			{ type = t, count = count, footprint = { f[1], f[2] }, floors = f[3], floorHeight = f[4] }
		)
	end
	table.sort(typeList, function(a, b)
		return if a.count ~= b.count then a.count > b.count else a.type < b.type
	end)
	m.graph = nil
	local area, streets, blocks = plan.area, plan.streets, plan.blocks
	local view = plan.view
	if plan.bent then
		local box = { x0 = math.huge, x1 = -math.huge, z0 = math.huge, z1 = -math.huge }
		local function reach(x: number, z: number)
			box.x0, box.x1 = math.min(box.x0, x), math.max(box.x1, x)
			box.z0, box.z1 = math.min(box.z0, z), math.max(box.z1, z)
		end
		streets = {}
		for _, st in plan.streets do
			local copy = table.clone(st)
			copy.line = TownMetrics.streetLine(plan, st, 8)
			for _, pt in copy.line do
				reach(pt[1], pt[2])
			end
			table.insert(streets, copy)
		end
		blocks = {}
		for bi, B in plan.blocks do
			local copy = table.clone(B)
			copy.quad = plan.bent.blocks[bi].quad
			for _, c in copy.quad do
				reach(c[1], c[2])
			end
			table.insert(blocks, copy)
		end
		area = { x0 = box.x0 - 6, x1 = box.x1 + 6, z0 = box.z0 - 6, z1 = box.z1 + 6 }
		local line = TownSteps.viewLine(plan)
		if type(view) == "table" and line then
			view = { from = view.from, at = line[2] }
		end
	end
	return {
		name = name,
		seed = plan.seed,
		bend = plan.bend or 0,
		area = area,
		square = plan.square,
		streets = streets,
		blocks = blocks,
		lots = lots,
		types = typeList,
		modules = if plan.facade then #Facade.STOREY * storeyHeights + #Facade.TOWN else nil,
		gates = plan.gates,
		mainGate = plan.mainGate,
		view = view,
		slope = if plan.slope
			then {
				rise = plan.slope.rise,
				toward = plan.slope.toward,
				drop = plan.slope.rise / 100 * (if plan.slope.toward == "N" or plan.slope.toward == "S"
					then plan.area.z1 - plan.area.z0
					else plan.area.x1 - plan.area.x0),
			}
			else nil,
		lamps = if plan.lamps then TownSteps.lampSpots(plan) else nil,
		stalls = if plan.market then TownSteps.stallSpots(plan) else nil,
		yardThings = if plan.yardDress then TownSteps.yardThingsBuilt(plan) else nil,
		yardWays = if plan.yardDress then TownSteps.yardWays(plan) else nil,
		nodes = nodes,
		measures = m,
		summary = TownMetrics.summary(plan, m),
	}
end

-- a small steady number from a type's name
local function hash(text: string): number
	local h = 7
	for i = 1, #text do
		h = (h * 31 + string.byte(text, i)) % 2147483647
	end
	return h
end

-- The KIT a skinned town needs: one mesh recipe per house type, or facade modules when spec.facade == true.
function TownSteps.kit(plan: any, spec: any): ({ any }, string?)
	if type(spec.skins) ~= "string" or spec.skins == "" then
		return {}, 'the town has no "skins": "<prefix>" (the name its house meshes start with)'
	end
	local look = if type(spec.kit) == "table" then spec.kit else {}
	local stones = if type(look.stones) == "table" and #look.stones > 0 then look.stones else nil
	if spec.facade == true then
		local heights, seen = {}, {}
		local door, win, thick = nil, nil, nil
		for _, step in TownSteps.steps(plan, spec) do
			local b = step.building
			if b and b.facade then
				if not seen[b.floorHeight] then
					seen[b.floorHeight] = true
					table.insert(heights, b.floorHeight)
				end
				door = door or { width = b.door.width, height = b.door.height }
				win = win
					or { width = b.windows.width, height = b.windows.sill + b.windows.height, sill = b.windows.sill }
				thick = thick or (b.thickness or 1)
			end
		end
		if #heights == 0 then
			return {}, "the town has no house to make modules for"
		end
		local list = Facade.kit({
			prefix = spec.skins,
			floorHeights = heights,
			thickness = look.thickness or (thick + 0.2),
			door = door,
			window = win,
		})
		for _, r in list do
			if stones then
				r.stone = stones[1]
			end
			if type(look.slate) == "table" then
				r.slate = look.slate
			end
		end
		return list, nil
	end
	local byName: { [string]: any } = {}
	local names: { string } = {}
	for _, step in TownSteps.steps(plan, spec) do
		local b = step.building
		if b and type(b.skin) == "string" and not byName[b.skin] then
			local front = b.door.side
			local alongX = front == "N" or front == "S"
			local width, depth = if alongX then b.size[1] else b.size[2], if alongX then b.size[2] else b.size[1]
			local sides = {}
			for _, side in { "S", "E", "N", "W" } do
				for _, have in b.windows.sides do
					if SKIN_SIDE[front][have] == side then
						table.insert(sides, side)
					end
				end
			end
			local h = hash(b.skin)
			local landmark = b.landmark == true
			local recipe: any = {
				name = b.skin,
				kind = "gothic_house",
				width = width,
				depth = depth,
				floors = b.floors,
				floorHeight = b.floorHeight,
				thickness = look.thickness or (plan.wall + 0.2),
				windows = {
					every = b.windows.every,
					width = b.windows.width,
					height = b.windows.height,
					sill = b.windows.sill,
					sides = sides,
				},
				door = { side = "S", width = b.door.width, height = b.door.height },
				gable = {
					height = math.clamp(math.floor(width * (if landmark then 0.9 else 0.7) + 0.5), 8, 30),
					steps = math.clamp(math.floor(width / 6 + 0.5), 3, 8),
				},
				chimney = not landmark and (h % 100) / 100 < (look.chimneys or 0.5),
				seed = h % 9973 + 1,
			}
			if stones then
				recipe.stone = stones[h % #stones + 1]
			end
			if type(look.slate) == "table" then
				recipe.slate = look.slate
			end
			byName[b.skin] = recipe
			table.insert(names, b.skin)
		end
	end
	table.sort(names)
	local out = {}
	for _, n in names do
		table.insert(out, byName[n])
	end
	return out, nil
end

return TownSteps
