-- steps_nature.luau — natural & environmental step handlers extracted from kit/lib/world.luau:
-- tree, forest, rocks, cliffs, peak, horizon, fog, falls, scatter, cover.
local Eco = require("../../lib/worldecosystem")
local Fog = require("../../lib/worldfog")
local Scatter = require("../../lib/worldscatter")
local TerrainField = require("./terrain_field")
local WorldMath = require("./math")

local lcg = WorldMath.lcg

local M = {}

local function buildTree(ctx: any, path: string, spec: any)
	local add, between, prism = ctx.add, ctx.between, ctx.prism
	-- { pos: [x, y, z], height, style: "oak" | "dead" | "golden" | "erd", seed, trunk: mat, leaves: mat,
	--   radius?, spread? } — a procedural tree: a leaning, tapering trunk, branches from its upper part,
	-- canopy clusters at the branch tips. "golden" glows (Neon canopy + light + falling leaves); "erd" is a
	-- colossal backdrop of twisting trunk strands under a golden dome (never collides, not analysed).
	local rnd = lcg(spec.seed or 1)
	local style = spec.style or "oak"
	local H = spec.height or 30
	local base = spec.pos or { 0, 0, 0 }
	if style == "bush" then
		-- undergrowth: 3 low overlapping clumps
		for k = 1, 3 do
			local a = rnd() * math.pi * 2
			local d = if k == 1 then 0 else H * 0.35
			local rr = H * (0.42 + rnd() * 0.2)
			add(
				path,
				{ name = "Canopy", mat = spec.leaves, shape = "Ball", collide = false },
				{ rr * 2, rr * 2, rr * 2 },
				{
					base[1] + math.cos(a) * d,
					base[2] + rr * 0.55,
					base[3] + math.sin(a) * d,
				}
			)
		end
		return
	end
	if style == "fern" then
		-- a ground fern: 7 fronds radiating from the ground, arching out and down (no trunk)
		for k = 1, 7 do
			local a = k / 7 * 360 + rnd() * 30
			local len = H * (0.8 + rnd() * 0.4)
			local r = WorldMath.rotation({ 0, a, 18 + rnd() * 14 })
			add(path, { name = "Frond", mat = spec.leaves, collide = false }, { len, 0.2, H * 0.22 }, {
				base[1] + r[1][1] * len / 2,
				base[2] + r[2][1] * len / 2 + 0.2,
				base[3] + r[3][1] * len / 2,
			}, r)
		end
		return
	end
	if style == "jungle" then
		-- a jungle giant: a tall straight trunk on buttress roots, a wide flat crown of clusters, vines hanging
		local rt = H * 0.035
		between(
			path,
			{ name = "Trunk", mat = spec.trunk },
			{ base[1], base[2] - 1, base[3] },
			{ base[1], base[2] + H * 0.8, base[3] },
			rt
		)
		for k = 1, 4 do -- buttresses: thin slabs flaring out at the foot
			local a = k / 4 * 360 + rnd() * 30
			local r = WorldMath.rotation({ 0, a, 0 })
			local L = H * 0.12
			add(path, { name = "Buttress", mat = spec.trunk, shape = "Wedge" }, { 0.6, H * 0.14, L }, {
				base[1] + r[1][3] * (rt + L / 2),
				base[2] + H * 0.07 - 0.5,
				base[3] + r[3][3] * (rt + L / 2),
			}, WorldMath.rotation({ 0, a + 180, 0 }))
		end
		local top = base[2] + H * 0.74
		local cr = H * 0.2
		local tips = {}
		for k = 1, 9 do
			local a = rnd() * math.pi * 2
			local d = if k == 1 then 0 else cr * (0.9 + rnd() * 0.9)
			local p = { base[1] + math.cos(a) * d, top + (rnd() - 0.3) * cr * 0.5, base[3] + math.sin(a) * d }
			local rr = cr * (0.7 + rnd() * 0.5)
			add(
				path,
				{ name = "Canopy", mat = spec.leaves, shape = "Ball", collide = false },
				{ rr * 2, rr * 2, rr * 2 },
				p
			)
			table.insert(tips, p)
		end
		for _ = 1, 3 do -- vines from the crown
			local t = tips[1 + math.floor(rnd() * #tips)]
			local len = H * (0.3 + rnd() * 0.35)
			local vx, vz = t[1] + (rnd() - 0.5) * cr, t[3] + (rnd() - 0.5) * cr
			add(
				path,
				{ name = "Vine", mat = spec.vine or spec.leaves, shape = "Cylinder", collide = false },
				{ len, 0.35, 0.35 },
				{
					vx,
					t[2] - cr * 0.4 - len / 2,
					vz,
				},
				WorldMath.rotation({ 0, 0, 90 })
			)
		end
		return
	end
	if style == "palm" then
		-- a palm: a trunk of 5 segments bending one way, a crown of 8 long fronds drooping outward
		local bendYaw = rnd() * math.pi * 2
		local bend = 0.1 + rnd() * 0.12
		local p = { base[1], base[2] - 1, base[3] }
		for k = 1, 5 do
			local t = k / 5
			local q = {
				base[1] + math.cos(bendYaw) * bend * H * t * t,
				base[2] + H * t,
				base[3] + math.sin(bendYaw) * bend * H * t * t,
			}
			between(path, { name = "Trunk", mat = spec.trunk }, p, q, H * (0.032 - 0.01 * t))
			p = q
		end
		for k = 1, 8 do
			local a = k / 8 * 360 + rnd() * 20
			local len = H * (0.42 + rnd() * 0.12)
			local droop = 22 + rnd() * 18
			local r = WorldMath.rotation({ 0, a, -droop })
			add(path, { name = "Frond", mat = spec.leaves, collide = false }, { len, 0.35, H * 0.07 }, {
				p[1] + r[1][1] * len / 2,
				p[2] + r[2][1] * len / 2,
				p[3] + r[3][1] * len / 2,
			}, r)
		end
		return
	end
	if style == "pine" then
		-- a conifer: a straight tapering trunk and 3-5 stacked tiers, each two short crossed prisms (a cone
		-- from any side), narrowing to the tip; "snow": mat lays a white cap on every tier
		local lean = { (rnd() - 0.5) * 0.06 * H, (rnd() - 0.5) * 0.06 * H }
		local top = { base[1] + lean[1], base[2] + H * 0.95, base[3] + lean[2] }
		between(path, { name = "Trunk", mat = spec.trunk }, { base[1], base[2] - 1, base[3] }, top, H * 0.03)
		local tiers = 3 + math.floor(rnd() * 3)
		for t = 1, tiers do
			local f = (t - 1) / tiers
			local w = H * (0.46 - 0.34 * f) * (0.9 + rnd() * 0.2)
			local th = H * (0.34 - 0.08 * f)
			local by = base[2] + H * (0.16 + 0.68 * f)
			local cx, cz = base[1] + lean[1] * (by - base[2]) / H, base[3] + lean[2] * (by - base[2]) / H
			local yaw = rnd() * 90
			for _, turn in { 0, 90 } do
				prism(
					path,
					{ name = "Needles", mat = spec.leaves, collide = false },
					cx,
					by,
					cz,
					w * 0.42,
					th,
					w,
					yaw + turn
				)
				if spec.snow and t >= tiers - 1 then -- snow on the top tiers (parts are a budget)
					prism(
						path,
						{ name = "Snow", mat = spec.snow, collide = false },
						cx,
						by + th * 0.62,
						cz,
						w * 0.18,
						th * 0.4,
						w * 0.42,
						yaw + turn
					)
				end
			end
		end
		return
	end
	local r0 = spec.radius or H * (if style == "erd" then 0.07 else 0.045)
	local giant = style == "erd"
	local tspec = { name = "Trunk", mat = spec.trunk, collide = not giant, backdrop = giant or nil }
	local strands = if giant then 7 else 1
	local tips = {}
	local jspec = { name = "Knot", mat = spec.trunk, shape = "Ball", collide = false, backdrop = giant or nil }
	if giant then -- flared roots, so it stands on the land instead of on stilts
		for k = 1, 8 do
			local a = (k / 8) * math.pi * 2 + rnd() * 0.4
			local from = { base[1] + math.cos(a) * r0 * 0.5, base[2] + H * 0.07, base[3] + math.sin(a) * r0 * 0.5 }
			local to = { base[1] + math.cos(a) * r0 * 2.8, base[2] - H * 0.02, base[3] + math.sin(a) * r0 * 2.8 }
			between(path, { name = "Root", mat = spec.trunk, collide = false, backdrop = true }, from, to, r0 * 0.32)
		end
	end
	for sIdx = 1, strands do
		local ang = (sIdx / strands) * math.pi * 2
		local off = if giant then r0 * 0.9 else 0
		local p = { base[1] + math.cos(ang) * off, base[2], base[3] + math.sin(ang) * off }
		local segs = if giant then 9 else 5
		local lean = { (rnd() - 0.5) * 0.25, (rnd() - 0.5) * 0.25 }
		for k = 1, segs do
			local t = k / segs
			local twist = if giant then ang + t * 1.6 else 0
			local q = {
				base[1] + math.cos(twist) * off * (1 - 0.5 * t) + lean[1] * H * t + (rnd() - 0.5) * H * 0.03,
				base[2] + H * 0.62 * t,
				base[3] + math.sin(twist) * off * (1 - 0.5 * t) + lean[2] * H * t + (rnd() - 0.5) * H * 0.03,
			}
			local rr = r0 * (1 - 0.5 * t) * (if giant then 0.55 else 1)
			between(path, tspec, p, q, rr)
			if k < segs and (giant or style == "golden") then -- a knot hides the seam at a bend (big trunks only: parts are a budget)
				add(path, jspec, { rr * 2, rr * 2, rr * 2 }, q)
			end
			p = q
		end
		table.insert(tips, p)
	end
	local top = tips[1]
	local nBranch = spec.branches or (if giant then 14 elseif style == "dead" then 6 else 5)
	local bspec = { name = "Branch", mat = spec.trunk, collide = false, backdrop = giant or nil }
	local ends = {}
	for b = 1, nBranch do
		local from = tips[(b - 1) % #tips + 1]
		local start = {
			from[1],
			base[2] + H * (0.42 + 0.2 * rnd()),
			from[3],
		}
		if b <= #tips then
			start = from
		end
		local yaw = (b / nBranch) * math.pi * 2 + rnd() * 0.6
		local up = if giant
			then 0.25 + rnd() * 0.25
			elseif style == "dead" then 0.5 + rnd() * 0.4
			else 0.55 + rnd() * 0.35
		local len = H * (if giant then 0.42 else 0.32) * (0.7 + rnd() * 0.5) * (spec.spread or 1)
		local dir = { math.cos(yaw), up, math.sin(yaw) }
		local dl = math.sqrt(dir[1] ^ 2 + dir[2] ^ 2 + dir[3] ^ 2)
		local e = {
			start[1] + dir[1] / dl * len,
			start[2] + dir[2] / dl * len,
			start[3] + dir[3] / dl * len,
		}
		between(path, bspec, start, e, r0 * 0.38 * (if giant then 0.6 else 1))
		if style == "dead" or giant then -- a crooked second fork
			local yaw2 = yaw + (rnd() - 0.5) * 1.6
			local e2 = {
				e[1] + math.cos(yaw2) * len * 0.45,
				e[2] + len * (0.15 + rnd() * 0.25),
				e[3] + math.sin(yaw2) * len * 0.45,
			}
			between(path, bspec, e, e2, r0 * 0.22 * (if giant then 0.6 else 1))
			table.insert(ends, e2)
		end
		table.insert(ends, e)
	end
	if style ~= "dead" then
		local glow = style == "golden" or giant
		local cr = H * (if giant then 0.1 else 0.16)
		local lspec = {
			name = "Canopy",
			mat = spec.leaves,
			shape = "Ball",
			collide = false,
			backdrop = giant or nil,
			transparency = if glow then 0.12 else nil,
		}
		local lit = false
		for idx, e in ends do
			local n = if giant then 6 else 2
			for _ = 1, n do
				local rr = cr * (0.6 + rnd() * 0.7)
				local spread = if giant then 2.6 else 1 -- the Erdtree's crown: wide and flat, a cloud of clusters
				local c = {
					e[1] + (rnd() - 0.5) * cr * spread,
					e[2] + (rnd() - 0.2) * cr * 0.6,
					e[3] + (rnd() - 0.5) * cr * spread,
				}
				local s = table.clone(lspec)
				if glow and not lit and idx == 1 then
					s.light = { color = { 255, 205, 110 }, range = 60, brightness = if giant then 6 else 3 }
					s.particles = "golden_leaves"
					lit = true
				end
				add(path, s, { rr * 2, rr * 2, rr * 2 }, c)
			end
		end
		-- crown over the top so the silhouette is a dome, not a bouquet
		local crown = table.clone(lspec)
		add(path, crown, { cr * 3, cr * 2.2, cr * 3 }, { top[1], top[2] + cr * 0.9, top[3] })
	end
end

function M.scatter(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, terrainSite, placeMesh = ctx.add, ctx.err, ctx.warn, ctx.terrainSite, ctx.placeMesh
	-- { center, area: [w, d], part: { size | [lo, hi], mat, ... }, meshes?, seed?, gap?, tilt?, embed? } and
	--   "count": N              N pieces thrown evenly over the area (30 tries each)
	--   or "density": { ... }   how full each place is and how close two pieces stand: the count comes out
	--                           of it (kit/lib/worldscatter.luau: a field + a true Poisson-disk sample)
	local c, area, pt = spec.center, spec.area, spec.part
	local dense = spec.density ~= nil and spec.density ~= false
	if dense then
		local wrong = Scatter.problems(spec.density)
		for _, p in wrong do
			err(path .. ".density", p)
		end
		if spec.count ~= nil then
			err(
				path .. ".count",
				'a scatter with a "density" has no "count": how many pieces there are comes out of the gap and the field'
			)
		end
		if #wrong > 0 or spec.count ~= nil then
			return false
		end
	elseif type(spec.count) ~= "number" or spec.count < 1 then
		err(path .. ".count", "scatter count must be ≥ 1")
		return false
	end
	local rnd = lcg(spec.seed or 1)
	local function sized(): { number }
		local size = pt.size
		if type(size[1]) == "table" then
			local lo, hi = size[1], size[2]
			size = {
				lo[1] + (hi[1] - lo[1]) * rnd(),
				lo[2] + (hi[2] - lo[2]) * rnd(),
				lo[3] + (hi[3] - lo[3]) * rnd(),
			}
		end
		return size
	end
	local function put(x: number, z: number, gy: number, size: { number })
		if spec.meshes then -- real rocks: a mesh each, sized by the part's height range
			local mname = spec.meshes[math.floor(rnd() * #spec.meshes) + 1]
			placeMesh(
				path,
				mname,
				x,
				gy + c[2] - (spec.embed or 0.2) * size[2],
				z,
				size[2] * 1.4,
				rnd() * 360,
				true,
				pt.mat
			)
		else
			local tilt = spec.tilt or 0
			add(path, {
				name = pt.name or "Prop",
				mat = pt.mat,
				shape = pt.shape,
				collide = pt.collide,
				rot = { (rnd() - 0.5) * 2 * tilt, rnd() * 360, (rnd() - 0.5) * 2 * tilt },
			}, size, { x, gy + c[2] + size[2] / 2 - (spec.embed or 0) * size[2], z })
		end
	end
	if dense then
		if spec.gap ~= nil then
			err(path .. ".gap", 'a scatter with a "density" says its gap there ("density": { "gap" }), not beside it')
			return false
		end
		-- two pieces at the least gap must not stand in each other. Each is turned any way round, so a piece
		-- reaches half its DIAGONAL: the gap is no less than the widest piece's diagonal (of a size range:
		-- the larger of the two ends, axis by axis)
		local wx, wz = pt.size[1], pt.size[3]
		if type(pt.size[1]) == "table" then
			wx = math.max(pt.size[1][1], pt.size[2][1])
			wz = math.max(pt.size[1][3], pt.size[2][3])
		end
		local across = math.sqrt(wx * wx + wz * wz)
		if spec.density.gap < across - 1e-9 then
			err(
				path .. ".density.gap",
				`the gap ({spec.density.gap}) is under the widest piece's diagonal ({math.ceil(across * 100) / 100} studs: a piece {wx} x {wz}, turned any way round): two pieces at the least gap would stand in each other`
			)
			return false
		end
		local pts, over = Scatter.sample(
			{ c[1], c[3], area[1], area[2] },
			spec.density,
			rnd,
			function(x: number, z: number): boolean
				return (terrainSite(spec, x, z))
			end
		)
		if over == "over" then
			err(
				path .. ".density",
				`this density comes to over {Scatter.MOST} pieces: widen the gap, thin the field or make the area smaller`
			)
			return false
		elseif over == "short" and #pts > 0 then
			warn(
				path .. ".density",
				`this scatter was cut short at {#pts} pieces: nearly all of its area is where nothing may stand ({Scatter.TRIES} tries) - make the "area" the place the pieces are meant for`
			)
		end
		if #pts == 0 then
			err(path .. ".density", "this density places nothing: the field is 0 wherever a piece may stand")
			return false
		end
		for _, q in pts do
			local _, gy = terrainSite(spec, q[1], q[2])
			put(q[1], q[2], gy, sized())
		end
		-- (no `continue` here: the step's group is made after this chain - without it the pieces are
		-- counted by the checks and never reach the model the game loads)
	else
		local placed: { { number } } = {}
		local tries = 0
		while #placed < spec.count and tries < spec.count * 30 do
			tries += 1
			local size = sized()
			local x = c[1] + (rnd() - 0.5) * area[1]
			local z = c[3] + (rnd() - 0.5) * area[2]
			local radius = math.max(size[1], size[3]) / 2 + (spec.gap or 1)
			local free = true
			for _, q in placed do
				if (q[1] - x) ^ 2 + (q[2] - z) ^ 2 < (q[3] + radius) ^ 2 then
					free = false
					break
				end
			end
			local okSite, gy = terrainSite(spec, x, z)
			if free and okSite then
				table.insert(placed, { x, z, radius })
				put(x, z, gy, size)
			end
		end
		if #placed < spec.count then
			warn(
				path,
				`scatter placed {#placed}/{spec.count} — area too small for the gap; enlarge area or lower count`
			)
		end
	end
	return true
end

function M.cover(ctx: any, path: string, spec: any): boolean?
	local add, warn, terrainSite = ctx.add, ctx.warn, ctx.terrainSite
	-- { center: [x, y, z], area: [w, d], count, seed, half?: share 0..1 (default 0.6), mat, gap? }
	-- half cover = 3 studs (crouch-less R6: you see over it, it blocks a body shot), full = 7 (breaks sight)
	local rnd = lcg(spec.seed or 1)
	local c, area = spec.center, spec.area or { 40, 40 }
	local placed, tries = {}, 0
	local count = spec.count or 6
	while #placed < count and tries < count * 40 do
		tries += 1
		local full = rnd() > (spec.half or 0.6)
		local w = 4 + rnd() * 6
		local size = { w, if full then 7 else 3, 1.5 + rnd() * 1.5 }
		local x = c[1] + (rnd() - 0.5) * area[1]
		local z = c[3] + (rnd() - 0.5) * area[2]
		local radius = w / 2 + (spec.gap or 6)
		local free = true
		for _, q in placed do
			if (q[1] - x) ^ 2 + (q[2] - z) ^ 2 < (q[3] + radius) ^ 2 then
				free = false
				break
			end
		end
		local okSite, gy = terrainSite(spec, x, z)
		if free and okSite then
			table.insert(placed, { x, z, radius })
			add(path, {
				name = if full then "FullCover" else "HalfCover",
				mat = spec.mat,
				rot = { 0, rnd() * 180, 0 },
			}, { size[1], size[2] + (if spec.ground then 2 else 0), size[3] }, {
				x,
				gy + c[2] + size[2] / 2 - (if spec.ground then 1 else 0),
				z,
			})
		end
	end
	if #placed < count then
		warn(path, `cover placed {#placed}/{count} — enlarge the area or lower the gap`)
	end
	return true
end

function M.tree(ctx: any, path: string, spec: any): boolean?
	local add, placeMesh, dressBegin = ctx.add, ctx.placeMesh, ctx.dressBegin
	if spec.mesh then -- a real mesh tree (+ an invisible trunk to bump into)
		local p, H = spec.pos or { 0, 0, 0 }, spec.height or 30
		dressBegin(path) -- (its unseen trunk is shown while its mesh is not there)
		placeMesh(path, spec.mesh, p[1], p[2], p[3], H, spec.yaw or 0, false, spec.leaves or spec.trunk)
		add(path, { name = "TrunkCollider", mat = spec.trunk, shape = "Cylinder", transparency = 1, sink = false }, {
			H * 0.6,
			H * 0.07,
			H * 0.07,
		}, { p[1], p[2] + H * 0.3, p[3] }, WorldMath.rotation({ 0, 0, 90 }))
	else
		buildTree(ctx, path, spec)
	end
	return true
end

function M.forest(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, terrainSite, placeMesh, dressBegin, ecosystems =
		ctx.add, ctx.err, ctx.warn, ctx.terrainSite, ctx.placeMesh, ctx.dressBegin, ctx.ecosystems
	-- { center: [x, y, z], area: [w, d], count, seed, styles?: ["oak", "dead"], height?: [lo, hi], trunk, leaves,
	--   leavesAlt?: a second canopy material (autumn), ground: true, slopeMax?, avoid?, gap? } — trees on the terrain
	if spec.seed ~= nil and type(spec.seed) ~= "number" then
		err(path .. ".seed", `a forest's "seed" is a number`) -- (it crashed the compile)
		return false
	end
	local rnd = lcg(spec.seed or 1)
	local c, area = spec.center, spec.area or { 100, 100 }
	local styles = spec.styles or { "oak" }
	local hr = spec.height or { 18, 30 }
	if type(hr) ~= "table" or type(hr[1]) ~= "number" or type(hr[2]) ~= "number" then
		err(path .. ".height", 'a forest\'s "height" is [lowest, tallest] in studs')
		return false
	end
	-- one tree at (x, z) on the ground gy, H studs tall (a grown forest says each tree's style or meshes)
	local function plant(x: number, z: number, gy: number, H: number, style: string?, meshes: { string }?)
		local meshList = meshes or (if style then nil else spec.meshes)
		local leaves = spec.leaves
		if spec.leavesAlt and rnd() < (spec.altShare or 0.3) then
			leaves = spec.leavesAlt
		end
		if meshList then -- real mesh trees, one of the list each (on THIS tree's ground, no step lift)
			ctx.setStepGround(nil)
			local mname = meshList[math.floor(rnd() * #meshList) + 1]
			dressBegin(path) -- (each tree its own: one missing mesh shows that tree's trunk only)
			placeMesh(path, mname, x, gy + c[2], z, H, rnd() * 360, false, spec.leaves or spec.trunk)
			add(path, {
				name = "TrunkCollider",
				mat = spec.trunk,
				shape = "Cylinder",
				transparency = 1,
				sink = false,
			}, {
				H * 0.6,
				H * 0.06,
				H * 0.06,
			}, { x, gy + c[2] + H * 0.3, z }, WorldMath.rotation({ 0, 0, 90 }))
			return
		end
		ctx.setStepGround({ dy = gy, sink = 0 })
		buildTree(ctx, path, {
			pos = { x, c[2] - 0.5, z },
			height = H,
			style = style or styles[math.floor(rnd() * #styles) + 1],
			seed = math.floor(rnd() * 1e6),
			trunk = spec.trunk,
			leaves = leaves,
			snow = spec.snow,
		})
		ctx.setStepGround(nil)
	end
	-- GROWN ("ecosystem": { "years", "species": [...] }: kit/lib/worldecosystem.luau): the trees come up, grow,
	-- shade each other out, seed and die for that many years; which kind stands where, how old and how tall
	-- comes out of it
	if spec.ecosystem ~= nil and spec.ecosystem ~= false then
		local wrong = Eco.problems(spec.ecosystem)
		for _, p in wrong do
			err(path .. ".ecosystem", p)
		end
		local beside = false
		for _, word in { "count", "density", "gap", "height", "styles", "meshes" } do
			if spec[word] ~= nil and spec[word] ~= false then
				beside = true
				err(
					path .. "." .. word,
					`a forest with an "ecosystem" has no "{word}": how many trees there are, how tall and of which kind comes out of its years (a kind says its own "height", "style" or "meshes")`
				)
			end
		end
		if
			type(area) ~= "table"
			or type(area[1]) ~= "number"
			or type(area[2]) ~= "number"
			or not (area[1] >= 8 and area[1] <= 4000 and area[2] >= 8 and area[2] <= 4000)
		then
			err(path .. ".area", 'a grown forest\'s "area" is [width, depth], 8 to 4000 studs each way')
			beside = true
		end
		if
			spec.seed ~= nil
			and (type(spec.seed) ~= "number" or spec.seed % 1 ~= 0 or spec.seed < 0 or spec.seed > 65535)
		then
			err(path .. ".seed", 'a grown forest\'s "seed" is a whole number 0 to 65535')
			beside = true
		end
		if #wrong > 0 or beside then
			return false
		end
		local grown = Eco.run(spec.ecosystem, area, spec.seed or 1, function(x: number, z: number): boolean
			return (terrainSite(spec, c[1] + x, c[3] + z))
		end)
		if grown.full then
			err(
				path .. ".ecosystem",
				`this forest fills up: over {Eco.MOST} plants alive at once - wider crowns, fewer seeds or a smaller area`
			)
			return false
		elseif #grown.plants == 0 then
			err(
				path .. ".ecosystem",
				`nothing stands after {grown.years} years: every kind died out (a kind lives its "life" and must seed before it) or no seedling found a place`
			)
			return false
		end
		if grown.first.set < grown.first.asked then
			warn(
				path .. ".ecosystem",
				`only {grown.first.set} of the {grown.first.asked} first seedlings found a place: the area is small for them, or little of it is where a tree may stand`
			)
		end
		local stand: { [string]: number } = {}
		for _, k in spec.ecosystem.species do
			stand[k.name] = 0
		end
		for _, p in grown.plants do
			local k = spec.ecosystem.species[p.kind]
			stand[k.name] += 1
			local _, gy = terrainSite(spec, c[1] + p.x, c[3] + p.z)
			plant(c[1] + p.x, c[3] + p.z, gy, p.height, if k.meshes then nil else (k.style or "oak"), k.meshes)
		end
		table.insert(ecosystems, {
			name = spec.name or path,
			trees = #grown.plants,
			stand = stand,
			years = grown.years,
			first = grown.first,
			census = grown.census,
			dead = grown.dead,
		})
		-- (no `continue` here: the step's group is made after this chain)
	elseif spec.density ~= nil and spec.density ~= false then
		local wrong = Scatter.problems(spec.density)
		for _, p in wrong do
			err(path .. ".density", p)
		end
		if spec.count ~= nil then
			err(
				path .. ".count",
				'a forest with a "density" has no "count": how many trees there are comes out of the gap and the field'
			)
		end
		if spec.gap ~= nil then
			err(path .. ".gap", 'a forest with a "density" says its gap there ("density": { "gap" }), not beside it')
		end
		if #wrong > 0 or spec.count ~= nil or spec.gap ~= nil then
			return false
		end
		-- two trees at the least gap stand as far apart as two of the tallest do by a count: a crown reaches
		-- about a quarter of its tree's height, and a count keeps 2 studs round each (half the tallest + 4)
		local tallest = math.max(hr[1], hr[2])
		local least = tallest * 0.5 + 4
		if spec.density.gap < least - 1e-9 then
			err(
				path .. ".density.gap",
				`the gap ({spec.density.gap}) is under what two of the tallest trees need ({tallest} studs tall: half of it and 4, {least}): two crowns at the least gap would stand in each other`
			)
			return false
		end
		local pts, how = Scatter.sample(
			{ c[1], c[3], area[1], area[2] },
			spec.density,
			rnd,
			function(x: number, z: number): boolean
				return (terrainSite(spec, x, z))
			end
		)
		if how == "over" then
			err(
				path .. ".density",
				`this density comes to over {Scatter.MOST} trees: widen the gap, thin the field or make the area smaller`
			)
			return false
		elseif #pts == 0 then
			err(path .. ".density", "this density places nothing: the field is 0 wherever a tree may stand")
			return false
		elseif how == "short" then
			warn(
				path .. ".density",
				`this forest was cut short at {#pts} trees: nearly all of its area is where nothing may stand ({Scatter.TRIES} tries) - make the "area" the place the trees are meant for`
			)
		end
		for _, q in pts do
			local _, gy = terrainSite(spec, q[1], q[2])
			plant(q[1], q[2], gy, hr[1] + (hr[2] - hr[1]) * rnd())
		end
		-- (no `continue` here: the step's group is made after this chain)
	else
		local placed, tries = {}, 0
		local count = spec.count or 10
		while #placed < count and tries < count * 40 do
			tries += 1
			local x = c[1] + (rnd() - 0.5) * area[1]
			local z = c[3] + (rnd() - 0.5) * area[2]
			local H = hr[1] + (hr[2] - hr[1]) * rnd()
			local radius = H * 0.25 + (spec.gap or 2)
			local free = true
			for _, q in placed do
				if (q[1] - x) ^ 2 + (q[2] - z) ^ 2 < (q[3] + radius) ^ 2 then
					free = false
					break
				end
			end
			local okSite, gy = terrainSite(spec, x, z)
			if free and okSite then
				table.insert(placed, { x, z, radius })
				plant(x, z, gy, H)
			end
		end
		if #placed < count then
			warn(path, `forest placed {#placed}/{count} — enlarge the area, relax slopeMax or the gap`)
		end
	end
	return true
end

function M.horizon(ctx: any, path: string, spec: any): boolean?
	local add, err, meshReg, placeMesh, dressBegin, greybox =
		ctx.add, ctx.err, ctx.meshReg, ctx.placeMesh, ctx.dressBegin, ctx.greybox
	-- { center?: [x, z], radius, count, height: [lo, hi], y?: base, mat, cap?: mat (snow on the crests), seed }
	-- distant ranges all round the map, so the world never ends in a void: backdrop ridges (never collide,
	-- not analysed). Each peak is 2-3 ridges (two wedges back to back), the tallest with a cap on its crest.
	local rnd = lcg(spec.seed or 1)
	local c = spec.center or { 0, 0 }
	local R = spec.radius or 1500
	local n = spec.count or 24
	local hl, hh = (spec.height or { 200, 500 })[1], (spec.height or { 200, 500 })[2]
	local y0 = spec.y or 0
	-- HLOD PROXIES (LIMITATIONS_FIXES_V3.md stage F.2: "batch far blocks into <= 2k-tri HLOD proxy clusters
	-- replacing the cardboard wedges"): "hlod": "<prefix>" names four proxy meshes, <prefix>_1 .. _4 (kit world
	-- meshes kind "hlod_ring": a quarter of the ring each, ctx.config.HLOD_TRIS at most). They DRESS the step: its
	-- wedges are still built, unseen, and the game shows them only while a proxy is not there (as a skin's walls)
	local proxies: { string }? = nil
	if spec.hlod ~= nil and not greybox then
		if type(spec.hlod) ~= "string" or spec.hlod == "" then
			err(path .. ".hlod", '"hlod" is the name its four proxies start with ("<name>_1" .. "<name>_4")')
		else
			local names, ok = {}, true
			for q = 1, 4 do
				local name = `{spec.hlod}_{q}`
				local r = meshReg[name]
				if type(r) ~= "table" or type(r.hlod) ~= "table" then
					err(
						path .. ".hlod",
						`no HLOD proxy "{name}" - make the ring's four quarters: lune run kit world meshes (kind "hlod_ring", "quadrant" 1 .. 4)`
					)
					ok = false
				elseif type(r.tris) ~= "number" or r.tris > ctx.config.HLOD_TRIS then
					err(
						path .. ".hlod",
						`HLOD proxy "{name}" has {tostring(r.tris)} triangles: {ctx.config.HLOD_TRIS} at most`
					)
					ok = false
				elseif r.hlod.quadrant ~= q or type(r.hlod.radius) ~= "number" or math.abs(r.hlod.radius - R) > 1 then
					-- (made for another quarter or another ring: the wedges would hide at this radius and the
					-- proxy stand at its own - a fresh review, 2026-11-19)
					err(
						path .. ".hlod",
						`HLOD proxy "{name}" was made as quarter {tostring(r.hlod.quadrant)} of a ring of radius {tostring(
							r.hlod.radius
						)}: this horizon is quarter {q} of radius {R} - its recipe's "quadrant" and "radius" must match`
					)
					ok = false
				end
				table.insert(names, name)
			end
			if ok then
				proxies = names
				dressBegin(path)
			end
		end
	end
	local function ridge(
		name: string,
		m: any,
		cx: number,
		by: number,
		cz: number,
		L: number,
		H: number,
		D: number,
		yaw: number
	)
		L, H, D = math.min(L, 2048), math.min(H, 2048), math.min(D, 4096)
		local ry = WorldMath.rotation({ 0, yaw, 0 })
		for side = -1, 1, 2 do
			local r = WorldMath.rotation({ 0, yaw + (if side > 0 then 180 else 0), 0 })
			local off = side * D / 4
			add(path, {
				name = name,
				mat = m,
				collide = false,
				backdrop = true,
				shape = "Wedge",
				transparency = if proxies then 1 else nil, -- (a stand-in for its proxy: shown while it is not there)
			}, { L, H, D / 2 }, {
				cx + ry[1][3] * off,
				by + H / 2,
				cz + ry[3][3] * off,
			}, r)
		end
	end
	if spec.floor then -- far land under the ranges (9 tiles; inside the map they lie under the terrain)
		for gx = -1, 1 do
			for gz = -1, 1 do
				add(path, { name = "FarLand", mat = spec.floor, collide = false, backdrop = true }, { 2048, 8, 2048 }, {
					c[1] + gx * 2048,
					y0 + 36,
					c[2] + gz * 2048,
				})
			end
		end
	end
	for k = 1, n do
		local a = (k + rnd() * 0.6) / n * 2 * math.pi
		local rr = R * (0.9 + rnd() * 0.25)
		local px, pz = c[1] + math.cos(a) * rr, c[2] + math.sin(a) * rr
		local h = hl + (hh - hl) * rnd()
		-- a long straight crest reads as a wall: every peak is two SHORT ridges crossed at right angles, so its
		-- silhouette is a point from any side; 2-3 peaks of falling height make the massif's skyline
		local peaks = 2 + math.floor(rnd() * 2)
		for j = 1, peaks do
			local hj = h * (if j == 1 then 1 else 0.45 + rnd() * 0.35)
			local L = hj * (0.35 + rnd() * 0.4)
			local D = hj * (1.6 + rnd() * 0.6)
			local yaw = rnd() * 180
			local ox, oz = (rnd() - 0.5) * h * 1.2, (rnd() - 0.5) * h * 1.2
			for t, turn in { 0, 90 } do
				-- the crossing ridge is lower, shorter and off-centre: a lopsided peak, never a pyramid
				local kh = if t == 1 then 1 else 0.68 + rnd() * 0.22
				local sx, sz =
					if t == 1 then 0 else (rnd() - 0.5) * hj * 0.5, if t == 1 then 0 else (rnd() - 0.5) * hj * 0.5
				ridge(
					"Range",
					spec.mat,
					px + ox + sx,
					y0,
					pz + oz + sz,
					L * (0.6 + rnd() * 0.8),
					hj * kh,
					D * kh,
					yaw + turn
				)
				if j == 1 and spec.cap then -- the crest: the same shape's top quarter, a hair bigger
					ridge(
						"RangeCap",
						spec.cap,
						px + ox + sx,
						y0 + hj * kh * 0.74,
						pz + oz + sz,
						L * 0.3,
						hj * kh * 0.27,
						D * kh * 0.27,
						yaw + turn
					)
				end
			end
		end
	end
	if proxies then -- the ring's four quarters, on its centre and foot
		for _, name in proxies do
			local p = placeMesh(path, name, c[1], y0, c[2], meshReg[name].size[2], 0, false, spec.mat)
			if p then
				p.backdrop = true
			end
		end
		ctx.dressEnd()
	end
	return true
end

function M.cliffs(ctx: any, path: string, spec: any): boolean?
	local err, groundOps, groundAt, roleAt, nearRoad, placeMesh =
		ctx.err, ctx.groundOps, ctx.groundAt, ctx.roleAt, ctx.nearRoad, ctx.placeMesh
	-- { meshes: [rock-face names], screeMeshes?: [names], center?, area? (default: the whole land), spacing?: 22,
	--   roles?: ["cliff"], minSlope?: 35, blockSlope?: 55, height?: [12, 60], max?: 160, seed, mat, avoid? } — Roblox terrain
	--   cannot hold a sharp cliff: a scanned rock face over every steep painted cell, turned downhill, as tall as
	--   the land drops there, its foot sunk; scree rocks at the foot (AAA gap W4)
	if type(spec.meshes) ~= "table" or #spec.meshes == 0 then
		err(path .. ".meshes", "cliffs need rock-face meshes (kit world import: ph_rockface, cliff_a ...)")
		return false
	end
	local rnd = lcg(spec.seed or 1)
	local spacing = spec.spacing or 22
	local roles = spec.roles or { "cliff" }
	local minSlope = spec.minSlope or 35
	local hlo, hhi = (spec.height or { 12, 60 })[1], (spec.height or { 12, 60 })[2]
	local x0, x1, z0, z1
	if spec.area then
		local cc = spec.center or { 0, 0, 0 }
		x0, x1 = cc[1] - spec.area[1] / 2, cc[1] + spec.area[1] / 2
		z0, z1 = cc[3] - spec.area[2] / 2, cc[3] + spec.area[2] / 2
	else
		for _, g in groundOps do
			if not g.backdrop then
				x0 = math.min(x0 or math.huge, g.center[1] - g.size[1] / 2)
				x1 = math.max(x1 or -math.huge, g.center[1] + g.size[1] / 2)
				z0 = math.min(z0 or math.huge, g.center[3] - g.size[2] / 2)
				z1 = math.max(z1 or -math.huge, g.center[3] + g.size[2] / 2)
			end
		end
	end
	if not x0 then
		err(path, "cliffs need terrain ground (a heightmap op) or a center + area")
		return false
	end
	local cands = {}
	local gx = (x0 :: number) + spacing / 2
	while gx < (x1 :: number) do
		local gz = (z0 :: number) + spacing / 2
		while gz < (z1 :: number) do
			local x, z = gx + (rnd() - 0.5) * spacing * 0.6, gz + (rnd() - 0.5) * spacing * 0.6
			local h = groundAt(x, z)
			if h then
				local e = 3
				local ddx = ((groundAt(x + e, z) or h) - (groundAt(x - e, z) or h)) / (2 * e)
				local ddz = ((groundAt(x, z + e) or h) - (groundAt(x, z - e) or h)) / (2 * e)
				local slope = math.deg(math.atan(math.sqrt(ddx * ddx + ddz * ddz)))
				local role = roleAt(x, z)
				-- truly steep only (a face on walkable land is a new wall: traps), and never the land's rim
				local steep = slope >= minSlope and (role == nil or table.find(roles, role) ~= nil)
				local rim = math.min(x - (x0 :: number), (x1 :: number) - x, z - (z0 :: number), (z1 :: number) - z)
				local free = rim > 48 and not nearRoad(x, z, 6)
				for _, a in spec.avoid or {} do
					free = free and (x - a[1]) ^ 2 + (z - a[2]) ^ 2 >= a[3] ^ 2
				end
				if steep and free then
					table.insert(cands, { x = x, z = z, h = h, dx = ddx, dz = ddz, slope = slope })
				end
			end
			gz += spacing
		end
		gx += spacing
	end
	-- too many: the steepest first (they are the ones terrain renders worst)
	table.sort(cands, function(a, b)
		return a.slope > b.slope
	end)
	local max = spec.max or 160
	for ci = 1, math.min(#cands, max) do
		local cd = cands[ci]
		local len = math.sqrt(cd.dx * cd.dx + cd.dz * cd.dz)
		local ux, uz = if len > 0 then -cd.dx / len else 0, if len > 0 then -cd.dz / len else 1 -- (downhill)
		local up = groundAt(cd.x - ux * spacing / 2, cd.z - uz * spacing / 2) or cd.h
		local down = groundAt(cd.x + ux * spacing / 2, cd.z + uz * spacing / 2) or cd.h
		local H = math.clamp((up - down) * 1.3, hlo, hhi)
		local yaw = math.deg(math.atan2(ux, uz)) + (rnd() - 0.5) * 40
		local mname = spec.meshes[math.floor(rnd() * #spec.meshes) + 1]
		-- sunk INTO the slope: shifted uphill by a sixth of its height, its foot below the downhill ground, so it
		-- covers the face of the hill instead of standing on it
		local fx, fz = cd.x - ux * H * 0.15, cd.z - uz * H * 0.15
		-- it COLLIDES only where the hill is already too steep to climb (blockSlope): on a climbable slope the terrain
		-- under it stays the walkable truth (a colliding face there turned a hill into a one-way drop: a trap)
		local blocks = cd.slope >= (spec.blockSlope or 55)
		-- a tall face near the land's edge spills past it (a ledge you drop onto and never leave): keep it in
		local edge = math.min(fx - (x0 :: number), (x1 :: number) - fx, fz - (z0 :: number), (z1 :: number) - fz)
		if edge < H * 1.2 + 24 then
			continue
		end
		-- a face buried by its own shift uphill shows nothing (wasted budget): its top must stand proud
		if down - H * 0.25 + H < (groundAt(fx, fz) or down) + 2 then
			continue
		end
		placeMesh(path, mname, fx, down - H * 0.25, fz, H, yaw, blocks, spec.mat)
		if type(spec.screeMeshes) == "table" and #spec.screeMeshes > 0 then
			for _ = 1, 2 do
				local d = spacing * 0.55 + rnd() * 6
				local sx, sz = cd.x + ux * d + (rnd() - 0.5) * 8, cd.z + uz * d + (rnd() - 0.5) * 8
				local sh = groundAt(sx, sz)
				if sh and not nearRoad(sx, sz, 4) then
					local smesh = spec.screeMeshes[math.floor(rnd() * #spec.screeMeshes) + 1]
					local SH = 2 + rnd() * 4
					placeMesh(path, smesh, sx, sh - SH * 0.3, sz, SH, rnd() * 360, true, spec.mat)
				end
			end
		end
	end
	return true
end

function M.rocks(ctx: any, path: string, spec: any): boolean?
	local add, terrainSite, placeMesh = ctx.add, ctx.terrainSite, ctx.placeMesh
	-- { center: [x, y, z], area: [w, d], count, seed, size: [lo, hi], mat, matAlt?, spires?: n,
	--   spireHeight?: [lo, hi], ground, slopeMax, avoid, meshes?: [names], spireMeshes?: [names] } — crags: each
	--   outcrop is 3-5 tilted blocks around one big one, half sunk into the land; spires are leaning stacks of
	--   tapering blocks. With "meshes" (scanned rocks: kit world import) each block is a real rock instead, and
	--   with "spireMeshes" each spire is one tall scanned rock face
	local rnd = lcg(spec.seed or 1)
	local c, area = spec.center or { 0, 0, 0 }, spec.area or { 100, 100 }
	local lo, hi = (spec.size or { 6, 16 })[1], (spec.size or { 6, 16 })[2]
	local function pick(): any
		return if spec.matAlt and rnd() < 0.35 then spec.matAlt else spec.mat
	end
	local function site(): (number?, number, number)
		for _ = 1, 40 do
			local x = c[1] + (rnd() - 0.5) * area[1]
			local z = c[3] + (rnd() - 0.5) * area[2]
			local ok, h = terrainSite(spec, x, z)
			if ok then
				return x, z, if spec.ground == true then h else c[2]
			end
		end
		return nil, 0, 0
	end
	local placed = 0
	for _ = 1, spec.count or 8 do
		local x, z, base = site()
		if not x then
			continue
		end
		local sz = lo + (hi - lo) * rnd()
		for j = 1, 3 + math.floor(rnd() * 3) do
			local f = if j == 1 then 1 else 0.4 + rnd() * 0.45
			local size = { sz * f * (0.8 + rnd() * 0.6), sz * f * (0.55 + rnd() * 0.6), sz * f * (0.8 + rnd() * 0.6) }
			local ox = if j == 1 then 0 else (rnd() - 0.5) * sz
			local oz = if j == 1 then 0 else (rnd() - 0.5) * sz
			if spec.meshes then
				local mname = spec.meshes[math.floor(rnd() * #spec.meshes) + 1]
				placeMesh(
					path,
					mname,
					(x :: number) + ox,
					base - size[2] * 0.25,
					z + oz,
					size[2] * 1.25,
					rnd() * 360,
					true,
					pick()
				)
				continue
			end
			add(path, { name = "Rock", mat = pick() }, size, {
				(x :: number) + ox,
				base + size[2] * 0.22,
				z + oz,
			}, WorldMath.rotation({ (rnd() - 0.5) * 46, rnd() * 360, (rnd() - 0.5) * 46 }))
		end
		placed += 1
	end
	local sl, sh = (spec.spireHeight or { 30, 60 })[1], (spec.spireHeight or { 30, 60 })[2]
	for _ = 1, spec.spires or 0 do
		local x, z, base = site()
		if not x then
			continue
		end
		local H = sl + (sh - sl) * rnd()
		if spec.spireMeshes then
			local mname = spec.spireMeshes[math.floor(rnd() * #spec.spireMeshes) + 1]
			placeMesh(path, mname, x :: number, base - H * 0.12, z, H, rnd() * 360, true, pick())
			placed += 1
			continue
		end
		local segs = 3 + math.floor(rnd() * 2)
		local w0 = H * (0.2 + rnd() * 0.08)
		local lean = { (rnd() - 0.5) * 0.22, (rnd() - 0.5) * 0.22 }
		local y = base - 2
		for k = 1, segs do
			local f = 1 - (k - 1) / segs * 0.62
			local sh2 = H / segs * 1.12
			add(
				path,
				{ name = "Spire", mat = pick() },
				{ w0 * f, sh2, w0 * f * (0.8 + rnd() * 0.3) },
				{
					(x :: number) + lean[1] * (y - base),
					y + sh2 / 2,
					z + lean[2] * (y - base),
				},
				WorldMath.rotation({
					lean[2] * 40 + (rnd() - 0.5) * 8,
					rnd() * 360,
					-lean[1] * 40 + (rnd() - 0.5) * 8,
				})
			)
			y += H / segs
		end
		placed += 1
	end
	if placed == 0 then
		warn(path, "rocks: no site fitted (area, slopeMax, avoid)")
	end
	return true
end

function M.peak(ctx: any, path: string, spec: any): boolean?
	local add, prism = ctx.add, ctx.prism
	-- { pos: [x, y, z] (its base), height, base (width), mat, cap?: mat, beam?: mat (a Neon light rising from
	--   the summit, "beamHeight"), seed } — ONE landmark mountain (backdrop): crossed prisms + a ring of
	--   foothills, so it reads from every side; the beam is the Journey mountain's light
	local rnd = lcg(spec.seed or 1)
	local p, H, B = spec.pos or { 0, 0, 0 }, spec.height or 800, spec.base or (spec.height or 800) * 1.4
	for _, yaw in { 0, 60, 120 } do
		prism(
			path,
			{ name = "Peak", mat = spec.mat, collide = false, backdrop = true },
			p[1],
			p[2],
			p[3],
			B * 0.12,
			H,
			B,
			yaw
		)
	end
	for k = 1, 6 do
		local a = k / 6 * math.pi * 2 + rnd() * 0.5
		local hh = H * (0.35 + rnd() * 0.25)
		local d = B * (0.32 + rnd() * 0.16)
		prism(
			path,
			{ name = "Foothill", mat = spec.mat, collide = false, backdrop = true },
			p[1] + math.cos(a) * d,
			p[2],
			p[3] + math.sin(a) * d,
			hh * 0.4,
			hh,
			hh * 1.5,
			math.deg(a) + rnd() * 40
		)
	end
	if spec.cap then
		for _, yaw in { 0, 60, 120 } do
			prism(
				path,
				{ name = "PeakCap", mat = spec.cap, collide = false, backdrop = true },
				p[1],
				p[2] + H * 0.72,
				p[3],
				B * 0.12 * 0.3,
				H * 0.29,
				B * 0.29,
				yaw
			)
		end
	end
	if spec.beam then
		local bh = spec.beamHeight or H * 2
		add(
			path,
			{
				name = "Beam",
				mat = spec.beam,
				shape = "Cylinder",
				collide = false,
				backdrop = true,
				transparency = 0.35,
				light = { color = { 255, 236, 200 }, range = 60, brightness = 6 },
			},
			{ math.min(bh, 2048), H * 0.03, H * 0.03 },
			{ p[1], p[2] + H + math.min(bh, 2048) / 2, p[3] },
			WorldMath.rotation({ 0, 0, 90 })
		)
	end
	return true
end

function M.fog(ctx: any, path: string, spec: any): boolean?
	local add, err, warn, groundOps, waterOps, groundAt, roleAt, fogLaid =
		ctx.add, ctx.err, ctx.warn, ctx.groundOps, ctx.waterOps, ctx.groundAt, ctx.roleAt, ctx.fogLaid
	-- FOG THAT LIES LOW (kit/lib/worldfog.luau): see-through sheets stacked over the land under a fog line, over
	-- water, or in the hollows; each sheet only where the land lies under it
	-- (the PLAY land only: far scenery - a backdrop ground - takes no fog and does not widen where it may lie)
	local play = {}
	local x0, z0, x1, z1 = math.huge, math.huge, -math.huge, -math.huge
	for _, s in groundOps do
		if not s.backdrop then
			table.insert(play, s)
			x0, x1 = math.min(x0, s.center[1] - s.size[1] / 2), math.max(x1, s.center[1] + s.size[1] / 2)
			z0, z1 = math.min(z0, s.center[3] - s.size[2] / 2), math.max(z1, s.center[3] + s.size[2] / 2)
		end
	end
	local function playAt(x: number, z: number): number?
		local best: number? = nil
		for _, s in play do
			if math.abs(x - s.center[1]) <= s.size[1] / 2 and math.abs(z - s.center[3]) <= s.size[2] / 2 then
				local h = TerrainField.groundHeight(s, x, z)
				if best == nil or h > best then
					best = h
				end
			end
		end
		return best
	end
	if #play == 0 then
		err(path, "fog lies over the land: this world has no ground (a terrain ground / heightmap step)")
	elseif spec.mat == nil then
		err(path .. ".mat", 'fog needs "mat": a palette entry for its colour (SmoothPlastic, a pale grey or blue)')
	else
		local sheets, mist, rec, problems = Fog.lay(spec, playAt, { x0, z0, x1, z1 }, function(x, z)
			local best: number? = nil
			for _, wop in waterOps do
				local surface = wop.center[2] + wop.size[2] / 2
				if
					math.abs(x - wop.center[1]) <= wop.size[1] / 2
					and math.abs(z - wop.center[3]) <= wop.size[3] / 2
					and (groundAt(x, z) or -math.huge) < surface
					and (best == nil or surface > best)
				then
					best = surface
				end
			end
			if best == nil and roleAt(x, z) == "river" then
				best = groundAt(x, z)
			end
			return best
		end)
		for _, m in problems do
			err(path, m)
		end
		if #problems == 0 and rec.fogged == 0 then
			local over = spec.over or "low"
			warn(
				path,
				if over == "water"
					then "fog over water: no water in it (a terrain water box or a painted river) - nothing laid"
					elseif over == "hollows" then "fog in hollows: no hollow in the land here - nothing laid"
					else `fog under {spec.below}: no land lies under that line - nothing laid`
			)
		end
		for _, sh in sheets do
			local p = add(path, {
				name = "Fog",
				mat = spec.mat,
				collide = false,
				query = false,
				sink = false,
				transparency = sh.transparency,
			}, sh.size, sh.pos)
			if p then
				p.castShadow = false
				p.touch = false
				p.fog = true
				p.attributes = { KitFog = sh.layer, KitAudioPass = true }
			end
		end
		for _, m in mist do
			local p = add(path, {
				name = "FogMist",
				mat = spec.mat,
				collide = false,
				query = false,
				sink = false,
				transparency = 1,
				particles = "mist",
			}, { 4, 0.2, 4 }, m.pos)
			if p then
				p.castShadow = false
				p.touch = false
				p.fog = true
			end
		end
		table.insert(fogLaid, { path = path, sheets = rec.sheets, fogged = rec.fogged, cells = rec.cells })
	end
	return true
end

function M.falls(ctx: any, path: string, spec: any): boolean?
	local add = ctx.add
	-- { top: [x, y, z], height, width, yaw, mat (the falling sheet), foam?: mat, ground? } — a waterfall: a
	--   sheet of falling water from a lip, a foam slab and mist where it lands
	local t = spec.top or { 0, 40, 0 }
	local h, w = spec.height or 30, spec.width or 12
	local r = WorldMath.rotation({ 0, spec.yaw or 0, 0 })
	if spec.bottom then -- a cascade down a slope: the sheet runs lip -> foot, a little proud of the rock
		local b = spec.bottom
		local d = { b[1] - t[1], b[2] - t[2], b[3] - t[3] }
		local len = math.sqrt(d[1] ^ 2 + d[2] ^ 2 + d[3] ^ 2)
		add(
			path,
			{ name = "Falls", mat = spec.mat, collide = false, transparency = 0.2, sink = false },
			{ len, 1.2, w },
			{
				(t[1] + b[1]) / 2,
				(t[2] + b[2]) / 2 + 2,
				(t[3] + b[3]) / 2,
			},
			WorldMath.alongX(d)
		)
		add(path, {
			name = "Foam",
			mat = spec.foam or spec.mat,
			collide = false,
			sink = false,
			particles = "mist",
		}, { w + 6, 0.4, w + 6 }, { b[1], b[2] + 0.3, b[3] })
		return true
	end
	add(path, { name = "Falls", mat = spec.mat, collide = false, transparency = 0.25, sink = false }, { w, h, 1.2 }, {
		t[1],
		t[2] - h / 2,
		t[3],
	}, r)
	add(
		path,
		{ name = "FallsLip", mat = spec.mat, collide = false, transparency = 0.25, sink = false },
		{ w, 1.4, 3 },
		{
			t[1] - r[1][3] * 1.5,
			t[2],
			t[3] - r[3][3] * 1.5,
		},
		r
	)
	add(path, {
		name = "Foam",
		mat = spec.foam or spec.mat,
		collide = false,
		sink = false,
		particles = "mist",
	}, { w + 4, 0.4, 6 }, { t[1] + r[1][3] * 2, t[2] - h + 0.2, t[3] + r[3][3] * 2 }, r)
	return true
end

M.HANDLERS = {
	tree = M.tree,
	forest = M.forest,
	rocks = M.rocks,
	cliffs = M.cliffs,
	peak = M.peak,
	horizon = M.horizon,
	fog = M.fog,
	falls = M.falls,
	scatter = M.scatter,
	cover = M.cover,
}

function M.handle(ctx: any, kind: string, path: string, spec: any): boolean?
	local fn = M.HANDLERS[kind]
	if not fn then
		return nil
	end
	return fn(ctx, path, spec)
end

return M
