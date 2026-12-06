-- steps_layout.luau — layout, roads, props, and placement step handlers extracted from kit/lib/world.luau:
-- path, row, palisade, ring, grid, crosswalk, story, grace, spawn, fit, breakable, decal, mesh, tiles.
local serde = require("@lune/serde")

local Curve = require("../../lib/worldcurve")
local Decal = require("../../lib/worlddecal")
local Environment = require("../../lib/environment")
local Junction = require("../../lib/worldjunction")
local Prefab = require("../../lib/worldprefab")
local RoadBed = require("../../../src/kit/RoadBed")
local StreetDresser = require("./street_dresser")
local TerrainField = require("./terrain_field")
local Wfc = require("../../lib/worldwfc")
local WorldMath = require("./math")

local lcg = WorldMath.lcg

local M = {}

local function dressPathSegments(ctx: any, path: string, spec: any, pts: { { number } }, width: number, y: number)
	if spec.dressing ~= true and type(spec.dressing) ~= "table" then
		return
	end
	local cfg = if type(spec.dressing) == "table" then spec.dressing else {}
	local segments: { StreetDresser.StreetSegment } = {}
	for k = 1, #pts - 1 do
		local a, b = pts[k], pts[k + 1]
		local segY = y
		if spec.ground == true then
			segY = (ctx.groundAt((a[1] + b[1]) / 2, (a[2] + b[2]) / 2) or 0) + y
		end
		table.insert(segments, {
			name = `{spec.name or "Path"}_{k}`,
			from = { a[1], a[2] },
			to = { b[1], b[2] },
			width = width,
			y = segY,
			doors = cfg.doors,
		})
	end
	if #segments == 0 then
		return
	end
	local dressed = StreetDresser.dress(segments, {
		style = cfg.style or spec.style,
		seed = cfg.seed or spec.seed,
		footpathWidth = cfg.footpathWidth,
	})
	for _, sp in dressed.parts do
		ctx.add(path, {
			name = sp.name,
			material = sp.material,
			color = sp.color,
			collide = sp.collide,
			query = sp.canQuery,
			touch = sp.canTouch,
			castShadow = sp.castShadow,
			sink = false,
			attributes = {
				KitRole = sp.role,
				KitCluster = sp.cluster,
				KitStyle = sp.style,
				KitPropMesh = sp.propMesh,
				KitComposite = sp.composite,
			},
		}, sp.size, sp.pos, sp.rot)
	end
end

function M.ring(ctx: any, path: string, spec: any): boolean?
	local add, err = ctx.add, ctx.err
	local c, n = spec.center, spec.segments or 16
	local gapCount = spec.gaps or 0
	if n < 3 then
		err(path .. ".segments", "a ring needs at least 3 segments")
		return false
	end
	if gapCount < 0 or gapCount >= n then
		err(path .. ".gaps", `gaps must be 0..{n - 1} (with {n} segments, {gapCount} gaps removes the whole ring)`)
		return false
	end
	-- spread the gaps evenly: gap k replaces segment floor(k * n / gaps)
	local isGap: { [number]: boolean } = {}
	for k = 0, gapCount - 1 do
		isGap[math.floor(k * n / gapCount)] = true
	end
	-- segment length that closes the OUTER corners (inner edge then overlaps slightly, which is hidden)
	local chord = 2 * (spec.radius + spec.thickness / 2) * math.sin(math.pi / n)
	for k = 0, n - 1 do
		if isGap[k] then
			continue
		end
		local a = (k + 0.5) * 2 * math.pi / n
		local yaw = -math.deg(a) - 90 -- local +X tangent to the circle (Ry maps X to (cos, 0, -sin))
		add(path, { name = "RingWall", mat = spec.mat }, { chord, spec.height, spec.thickness }, {
			c[1] + math.cos(a) * spec.radius,
			c[2] + spec.height / 2,
			c[3] + math.sin(a) * spec.radius,
		}, WorldMath.rotation({ 0, yaw, 0 }))
	end
	return true
end

function M.grid(ctx: any, path: string, spec: any): boolean?
	local add = ctx.add
	local o, cnt, sp, pt = spec.origin, spec.count, spec.spacing, spec.part
	for ix = 0, cnt[1] - 1 do
		for iz = 0, cnt[2] - 1 do
			add(path, pt, pt.size, { o[1] + ix * sp[1], o[2] + pt.size[2] / 2, o[3] + iz * sp[2] })
		end
	end
	return true
end

function M.tiles(ctx: any, path: string, spec: any): boolean?
	local add, err, tileLayouts = ctx.add, ctx.err, ctx.tileLayouts
	-- A PLACE LAID OUT OF TILES THAT FIT (kit/lib/worldwfc.luau: wave function collapse): a grid filled with
	-- the set's tiles so that the words on two sides that touch are the same; each tile's parts set down
	-- in its cell, turned with it
	local wrong = Wfc.problems(spec)
	for _, p in wrong do
		err(path, p)
	end
	if #wrong == 0 then
		local laid, tries = Wfc.solve(spec)
		if not laid then
			err(path, `tiles: {tries}`)
		else
			local c, cell = spec.center, spec.cell
			local nx, nz = spec.grid[1], spec.grid[2]
			local count: { [string]: number } = {}
			for ti = 1, nx do
				for tj = 1, nz do
					local way = laid[ti][tj]
					local t = spec.set.tiles[way.tile]
					count[t.name] = (count[t.name] or 0) + 1
					local cx = c[1] - nx * cell / 2 + (ti - 0.5) * cell
					local cz = c[3] - nz * cell / 2 + (tj - 0.5) * cell
					-- (a quarter turn clockwise seen from above is a yaw of -90)
					local rot = WorldMath.turnMatrix(-90 * way.turn)
					for _, q in t.parts do
						local x, z = Wfc.turned(q.pos[1], q.pos[3], way.turn)
						add(
							path,
							{ name = q.name or t.name, mat = q.mat },
							{ q.size[1], q.size[2], q.size[3] },
							{ cx + x, c[2] + q.pos[2], cz + z },
							rot
						)
					end
				end
			end
			table.insert(
				tileLayouts,
				{ name = spec.name or path, cells = nx * nz, count = count, tries = tries, grid = laid }
			)
		end
	end
	return true
end

function M.decal(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, parts, palette, opts, groundAt =
		ctx.add, ctx.err, ctx.warn, ctx.parts, ctx.palette, ctx.opts, ctx.groundAt
	local decalsLaid, decalsWaiting, decalsAt, stepPlace =
		ctx.decalsLaid, ctx.decalsWaiting, ctx.decalsAt, ctx.stepPlace
	-- DECALS ON WALLS AND FLOORS (kit/lib/worlddecal.luau): a picture made by `kit world decal`, laid on a
	-- face that is there. Each is a thin unseen part just off the face with a Decal on its outward side
	local wrong = Decal.problems(spec)
	for _, p in wrong do
		err(path, p)
	end
	if #wrong == 0 then
		local boxes = {}
		for _, q in parts do
			-- (a face a decal can lie on: a block that stands square - not turned, not round - solid and seen)
			local square = q.shape == nil or q.shape == "Block"
			for a = 1, 3 do
				for c = 1, 3 do
					local v = math.abs(q.rot[a][c])
					square = square and (v < 1e-6 or math.abs(v - 1) < 1e-6)
				end
			end
			if square and q.collide and q.transparency < 1 and not q.backdrop then
				local half = {}
				for a = 1, 3 do
					half[a] = math.abs(q.rot[a][1]) * q.size[1] / 2
						+ math.abs(q.rot[a][2]) * q.size[2] / 2
						+ math.abs(q.rot[a][3]) * q.size[3] / 2
				end
				table.insert(boxes, { pos = q.pos, half = half })
			end
		end
		local read = if type(opts) == "table" and type(opts.decals) == "function" then opts.decals else Decal.read
		local known: { [string]: any } = {}
		local placed, waiting, floating = 0, 0, 0
		local laid = Decal.lay(spec)
		if stepPlace then
			-- IN A PREFAB: the walls of its prefab that were built before it stand where they will stand
			-- (each step is moved before the next begins), so the decal is moved FIRST and judged there -
			-- its place, and the side it looks toward; and it is not moved again
			ctx.clearPlacing()
			local moved = {}
			for _, d in laid do
				local x, y, z, deg = Prefab.moved(stepPlace.moves, d.at[1], d.at[2], d.at[3])
				local f = Decal.FACING[d.facing]
				local nx, nz = Prefab.turn(f.normal[1], f.normal[3], 0, 0, deg)
				local side = if deg % 90 == 0 then Decal.facingOf(math.round(nx), f.normal[2], math.round(nz)) else nil
				if not side then
					err(
						path,
						`a decal in a prefab turned {deg} degrees in all: a decal lies on a face that stands square (quarter turns only)`
					)
					moved = {}
					break
				end
				-- (on a floor a quarter turn changes which way its width runs)
				local size = d.size
				if f.normal[2] ~= 0 and deg % 180 ~= 0 then
					size = { d.size[2], d.size[1] }
				end
				table.insert(moved, { name = d.name, at = { x, y, z }, size = size, facing = side })
			end
			laid = moved
		end
		if next(palette) == nil then
			err(path, 'a decal needs the blueprint to have a "palette" (any entry: its unseen part is made of one)')
			laid = {}
		end
		for _, d in laid do
			local spot = `{d.facing}:{d.at[1]}:{d.at[2]}:{d.at[3]}`
			if decalsAt[spot] then
				err(
					path,
					`two decals lie on one spot ({d.at[1]}, {d.at[2]}, {d.at[3]}) looking {d.facing}: they would flicker through each other`
				)
			end
			decalsAt[spot] = true
			if known[d.name] == nil then
				local record, id = read(d.name)
				known[d.name] = { record = record, id = id }
				if record == nil then
					err(
						path,
						`no decal "{d.name}" - make it: lune run kit world decal {d.name} --kind leak|stain|crack|moss|soot`
					)
				elseif record == false then
					err(
						path,
						`the decal "{d.name}" has no record that can be read (its .decal.json is damaged) - make it again: lune run kit world decal {d.name} --kind ...`
					)
				elseif id == nil and not decalsWaiting[d.name] then
					decalsWaiting[d.name] = true
					warn(
						path,
						`the decal "{d.name}" is not uploaded: it is left out of the game until its picture is uploaded and its id stands in the project's ids file as decals.{d.name} (kit upload does not take decals yet)`
					)
				end
			end
			local k = known[d.name]
			if type(k.record) == "table" then
				-- (the picture's own tint under the step's: what it comes to must not read as blood either)
				local made = k.record.tint
				if
					spec.tint
					and type(made) == "table"
					and type(made[1]) == "number"
					and type(made[2]) == "number"
					and type(made[3]) == "number"
					and Decal.bloody(
						made[1] * spec.tint[1] / 255,
						made[2] * spec.tint[2] / 255,
						made[3] * spec.tint[3] / 255
					)
				then
					err(
						path,
						`the decal "{d.name}" under this "tint" reads as blood: not laid (no blood or gore in this kit)`
					)
					continue
				end
				local why = Decal.lies(d, boxes, groundAt(d.at[1], d.at[3]))
				if why then
					floating += 1
					if floating <= 3 then
						err(
							path,
							`a decal lies on nothing at ({d.at[1]}, {d.at[2]}, {d.at[3]}): {why} (build the wall before the decal)`
						)
					end
				elseif k.id == nil then
					waiting += 1
				else
					local size, pos, face = Decal.part(d)
					local part = add(path, { name = `Decal_{d.name}`, mat = next(palette), sink = false }, size, pos)
					if part then
						part.transparency = 1
						part.collide = false
						part.query = false
						part.castShadow = false
						part.children = {
							{
								kind = "decal",
								id = k.id,
								face = face,
								transparency = spec.transparency,
								tint = spec.tint,
							},
						}
						placed += 1
					else
						-- (the compiler drops a part that stands wholly under the land: said, never silent)
						err(
							path,
							`a decal at ({d.at[1]}, {d.at[2]}, {d.at[3]}) lies under the land: it would not be seen`
						)
					end
				end
			end
		end
		if floating > 3 then
			err(path, `{floating} decals of this step lie on nothing in all`)
		end
		table.insert(decalsLaid, { name = path, laid = #laid, placed = placed, waiting = waiting, floating = floating })
	end
	return true
end

function M.path(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, bp, parts, paints, roadLines, groundOps =
		ctx.add, ctx.err, ctx.warn, ctx.bp, ctx.parts, ctx.paints, ctx.roadLines, ctx.groundOps
	local bedsOf, bedsLaid, junctionsLaid, groundAt = ctx.bedsOf, ctx.bedsLaid, ctx.junctionsLaid, ctx.groundAt
	local junctionsOf, junctionPlanes, junctionLaid, routedRoad, curved =
		ctx.junctionsOf, ctx.junctionPlanes, ctx.junctionLaid, ctx.routedRoad, ctx.curved
	-- { points: [[x, z], ...], y: top, width, thickness?, mat, curb?: { height, width, mat } }
	local pts, y, w = spec.points, spec.y or 0, spec.width or 8
	local th = spec.thickness or 0.4
	if type(pts) ~= "table" or #pts < 2 then
		err(path, "path needs at least 2 points [[x, z], ...]")
		return false
	end
	local painted = if spec.worn ~= nil then (spec.wornWidth or w * 1.6) else w
	table.insert(roadLines, { points = pts, r = math.max(w, painted) / 2 + 3 })
	if spec.bed ~= nil and spec.bed ~= false and spec.ground ~= true then
		err(path .. ".bed", 'a "bed" is cut into the land: it is for a path with "ground": true')
	end
	if spec.ground == true and spec.bed ~= nil and spec.bed ~= false then
		-- A BED (the owner's W-R07): the road's own line through the land, never steeper than its grade; the
		-- land is cut down to it and filled up to it, and comes back to itself over a shoulder. Laid BEFORE
		-- the road's pieces and its worn trail, so both lie on the graded land - and so does every later step
		local b = if spec.bed == true then {} else spec.bed
		local grade = if type(b) == "table" then b.grade else nil
		if grade == nil and type(spec.route) == "table" then
			grade = spec.route.grade
		end
		local shoulder = if type(b) == "table" and b.shoulder ~= nil then b.shoulder else 10
		if type(b) ~= "table" then
			err(path .. ".bed", '"bed" is true or { "grade": 0.15, "shoulder": 10 }')
		elseif type(grade) ~= "number" or grade ~= grade or grade <= 0 or grade > 1 then
			err(
				path .. ".bed",
				'a bed needs its "grade" (the steepest it may climb, rise over run: over 0, 1 at most; a routed road hands on its own)'
			)
		elseif type(shoulder) ~= "number" or shoulder ~= shoulder or shoulder < 2 or shoulder > 64 then
			err(path .. ".bed", 'a bed\'s "shoulder" is 2 to 64 studs')
		elseif w + 2 > 64 then
			err(path .. ".bed", "a road over 62 studs wide takes no bed")
		else
			-- (the ground op the road lies on: the one its first point stands on; a road that leaves it has
			-- no land to be cut into there)
			local index: number? = nil
			for gi, g in groundOps do
				if
					index == nil
					and math.abs(pts[1][1] - g.center[1]) <= g.size[1] / 2
					and math.abs(pts[1][2] - g.center[3]) <= g.size[2] / 2
				then
					index = gi
				end
			end
			local made, why = nil, "the road's first point stands on no land"
			local higher: { number }? = nil -- (a place on the road where another ground stands higher)
			if index then
				local g = groundOps[index]
				made, why = RoadBed.profile(pts, function(x: number, z: number): number?
					if math.abs(x - g.center[1]) > g.size[1] / 2 or math.abs(z - g.center[3]) > g.size[2] / 2 then
						return nil
					end
					local h = TerrainField.groundHeight(g, x, z)
					-- (the land a body walks is the highest ground there: a bed cut into one ground under
					-- another would lie buried)
					local top = groundAt(x, z)
					if higher == nil and top ~= nil and top > h + 1e-6 then
						higher = { x, z }
					end
					return h
				end, grade, nil, w / 2 + 1)
			end
			if made and higher then
				err(
					path .. ".bed",
					`no bed: where this road runs ([{math.floor(higher[1] + 0.5)}, {math.floor(higher[2] + 0.5)}]) another ground stands higher than the one its bed would be cut into - a bed is cut into one ground: lay the road on one, or let the other have no land there`
				)
			elseif not made or not index then
				err(path .. ".bed", `no bed: {why}`)
			else
				-- (a copy of the op: the blueprint's own table is never written on)
				local old = groundOps[index]
				local g = table.clone(old)
				groundOps[index] = g
				local bed = { points = made.points, width = w + 2, shoulder = shoulder }
				g.beds = if g.beds then table.clone(g.beds) else {}
				table.insert(g.beds, bed)
				bedsOf[index] = bedsOf[index] or {}
				table.insert(bedsOf[index], bed)
				-- (the game's record of its land is one string of about 200,000 characters in all)
				ctx.bedChars += #serde.encode("json", bed)
				if ctx.bedChars > ctx.config.BED_CHARS then
					err(
						path .. ".bed",
						`the roads' beds come to {ctx.bedChars} characters in the game's record of its land ({ctx.config.BED_CHARS} at most: it holds about 200,000 in all) - fewer or shorter roads with beds`
					)
				end
				local record = {
					name = spec.name or path,
					grade = grade,
					steepest = RoadBed.steepest(made.points),
					cut = made.cut,
					fill = made.fill,
					length = made.length,
					loop = made.loop,
				}
				table.insert(bedsLaid, record)
				if routedRoad then
					-- (a routed road is measured on its bed: that is where its pieces lie)
					routedRoad.steepest = record.steepest
					routedRoad.bed = true
				end
				local depth = math.max(made.cut, made.fill)
				-- (a side falls by the smoothstep's steepest, 1.5 times the depth over the shoulder: past one, it
				-- stands steeper than 45 degrees - at the road's sides and round its ends alike)
				if depth * 1.5 > shoulder and depth <= 24 then
					warn(
						path .. ".bed",
						`this bed's sides stand steeper than 45 degrees at its deepest ({math.floor(depth + 0.5)} studs of cut or fill, at the road's edge or on its line, over a shoulder of {shoulder}): a "shoulder" of {math.ceil(
							depth * 1.5
						)} or more makes a bank, not a wall`
					)
				end
				if made.cut > 24 or made.fill > 24 then
					warn(
						path .. ".bed",
						`this bed cuts {math.floor(made.cut + 0.5)} studs into the land and fills {math.floor(
							made.fill + 0.5
						)} at its most: a tunnel, a bridge or a way round may be what is meant (a "route" finds one)`
					)
				end
				-- what was built BEFORE the road stands on the land as it was: where the bed moved it by more
				-- than a stud, it now floats or is buried - said
				local moved, firstMoved = 0, nil
				for _, q in parts do
					if
						not q.backdrop
						and math.abs(q.pos[1] - g.center[1]) <= g.size[1] / 2
						and math.abs(q.pos[3] - g.center[3]) <= g.size[2] / 2
					then
						local before = TerrainField.groundHeight(old, q.pos[1], q.pos[3])
						local after = TerrainField.groundHeight(g, q.pos[1], q.pos[3])
						if math.abs(after - before) > 1 then
							moved += 1
							firstMoved = firstMoved or q
						end
					end
				end
				if firstMoved then
					warn(
						path .. ".bed",
						`{moved} part(s) built before this road stand where its bed moved the land by more than a stud (the first: "{firstMoved.name}" at [{math.floor(
							firstMoved.pos[1] + 0.5
						)}, {math.floor(firstMoved.pos[3] + 0.5)}]): they stand on the land as it was, floating or buried - lay the road before them`
					)
				end
			end
		end
	end
	if spec.ground == true then
		-- a road over the terrain: short pieces, each tilted from ground to ground (y = height above it).
		-- "worn": "<terrain material>" also wears a trail INTO the land (wider than the road, ragged at the
		-- edge in the viewer); "parts": false = only the trail (a dirt path, no stones)
		if spec.worn ~= nil then
			if not Environment.MATERIALS[spec.worn] then
				err(path .. ".worn", `unknown terrain material "{tostring(spec.worn)}"`)
			else
				local stroke = { material = spec.worn, width = spec.wornWidth or w * 1.6, points = {} }
				for k = 1, #pts - 1 do
					local a, b = pts[k], pts[k + 1]
					local len = math.sqrt((b[1] - a[1]) ^ 2 + (b[2] - a[2]) ^ 2)
					local n = math.max(1, math.ceil(len / 4))
					for j = 0, n - (if k < #pts - 1 then 1 else 0) do
						local f = j / n
						local x, z = a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f
						table.insert(stroke.points, { x, groundAt(x, z) or 0, z })
					end
				end
				table.insert(paints, stroke)
			end
		end
		local stairSaid = false -- (a road too steep for R6 steps is said once, not at every stretch)
		-- (on by default; the worlds built before them keep their ramps and level planks unless they say
		-- "stairs": true / "bank": true - ctx.config.ROAD_V3_BEFORE)
		local before = ctx.config.ROAD_V3_BEFORE[tostring(bp.name)] == true
		local stairsOn = if spec.stairs == nil then not before else spec.stairs == true
		local bankOn = if spec.bank == nil then not before else spec.bank == true
		-- (where it meets other roads: cut at each pad's rim, its ends on the pad's plane - kit/lib/worldjunction.luau)
		local myNodes = junctionsOf[ctx.stepIndex] or {}
		local function planeOf(nd: Junction.Node): { number }?
			if junctionPlanes[nd] == nil then
				junctionPlanes[nd] = Junction.plane(nd, groundAt, ctx.config.ROAD_BANK_MAX) or false
			end
			local pl = junctionPlanes[nd]
			return if pl then pl else nil
		end
		local function landY(x: number, z: number): number
			for _, nd in myNodes do
				local pl = planeOf(nd)
				if pl and (x - nd.x) ^ 2 + (z - nd.z) ^ 2 <= (nd.r + 0.01) ^ 2 then
					return Junction.height(nd, pl, x, z)
				end
			end
			return groundAt(x, z) or 0
		end
		local runs = if #myNodes > 0 then Junction.cut(pts, myNodes, w) else { pts }
		for _, line in runs do
			local laid = line
			for k = 1, if spec.parts == false then 0 else #laid - 1 do
				local a, b = laid[k], laid[k + 1]
				local len = math.sqrt((b[1] - a[1]) ^ 2 + (b[2] - a[2]) ^ 2)
				local n = math.max(1, math.ceil(len / 6))
				for j = 0, n - 1 do
					local f0, f1 = j / n, (j + 1) / n
					local x0, z0 = a[1] + (b[1] - a[1]) * f0, a[2] + (b[2] - a[2]) * f0
					local x1, z1 = a[1] + (b[1] - a[1]) * f1, a[2] + (b[2] - a[2]) * f1
					local y0 = landY(x0, z0) + y
					local y1 = landY(x1, z1) + y
					local d = { x1 - x0, y1 - y0, z1 - z0 }
					local l3 = math.sqrt(d[1] ^ 2 + d[2] ^ 2 + d[3] ^ 2)
					local flat = math.sqrt(d[1] ^ 2 + d[3] ^ 2)
					local pitch = math.deg(math.atan2(math.abs(d[2]), math.max(flat, 1e-6)))
					if stairsOn and pitch > ctx.config.ROAD_STAIR_DEG and flat > 0.5 then
						-- STONE STEPS (LIMITATIONS_FIXES_V3.md stage E.3: "stone stairs > 16 deg"): a stretch
						-- steeper than a cart climbs is a flight - treads about a stud apart in height (the r6
						-- step), each a block from its tread down to the stretch's foot, square to the road
						local rises = math.max(1, math.floor(math.abs(d[2]) / ctx.config.ROAD_STAIR_RISE + 0.5))
						local run = flat / rises
						local foot = math.min(y0, y1) - th
						local r = WorldMath.alongX({ d[1], 0, d[3] })
						for st = 1, rises do
							local top = if d[2] >= 0 then y0 + d[2] * st / rises else y0 + d[2] * (st - 1) / rises
							local mid = (st - 0.5) / rises
							add(path, { name = "Step", mat = spec.mat }, { run + 0.05, top - foot, w }, {
								x0 + d[1] * mid,
								(top + foot) / 2,
								z0 + d[3] * mid,
							}, r)
						end
						if run < ctx.config.ROAD_STAIR_RUN and not stairSaid then
							stairSaid = true
							warn(
								path,
								`this road climbs {math.floor(pitch + 0.5)} degrees on the land: its steps are {math.floor(
									run * 10 + 0.5
								) / 10} studs deep, under an R6 stair's {ctx.config.ROAD_STAIR_RUN} - a gentler line (a "route" with its "grade") or a bed`
							)
						end
					else
						-- BANKED with the land across it (V3 stage E.3: "banked roads"): a piece rolls about its own
						-- line to the land's fall from one side to the other, up to ROAD_BANK_MAX degrees - a level
						-- plank on a hillside stood in the air on its low side and in the land on its high one
						local rot = WorldMath.alongX(d)
						local zx, zz = rot[1][3], rot[3][3]
						local roll: number? = nil
						if bankOn then
							local mx, mz = (x0 + x1) / 2, (z0 + z1) / 2
							local hi = groundAt(mx + zx * w / 2, mz + zz * w / 2)
							local lo = groundAt(mx - zx * w / 2, mz - zz * w / 2)
							if hi and lo then
								local cap = math.rad(ctx.config.ROAD_BANK_MAX)
								roll = math.clamp(math.atan((hi - lo) / w), -cap, cap)
							end
						end
						-- (near a junction the roll goes over to the pad's: the slope of its plane across this road -
						-- all of it at the piece's end nearest the rim, none an EASE past it)
						if #myNodes > 0 then
							local t0, n0 = Junction.ease(myNodes, x0, z0)
							local t1, n1 = Junction.ease(myNodes, x1, z1)
							local t, nd = t0, n0
							if t1 ~= nil and (t == nil or t1 < t) then
								t, nd = t1, n1
							end
							local pl = if nd then planeOf(nd) else nil
							if t ~= nil and pl then
								roll = Junction.roll(pl, d[1], d[3], zx, zz) * (1 - t) + (roll or 0) * t
							end
						end
						if roll ~= nil and roll ~= 0 then
							local c, sn = math.cos(roll), math.sin(roll)
							for row = 1, 3 do
								local yy, zz2 = rot[row][2], rot[row][3]
								rot[row][2] = yy * c - zz2 * sn
								rot[row][3] = zz2 * c + yy * sn
							end
						end
						add(path, { name = "Road", mat = spec.mat }, { l3 + 0.8, th, w }, {
							(x0 + x1) / 2,
							(y0 + y1) / 2 - th / 2,
							(z0 + z1) / 2,
						}, rot)
					end
				end
			end
		end
		-- the PAD of each junction (laid once, by the first road that reaches it): a disc in the plane that fits
		-- the land round it, its top Junction.LIFT over the roads' ends, its foot a stud down in the land
		for _, nd in myNodes do
			if junctionLaid[nd] or spec.parts == false then
				continue
			end
			junctionLaid[nd] = true
			local pl = planeOf(nd)
			if not pl then
				warn(
					path,
					`a junction at [{math.floor(nd.x + 0.5)}, {math.floor(nd.z + 0.5)}] has no land all round it: no pad`
				)
				continue
			end
			local nl = math.sqrt(pl[1] ^ 2 + 1 + pl[2] ^ 2)
			local up = { -pl[1] / nl, 1 / nl, -pl[2] / nl }
			local tall = Junction.LIFT + th + 1
			local topY = pl[3] + y + Junction.LIFT
			add(path, { name = "Junction", mat = spec.mat, shape = "Cylinder" }, { tall, nd.r * 2, nd.r * 2 }, {
				nd.x - up[1] * tall / 2,
				topY - up[2] * tall / 2,
				nd.z - up[3] * tall / 2,
			}, WorldMath.alongX(up))
			table.insert(junctionsLaid, {
				name = spec.name or path,
				kind = nd.kind,
				at = { nd.x, nd.z },
				radius = nd.r,
				arms = #nd.arms,
				tilt = math.deg(math.atan(math.sqrt(pl[1] ^ 2 + pl[2] ^ 2))),
			})
		end
		dressPathSegments(ctx, path, spec, pts, w, y)
		return true
	end
	for k = 1, #pts - 1 do
		local a, b = pts[k], pts[k + 1]
		local dx, dz = b[1] - a[1], b[2] - a[2]
		local len = math.sqrt(dx * dx + dz * dz)
		if len <= 0 then
			continue
		end
		local r = WorldMath.rotation({ 0, math.deg(math.atan2(-dz, dx)), 0 })
		local mx, mz = (a[1] + b[1]) / 2, (a[2] + b[2]) / 2
		-- a curved path's pieces meet at an angle: each runs past a joint by what that joint's OWN angle opens
		-- at the path's rim (never past the path's typed ends), and six pieces in a row lie each a hair lower
		-- than the last (two tops in one plane would flicker where they lap; on a tight bend several lap)
		local l0, l1, dip = 0, 0, 0
		if curved then
			local function lapOf(at: number, half: number): number
				if at <= 1 or at >= #pts then
					return 0
				end
				local d = math.min(Curve.turn(pts[at - 1], pts[at], pts[at + 1]), 120)
				return half * math.tan(math.rad(d) / 2) + 0.02
			end
			l0, l1 = lapOf(k, w / 2), lapOf(k + 1, w / 2)
			dip = (k % ctx.config.PATH_LEVELS) * 0.01
			mx, mz = mx + dx / len * (l1 - l0) / 2, mz + dz / len * (l1 - l0) / 2
		end
		add(path, { name = "Path", mat = spec.mat }, { len + l0 + l1, th, w }, { mx, y - th / 2 - dip, mz }, r)
		local curb = spec.curb
		if curb then
			for _, side in { -1, 1 } do
				-- the curb sits just outside the path's edge, perpendicular offset in the ground plane
				local ox, oz =
					-dz / len * side * (w / 2 + (curb.width or 1) / 2),
					dx / len * side * (w / 2 + (curb.width or 1) / 2)
				add(path, { name = "Curb", mat = curb.mat or spec.mat }, {
					-- (a curb stands farther out than the rim: it laps by its own reach, and dips with its piece)
					len + (l0 + l1) * (1 + 2 * (curb.width or 1) / w),
					curb.height or 0.6,
					curb.width or 1,
				}, { mx + ox, y + (curb.height or 0.6) / 2 - th - dip, mz + oz }, r)
			end
		end
		if k < #pts - 1 and not curved then -- a square pad on the joint so turns have no wedge-shaped hole
			add(path, { name = "PathJoint", mat = spec.mat }, { w, th, w }, { b[1], y - th / 2, b[2] })
		end
	end
	dressPathSegments(ctx, path, spec, pts, w, y)
	return true
end

function M.breakable(ctx: any, path: string, spec: any): boolean?
	local add = ctx.add
	-- a part the combat code may break: tagged KitBreakable (+ KitHealth) for the game to read
	local part = add(path, spec, spec.size or {}, spec.pos or { 0, 0, 0 })
	if part then
		part.attributes = { KitBreakable = true, KitHealth = spec.health or 50 }
	end
	return true
end

function M.mesh(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, palette, meshReg, placeMesh, pointsOn, onMeshes =
		ctx.add, ctx.err, ctx.warn, ctx.palette, ctx.meshReg, ctx.placeMesh, ctx.pointsOn, ctx.onMeshes
	-- one world mesh (kit world meshes) at pos: { mesh, pos: [x, y, z], height? (its own), yaw?, collide?, mat? }
	local r = meshReg[spec.mesh or ""]
	if not r then
		err(path .. ".mesh", `no world mesh "{tostring(spec.mesh)}" — make it: lune run kit world meshes`)
	elseif
		r.scan
		and spec.height ~= nil
		and spec.resize ~= true
		and math.abs(spec.height / math.max(r.size[2], 0.01) - 1) > ctx.config.SCAN_SPREAD
	then
		err(
			path .. ".height",
			`"{spec.mesh}" is a scanned real thing, {string.format("%.1f", r.size[2])} studs tall ({r.scan.metres} m along its {r.scan.axis}): a height of {spec.height} is not its size - leave "height" out, or write "resize": true to change it on purpose`
		)
	else
		local p = spec.pos or { 0, 0, 0 }
		placeMesh(
			path,
			spec.mesh,
			p[1],
			p[2],
			p[3],
			spec.height or r.size[2],
			spec.yaw or 0,
			spec.collide == true,
			spec.mat,
			spec.resize == true
		)
		-- THINGS SET DOWN ON ITS SURFACE ("on": { "points", "part": { "size", "mat" }, "sink"?, "share"?,
		-- "seed"?, "turn"?, "collide"? }): one part on every point Geometry Nodes scattered over the mesh, its
		-- foot on the surface and its up along the surface's normal - moss on a cliff's ledges, ivy on a
		-- wall's face, barnacles under an arch. The points are the MESH'S (its own space): they are scaled
		-- and turned with it
		local on = spec.on
		if on ~= nil and on ~= false then
			local wrong: { string } = {}
			if type(on) ~= "table" then
				wrong = { ' is { "points": "<name>", "part": { "size": [x, y, z], "mat": "<palette>" } }' }
				on = {}
			end
			local known = {
				points = true,
				part = true,
				sink = true,
				share = true,
				seed = true,
				turn = true,
				collide = true,
			}
			for word in on do
				if not known[word] then
					table.insert(
						wrong,
						`.{tostring(word)} is not a word it knows (points, part, sink, share, seed, turn, collide)`
					)
				end
			end
			local function finite(v: any): boolean
				return type(v) == "number" and v == v and math.abs(v) ~= math.huge
			end
			local part = on.part
			local size = if type(part) == "table" then part.size else nil
			if
				type(size) ~= "table"
				or #size ~= 3
				or not (finite(size[1]) and finite(size[2]) and finite(size[3]))
				or math.min(size[1], size[2], size[3]) < 0.05
				or math.max(size[1], size[2], size[3]) > 64
				or type(part.mat) ~= "string"
			then
				table.insert(
					wrong,
					'.part is { "size": [x, y, z] (0.05 to 64 studs each; y stands along the surface\'s normal), "mat": a palette entry }'
				)
			end
			for word in if type(part) == "table" then part else {} do
				if word ~= "size" and word ~= "mat" then
					table.insert(wrong, `.part.{tostring(word)} is not a word a piece knows (size, mat)`)
				end
			end
			if type(on.points) ~= "string" or on.points == "" then
				table.insert(
					wrong,
					".points is the name the points were made as (kit world scatter-on <mesh> --as <name>)"
				)
			end
			if
				on.sink ~= nil
				and (
					not finite(on.sink)
					or on.sink < 0
					or (type(size) == "table" and finite(size[2]) and on.sink > size[2])
				)
			then
				table.insert(wrong, ".sink is how deep a piece sits in the surface, 0 to its own height")
			end
			if on.share ~= nil and (not finite(on.share) or on.share <= 0 or on.share > 1) then
				table.insert(wrong, ".share is the share of the points that take a piece, over 0 to 1")
			end
			if on.seed ~= nil and (not finite(on.seed) or on.seed % 1 ~= 0 or on.seed < 0 or on.seed > 65535) then
				table.insert(wrong, ".seed is a whole number 0 to 65535")
			end
			for _, word in { "turn", "collide" } do
				if on[word] ~= nil and type(on[word]) ~= "boolean" then
					table.insert(wrong, `.{word} is true or false`)
				end
			end
			if type(part) == "table" and type(part.mat) == "string" and type(palette[part.mat]) ~= "table" then
				-- (said once here: not once a point by every piece that would be made of it)
				table.insert(wrong, `.part.mat: unknown palette entry "{part.mat}"`)
			end
			if r.parts then
				table.insert(
					wrong,
					": this mesh is several meshes placed together (an imported asset); points are made on one mesh"
				)
			end
			for _, w in wrong do
				err(path .. ".on", `a mesh's "on"{w}`)
			end
			local data = if #wrong == 0 then pointsOn(spec.mesh, on.points) else nil
			if #wrong > 0 then
				data = nil
			elseif type(data) ~= "table" or type(data.points) ~= "table" then
				err(
					path .. ".on",
					`no points "{on.points}" on the mesh "{spec.mesh}" - make them: lune run kit world scatter-on {spec.mesh} --as {on.points} --gap 3 --facing up`
				)
				data = nil
			else
				-- THE POINTS ARE THIS BUILD'S OF THE MESH: the same count of triangles and the same box (a mesh
				-- made again is another surface; one made larger with as many triangles is too). Points that
				-- do not say both are not trusted
				local same = type(data.tris) == "number" and data.tris == r.tris
				local boxed = type(data.min) == "table" and type(data.size) == "table"
				for k = 1, 3 do
					same = same
						and boxed
						and finite(data.min[k])
						and finite(data.size[k])
						and math.abs(data.min[k] - r.min[k]) <= 0.01
						and math.abs(data.size[k] - r.size[k]) <= 0.01
				end
				local listed = 0
				for _ in data.points do
					listed += 1
				end
				if not same then
					err(
						path .. ".on",
						`the points "{on.points}" were made on another build of "{spec.mesh}" (they say {tostring(
							data.tris
						)} triangles in a box of {if boxed then table.concat(data.size, " x ") else "no size"}; the mesh has {tostring(
							r.tris
						)} in {table.concat(r.size, " x ")}) - make them again: lune run kit world scatter-on {spec.mesh} --as {on.points} ...`
					)
					data = nil
				elseif listed ~= #data.points or listed == 0 then
					err(path .. ".on", `the points "{on.points}" are no list of points`)
					data = nil
				elseif #data.points > 4000 then
					err(path .. ".on", `{#data.points} points: over 4000 pieces on one mesh`)
					data = nil
				end
			end
			-- (every point is looked at before any piece is set down: half a scatter is not built)
			for at, q in if data then data.points else {} do
				local pos, n = if type(q) == "table" then q.pos else nil, if type(q) == "table" then q.normal else nil
				if
					type(pos) ~= "table"
					or type(n) ~= "table"
					or not (finite(pos[1]) and finite(pos[2]) and finite(pos[3]))
					or not (finite(n[1]) and finite(n[2]) and finite(n[3]))
					or n[1] ^ 2 + n[2] ^ 2 + n[3] ^ 2 < 1e-6
				then
					err(path .. ".on", `point {at} of "{on.points}" is not \{ "pos": [x, y, z], "normal": [x, y, z] }`)
					data = nil
					break
				end
				-- (a point is ON the mesh: inside its box, to half a stud)
				local inside = true
				for k = 1, 3 do
					inside = inside and pos[k] >= r.min[k] - 0.5 and pos[k] <= r.min[k] + r.size[k] + 0.5
				end
				if not inside then
					err(path .. ".on", `point {at} of "{on.points}" lies outside the mesh "{spec.mesh}"`)
					data = nil
					break
				end
			end
			if data then
				local k = (spec.height or r.size[2]) / math.max(r.size[2], 0.01)
				local a = math.rad(spec.yaw or 0)
				local ca, sa = math.cos(a), math.sin(a)
				local rnd = lcg(on.seed or 1)
				local sink = on.sink or 0
				local placed = 0
				for _, q in data.points do
					local keep, spin = rnd(), rnd() -- (drawn for every point: a share keeps the others where they are)
					local pos, n = q.pos, q.normal
					if keep < (on.share or 1) then
						-- the point and its normal, scaled and turned with the mesh
						local wx = p[1] + (pos[1] * ca + pos[3] * sa) * k
						local wy = p[2] + pos[2] * k
						local wz = p[3] + (-pos[1] * sa + pos[3] * ca) * k
						local len = math.sqrt(n[1] ^ 2 + n[2] ^ 2 + n[3] ^ 2)
						local nx, ny, nz = (n[1] * ca + n[3] * sa) / len, n[2] / len, (-n[1] * sa + n[3] * ca) / len
						-- a side way u across the normal (level where the surface is not), turned about the normal
						-- by chance; w = u x n: the piece's X, Y, Z are u, n, w
						local ux, uy, uz = nz, 0, -nx -- (up x n)
						local ul = math.sqrt(ux * ux + uz * uz)
						if ul < 1e-6 then
							ux, uy, uz = 1, 0, 0
						else
							ux, uz = ux / ul, uz / ul
						end
						if on.turn ~= false then
							local t = spin * 2 * math.pi
							-- (n x u, the other side way)
							local vx, vy, vz = ny * uz - nz * uy, nz * ux - nx * uz, nx * uy - ny * ux
							ux, uy, uz =
								ux * math.cos(t) + vx * math.sin(t),
								uy * math.cos(t) + vy * math.sin(t),
								uz * math.cos(t) + vz * math.sin(t)
						end
						local wwx, wwy, wwz = uy * nz - uz * ny, uz * nx - ux * nz, ux * ny - uy * nx
						local lift = size[2] / 2 - sink
						local piece = add(
							path,
							{ name = "On", mat = part.mat, collide = on.collide == true, sink = false },
							{ size[1], size[2], size[3] },
							{ wx + nx * lift, wy + ny * lift, wz + nz * lift },
							{ { ux, nx, wwx }, { uy, ny, wwy }, { uz, nz, wwz } }
						)
						if piece then
							placed += 1
						end
					end
				end
				table.insert(onMeshes, {
					name = spec.name or path,
					mesh = spec.mesh,
					points = #data.points,
					placed = placed,
					gap = if finite(data.gap) then data.gap * k else nil,
				})
			end
		end
	end
	return true
end

function M.grace(ctx: any, path: string, spec: any): boolean?
	local add = ctx.add
	-- a Site of Grace: a golden light hovering over the ground (light + rising motes), walk-through
	local p = spec.pos or { 0, 0, 0 }
	add(path, {
		name = spec.name or "Grace",
		mat = spec.mat,
		shape = "Ball",
		collide = false,
		transparency = 0.45,
		light = { color = { 255, 196, 92 }, range = 22, brightness = 2.5 },
		particles = "grace_motes",
	}, { 0.6, 0.6, 0.6 }, { p[1], p[2] + 1.6, p[3] }) -- (a small flicker, as in the source: a big neon ball blooms over the view)
	add(
		path,
		{ name = "GraceStone", mat = spec.stone or spec.mat, rot = { 0, 20, 0 } },
		{ 2.4, 0.8, 2 },
		{ p[1], p[2] + 0.4, p[3] }
	)
	return true
end

function M.story(ctx: any, path: string, spec: any): boolean?
	local add, err, palette, groundAt = ctx.add, ctx.err, ctx.palette, ctx.groundAt
	-- { kind: "camp" | "battle" | "cart", center: [x, 0, z], ground: true, seed, yaw?, mats?: { wood, cloth,
	--   stone, metal, fire, scorch } } — SET DRESSING THAT TELLS A STORY (AAA gap W7): a small scene placed by
	--   rule round its anchor, every prop on its own ground. Primitives for now (meshes: the modular kit, W3)
	local rnd = lcg(spec.seed or 1)
	local c = spec.center or { 0, 0, 0 }
	local m = spec.mats or {}
	local function pal(role: string, fallback: string): string
		if type(m[role]) == "string" then
			return m[role]
		end
		return if palette[role] then role else fallback
	end
	local wood, cloth = pal("wood", spec.mat or next(palette)), pal("cloth", spec.mat or next(palette))
	local stone, metal = pal("stone", spec.mat or next(palette)), pal("metal", spec.mat or next(palette))
	local yaw0 = spec.yaw or rnd() * 360
	local function at(dx: number, dz: number): (number, number, number)
		local a = math.rad(yaw0)
		local x = c[1] + dx * math.cos(a) + dz * math.sin(a)
		local z = c[3] - dx * math.sin(a) + dz * math.cos(a)
		local gy = if spec.ground == true then groundAt(x, z) or c[2] else c[2]
		return x, gy, z
	end
	local function prop(
		name: string,
		pm: string,
		size: { number },
		dx: number,
		dz: number,
		lift: number,
		rot: { number }?,
		extra: any?
	)
		local x, gy, z = at(dx, dz)
		local s = { name = name, mat = pm, sink = false }
		for k, v in extra or {} do
			s[k] = v
		end
		add(path, s, size, { x, gy + lift, z }, WorldMath.rotation(rot or { 0, yaw0 + (rnd() - 0.5) * 40, 0 }))
	end
	local story = spec.kind or "camp"
	if story == "camp" then
		for k = 0, 9 do -- the fire ring
			local a = k / 10 * 2 * math.pi
			prop("RingStone", stone, { 1.2, 0.8, 1.2 }, math.cos(a) * 2.6, math.sin(a) * 2.6, 0.3)
		end
		prop("Fire", pal("fire", wood), { 1.6, 1, 1.6 }, 0, 0, 0.5, { 0, 0, 0 }, {
			collide = false,
			particles = "embers",
			light = { color = { 255, 140, 60 }, range = 24, brightness = 2.5 },
		})
		for k = 0, 2 do -- logs to sit on, round the fire
			local a = (k / 3) * 2 * math.pi + 0.4
			prop(
				"Log",
				wood,
				{ 5, 1.2, 1.2 },
				math.cos(a) * 6,
				math.sin(a) * 6,
				0.6,
				{ 0, math.deg(-a) + 90 + yaw0, 0 },
				{
					shape = "Cylinder",
				}
			)
		end
		for k = 0, 1 do -- bedrolls
			prop("Bedroll", cloth, { 2.4, 0.5, 6 }, -9 + k * 3.2, 7, 0.25, nil, { collide = false })
		end
		-- an A-frame tent: two cloth slopes back to back
		local tx, tz = 9, 8
		prop("Tent", cloth, { 7, 6, 4.2 }, tx, tz - 2.1, 3, { 0, yaw0, 0 }, { shape = "Wedge" })
		prop("Tent", cloth, { 7, 6, 4.2 }, tx, tz + 2.1, 3, { 0, yaw0 + 180, 0 }, { shape = "Wedge" })
		prop("Crate", wood, { 3, 3, 3 }, 11, -4, 1.5)
		prop("Crate", wood, { 2.4, 2.4, 2.4 }, 12.5, -1.4, 1.2)
	elseif story == "battle" then
		for _ = 1, 7 do -- broken blades and spears stuck in the ground at angles
			local dx, dz = (rnd() - 0.5) * 30, (rnd() - 0.5) * 30
			local len = 3 + rnd() * 4
			prop("Blade", metal, { 0.3, len, 0.8 }, dx, dz, len * 0.35, {
				(rnd() - 0.5) * 50,
				rnd() * 360,
				(rnd() - 0.5) * 50,
			})
		end
		for _ = 1, 4 do -- fallen shields
			prop("Shield", wood, { 0.4, 3.6, 3.6 }, (rnd() - 0.5) * 28, (rnd() - 0.5) * 28, 0.3, {
				0,
				rnd() * 360,
				85,
			}, { shape = "Cylinder" })
		end
		for _ = 1, 3 do -- scorched earth where the fires burned
			prop(
				"Scorch",
				pal("scorch", stone),
				{ 6 + rnd() * 4, 0.1, 6 + rnd() * 4 },
				(rnd() - 0.5) * 24,
				(rnd() - 0.5) * 24,
				0.05,
				nil,
				{
					collide = false,
				}
			)
		end
		for _ = 1, 6 do -- debris
			prop(
				"Debris",
				stone,
				{ 1 + rnd() * 1.5, 0.8 + rnd(), 1 + rnd() * 1.5 },
				(rnd() - 0.5) * 30,
				(rnd() - 0.5) * 30,
				0.4
			)
		end
	elseif story == "cart" then
		prop("CartBed", wood, { 5, 1.2, 9 }, 0, 0, 2.4, { 6, yaw0, -8 }) -- (tilted: a wheel is gone)
		for _, w in { { -2.9, -3 }, { 2.9, -3 }, { -2.9, 3 } } do
			prop("Wheel", wood, { 0.6, 3.6, 3.6 }, w[1], w[2], 1.6, { 0, yaw0, 0 }, { shape = "Cylinder" })
		end
		prop("Wheel", wood, { 0.6, 3.6, 3.6 }, 6, 6, 0.35, { 0, yaw0 + 30, 90 }, { shape = "Cylinder" }) -- (the lost one)
		for _ = 1, 4 do -- the load, spilled
			local big = rnd() < 0.5
			prop(
				if big then "Crate" else "Sack",
				if big then wood else cloth,
				if big then { 2.6, 2.6, 2.6 } else { 2.2, 1.6, 2.6 },
				3 + rnd() * 6,
				-4 + rnd() * 8,
				if big then 1.3 else 0.8
			)
		end
	else
		err(path .. ".kind", 'story kind is "camp" | "battle" | "cart"')
	end
	return true
end

function M.crosswalk(ctx: any, path: string, spec: any): boolean?
	local add, err, groundAt = ctx.add, ctx.err, ctx.groundAt
	-- { from: [x, z], to: [x, z], width: 10, stripe: 1.2, gap: 1.2, y: 0.05, mat, ground } — zebra stripes
	-- across a road: each stripe a thin slab crossing the from -> to line
	local fx, fz, tx, tz = spec.from[1], spec.from[2], spec.to[1], spec.to[2]
	local dx, dz = tx - fx, tz - fz
	local len = math.sqrt(dx * dx + dz * dz)
	if len < 0.5 then
		err(path, "crosswalk needs from != to")
		return false
	end
	local stripe, gap, w = spec.stripe or 1.2, spec.gap or 1.2, spec.width or 10
	local r = WorldMath.rotation({ 0, math.deg(math.atan2(-dz, dx)), 0 })
	local at = stripe / 2
	while at <= len - stripe / 2 do
		local x, z = fx + dx / len * at, fz + dz / len * at
		local base = if spec.ground == true then (groundAt(x, z) or 0) else 0
		add(path, { name = "Stripe", mat = spec.mat, sink = false }, { stripe, 0.12, w }, {
			x,
			base + (spec.y or 0.05),
			z,
		}, r)
		at += stripe + gap
	end
	return true
end

function M.row(ctx: any, path: string, spec: any): boolean?
	local add, err, groundAt = ctx.add, ctx.err, ctx.groundAt
	-- { points: [[x, z], ...], every: 24, side?: 6 (offset to the right of the line; negative = left),
	--   item: "lamp" | { part spec }, mat, light?: mat (lamp head), color?: [r, g, b], ground } — things set out
	--   along a line: street lamps (pole, arm, glowing head + light), bollards, posts
	local pts = spec.points
	if type(pts) ~= "table" or #pts < 2 then
		err(path, "row needs at least 2 points [[x, z], ...]")
		return false
	end
	-- a lamp only where it has a reason: the owner on the District (2026-10-28) "I hate the fact that you added a
	-- lamp everywhere" - a row of lamps defaults to 90 studs apart (a lamp every 24 was that street); other
	-- items (bollards, posts) keep 24. kit world check fails a new world whose lamps crowd (worldcheck lamp_density)
	local every = spec.every or (if spec.item == "lamp" then 90 else 24)
	local side = spec.side or 0
	local walked = 0
	for k = 1, #pts - 1 do
		local a, b = pts[k], pts[k + 1]
		local dx, dz = b[1] - a[1], b[2] - a[2]
		local len = math.sqrt(dx * dx + dz * dz)
		if len < 0.01 then
			continue
		end
		local nxs, nzs = -dz / len, dx / len -- right-hand normal
		local d = (every - walked % every) % every
		local last = k == #pts - 1
		while d < len or (last and d <= len) do -- (a corner belongs to the next segment)
			local x = a[1] + dx / len * d + nxs * side
			local z = a[2] + dz / len * d + nzs * side
			local base = if spec.ground == true then (groundAt(x, z) or 0) else (spec.y or 0)
			if spec.item == "lamp" then
				local hgt = spec.height or 12
				add(
					path,
					{ name = "LampPole", mat = spec.mat, sink = false },
					{ 0.5, hgt, 0.5 },
					{ x, base + hgt / 2, z }
				)
				local toward = if side >= 0 then -1 else 1 -- the arm reaches back over the road
				local ax, az = x + nxs * 1.6 * toward, z + nzs * 1.6 * toward
				add(path, { name = "LampArm", mat = spec.mat, sink = false }, { 0.3, 0.3, 1.9 }, {
					(x + ax) / 2,
					base + hgt - 0.2,
					(z + az) / 2,
				}, WorldMath.rotation({ 0, math.deg(math.atan2(nxs, nzs)), 0 }))
				add(path, {
					name = "LampHead",
					mat = spec.light or spec.mat,
					collide = false,
					sink = false,
					light = {
						color = spec.color or { 255, 214, 160 },
						range = spec.range or 22,
						brightness = 2,
					},
				}, { 1, 0.5, 1 }, { ax, base + hgt - 0.6, az })
			elseif type(spec.item) == "table" then
				local s = table.clone(spec.item)
				s.sink = false
				local sz = s.size or { 1, 1, 1 }
				add(path, s, sz, { x, base + sz[2] / 2, z })
			end
			d += every
		end
		walked += len
	end
	return true
end

function M.palisade(ctx: any, path: string, spec: any): boolean?
	local add, err, groundAt = ctx.add, ctx.err, ctx.groundAt
	-- { points: [[x, z], ...], height, radius?: 1.2, mat, gaps?: [{ at, width }] (studs along the line), seed,
	--   ground } — a wall of upright logs, each standing on the land, heights uneven
	local pts = spec.points
	if type(pts) ~= "table" or #pts < 2 then
		err(path, "palisade needs at least 2 points [[x, z], ...]")
		return false
	end
	local rnd = lcg(spec.seed or 1)
	local r, hgt = spec.radius or 1.2, spec.height or 12
	local spacing = r * 1.96
	local walked = 0
	for k = 1, #pts - 1 do
		local a, b = pts[k], pts[k + 1]
		local len = math.sqrt((b[1] - a[1]) ^ 2 + (b[2] - a[2]) ^ 2)
		if len < 0.01 then -- a repeated point: nothing to walk
			continue
		end
		local d = (spacing - walked % spacing) % spacing
		while d <= len do
			local along = walked + d
			local open = false
			for _, g in spec.gaps or {} do
				if math.abs(along - g.at) < (g.width or 8) / 2 then
					open = true
				end
			end
			if not open then
				local x, z = a[1] + (b[1] - a[1]) * d / len, a[2] + (b[2] - a[2]) * d / len
				local base = if spec.ground == true then (groundAt(x, z) or 0) else (spec.y or 0)
				local h = hgt * (0.86 + rnd() * 0.28)
				add(
					path,
					{ name = "Log", mat = spec.mat, shape = "Cylinder" },
					{ h + 2, r * 2 * (0.9 + rnd() * 0.2), r * 2 },
					{ x, base + h / 2 - 1, z },
					WorldMath.rotation({ (rnd() - 0.5) * 4, rnd() * 360, 90 })
				)
			end
			d += spacing
		end
		walked += len
	end
	return true
end

function M.spawn(ctx: any, path: string, spec: any): boolean?
	local add, palette = ctx.add, ctx.palette
	local p = spec.pos
	local part = add(path, { name = "Spawn", mat = spec.mat or next(palette) }, { 6, 1, 6 }, { p[1], p[2] + 0.5, p[3] })
	if part then
		part.class = "SpawnLocation"
		part.spawn = true
	end
	return true
end

function M.fit(ctx: any, path: string, spec: any): boolean?
	local err, fits = ctx.err, ctx.fits
	-- { "fit": { kind, name?, size?: [w, h, d], pos: [x, y, z], from?: [x, z], to?: [x, z], ... } }: a claim only
	-- (no part): kit world check holds it to the scale sheet and, for an alley / street / run wall, MEASURES it.
	-- An alley / street on sloping ground adds "ground": [its floor's height at from, at to] and, where the
	-- hill climbs across it, "cross": studs up for every stud to its left: its width is then read in a band
	-- that follows the floor's plane (a town on a slope writes both: kit/lib/worldtown.luau)
	if type(spec.kind) ~= "string" or type(spec.pos) ~= "table" then
		err(path, '"fit" needs kind + pos (and size, or from / to)')
	else
		local f = table.clone(spec)
		f.path = path
		table.insert(fits, f)
	end
	return true
end

M.HANDLERS = {
	path = M.path,
	row = M.row,
	palisade = M.palisade,
	ring = M.ring,
	grid = M.grid,
	crosswalk = M.crosswalk,
	story = M.story,
	grace = M.grace,
	spawn = M.spawn,
	fit = M.fit,
	breakable = M.breakable,
	decal = M.decal,
	mesh = M.mesh,
	tiles = M.tiles,
}

function M.handle(ctx: any, kind: string, path: string, spec: any): boolean?
	local fn = M.HANDLERS[kind]
	if not fn then
		return nil
	end
	return fn(ctx, path, spec)
end

return M
