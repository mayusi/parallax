-- steps_arch.luau — architectural step handlers extracted from kit/lib/world.luau:
-- building, room, wall, floor, stairs, arch, ruin, tower, bridge, ziggurat, city.
local Curve = require("../../lib/worldcurve")
local DetailKit = require("./detail_kit")
local Facade = require("../../lib/worldfacade")
local Interior = require("../../lib/interior")
local Rooms = require("../../lib/worldrooms")
local StylePack = require("./style_pack")
local WorldMath = require("./math")
local WorldSkin = require("./skin")

local lcg = WorldMath.lcg

local M = {}

local function buildWall(ctx: any, path: string, spec: any)
	local add, err, meshReg, placeMesh, dressBegin = ctx.add, ctx.err, ctx.meshReg, ctx.placeMesh, ctx.dressBegin
	-- "mesh": a castle wall module (kit world meshes kind "wall") tiled along it: the parts stay as invisible
	-- collision (walking, reachability and kit world check are unchanged), the modules are what is seen
	local hide = if spec.mesh or spec.hidden then 1 else nil
	local ownDress = spec.mesh ~= nil and ctx.getDressKey() == nil -- (a wall of modules that is no building's)
	if ownDress then
		dressBegin(path)
	end
	local fx, fz, tx, tz = spec.from[1], spec.from[2], spec.to[1], spec.to[2]
	local dx, dz = tx - fx, tz - fz
	local len = math.sqrt(dx * dx + dz * dz)
	local y0, h, t = spec.y or 0, spec.height, spec.thickness
	if len <= 0 or not h or not t then
		err(path, "wall needs from != to, height and thickness")
		return
	end
	local yaw = math.deg(math.atan2(-dz, dx)) -- CFrame.Angles yaw so local +X runs from -> to
	local r = WorldMath.rotation({ 0, yaw, 0 })
	local gaps = table.clone(spec.gaps or {})
	table.sort(gaps, function(a, b)
		return a.at < b.at
	end)
	local cursor = 0
	local function segment(a: number, b: number, bottom: number, top: number, name: string)
		if b - a <= 0.01 or top - bottom <= 0.01 then
			return
		end
		local mid = (a + b) / 2
		add(path, { name = name, mat = spec.mat, transparency = hide }, { b - a, top - bottom, t }, {
			fx + dx / len * mid,
			y0 + (bottom + top) / 2,
			fz + dz / len * mid,
		}, r)
	end
	for gi, g in gaps do
		local gs, ge = g.at - g.width / 2, g.at + g.width / 2
		if gs < cursor or ge > len then
			err(`{path}.gaps[{gi}]`, "gap must lie inside the wall and not overlap the previous gap")
			continue
		end
		segment(cursor, gs, 0, h, "Wall")
		segment(gs, ge, 0, g.sill or 0, "Sill")
		segment(gs, ge, g.height or (h * 0.7), h, "Lintel")
		cursor = ge
	end
	segment(cursor, len, 0, h, "Wall")
	local function inGap(at: number, pad: number): boolean
		for _, g in gaps do
			if math.abs(at - g.at) < g.width / 2 + pad then
				return true
			end
		end
		return false
	end
	-- "crenels": true | { width } — merlons along the top (a battlement)
	if spec.crenels then
		local cw = if type(spec.crenels) == "table" then spec.crenels.width or 1.6 else 1.6
		local at = cw / 2
		while at <= len - cw / 2 do
			-- (no merlon over a gateway that opens to the top of the wall)
			local overGap = false
			for _, g in gaps do
				if math.abs(at - g.at) < g.width / 2 and (g.height or (h * 0.7)) >= h then
					overGap = true
				end
			end
			if overGap then
				at += cw * 2
				continue
			end
			add(path, { name = "Merlon", mat = spec.mat, sink = false, transparency = hide }, { cw, 2.4, t }, {
				fx + dx / len * at,
				y0 + h + 1.2,
				fz + dz / len * at,
			}, r)
			at += cw * 2
		end
	end
	-- "buttresses": { every, depth, width, side: 1 | -1 } — piers against one face with a sloped cap
	local b = spec.buttresses
	if type(b) == "table" and not spec.mesh then
		local every, bd, bw, side = b.every or 12, b.depth or 3, b.width or 2.5, b.side or 1
		local nx, nz = r[1][3] * side, r[3][3] * side -- the wall's local Z, toward the chosen face
		local capYaw = yaw + (if side > 0 then 180 else 0) -- the cap's back (vertical) face against the wall
		local at = every / 2
		while at < len do
			if not inGap(at, bw) then
				local px = fx + dx / len * at + nx * (t / 2 + bd / 2)
				local pz = fz + dz / len * at + nz * (t / 2 + bd / 2)
				local bh = h * 0.72
				add(path, { name = "Buttress", mat = spec.mat }, { bw, bh, bd }, { px, y0 + bh / 2, pz }, r)
				add(
					path,
					{ name = "ButtressCap", mat = spec.mat, shape = "Wedge", sink = false },
					{ bw, h * 0.18, bd },
					{ px, y0 + bh + h * 0.09, pz },
					WorldMath.rotation({ 0, capYaw, 0 })
				)
			end
			at += every
		end
	end
	if spec.mesh then
		if not meshReg[spec.mesh] then
			err(path .. ".mesh", `no world mesh "{spec.mesh}" — make it: lune run kit world meshes`)
			return
		end
		-- scale: the module's walkway (meshWalk, studs in the mesh) lands on the wall's walkable top; each run
		-- between gaps is then filled by a whole number of modules, stretched a few % to fit exactly
		local k0 = h / (spec.meshWalk or 14.85)
		local front = if spec.meshFront == -1 then -1 else 1 -- which face is the castle's outside: local +Z or -Z
		local nx, nz = r[1][3] * front, r[3][3] * front -- (the wall's local Z, toward the outside)
		local function run(ra: number, rb: number, name: string)
			local reg = meshReg[name]
			if not reg or rb - ra < 1 then
				return
			end
			local n = math.max(1, math.floor((rb - ra) / (reg.size[1] * k0) + 0.5))
			local k = (rb - ra) / (n * reg.size[1])
			for i = 0, n - 1 do
				-- the module's origin is its outer face at its start; it runs along +X (front 1) or back (front -1)
				local along = if front == 1 then ra + i * reg.size[1] * k else rb - i * reg.size[1] * k
				local ox = fx + dx / len * along + nx * t / 2
				local oz = fz + dz / len * along + nz * t / 2
				placeMesh(
					path,
					name,
					ox,
					y0,
					oz,
					reg.size[2] * k,
					if front == 1 then yaw else yaw + 180,
					false,
					spec.mat
				)
			end
		end
		local cur = 0
		for _, g in gaps do
			local gs, ge = g.at - g.width / 2, g.at + g.width / 2
			run(cur, gs, spec.mesh)
			if spec.gateMesh then -- a gate module (kind "wall", open "ground") spans the gap
				run(gs, ge, spec.gateMesh)
			end
			cur = ge
		end
		run(cur, len, spec.mesh)
	end
	if ownDress then
		ctx.dressEnd()
	end
end

local function placeFurniture(ctx: any, spec: any, path: string, pieces: { Interior.Piece }, y: number)
	local add, palette = ctx.add, ctx.palette
	local cfg = if type(spec.interior) == "table" then spec.interior else {}
	local mats = if type(cfg.mats) == "table" then cfg.mats else {}
	local function roleMat(role: string): string
		if type(mats[role]) == "string" then
			return mats[role]
		end
		if role == "wood" then
			return if palette.wood then "wood" else spec.slab or spec.mat
		elseif role == "cloth" then
			return if palette.cloth then "cloth" else spec.roofMat or spec.mat
		elseif role == "metal" then
			return if palette.metal then "metal" else spec.trim or spec.mat
		elseif role == "fire" then
			return if palette.fire then "fire" else spec.mat
		end
		return spec.mat
	end
	for _, p in pieces do
		add(path, { name = p.name, mat = roleMat(p.role), sink = false, collide = not p.flat }, p.size, p.pos)
		if p.flame then -- a candle flame on top, lit
			add(path, {
				name = "Candle",
				mat = roleMat("fire"),
				collide = false,
				sink = false,
				light = { color = { 255, 170, 90 }, range = 14, brightness = 1.2 },
			}, { 0.5, 0.8, 0.5 }, { p.pos[1], p.pos[2] + p.size[2] / 2 + 0.4, p.pos[3] })
		end
		if p.light then -- a hearth: a fire in its mouth, lit
			add(path, {
				name = "HearthFire",
				mat = roleMat("fire"),
				collide = false,
				sink = false,
				light = { color = { 255, 140, 60 }, range = 22, brightness = 2.5 },
			}, { math.max(1, p.size[1] * 0.4), 1.2, math.max(1, p.size[3] * 0.4) }, {
				p.pos[1],
				y + 0.6,
				p.pos[3],
			})
		end
	end
end

local function furnish(
	ctx: any,
	spec: any,
	path: string,
	f: number,
	y: number,
	fh: number,
	t: number,
	lane: any,
	flight: number,
	openings: { any },
	sides: any
)
	local err = ctx.err
	local c, s = spec.center, spec.size
	local cfg = if type(spec.interior) == "table" then spec.interior else {}
	local kinds = if type(cfg.floors) == "table" then cfg.floors else { "hall", "chamber", "store" }
	local kind = kinds[math.min(f + 1, #kinds)]
	if f > 0 and kind == "hall" then
		kind = "chamber"
	end
	if not table.find(Interior.KINDS, kind) then
		-- (an unknown kind furnished nothing, said nowhere: an empty room)
		err(`{path}.interior.floors`, `no room kind "{tostring(kind)}" ({table.concat(Interior.KINDS, " | ")})`)
		return
	end
	local room: Interior.Room = {
		x0 = c[1] - s[1] / 2 + t / 2,
		x1 = c[1] + s[1] / 2 - t / 2,
		z0 = c[3] - s[2] / 2 + t / 2,
		z1 = c[3] + s[2] / 2 - t / 2,
		y = y,
		height = fh,
		clear = {},
		windows = {},
		door = if f == 0 and type(spec.door) == "table" then spec.door.side else nil,
	}
	if spec.stairs == true then
		table.insert(room.clear :: { Interior.Rect }, {
			x0 = lane.x - lane.w / 2 - 0.5,
			x1 = (lane.east or (lane.x + lane.w / 2)) + 0.5,
			z0 = lane.z0 - Interior.WALKWAY,
			z1 = lane.z0 + flight + Interior.WALKWAY,
		})
	end
	for _, o in openings do
		local sd = sides[o.side]
		local ax, az = sd[2][1] - sd[1][1], sd[2][2] - sd[1][2]
		local along = (sd[3] / 2 + o.at) / sd[3]
		local px, pz = sd[1][1] + ax * along, sd[1][2] + az * along
		if (o.sill or 0) > 0 then
			local axis = if o.side == "N" or o.side == "S" then px else pz
			table.insert(
				room.windows :: { any },
				{ side = o.side, from = axis - o.width / 2, to = axis + o.width / 2, sill = o.sill }
			)
		else -- a door: its swing and the path in stay clear (width + 2 across, 7 studs in)
			local half = o.width / 2 + 1
			local depth = 7
			local r: Interior.Rect = if o.side == "N"
				then { x0 = px - half, x1 = px + half, z0 = room.z0, z1 = room.z0 + depth }
				elseif o.side == "S" then { x0 = px - half, x1 = px + half, z0 = room.z1 - depth, z1 = room.z1 }
				elseif o.side == "W" then { x0 = room.x0, x1 = room.x0 + depth, z0 = pz - half, z1 = pz + half }
				else { x0 = room.x1 - depth, x1 = room.x1, z0 = pz - half, z1 = pz + half }
			table.insert(room.clear :: { Interior.Rect }, r)
		end
	end
	local pieces = Interior.layout(room, kind, f)
	for _, problem in Interior.check(room, pieces) do
		err(`{path}.interior.floor{f + 1}`, problem)
	end
	placeFurniture(ctx, spec, path, pieces, y)
end

local function furnishRooms(
	ctx: any,
	spec: any,
	path: string,
	f: number,
	floors: number,
	y: number,
	fh: number,
	t: number,
	lane: any,
	flight: number,
	openings: { any },
	sides: any,
	floorPlan: any,
	ox: number,
	oz: number
)
	local err, roomsFurnished = ctx.err, ctx.roomsFurnished
	local cfg = if type(spec.interior) == "table" then spec.interior else {}
	local half = Rooms.DEFAULTS.thickness / 2
	local infos = {}
	for _, r in floorPlan.rooms do
		table.insert(infos, { area = (r.x1 - r.x0) * (r.z1 - r.z0), openToHall = r.openToHall })
	end
	local kinds = Interior.program(infos, f, floors, spec.stairs == true)
	local named = if type(cfg.rooms) == "table" then cfg.rooms[f + 1] else nil
	local c, s = spec.center, spec.size
	-- the outer walls' inner faces (where a room meets the outside)
	local inX0, inX1 = c[1] - s[1] / 2 + t / 2, c[1] + s[1] / 2 - t / 2
	local inZ0, inZ1 = c[3] - s[2] / 2 + t / 2, c[3] + s[2] / 2 - t / 2
	for k, r in floorPlan.rooms do
		local kind = kinds[k]
		if type(named) == "table" and named[k] ~= nil then
			kind = named[k]
		end
		if not table.find(Interior.KINDS, kind) then
			err(`{path}.interior.rooms`, `no room kind "{tostring(kind)}" ({table.concat(Interior.KINDS, " | ")})`)
			continue
		end
		local room: Interior.Room = {
			x0 = ox + r.x0,
			x1 = ox + r.x1,
			z0 = oz + r.z0,
			z1 = oz + r.z1,
			y = y,
			height = fh,
			clear = {},
			windows = {},
		}
		local clear = room.clear :: { Interior.Rect }
		local ways: { string } = {} -- (the sides its ways in are on, the first is its door)
		-- its partitions: the room stands inside them, each doorway in them a way in
		for _, wall in floorPlan.walls do
			if wall.axis == "z" then
				local onLo, onHi = math.abs(r.x0 - wall.at) < 1e-6, math.abs(r.x1 - wall.at) < 1e-6
				if (onLo or onHi) and wall.from < r.z1 - 1e-6 and wall.to > r.z0 + 1e-6 then
					if onLo then
						room.x0 = ox + r.x0 + half
					else
						room.x1 = ox + r.x1 - half
					end
					if wall.door > r.z0 and wall.door < r.z1 then
						local dz, hw = oz + wall.door, wall.doorWidth / 2 + 1
						if onLo then
							table.insert(clear, { x0 = room.x0, x1 = room.x0 + 7, z0 = dz - hw, z1 = dz + hw })
							table.insert(ways, "W")
						else
							table.insert(clear, { x0 = room.x1 - 7, x1 = room.x1, z0 = dz - hw, z1 = dz + hw })
							table.insert(ways, "E")
						end
					end
				end
			else
				local onLo, onHi = math.abs(r.z0 - wall.at) < 1e-6, math.abs(r.z1 - wall.at) < 1e-6
				if (onLo or onHi) and wall.from < r.x1 - 1e-6 and wall.to > r.x0 + 1e-6 then
					if onLo then
						room.z0 = oz + r.z0 + half
					else
						room.z1 = oz + r.z1 - half
					end
					if wall.door > r.x0 and wall.door < r.x1 then
						local dx, hw = ox + wall.door, wall.doorWidth / 2 + 1
						if onLo then
							table.insert(clear, { x0 = dx - hw, x1 = dx + hw, z0 = room.z0, z1 = room.z0 + 7 })
							table.insert(ways, "N")
						else
							table.insert(clear, { x0 = dx - hw, x1 = dx + hw, z0 = room.z1 - 7, z1 = room.z1 })
							table.insert(ways, "S")
						end
					end
				end
			end
		end
		-- (the clear zones were cut before the partition's half was known on the other axis: kept inside)
		for _, z in clear do
			z.x0, z.x1 = math.max(z.x0, room.x0), math.min(z.x1, room.x1)
			z.z0, z.z1 = math.max(z.z0, room.z0), math.min(z.z1, room.z1)
		end
		-- its side open to the stair hall: the whole side a way in, a walkway deep
		if r.openToHall and floorPlan.hall > 0 and math.abs(r.x0 - floorPlan.hall) < 1e-6 then
			table.insert(clear, {
				x0 = room.x0,
				x1 = room.x0 + Interior.WALKWAY,
				z0 = room.z0,
				z1 = room.z1,
			})
			table.insert(ways, "W")
		end
		-- the outer walls' openings on its sides: a door a way in, a window kept clear of tall pieces
		for _, o in openings do
			local sd = sides[o.side]
			local ax, az = sd[2][1] - sd[1][1], sd[2][2] - sd[1][2]
			local along = (sd[3] / 2 + o.at) / sd[3]
			local px, pz = sd[1][1] + ax * along, sd[1][2] + az * along
			local onSide = (o.side == "N" and math.abs(room.z0 - inZ0) < 0.01 and px > room.x0 and px < room.x1)
				or (o.side == "S" and math.abs(room.z1 - inZ1) < 0.01 and px > room.x0 and px < room.x1)
				or (o.side == "W" and math.abs(room.x0 - inX0) < 0.01 and pz > room.z0 and pz < room.z1)
				or (o.side == "E" and math.abs(room.x1 - inX1) < 0.01 and pz > room.z0 and pz < room.z1)
			if onSide then
				local axis = if o.side == "N" or o.side == "S" then px else pz
				if (o.sill or 0) > 0 then
					table.insert(
						room.windows :: { any },
						{ side = o.side, from = axis - o.width / 2, to = axis + o.width / 2, sill = o.sill }
					)
				else
					local hw = o.width / 2 + 1
					table.insert(
						clear,
						if o.side == "N"
							then { x0 = px - hw, x1 = px + hw, z0 = room.z0, z1 = room.z0 + 7 }
							elseif o.side == "S" then {
								x0 = px - hw,
								x1 = px + hw,
								z0 = room.z1 - 7,
								z1 = room.z1,
							}
							elseif o.side == "W" then {
								x0 = room.x0,
								x1 = room.x0 + 7,
								z0 = pz - hw,
								z1 = pz + hw,
							}
							else { x0 = room.x1 - 7, x1 = room.x1, z0 = pz - hw, z1 = pz + hw }
					)
					table.insert(ways, 1, o.side) -- (the street door is the room's door)
				end
			end
		end
		if spec.stairs == true then -- (the flight and its landings, where they reach into this room)
			local st = {
				x0 = lane.x - lane.w / 2 - 0.5,
				x1 = (lane.east or (lane.x + lane.w / 2)) + 0.5,
				z0 = lane.z0 - Interior.WALKWAY,
				z1 = lane.z0 + flight + Interior.WALKWAY,
			}
			if Interior.overlaps(st, { x0 = room.x0, x1 = room.x1, z0 = room.z0, z1 = room.z1 }) then
				table.insert(clear, st)
			end
		end
		room.door = ways[1]
		local pieces = Interior.layout(room, kind, f * 17 + k)
		-- (a room its kind cannot furnish - a 20 x 9 chamber whose doors' ways in leave no wall a bed fits - takes
		-- the next kind that fits it: a study, a store; a stair's room left clear is a passage, as meant)
		local function standing(ps: { Interior.Piece }): number
			local n = 0
			for _, p in ps do
				n += if p.flat then 0 else 1
			end
			return n
		end
		if standing(pieces) == 0 and kind ~= "stair_shaft" and kind ~= "landing" then
			for _, other in { "study", "store", "landing" } do
				local tryPieces = Interior.layout(room, other, f * 17 + k)
				if standing(tryPieces) > 0 then
					pieces, kind = tryPieces, other
					break
				end
			end
		end
		for _, problem in Interior.check(room, pieces) do
			err(`{path}.interior.floor{f + 1}.room{k}`, `({kind}) {problem}`)
		end
		placeFurniture(ctx, spec, path, pieces, y)
		table.insert(roomsFurnished, {
			building = spec.name or path,
			floor = f + 1,
			y = y,
			room = k,
			kind = kind,
			rect = { room.x0, room.z0, room.x1, room.z1 },
			pieces = #pieces,
			standing = standing(pieces),
			ways = #clear,
		})
	end
end

function M.wall(ctx: any, path: string, spec: any): boolean?
	local add, err, curved = ctx.add, ctx.err, ctx.curved
	if spec.points ~= nil then
		-- a wall ALONG points (a town wall, a churchyard's, a fence): one straight piece a pair of points, same
		-- height / thickness / mat; "gaps" are measured along the WHOLE line. How its pieces meet (a fresh
		-- reader, 2026-11-13, found slivers of wall standing in a gate and a notch at every hard corner):
		--   - a GENTLE joint (up to WALL_CORNER degrees: a curve's): each piece runs past the joint by what the
		--     joint's own angle opens at the wall's outer face, so no slit shows;
		--   - a HARD corner: the pieces end on the joint and a corner post stands on it (a hair proud of both,
		--     so no two faces share a plane), unless a gate is cut there;
		--   - a gate that crosses a joint is cut out of both pieces to their very ends: nothing is left in it.
		local pts = if type(spec.points) == "table" then Curve.distinct(spec.points) else {}
		if type(spec.points) ~= "table" or #spec.points < 2 then
			err(path, 'a wall along "points" needs at least 2 points [[x, z], ...]')
			return false
		end
		if #pts < 2 then
			err(path, 'a wall along "points" needs two points that are apart')
			return false
		end
		if curved and (spec.crenels or spec.buttresses or spec.mesh) then
			-- (each short piece would start its own row of merlons, piers or modules)
			err(
				path .. ".curve",
				'a curved wall takes no "crenels", "buttresses" or "mesh" modules yet: leave them off, or type the wall with "curve": false'
			)
			return false
		end
		local t = if type(spec.thickness) == "number" then spec.thickness else 0
		local h = if type(spec.height) == "number" then spec.height else 0
		local gapList = {}
		for _, g in spec.gaps or {} do
			if type(g) == "table" and type(g.at) == "number" and type(g.width) == "number" then
				table.insert(gapList, g)
			end
		end
		local function inGap(at: number): boolean
			for _, g in gapList do
				if at > g.at - g.width / 2 - 1e-6 and at < g.at + g.width / 2 + 1e-6 then
					return true
				end
			end
			return false
		end
		-- the turn at each inner joint (degrees), and what a gentle one needs of each piece
		local turns = {}
		for k = 2, #pts - 1 do
			turns[k] = Curve.turn(pts[k - 1], pts[k], pts[k + 1])
		end
		local function lapAt(k: number): number -- (joint k is point k; the line's two ends are no joints)
			local d = turns[k]
			if not d or d > ctx.config.WALL_CORNER then
				return 0
			end
			return t / 2 * math.tan(math.rad(d) / 2) + 0.01
		end
		local walked = 0
		for k = 1, #pts - 1 do
			local a, b = pts[k], pts[k + 1]
			local dx, dz = b[1] - a[1], b[2] - a[2]
			local len = math.sqrt(dx * dx + dz * dz)
			local l0, l1 = lapAt(k), lapAt(k + 1)
			local piece = table.clone(spec)
			piece.points = nil
			piece.curve = nil
			piece.from = { a[1] - dx / len * l0, a[2] - dz / len * l0 }
			piece.to = { b[1] + dx / len * l1, b[2] + dz / len * l1 }
			local gaps = {}
			for _, g in gapList do
				local g0, g1 = g.at - g.width / 2, g.at + g.width / 2
				if math.min(g1, walked + len) - math.max(g0, walked) > 0.01 then
					-- (in the piece's own run, which starts l0 before the joint; a gate that goes on past a
					-- joint takes the piece's lap there with it)
					local from = if g0 <= walked + 1e-6 and k > 1 then 0 else math.max(g0 - walked, 0) + l0
					local to = if g1 >= walked + len - 1e-6 and k < #pts - 1
						then len + l0 + l1
						else math.min(g1 - walked, len) + l0
					table.insert(gaps, { at = (from + to) / 2, width = to - from, height = g.height, sill = g.sill })
				end
			end
			piece.gaps = gaps
			buildWall(ctx, `{path}.piece{k}`, piece)
			walked += len
			-- a hard corner's post (not on the line's last point, not where a gate is cut)
			local d = turns[k + 1]
			if d and d > ctx.config.WALL_CORNER and t > 0 and h > 0 and not inGap(walked) then
				add(
					path,
					{ name = "WallCorner", mat = spec.mat, transparency = if spec.hidden then 1 else nil },
					{ t + 0.04, h + 0.02, t + 0.04 },
					{ b[1], (spec.y or 0) + (h + 0.02) / 2, b[2] },
					WorldMath.rotation({ 0, math.deg(math.atan2(-dz, dx)), 0 })
				)
			end
		end
		for gi, g in gapList do
			if g.at - g.width / 2 < 0 or g.at + g.width / 2 > walked then
				err(
					`{path}.gaps[{gi}]`,
					`gap must lie inside the wall's {math.floor(walked * 10 + 0.5) / 10} studs of line`
				)
			end
		end
	else
		buildWall(ctx, path, spec)
	end
	return true
end

function M.floor(ctx: any, path: string, spec: any): boolean?
	local add = ctx.add
	local c, s, th = spec.center, spec.size, spec.thickness or 1
	if spec.checker then
		local tile, other = spec.checker[1], spec.checker[2]
		local nx, nz = math.max(1, math.floor(s[1] / tile)), math.max(1, math.floor(s[2] / tile))
		for ix = 0, nx - 1 do
			for iz = 0, nz - 1 do
				local m = if (ix + iz) % 2 == 0 then spec.mat else other
				add(path, { name = "Tile", mat = m }, { s[1] / nx, th, s[2] / nz }, {
					c[1] - s[1] / 2 + (ix + 0.5) * s[1] / nx,
					c[2] - th / 2,
					c[3] - s[2] / 2 + (iz + 0.5) * s[2] / nz,
				})
			end
		end
	else
		add(path, { name = "Floor", mat = spec.mat }, { s[1], th, s[2] }, { c[1], c[2] - th / 2, c[3] })
	end
	return true
end

function M.stairs(ctx: any, path: string, spec: any): boolean?
	local add, err, fits = ctx.add, ctx.err, ctx.fits
	local dirs = { ["+X"] = { 1, 0 }, ["-X"] = { -1, 0 }, ["+Z"] = { 0, 1 }, ["-Z"] = { 0, -1 } }
	local d = dirs[spec.dir]
	if not d then
		err(path .. ".dir", 'dir must be "+X" | "-X" | "+Z" | "-Z"')
		return false
	end
	local s0 = spec.start
	table.insert(fits, {
		kind = "step",
		name = spec.name,
		rise = spec.rise,
		run = spec.run,
		width = spec.width,
		pos = s0,
		path = path,
	})
	for k = 1, spec.steps do
		local h = spec.rise * k -- solid steps (no floating treads)
		local along = (k - 0.5) * spec.run
		local size = if d[1] ~= 0 then { spec.run, h, spec.width } else { spec.width, h, spec.run }
		add(
			path,
			{ name = "Step", mat = spec.mat },
			size,
			{ s0[1] + d[1] * along, s0[2] + h / 2, s0[3] + d[2] * along }
		)
	end
	return true
end

function M.room(ctx: any, path: string, spec: any): boolean?
	local add, err, fits, stampPads, stepTurn = ctx.add, ctx.err, ctx.fits, ctx.stampPads, ctx.stepTurn
	local parseTerrace, recordTerracePad = ctx.parseTerrace, ctx.recordTerracePad
	-- { center: [x, floorTop, z], size: [w, d], height, thickness, mat, floor?, roof?,
	--   openings: [{ side: "N"|"S"|"E"|"W", at: offset from the side's centre, width, height, sill? }] }
	-- N = -Z, S = +Z, E = +X, W = -X (the map's +Z is down / south)
	local c, s = spec.center, spec.size
	local h, t = spec.height or 12, spec.thickness or 1
	if type(c) ~= "table" or type(s) ~= "table" then
		err(path, "room needs center [x, floorTop, z] and size [w, d]")
		return false
	end
	if spec.terrace ~= nil then
		local tCfg = parseTerrace(spec.terrace, path .. ".terrace", err)
		if tCfg then
			recordTerracePad(stampPads, spec.name or path, "room", c, s, tCfg, stepTurn)
		end
	end
	-- the room CLAIMS its ceiling (only under a roof: a roofless yard or ruin has none) and its doorways (an
	-- opening with no sill, door-wide) for the rig's sheet; windows are not claimed (clerestories, broken gaps)
	if spec.roof then
		table.insert(fits, {
			kind = "ceiling",
			name = spec.name or "room",
			size = { s[1] - 2 * t, h, s[2] - 2 * t },
			pos = { c[1], c[2] + h / 2, c[3] },
			path = path,
		})
	end
	for k, o in spec.openings or {} do
		-- (a window - an opening with a sill - is not claimed; a gap wider than 8 is an open side, not a door)
		local window = type(o) == "table" and type(o.sill) == "number" and o.sill > 0
		if type(o) == "table" and not window and (o.width or 6) <= 8 then
			table.insert(fits, {
				kind = "opening",
				name = `{spec.name or "room"} opening {k}`,
				size = { o.width or 6, o.height or 8, t },
				pos = { c[1], c[2], c[3] },
				path = path,
			})
		end
	end
	local hw, hd = s[1] / 2, s[2] / 2
	local sides = {
		N = { from = { c[1] - hw, c[3] - hd }, to = { c[1] + hw, c[3] - hd }, len = s[1] },
		E = { from = { c[1] + hw, c[3] - hd }, to = { c[1] + hw, c[3] + hd }, len = s[2] },
		S = { from = { c[1] + hw, c[3] + hd }, to = { c[1] - hw, c[3] + hd }, len = s[1] },
		W = { from = { c[1] - hw, c[3] + hd }, to = { c[1] - hw, c[3] - hd }, len = s[2] },
	}
	for _, side in { "N", "E", "S", "W" } do
		local sd = sides[side]
		local gaps = {}
		for _, o in spec.openings or {} do
			if o.side == side then
				table.insert(gaps, {
					at = sd.len / 2 + (o.at or 0),
					width = o.width or 6,
					height = o.height or 8,
					sill = o.sill,
				})
			end
		end
		buildWall(
			ctx,
			`{path}.{side}`,
			{ from = sd.from, to = sd.to, y = c[2], height = h, thickness = t, mat = spec.mat, gaps = gaps }
		)
	end
	if spec.floor then
		add(path, { name = "RoomFloor", mat = spec.floor }, { s[1], 1, s[2] }, { c[1], c[2] - 0.5, c[3] })
	end
	if spec.roof then
		add(
			path,
			{ name = "Roof", mat = spec.roof, collide = spec.roofCollide ~= false },
			{ s[1] + t, 1, s[2] + t },
			{ c[1], c[2] + h + 0.5, c[3] }
		)
	end
	return true
end

function M.building(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, fits, meshReg, greybox = ctx.add, ctx.err, ctx.warn, ctx.fits, ctx.meshReg, ctx.greybox
	local placeMesh, placeModule, dressBegin, facadeSaid, quoined =
		ctx.placeMesh, ctx.placeModule, ctx.dressBegin, ctx.facadeSaid, ctx.quoined
	local stampPads, stepTurn, parseTerrace, recordTerracePad =
		ctx.stampPads, ctx.stepTurn, ctx.parseTerrace, ctx.recordTerracePad
	-- { center: [x, groundTop, z], size: [w, d], floors, floorHeight?, thickness?, mat, slab?, roof?: "flat" |
	--   "gable", roofMat?, door?: { side, width, height }, windows?: { every, width, height, sill } }
	--   (roofCollide: false — a pitched / flat roof no one can climb onto is decoration, not floor)
	local c, s = spec.center, spec.size
	if type(c) ~= "table" or type(s) ~= "table" then
		err(path, "building needs center [x, groundTop, z] and size [w, d]")
		return false
	end
	if spec.terrace ~= nil then
		local tCfg = parseTerrace(spec.terrace, path .. ".terrace", err)
		if tCfg then
			recordTerracePad(stampPads, spec.name or path, "building", c, s, tCfg, stepTurn)
		end
	end
	local styleDims: any = nil
	if spec.style ~= nil then
		if type(spec.style) ~= "string" or spec.style == "" then
			err(path .. ".style", 'style must be a style pack name (e.g. "medieval_stone", "japanese_timber")')
		else
			local loaded, sErr = StylePack.dims(spec.style)
			if not loaded then
				err(path .. ".style", sErr or `unknown style pack "{spec.style}"`)
			else
				styleDims = loaded
			end
		end
	end
	-- the defaults sit on the owner's R6 rig (kit world check's r6 sheet; his 2026-10-29 verdict "some things are
	-- not ... to perfectly fit my R6 rig" was "a room a head too low and a rail at the knee"): 14 floor to floor =
	-- 13 clear under the 1-stud slab (12 was 11 clear: a room a head too low), a 3.5-stud window sill
	local floors = spec.floors or 2
	local fh = spec.floorHeight or (if styleDims then styleDims.floorHeight else 14)
	local t = spec.thickness or (if styleDims then styleDims.thickness else 1)
	local roofKind = if spec.roof ~= nil then spec.roof elseif styleDims then styleDims.roof.blueprintRoof else nil
	local doorSpec: any = if type(spec.door) == "table" then spec.door else nil
	if doorSpec and styleDims then
		doorSpec = table.clone(doorSpec)
		if doorSpec.width == nil then
			doorSpec.width = styleDims.door.width
		end
		if doorSpec.height == nil then
			doorSpec.height = styleDims.door.height
		end
	end
	local win: any
	if styleDims then
		local wSrc = if type(spec.windows) == "table" then spec.windows else {}
		win = table.clone(wSrc)
		win.every = win.every or math.max(8, styleDims.grid * 2.5)
		win.width = win.width or styleDims.window.width
		win.height = win.height or styleDims.window.height
		win.sill = win.sill or styleDims.window.sill
	else
		win = spec.windows or { every = 10, width = 4, height = 8, sill = 3.5 }
	end
	-- "skin": the building's look is a whole-building mesh (WorldSkin.skinProblem says when it cannot wrap this one):
	-- its walls and roof stay as invisible collision, its floors, panes and furniture stay seen
	local skin = if type(spec.skin) == "string" and not greybox then spec.skin else nil
	local skinYaw = WorldSkin.SKIN_YAW[if doorSpec then doorSpec.side or "S" else "S"] or 0
	if skin then
		local bad = WorldSkin.skinProblem(meshReg[skin], skin, s, floors, fh, doorSpec, win, skinYaw)
		if bad then
			err(path .. ".skin", bad)
			skin = nil
		end
	end
	-- "facade": "<prefix>" - the building's look is put together from MODULES (kit/lib/worldfacade.luau): every
	-- wall of every storey split into its openings and the plain runs between, each filled by one stretched
	-- module "<prefix>_<kind>_<storey height>". Its walls and roof stay as invisible collision, as with a skin.
	-- A module that is missing or made for other openings is said once, and the house is built plain.
	local facade = if not skin
			and not greybox
			and type(spec.facade) == "string"
			and spec.facade ~= ""
		then spec.facade
		else nil
	if type(spec.skin) == "string" and type(spec.facade) == "string" then
		err(path .. ".facade", 'a building wears a "skin" (one whole mesh) or a "facade" (modules), not both')
		skin, facade = nil, nil -- (which one was meant is not the compiler's to guess: built plain)
	end
	local facadeWin, facadeOriel = "window", false
	if facade then
		local seed = if type(spec.seed) == "number" then spec.seed else math.floor(c[1] * 7 + c[3] * 13)
		facadeWin, facadeOriel = Facade.pick(seed, floors)
		local door = doorSpec
		local winGap =
			{ width = win.width or 4, height = (win.sill or 3.5) + (win.height or 5), sill = win.sill or 3.5 }
		local wants = { { kind = "wall", floorHeight = fh }, { kind = facadeWin, floorHeight = fh, gap = winGap } }
		if door then
			table.insert(wants, {
				kind = "door",
				floorHeight = fh,
				gap = { width = door.width or 6, height = door.height or 8.5, sill = 0 },
			})
		end
		if facadeOriel then
			table.insert(wants, { kind = "oriel", floorHeight = fh, gap = winGap })
		end
		if floors > 1 then
			table.insert(wants, { kind = "band" })
		end
		if roofKind == "gable" then
			local alongX = skinYaw == 0 or skinYaw == 180
			table.insert(wants, {
				kind = "roof",
				front = (if alongX then s[1] else s[2]) + 2 * t,
				depth = (if alongX then s[2] else s[1]) + 2 * t,
			})
			table.insert(wants, { kind = "chimney" })
		end
		local ok = true
		for _, want in wants do
			local name = Facade.name(facade, want.kind, fh)
			local bad = Facade.problem(meshReg[name], name, want)
			-- (a W3 module's meshes on its other trim sheet: a window without its glass is no window)
			local reg = meshReg[name]
			if not bad and type(reg) == "table" and type(reg.parts) == "table" then
				for _, part in reg.parts do
					local pr = meshReg[part]
					if type(pr) ~= "table" or type(pr.min) ~= "table" or type(pr.size) ~= "table" then
						bad =
							`the module "{name}"'s part "{tostring(part)}" is not in the registry: make it again, kit world meshes`
					end
				end
			end
			if bad then
				ok = false
				if not facadeSaid[bad] then -- (once a fault, not once a house of a hundred)
					facadeSaid[bad] = true
					err(path .. ".facade", bad)
				end
			end
		end
		if not ok then
			facade = nil
		end
	end
	local dressed = skin ~= nil or facade ~= nil
	ctx.dressEnd()
	if dressed then
		dressBegin(path)
	end
	-- "stairs": true — a flight per floor (and to a flat roof) along the inside of the west wall, and a
	-- stairwell cut in the slab above where a 5-stud body would hit its head. The R6 run is 1.8; a building too
	-- shallow for it keeps a steeper flight (down to the old 1.6) and the r6 sheet names the step
	local lane = { w = 4, run = 1.8, x = c[1] - s[1] / 2 + t + 2, z0 = c[3] - s[2] / 2 + t + 1 }
	if math.ceil(fh) * lane.run > s[2] - 2 * t - 2 then
		lane.run = math.max(1.6, (s[2] - 2 * t - 2) / math.ceil(fh))
	end
	local flight = math.ceil(fh) * lane.run
	if spec.stairs == true and flight > s[2] - 2 * t - 2 then
		err(path .. ".stairs", `a {fh}-stud floor needs a {flight}-stud stair run; the building is {s[2]} deep`)
	end
	-- THE FLIGHTS TURN BACK (a switchback; card u3re, 2026-11-15). Every flight was built in the SAME lane,
	-- each starting again at the north end: the upper flight's solid steps then stood on the very hole the
	-- flight below comes up through - 0 studs over its top tread. No building of three floors, or of two
	-- under a flat roof, could be climbed past its first floor. Now the flights alternate between two lanes
	-- side by side: flight 0 runs south in the first, flight 1 comes back north in the second, flight 2
	-- runs south in the first again. Each slab's stairwell is cut over the top of the flight BELOW it.
	local flights = if spec.stairs == true then floors - (if roofKind == "gable" then 1 else 0) else 0
	local twoLanes = flights >= 2
	lane.east = lane.x + lane.w / 2 + (if twoLanes then lane.w else 0) -- (the stair hall's east edge)
	if twoLanes and s[1] - 2 * t < 2 * lane.w + 3 then
		err(
			path .. ".stairs",
			`{flights} flights of stairs turn back beside each other: two lanes of {lane.w} studs and a body's width, {2 * lane.w + 3} inside the walls - the building is {s[1]} wide (inside: {s[1] - 2 * t})`
		)
	end
	-- flight g (from floor g up): which lane, and which way it climbs along z
	local function flightOf(g: number): (number, number)
		return if g % 2 == 0 then lane.x else lane.x + lane.w, if g % 2 == 0 then 1 else -1
	end
	-- the building CLAIMS its own sizes (like stairs do): every floor's clear ceiling, the door, the stair
	-- flight - kit world check holds them to the rig's sheet when the world names one (window sills are not
	-- claimed: a high sill is a choice, not a misfit)
	local label = spec.name or "building"
	for f = 0, floors - 1 do
		-- under the next floor's 1-stud slab: fh - 1 clear; the top floor has the whole fh under its flat roof
		-- (which sits on top of the walls), and no ceiling at all under a gable (open to the ridge)
		local top = f == floors - 1
		if not (top and roofKind == "gable") then
			local clear = if top then fh else fh - 1
			table.insert(fits, {
				kind = "ceiling",
				name = `{label} floor {f + 1}`,
				size = { s[1] - 2 * t, clear, s[2] - 2 * t },
				pos = { c[1], c[2] + f * fh + clear / 2, c[3] },
				path = path,
			})
		end
	end
	if doorSpec then
		local dz = if doorSpec.side == "N" then -s[2] / 2 elseif doorSpec.side == "S" then s[2] / 2 else 0
		local dx = if doorSpec.side == "W" then -s[1] / 2 elseif doorSpec.side == "E" then s[1] / 2 else 0
		table.insert(fits, {
			kind = "opening",
			name = `{label} door`,
			size = { doorSpec.width or 6, doorSpec.height or 8.5, t },
			pos = { c[1] + dx, c[2], c[3] + dz },
			path = path,
		})
	end
	if spec.stairs == true then
		table.insert(fits, {
			kind = "step",
			name = `{label} stairs`,
			rise = fh / math.ceil(fh),
			run = lane.run,
			width = lane.w,
			pos = { lane.x, c[2], lane.z0 },
			path = path,
		})
	end
	local holeLen = math.min(flight, (6 / (fh / math.ceil(fh))) * lane.run + 2)
	-- below: the flight that comes up through this slab (its number: the floor it starts on)
	-- lift: the ground floor's boards stand that much over the storey line, the slab's foot where it was (a house's
	-- plinth or the ground's cut meets it with no slit)
	local function slabWithHole(y: number, hole: boolean, below: number?, lift: number?)
		local slabMat = spec.slab or spec.mat
		local x0, x1 = c[1] - s[1] / 2, c[1] + s[1] / 2
		local z0, z1 = c[3] - s[2] / 2, c[3] + s[2] / 2
		if not hole then
			local up = lift or 0
			add(path, { name = "Slab", mat = slabMat }, { s[1], 1 + up, s[2] }, { c[1], y - 0.5 + up / 2, c[3] })
			return
		end
		-- the stairwell: over the TOP end of the flight below, in that flight's own lane
		local fx, dir = flightOf(below or 0)
		local lx0, lx1 = fx - lane.w / 2, fx + lane.w / 2
		local hz0, hz1 = lane.z0 + flight - holeLen, lane.z0 + flight
		if dir < 0 then
			hz0, hz1 = lane.z0, lane.z0 + holeLen
		end
		local function piece(ax: number, bx: number, az: number, bz: number)
			if bx - ax > 0.05 and bz - az > 0.05 then
				add(
					path,
					{ name = "Slab", mat = slabMat },
					{ bx - ax, 1, bz - az },
					{ (ax + bx) / 2, y - 0.5, (az + bz) / 2 }
				)
			end
		end
		piece(x0, lx0, z0, z1) -- west of the stairwell
		piece(lx1, x1, z0, z1) -- east of it
		piece(lx0, lx1, z0, hz0) -- the lane before the hole
		piece(lx0, lx1, hz1, z1) -- the lane after it
	end
	for f = 0, floors - 1 do
		local openings = {}
		for _, side in { "N", "E", "S", "W" } do
			local len = if side == "N" or side == "S" then s[1] else s[2]
			local n = math.floor((len - 4) / (win.every or 10))
			for k = 1, n do
				local at = -len / 2 + (k - 0.5) * len / n
				local isDoor = f == 0 and doorSpec and doorSpec.side == side and k == math.ceil(n / 2)
				local noWin = type(win.sides) == "table" and not table.find(win.sides, side)
				if not isDoor and noWin then
					continue
				end
				if isDoor then
					table.insert(
						openings,
						{ side = side, at = at, width = doorSpec.width or 6, height = doorSpec.height or 8.5 }
					)
				else
					table.insert(openings, {
						side = side,
						at = at,
						width = win.width or 4,
						height = (win.sill or 3.5) + (win.height or 5),
						sill = win.sill or 3.5,
					})
				end
			end
		end
		local y = c[2] + f * fh
		local hw, hd = s[1] / 2, s[2] / 2
		local sides = {
			N = { { c[1] - hw, c[3] - hd }, { c[1] + hw, c[3] - hd }, s[1] },
			E = { { c[1] + hw, c[3] - hd }, { c[1] + hw, c[3] + hd }, s[2] },
			S = { { c[1] + hw, c[3] + hd }, { c[1] - hw, c[3] + hd }, s[1] },
			W = { { c[1] - hw, c[3] + hd }, { c[1] - hw, c[3] - hd }, s[2] },
		}
		for _, side in { "N", "E", "S", "W" } do
			local sd = sides[side]
			local gaps = {}
			for _, o in openings do
				if o.side == side then
					table.insert(gaps, { at = sd[3] / 2 + o.at, width = o.width, height = o.height, sill = o.sill })
				end
			end
			buildWall(ctx, `{path}.floor{f + 1}.{side}`, {
				from = sd[1],
				to = sd[2],
				y = y,
				height = fh,
				thickness = t,
				mat = spec.mat,
				gaps = gaps,
				hidden = dressed,
			})
			local ax, az = sd[2][1] - sd[1][1], sd[2][2] - sd[1][2]
			local alen = math.sqrt(ax * ax + az * az)
			if facade then
				-- this storey's wall in modules, split on the very gaps the wall was cut with; the oriel (if
				-- this house wears one) is the middle window of the first upper storey over the door
				-- (a module's own front is its +Z, as a skin's is; the wall's own +Z is the house's inside:
				-- a half turn sets the module's face to the street)
				local wyaw = math.deg(math.atan2(-az, ax)) + 180
				table.sort(gaps, function(g1, g2)
					return g1.at < g2.at
				end)
				local oriel = nil
				if facadeOriel and f == 1 and doorSpec and doorSpec.side == side and #gaps > 0 then
					oriel = math.ceil(#gaps / 2)
				end
				for _, piece in Facade.wall(alen, gaps, { window = facadeWin, oriel = oriel }) do
					local name = Facade.name(facade, piece.kind, fh)
					local own = meshReg[name].box or meshReg[name].size
					placeModule(
						`{path}.floor{f + 1}.{side}`,
						name,
						sd[1][1] + ax / alen * piece.at,
						y,
						sd[1][2] + az / alen * piece.at,
						wyaw,
						piece.width / own[1],
						fh / own[2],
						1,
						spec.mat
					)
				end
				-- the kit's QUOIN (optional, Facade.EXTRA): up the corner at this wall's END, on the outer
				-- edge the wall modules leave open (they meet on the centre lines), turned as the wall's
				-- modules are (its long blocks back along this wall, its return along the next one) - unless
				-- an opening on either face starts inside its reach
				local qname = Facade.name(facade, "quoin", fh)
				local qreg, wreg = meshReg[qname], meshReg[Facade.name(facade, "wall", fh)]
				if
					type(qreg) == "table"
					and qreg.module == "quoin"
					and type(qreg.floorHeight) == "number"
					and math.abs(qreg.floorHeight - fh) <= 0.05
					and type(wreg) == "table"
				then
					local nxt = ({ N = "E", E = "S", S = "W", W = "N" })[side]
					local clear = true
					for _, g in gaps do
						if alen - (g.at + g.width / 2) < Facade.QUOIN_REACH then
							clear = false
						end
					end
					for _, o in openings do
						if o.side == nxt and sides[nxt][3] / 2 + o.at - o.width / 2 < Facade.QUOIN_REACH then
							clear = false
						end
					end
					if clear then
						local half = (wreg.box or wreg.size)[3] / 2 -- (the wall module's own half-thickness)
						local ux, uz = ax / alen, az / alen
						local nx, nz = uz, -ux
						if nx * (sd[1][1] - c[1]) + nz * (sd[1][2] - c[3]) < 0 then
							nx, nz = -nx, -nz
						end
						placeModule(
							`{path}.floor{f + 1}.{side}`,
							qname,
							sd[2][1] + (ux + nx) * half,
							y,
							sd[2][2] + (uz + nz) * half,
							wyaw,
							1,
							1,
							1,
							spec.mat
						)
					end
				end
				if f > 0 then
					local name = Facade.name(facade, "band")
					local own = meshReg[name].box or meshReg[name].size
					for _, piece in Facade.band(alen) do
						placeModule(
							`{path}.floor{f + 1}.{side}`,
							name,
							sd[1][1] + ax / alen * piece.at,
							y,
							sd[1][2] + az / alen * piece.at,
							wyaw,
							piece.width / own[1],
							1,
							1,
							spec.mat
						)
					end
				end
			end
			-- "glass": a pane in every window (Neon = lit at night, Glass = glazed)
			if spec.glass then
				for _, g in gaps do
					if (g.sill or 0) > 0 then
						local along = g.at / alen
						add(
							path,
							{ name = "Pane", mat = spec.glass, collide = false, sink = false },
							{ g.width, g.height or 4, 0.2 },
							{ sd[1][1] + ax * along, y + g.sill + (g.height or 4) / 2, sd[1][2] + az * along },
							WorldMath.rotation({ 0, math.deg(math.atan2(-az, ax)), 0 })
						)
					end
				end
			end
			-- "trim": a band along the floor line, standing proud of the wall (a cornice, a timber sill)
			if spec.trim and f > 0 and not dressed then -- (not at the foot: on a slope it would sink into the land)
				local ox, oz = -az / alen * (t / 2 + 0.3), ax / alen * (t / 2 + 0.3)
				add(path, { name = "Band", mat = spec.trim, sink = false }, { alen + t + 0.6, 0.7, 0.6 }, {
					(sd[1][1] + sd[2][1]) / 2 - ox,
					y + 0.35,
					(sd[1][2] + sd[2][2]) / 2 - oz,
				}, WorldMath.rotation({ 0, math.deg(math.atan2(-az, ax)), 0 }))
			end
		end
		-- the slab under this floor: whole, or with the stairwell of the flight below cut out
		slabWithHole(y, f > 0 and spec.stairs == true, f - 1, if f == 0 then ctx.config.GROUND_LIFT else 0)
		if spec.stairs == true and (f < floors - 1 or roofKind ~= "gable") then
			-- a flight by the west wall, solid steps of <= 1 stud: even floors climb +Z (north -> south) in the
			-- first lane, odd floors come back -Z in the second
			local steps = math.ceil(fh / 1)
			local rise = fh / steps
			local fx, dir = flightOf(f)
			for k = 1, steps do
				local h = rise * k
				add(path, { name = "Stair", mat = spec.slab or spec.mat }, { lane.w, h, lane.run }, {
					fx,
					y + h / 2,
					if dir > 0 then lane.z0 + (k - 0.5) * lane.run else lane.z0 + flight - (k - 0.5) * lane.run,
				})
			end
		end
		-- "rooms": true | { least, depth, door, mat } - the floor is cut into ROOMS by rule (kit/lib/worldrooms.luau):
		-- partition walls under the slab above, one doorway each, every room reached from every other; with
		-- "stairs" the strip the flight runs in (the west side) is a stair hall no partition crosses
		if spec.rooms ~= nil and spec.rooms ~= false and spec.rooms ~= true and type(spec.rooms) ~= "table" then
			-- (a word that means "no" must not turn rooms ON: "no", 0 and "false" each built 18 partitions)
			if f == 0 then
				err(
					path .. ".rooms",
					`"rooms" is true, false or \{ "least", "depth", "door", "mat", "seed" } (got {tostring(spec.rooms)})`
				)
			end
		elseif spec.rooms == true or type(spec.rooms) == "table" then
			local ro = if type(spec.rooms) == "table" then spec.rooms else {}
			if f == 0 and ro.door ~= nil and (type(ro.door) ~= "number" or ro.door < 4.5) then
				err(
					path .. ".rooms.door",
					`a room's doorway is at least 4.5 studs wide (the rig's sheet; got {tostring(ro.door)})`
				)
			end
			local iw, id = s[1] - t, s[2] - t -- (inside the outer walls, which are centred on the footprint)
			local seed = 0
			for ch in string.gmatch(label, ".") do
				seed = (seed * 31 + string.byte(ch)) % 1000003
			end
			-- this floor's door and windows, by the side of the floor they are on (a wall's own run starts at:
			-- N the west corner, E the north, S the EAST, W the SOUTH): no partition ends in one
			local keep = {}
			for _, o in openings do
				local len = if o.side == "N" or o.side == "S" then s[1] else s[2]
				local along = len / 2 + o.at -- (from the wall's start corner, on the footprint)
				if o.side == "S" or o.side == "W" then
					along = len - along
				end
				table.insert(keep, {
					side = if o.side == "N"
						then "z0"
						elseif o.side == "S" then "z1"
						elseif o.side == "W" then "x0"
						else "x1",
					at = along - t / 2,
					width = o.width,
				})
			end
			local floorPlan = Rooms.plan(iw, id, {
				least = ro.least,
				depth = ro.depth,
				door = ro.door,
				-- (the flight runs lane.w wide from the wall's inner face, which stands half a wall inside the
				-- floor's edge; the hall is the flight and a body's width beside it, whatever the wall's thickness)
				hall = if spec.stairs == true then t / 2 + lane.w * (if twoLanes then 2 else 1) + 2 else 0,
				seed = (if type(ro.seed) == "number" then ro.seed else seed) + f * 7919,
				keep = keep,
			})
			local ox, oz = c[1] - iw / 2, c[3] - id / 2
			-- (under the next floor's 1-stud slab; the top floor's walls reach the roof, flat or gabled)
			local wallTop = if f == floors - 1 then fh else fh - 1
			for wi, wall in floorPlan.walls do
				local from, to
				if wall.axis == "z" then
					from, to = { ox + wall.at, oz + wall.from }, { ox + wall.at, oz + wall.to }
				else
					from, to = { ox + wall.from, oz + wall.at }, { ox + wall.to, oz + wall.at }
				end
				buildWall(ctx, `{path}.floor{f + 1}.room{wi}`, {
					from = from,
					to = to,
					y = y,
					height = wallTop,
					thickness = Rooms.DEFAULTS.thickness,
					mat = ro.mat or spec.mat,
					gaps = {
						{
							at = wall.door - wall.from,
							width = wall.doorWidth,
							height = Rooms.DEFAULTS.doorHeight,
						},
					},
				})
				local mid = if wall.axis == "z"
					then { ox + wall.at, y, oz + wall.door }
					else { ox + wall.door, y, oz + wall.at }
				table.insert(fits, {
					kind = "opening",
					name = `{label} floor {f + 1} room door {wi}`,
					size = { wall.doorWidth, Rooms.DEFAULTS.doorHeight, Rooms.DEFAULTS.thickness },
					pos = mid,
					path = path,
				})
			end
			if type(spec.interior) == "table" and spec.interior.byRoom == true then
				-- interior_v2: every room of the split furnished on its own (furnishRooms)
				furnishRooms(
					ctx,
					spec,
					path,
					f,
					floors,
					if f == 0 then y + ctx.config.GROUND_LIFT else y,
					fh,
					t,
					lane,
					flight,
					openings,
					sides,
					floorPlan,
					ox,
					oz
				)
			elseif spec.interior and f == 0 then
				warn(
					path .. ".rooms",
					'"interior" furniture is set out for one room a floor: with "rooms" it is left out (furniture by room is not built yet here: "interior": { "byRoom": true } builds it)'
				)
			end
		end
		-- "interior": furnished rooms by rules (kit/lib/interior.luau): a hall below, chambers / stores above
		if spec.interior and (spec.rooms == nil or spec.rooms == false) then
			furnish(
				ctx,
				spec,
				path,
				f,
				if f == 0 then y + ctx.config.GROUND_LIFT else y,
				fh,
				t,
				lane,
				flight,
				openings,
				sides
			)
		end
	end
	local top = c[2] + floors * fh
	if spec.trim and not dressed then -- corner posts the full height (a timber frame, stone quoins)
		for _, cxz in { { -1, -1 }, { 1, -1 }, { 1, 1 }, { -1, 1 } } do
			add(path, { name = "Post", mat = spec.trim }, { t + 0.8, top - c[2], t + 0.8 }, {
				c[1] + cxz[1] * s[1] / 2,
				c[2] + (top - c[2]) / 2,
				c[3] + cxz[2] * s[2] / 2,
			})
		end
	end
	-- a facade's roof, laid out first: the roof you bump into (below) is then the roof you see - its ridge the
	-- module's ridge, its height the module's (a fresh reader: the hidden roof's ridge ran along X whatever
	-- the house, across the seen roof's on half the houses, and stood under half as high)
	local facadeRoof: any = nil
	if facade and roofKind == "gable" then
		local alongX = skinYaw == 0 or skinYaw == 180
		local roofReg = meshReg[Facade.name(facade, "roof")]
		local own = roofReg.box or roofReg.size
		local lay = Facade.roof((if alongX then s[1] else s[2]) + 2 * t, (if alongX then s[2] else s[1]) + 2 * t, own)
		local yaw = skinYaw + (if lay.turned then 90 else 0)
		facadeRoof = { lay = lay, yaw = yaw, own = own, rise = own[2] * lay.scale, ridgeX = yaw % 180 == 90 }
	end
	if roofKind == "gable" then
		local rise = if facadeRoof then facadeRoof.rise else math.min(s[1], s[2]) * 0.35
		if facadeRoof and not facadeRoof.ridgeX then
			-- two wedges back to back along Z (the ridge runs from the street to the yard)
			local half = s[1] / 2 + t
			for _, side in { -1, 1 } do
				add(path, {
					name = if side < 0 then "RoofN" else "RoofS",
					mat = spec.roofMat or spec.mat,
					shape = "Wedge",
					rot = { 0, if side < 0 then 90 else 270, 0 },
					collide = spec.roofCollide ~= false,
					transparency = 1,
				}, { s[2] + t * 2, rise, half }, { c[1] + side * half / 2, top + rise / 2, c[3] })
			end
		else
			-- two wedges back to back along X: each high at its back (+Z local) = the ridge in the middle
			local half = s[2] / 2 + t
			add(path, {
				name = "RoofN",
				mat = spec.roofMat or spec.mat,
				shape = "Wedge",
				collide = spec.roofCollide ~= false,
				transparency = if dressed then 1 else nil,
			}, { s[1] + t * 2, rise, half }, { c[1], top + rise / 2, c[3] - half / 2 })
			add(path, {
				name = "RoofS",
				mat = spec.roofMat or spec.mat,
				shape = "Wedge",
				rot = { 0, 180, 0 },
				collide = spec.roofCollide ~= false,
				transparency = if dressed then 1 else nil,
			}, { s[1] + t * 2, rise, half }, { c[1], top + rise / 2, c[3] + half / 2 })
		end
		if spec.trim and not dressed then -- the ridge beam
			add(
				path,
				{ name = "Ridge", mat = spec.trim, sink = false, collide = spec.roofCollide ~= false },
				{ s[1] + t * 2 + 1, 0.8, 0.8 },
				{ c[1], top + rise, c[3] }
			)
		end
	elseif spec.stairs == true then
		-- a flat roof you can climb onto: the last flight comes up through a hatch
		slabWithHole(top + 1, true, floors - 1)
	else
		add(
			path,
			-- (a facade has no flat-roof module: its flat roof stays the seen slab)
			{ name = "Roof", mat = spec.roofMat or spec.mat, transparency = if skin then 1 else nil },
			{ s[1] + t, 1, s[2] + t },
			{ c[1], top + 0.5, c[3] }
		)
	end
	if facadeRoof then
		-- the roof modules: the gable to the street (turned as a skin is) unless the rule turned it, grown to
		-- the house's front, end to end along the ridge, the height with the front (the module's own pitch)
		local name = Facade.name(facade :: string, "roof")
		local lay, roofYaw = facadeRoof.lay, facadeRoof.yaw
		local m = WorldMath.turnMatrix(roofYaw) -- (the module's own +X across the gable, +Z along its ridge)
		for _, tile in lay.tiles do
			placeModule(
				path,
				name,
				c[1] + m[1][3] * tile.at,
				top,
				c[3] + m[3][3] * tile.at,
				roofYaw,
				lay.scale,
				lay.scale,
				tile.stretch,
				spec.roofMat or spec.mat
			)
		end
		local seed = if type(spec.seed) == "number" then spec.seed else math.floor(c[1] * 7 + c[3] * 13)
		if Facade.chimney(seed) then
			-- a chimney on the roof's SLOPE: a quarter of the gable off the ridge (the roof is half its
			-- height there), a quarter of the ridge's length back, its foot half a stud into the slates on its
			-- DOWNHILL side (the roof falls its own pitch across the stack's half width: set at its middle the
			-- stack's lower face hung 0.9 studs over the slates, open underneath)
			local gable = facadeRoof.own[1] * lay.scale
			local ridge = (if facadeRoof.ridgeX then s[1] else s[2]) + 2 * t
			local u, v = gable / 4, -ridge / 4
			placeModule(
				path,
				Facade.name(facade :: string, "chimney"),
				c[1] + m[1][1] * u + m[1][3] * v,
				top
					+ facadeRoof.rise / 2
					- 0.5
					- (facadeRoof.own[2] / (facadeRoof.own[1] / 2))
						* meshReg[Facade.name(facade :: string, "chimney")].size[1]
						/ 2,
				c[3] + m[3][1] * u + m[3][3] * v,
				roofYaw,
				1,
				1,
				1,
				spec.mat
			)
		end
	end
	if skin then -- the look: the mesh on the building's footprint, turned to face its door, at its own size
		placeMesh(path, skin, c[1], c[2], c[3], meshReg[skin].size[2], skinYaw, false, spec.mat)
		-- ITS CORNER QUOINS (LIMITATIONS_FIXES_V3.md stage B.1: "corner quoins as instanced strips - never
		-- stripped"): the skin names a strip (kit world meshes kind gothic_quoin: one storey of one corner) and it
		-- stands at every corner of every storey - one mesh, placed many times. A strip that is not made is said:
		-- the house is never quietly built without them.
		local q = meshReg[skin].quoins
		if type(q) == "string" then
			if type(meshReg[q]) ~= "table" or type(meshReg[q].quoin) ~= "table" then
				err(
					path .. ".skin",
					`the skin "{skin}" wears corner quoins "{q}" and they are not made - make them: lune run kit world meshes`
				)
			else
				-- (the corners of the skin's outer faces, WorldSkin.QUOIN_OUT out from the building's box; the strip
				-- is made for the south-west corner and turned for the others)
				local hx, hz = s[1] / 2 + WorldSkin.QUOIN_OUT, s[2] / 2 + WorldSkin.QUOIN_OUT
				local rq = meshReg[q]
				local k = fh / math.max(rq.size[2], 0.01)
				local mid = {
					(rq.min[1] + rq.size[1] / 2) * k,
					(rq.min[2] + rq.size[2] / 2) * k,
					(rq.min[3] + rq.size[3] / 2) * k,
				}
				for f = 0, floors - 1 do
					for _, cn in { { -hx, hz, 0 }, { hx, hz, 90 }, { hx, -hz, 180 }, { -hx, -hz, 270 } } do
						local qp =
							placeMesh(path, q, c[1] + cn[1], c[2] + f * fh, c[3] + cn[2], fh, cn[3], false, spec.mat)
						if qp then
							table.insert(quoined, { part = qp, c = mid, owner = ctx.getDressKey() })
						end
					end
				end
			end
		end
	end
	ctx.dressEnd()
	return true
end

function M.ruin(ctx: any, path: string, spec: any): boolean?
	local add, between, groundAt = ctx.add, ctx.between, ctx.groundAt
	local stepGround = ctx.getStepGround()
	-- { center: [x, y, z], size: [w, d], height, thickness, mat, decay: 0..1, seed, chunk?: studs,
	--   openings?: like room, columns?: { count, radius, height, mat }, rubble?: { count, mat } }
	-- broken walls (chunks missing, tops jagged), broken + fallen columns, rubble where it fell
	local rnd = lcg(spec.seed or 1)
	local c, s = spec.center, spec.size
	local h, t = spec.height or 10, spec.thickness or 2
	local decay = spec.decay or 0.5
	local chunk = spec.chunk or 3
	local hw, hd = s[1] / 2, s[2] / 2
	local sides = {
		N = { { c[1] - hw, c[3] - hd }, { c[1] + hw, c[3] - hd }, s[1] },
		E = { { c[1] + hw, c[3] - hd }, { c[1] + hw, c[3] + hd }, s[2] },
		S = { { c[1] + hw, c[3] + hd }, { c[1] - hw, c[3] + hd }, s[1] },
		W = { { c[1] - hw, c[3] + hd }, { c[1] - hw, c[3] - hd }, s[2] },
	}
	for _, side in { "N", "E", "S", "W" } do
		local sd = sides[side]
		local fx, fz = sd[1][1], sd[1][2]
		local dx, dz = (sd[2][1] - fx) / sd[3], (sd[2][2] - fz) / sd[3]
		local r = WorldMath.rotation({ 0, math.deg(math.atan2(-dz, dx)), 0 })
		local holes = {}
		for _, o in spec.openings or {} do
			if o.side == side then
				table.insert(holes, {
					sd[3] / 2 + (o.at or 0) - (o.width or 6) / 2,
					sd[3] / 2 + (o.at or 0) + (o.width or 6) / 2,
				})
			end
		end
		local along = 0
		while along < sd[3] - 0.01 do
			local w = math.min(chunk * (0.7 + rnd() * 0.6), sd[3] - along)
			local mid = along + w / 2
			local inHole = false
			for _, hl in holes do
				if mid > hl[1] and mid < hl[2] then
					inHole = true
				end
			end
			if not inHole and rnd() > decay * 0.35 then
				local hh = h * (1 - decay * rnd() ^ 1.4)
				add(path, { name = "RuinWall", mat = spec.mat }, { w, math.max(1, hh), t }, {
					fx + dx * mid,
					c[2] + math.max(1, hh) / 2,
					fz + dz * mid,
				}, r)
			end
			along += w
		end
	end
	local col = spec.columns
	if col then
		local n = col.count or 4
		for k = 1, n do
			-- a colonnade along the front (south) side, one stud in from the wall
			local x = c[1] - hw + (k - 0.5) * s[1] / n
			local z = c[3] + hd + (col.offset or 4)
			local ch = (col.height or h * 1.3) * (1 - decay * 0.8 * rnd())
			local cspec = { name = "Column", mat = col.mat or spec.mat }
			add(
				path,
				{ name = "Plinth", mat = col.mat or spec.mat },
				{ (col.radius or 1.4) * 2.8, 1, (col.radius or 1.4) * 2.8 },
				{ x, c[2] + 0.5, z }
			)
			if rnd() < decay * 0.5 then -- fallen: the shaft lies where it toppled
				local yaw = rnd() * math.pi * 2
				local L = col.height or h * 1.3
				between(path, cspec, { x + math.cos(yaw) * 1.5, c[2] + (col.radius or 1.4), z + math.sin(yaw) * 1.5 }, {
					x + math.cos(yaw) * (1.5 + L * 0.7),
					c[2] + (col.radius or 1.4),
					z + math.sin(yaw) * (1.5 + L * 0.7),
				}, col.radius or 1.4)
			else
				between(path, cspec, { x, c[2] + 1, z }, { x, c[2] + 1 + ch, z }, col.radius or 1.4)
			end
		end
	end
	local rub = spec.rubble
	if rub then
		for _ = 1, rub.count or 12 do
			local ang = rnd() * math.pi * 2
			local rr = math.max(hw, hd) * (0.6 + rnd() * 0.7)
			local sz = 0.8 + rnd() * 2.4
			add(
				path,
				{
					name = "Rubble",
					mat = rub.mat or spec.mat,
					rot = { rnd() * 40, rnd() * 360, rnd() * 40 },
					sink = false,
				},
				{
					sz * (1 + rnd()),
					sz,
					sz * (0.8 + rnd()),
				},
				(function()
					local x, z = c[1] + math.cos(ang) * rr, c[3] + math.sin(ang) * rr
					local lift = stepGround and stepGround.dy or 0
					local land = if stepGround then (groundAt(x, z) or lift) - lift else 0
					return { x, c[2] + land + sz * 0.35, z }
				end)()
			)
		end
	end
	return true
end

function M.tower(ctx: any, path: string, spec: any): boolean?
	local add, err, prism, meshReg, placeMesh, dressBegin =
		ctx.add, ctx.err, ctx.prism, ctx.meshReg, ctx.placeMesh, ctx.dressBegin
	-- { center: [x, y, z], radius, height, thickness, segments, mat, crenels?: true, roof?: "cone" | "flat",
	--   roofMat?, door?: { width, height, angle? (degrees, 0 = +X, 90 = +Z: the default) } } — a round keep tower
	--   with merlons and a pointed roof (a corner tower's door faces its courtyard, not the wall it joins)
	--   (roofCollide: false — a roof no one can reach is decoration: kit world check names unreachable roofs)
	local c, R, h = spec.center, spec.radius or 8, spec.height or 30
	local t, n = spec.thickness or 2, spec.segments or 16
	-- "mesh" / "roofMesh": a meshed tower (kit world meshes kind "tower", its door at local +X) + its slate roof;
	-- the segment ring stays as the tower's INSIDE (a mesh has no inner faces), the top, merlons and cone hide
	local hideTop = if spec.mesh then 1 else nil
	if spec.mesh then
		dressBegin(path) -- (its unseen top and merlons are shown while its mesh is not there)
	end
	local chord = 2 * (R + t / 2) * math.sin(math.pi / n)
	for k = 0, n - 1 do
		local a = (k + 0.5) * 2 * math.pi / n
		local yaw = -math.deg(a) - 90
		local rr = WorldMath.rotation({ 0, yaw, 0 })
		local px, pz = c[1] + math.cos(a) * R, c[3] + math.sin(a) * R
		-- the door: the segments within one segment's width of door.angle (degrees: 0 = +X, 90 = +Z, the default)
		local da = math.rad(if spec.door and type(spec.door.angle) == "number" then spec.door.angle else 90)
		local off = math.abs(((a - da + math.pi) % (2 * math.pi)) - math.pi)
		local door = spec.door and off < 2 * math.pi / n
		if door then
			local dh = spec.door.height or 9
			add(
				path,
				{ name = "TowerWall", mat = spec.mat },
				{ chord, h - dh, t },
				{ px, c[2] + dh + (h - dh) / 2, pz },
				rr
			)
		else
			add(path, { name = "TowerWall", mat = spec.mat }, { chord, h, t }, { px, c[2] + h / 2, pz }, rr)
		end
		if spec.crenels ~= false and k % 2 == 0 then
			add(
				path,
				{ name = "Merlon", mat = spec.mat, transparency = hideTop },
				{ chord, 2.5, t },
				{ px, c[2] + h + 1.25, pz },
				rr
			)
		end
	end
	add(path, {
		name = "TowerFloor",
		mat = spec.mat,
		shape = "Cylinder",
		rot = { 0, 0, 90 },
		-- (the top floor is the roof, or under a cone its underside: decoration with it)
		collide = spec.roofCollide ~= false,
		transparency = hideTop,
	}, { 1, R * 2, R * 2 }, { c[1], c[2] + h - 0.5, c[3] })
	if spec.mesh then
		local rt = meshReg[spec.mesh]
		if not rt then
			err(path .. ".mesh", `no world mesh "{spec.mesh}" — make it: lune run kit world meshes`)
		else
			-- the mesh's fighting top (meshTop studs) lands on the tower's top; its door (local +X) faces door.angle
			local kT = h / (spec.meshTop or 27.7)
			local doorAngle = if spec.door and type(spec.door.angle) == "number" then spec.door.angle else 0
			placeMesh(path, spec.mesh, c[1], c[2], c[3], rt.size[2] * kT, -doorAngle, false, spec.mat)
			local rr_ = spec.roofMesh and meshReg[spec.roofMesh]
			if spec.roofMesh and not rr_ then
				err(path .. ".roofMesh", `no world mesh "{spec.roofMesh}"`)
			elseif rr_ then
				placeMesh(
					path,
					spec.roofMesh,
					c[1],
					c[2] + (spec.meshRoofAt or 28) * kT,
					c[3],
					rr_.size[2] * kT,
					0,
					false,
					spec.roofMat or spec.mat
				)
			end
		end
	elseif spec.roof == "cone" then -- an eight-sided spire: four crossed prisms over a short eave ring
		local bw = (R + t) * 2.3
		add(path, {
			name = "Eave",
			mat = spec.roofMat or spec.mat,
			shape = "Cylinder",
			rot = { 0, 0, 90 },
			collide = spec.roofCollide ~= false,
		}, { 1, bw, bw }, { c[1], c[2] + h + 0.5, c[3] })
		for _, yaw in { 0, 45, 90, 135 } do
			prism(
				path,
				{ name = "Roof", mat = spec.roofMat or spec.mat, collide = spec.roofCollide ~= false },
				c[1],
				c[2] + h + 1,
				c[3],
				bw * 0.16,
				R * 2,
				bw,
				yaw
			)
		end
	end
	return true
end

function M.bridge(ctx: any, path: string, spec: any): boolean?
	local add, fits = ctx.add, ctx.fits
	-- { from: [x, z], to: [x, z], y: deck top, width, thickness?, mat, arches?: n, pierDepth?, rails?: true }
	local fx, fz, tx, tz = spec.from[1], spec.from[2], spec.to[1], spec.to[2]
	local dx, dz = tx - fx, tz - fz
	local len = math.sqrt(dx * dx + dz * dz)
	local y, w, th = spec.y or 0, spec.width or 8, spec.thickness or 2
	local r = WorldMath.rotation({ 0, math.deg(math.atan2(-dz, dx)), 0 })
	local mx, mz = (fx + tx) / 2, (fz + tz) / 2
	add(path, { name = "Deck", mat = spec.mat, sink = false }, { len, th, w }, { mx, y - th / 2, mz }, r)
	local n = spec.arches or 3
	local depth = spec.pierDepth or 14
	for k = 0, n do
		local f = k / n
		local px, pz = fx + dx * f, fz + dz * f
		add(
			path,
			{ name = "Pier", mat = spec.mat, sink = false },
			{ 4, depth, w + 1 },
			{ px, y - th - depth / 2, pz },
			r
		)
	end
	for k = 0, n - 1 do -- each arch: three stepped blocks under the deck read as a curve from afar
		local span = len / n
		for j = 1, 3 do
			local f = (k + 0.5) / n
			local cx, cz = fx + dx * f, fz + dz * f
			local ww = span * (1 - j * 0.28)
			add(
				path,
				{ name = "Arch", mat = spec.mat, sink = false },
				{ ww, 1.2, w },
				{ cx, y - th - 1.2 * j + 0.6, cz },
				r
			)
		end
	end
	if spec.rails ~= false then
		-- the R6 rail: 3 studs over the deck (it was 2.2 - "a rail at the knee"); the bridge claims it for the sheet
		local railH = if type(spec.railHeight) == "number" then spec.railHeight else 3
		for _, side in { -1, 1 } do
			local ox, oz = -dz / len * side * (w / 2 - 0.5), dx / len * side * (w / 2 - 0.5)
			add(
				path,
				{ name = "Rail", mat = spec.mat, sink = false },
				{ len, railH, 1 },
				{ mx + ox, y + railH / 2, mz + oz },
				r
			)
		end
		table.insert(fits, {
			kind = "rail",
			name = `{spec.name or "bridge"} rails`,
			size = { len, railH, 1 },
			pos = { mx, y + railH / 2, mz },
			path = path,
		})
	end
	return true
end

function M.arch(ctx: any, path: string, spec: any): boolean?
	local add = ctx.add
	-- { pos: [x, y, z] (the opening's centre at its floor), span: opening width, height: where the curve
	--   starts, depth: thickness through, pier: pier width, yaw, stones?: 9, mat, keystone?: mat } — a round
	--   arch: two piers and a ring of stones around a semicircle, the middle one a keystone
	local p = spec.pos or { 0, 0, 0 }
	local span, hgt = spec.span or 8, spec.height or 10
	local dep, pw = spec.depth or 3, spec.pier or 2.5
	local yaw = spec.yaw or 0
	local r = WorldMath.rotation({ 0, yaw, 0 })
	local function at(lx: number, ly: number): { number }
		return { p[1] + r[1][1] * lx, p[2] + ly, p[3] + r[3][1] * lx }
	end
	for _, sgn in { -1, 1 } do
		add(path, { name = "Pier", mat = spec.mat }, { pw, hgt, dep }, at(sgn * (span / 2 + pw / 2), hgt / 2), r)
	end
	local n = spec.stones or 9
	local R = span / 2 + pw / 2
	for k = 0, n - 1 do
		local th = (k + 0.5) / n * math.pi
		local key = k == math.floor(n / 2)
		local len = math.pi * R / n * (if key then 1.25 else 1.04)
		add(
			path,
			{
				name = if key then "Keystone" else "Voussoir",
				mat = if key then (spec.keystone or spec.mat) else spec.mat,
				sink = false,
			},
			{ len, pw * (if key then 1.25 else 1), dep * (if key then 1.08 else 1) },
			at(math.cos(th) * R, hgt + math.sin(th) * R),
			WorldMath.rotation({ 0, yaw, math.deg(th) + 90 })
		)
	end
	return true
end

function M.city(ctx: any, path: string, spec: any): boolean?
	local add, groundAt, palette = ctx.add, ctx.groundAt, ctx.palette
	-- { center: [x, y, z], area: [w, d], block: [bw, bd] (one city block), street: width, heights: [lo, hi],
	--   mat, matAlt?, glass: mat (window bands), signs?: [mat, ...] (neon boards), plaza?: [[x, z, r]] (kept
	--   open), seed, ground } — blocks of buildings between streets: each block split into 1-3 buildings,
	--   each with a roof ledge, bands of lit windows on its street faces and now and then a neon sign
	local rnd = lcg(spec.seed or 1)
	local c, area = spec.center or { 0, 0, 0 }, spec.area or { 300, 300 }
	local bw, bd = (spec.block or { 60, 60 })[1], (spec.block or { 60, 60 })[2]
	local st = spec.street or 14
	local hl, hh = (spec.heights or { 16, 60 })[1], (spec.heights or { 16, 60 })[2]
	local nx = math.max(1, math.floor((area[1] + st) / (bw + st)))
	local nz = math.max(1, math.floor((area[2] + st) / (bd + st)))
	local x0 = c[1] - (nx * bw + (nx - 1) * st) / 2
	local z0 = c[3] - (nz * bd + (nz - 1) * st) / 2
	local function inPlaza(x: number, z: number, pad: number): boolean
		for _, pz in spec.plaza or {} do
			if (x - pz[1]) ^ 2 + (z - pz[2]) ^ 2 < (pz[3] + pad) ^ 2 then
				return true
			end
		end
		return false
	end
	local made = 0
	for ix = 0, nx - 1 do
		for iz = 0, nz - 1 do
			local bx, bz = x0 + ix * (bw + st), z0 + iz * (bd + st)
			if spec.sidewalk and not inPlaza(bx + bw / 2, bz + bd / 2, math.max(bw, bd) / 2) then
				local sb = if spec.ground == true then (groundAt(bx + bw / 2, bz + bd / 2) or c[2]) else c[2]
				add(
					path,
					{ name = "Sidewalk", mat = spec.sidewalk, sink = false, backdrop = spec.backdrop },
					{ bw + 4, 0.5, bd + 4 },
					{
						bx + bw / 2,
						sb + 0.25,
						bz + bd / 2,
					}
				)
			end
			-- split the block along its longer side into 1-3 lots
			local splits = 1 + math.floor(rnd() * 3)
			local alongX = bw >= bd
			for k = 1, splits do
				local f0, f1 = (k - 1) / splits, k / splits
				local lx0 = if alongX then bx + bw * f0 else bx
				local lx1 = if alongX then bx + bw * f1 else bx + bw
				local lz0 = if alongX then bz else bz + bd * f0
				local lz1 = if alongX then bz + bd else bz + bd * f1
				local gap = 1.5 -- an alley between lots
				lx0, lx1, lz0, lz1 = lx0 + gap, lx1 - gap, lz0 + gap, lz1 - gap
				local cx, cz = (lx0 + lx1) / 2, (lz0 + lz1) / 2
				local w, d = lx1 - lx0, lz1 - lz0
				if w < 6 or d < 6 or inPlaza(cx, cz, math.max(w, d) / 2) then
					continue
				end
				local base = if spec.ground == true then (groundAt(cx, cz) or c[2]) else c[2]
				local h = hl + (hh - hl) * rnd() ^ 1.6
				local m = if spec.matAlt and rnd() < 0.4 then spec.matAlt else spec.mat
				add(
					path,
					{ name = "Building", mat = m, backdrop = spec.backdrop, collide = spec.backdrop ~= true },
					{ w, h + 4, d },
					{ cx, base + h / 2 - 2, cz }
				)
				add(path, {
					name = "Ledge",
					mat = m,
					sink = false,
					backdrop = spec.backdrop,
					collide = spec.backdrop ~= true,
				}, { w + 1, 1, d + 1 }, { cx, base + h + 0.5, cz })
				-- window bands on the long faces: thin glowing strips every floor
				if spec.glass then
					local floors = math.floor((h - 4) / 4.5)
					for fl = 1, floors do
						if rnd() < 0.82 then
							local y = base + 2 + fl * 4.5
							local lit = if rnd() < 0.55 then spec.glass else (spec.glassDark or spec.glass)
							for _, side in { -1, 1 } do
								if alongX then
									add(path, {
										name = "Windows",
										mat = lit,
										collide = false,
										sink = false,
										backdrop = spec.backdrop,
									}, { w * 0.86, 1.6, 0.2 }, {
										cx,
										y,
										cz + side * (d / 2 + 0.1),
									})
								else
									add(path, {
										name = "Windows",
										mat = lit,
										collide = false,
										sink = false,
										backdrop = spec.backdrop,
									}, { 0.2, 1.6, d * 0.86 }, {
										cx + side * (w / 2 + 0.1),
										y,
										cz,
									})
								end
							end
						end
					end
				end
				-- a vertical neon sign hanging off a corner, now and then
				-- (an alongX block's middle lots face alleys on both X sides: no sign there)
				local streetSide = if not alongX
					then (if rnd() < 0.5 then -1 else 1)
					elseif k == 1 then -1
					elseif k == splits then 1
					else 0
				if streetSide ~= 0 and spec.signs and #spec.signs > 0 and rnd() < 0.45 and h > 20 then
					local sm = spec.signs[math.floor(rnd() * #spec.signs) + 1]
					local sh = math.min(h * 0.45, 18)
					local sx = if streetSide < 0 then lx0 - 0.3 else lx1 + 0.3 -- flush on the wall
					add(path, {
						name = "Sign",
						mat = sm,
						collide = false,
						backdrop = spec.backdrop,
						sink = false,
						light = {
							color = (palette[sm] and palette[sm].color) or { 255, 120, 200 },
							range = 18,
							brightness = 1.6,
						},
					}, { 0.6, sh, 3.2 }, { sx, base + h - sh / 2 - 2, cz })
				end
				made += 1
			end
		end
	end
	if made == 0 then
		warn(path, "city: no lot fitted (area, block, plaza)")
	end
	return true
end

function M.ziggurat(ctx: any, path: string, spec: any): boolean?
	local add, prism = ctx.add, ctx.prism
	-- { center: [x, y, z], base: [w, d], tiers: 5, tierHeight: 8, shrink: 0.78, mat, stair: "S" | "N" | "E" | "W",
	--   stairMat?, shrine?: { mat, roofMat }, ground } — a stepped temple pyramid: tiers narrowing upward, one
	--   grand stair up the middle of a face (steps of 1 stud), a shrine on the summit
	local c = spec.center or { 0, 0, 0 }
	local w, d = (spec.base or { 80, 80 })[1], (spec.base or { 80, 80 })[2]
	local tiers, th, shrink = spec.tiers or 5, spec.tierHeight or 8, spec.shrink or 0.78
	local y = c[2]
	local tw, td = w, d
	for _ = 1, tiers do
		add(path, { name = "Tier", mat = spec.mat }, { tw, th, td }, { c[1], y + th / 2, c[3] })
		-- a ledge band where the next tier sits (shadow line)
		add(path, { name = "TierLip", mat = spec.stairMat or spec.mat, sink = false }, { tw + 1, 0.8, td + 1 }, {
			c[1],
			y + th - 0.4,
			c[3],
		})
		y += th
		tw, td = tw * shrink, td * shrink
	end
	local H = tiers * th
	local side = spec.stair or "S"
	local dir = ({ S = { 0, 1 }, N = { 0, -1 }, E = { 1, 0 }, W = { -1, 0 } })[side] or { 0, 1 }
	local reach = if dir[1] ~= 0 then w / 2 else d / 2
	local steps = math.ceil(H / 1)
	local stepRun = (reach - (if dir[1] ~= 0 then tw else td) / 2 + 2) / steps
	local sw = spec.stairWidth or math.min(w, d) * 0.18
	for k = 1, steps do
		local h = k * (H / steps)
		local out = reach + 2 - (k - 0.5) * stepRun
		local sx, sz = c[1] + dir[1] * out, c[3] + dir[2] * out
		add(
			path,
			{ name = "Stair", mat = spec.stairMat or spec.mat },
			if dir[1] ~= 0 then { stepRun + 0.05, h, sw } else { sw, h, stepRun + 0.05 },
			{ sx, c[2] + h / 2, sz }
		)
	end
	if spec.shrine then
		local sh = spec.shrine
		local sw2, sd2 = tw / shrink * 0.6, td / shrink * 0.6
		local sy = c[2] + H
		for _, o in { { -1, -1 }, { 1, -1 }, { 1, 1 }, { -1, 1 } } do
			add(path, { name = "ShrinePillar", mat = sh.mat or spec.mat }, { 2, 9, 2 }, {
				c[1] + o[1] * (sw2 / 2 - 1),
				sy + 4.5,
				c[3] + o[2] * (sd2 / 2 - 1),
			})
		end
		add(
			path,
			{ name = "ShrineRoof", mat = sh.roofMat or sh.mat or spec.mat, sink = false },
			{ sw2 + 2, 2, sd2 + 2 },
			{
				c[1],
				sy + 10,
				c[3],
			}
		)
		prism(
			path,
			{ name = "ShrineCap", mat = sh.roofMat or sh.mat or spec.mat },
			c[1],
			sy + 11,
			c[3],
			sw2 * 0.5,
			5,
			sd2 + 2,
			0
		)
		if sh.glow then
			add(path, {
				name = "Relic",
				mat = sh.glow,
				shape = "Ball",
				collide = false,
				light = { color = { 120, 255, 200 }, range = 30, brightness = 3 },
			}, { 2.2, 2.2, 2.2 }, { c[1], sy + 2.5, c[3] })
		end
	end
	return true
end

M.HANDLERS = {
	building = M.building,
	room = M.room,
	wall = M.wall,
	floor = M.floor,
	stairs = M.stairs,
	arch = M.arch,
	ruin = M.ruin,
	tower = M.tower,
	bridge = M.bridge,
	ziggurat = M.ziggurat,
	city = M.city,
	truss_bridge = DetailKit.truss_bridge,
	console_bank = DetailKit.console_bank,
	vitrine = DetailKit.vitrine,
}

function M.handle(ctx: any, kind: string, path: string, spec: any): boolean?
	local fn = M.HANDLERS[kind]
	if not fn then
		return nil
	end
	return fn(ctx, path, spec)
end

return M
