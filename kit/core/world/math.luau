-- math.luau — pure engine-agnostic 3D rotation, grid, and deterministic math helpers for worlds.
local Dungeon = require("../../lib/worlddungeon")

local WorldMath = {}

WorldMath.IDENTITY = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } }

-- the rotation whose local X axis points along d (cylinders and beams): columns = X, Y, Z in world space
function WorldMath.alongX(d: { number }): { { number } }
	local len = math.sqrt(d[1] ^ 2 + d[2] ^ 2 + d[3] ^ 2)
	local x = { d[1] / len, d[2] / len, d[3] / len }
	local ref = if math.abs(x[2]) < 0.99 then { 0, 1, 0 } else { 1, 0, 0 }
	local z = { x[2] * ref[3] - x[3] * ref[2], x[3] * ref[1] - x[1] * ref[3], x[1] * ref[2] - x[2] * ref[1] }
	local zl = math.sqrt(z[1] ^ 2 + z[2] ^ 2 + z[3] ^ 2)
	z = { z[1] / zl, z[2] / zl, z[3] / zl }
	local y = { z[2] * x[3] - z[3] * x[2], z[3] * x[1] - z[1] * x[3], z[1] * x[2] - z[2] * x[1] }
	return { { x[1], y[1], z[1] }, { x[2], y[2], z[2] }, { x[3], y[3], z[3] } }
end

function WorldMath.mul(a: { { number } }, b: { { number } }): { { number } }
	local out = {}
	for i = 1, 3 do
		out[i] = {}
		for j = 1, 3 do
			out[i][j] = a[i][1] * b[1][j] + a[i][2] * b[2][j] + a[i][3] * b[3][j]
		end
	end
	return out
end

-- 3x3 rotation math (Rx*Ry*Rz order, degrees)
function WorldMath.rotation(rot: { number }?): { { number } }
	if not rot then
		return WorldMath.IDENTITY
	end
	local x, y, z = math.rad(rot[1] or 0), math.rad(rot[2] or 0), math.rad(rot[3] or 0)
	local rx = { { 1, 0, 0 }, { 0, math.cos(x), -math.sin(x) }, { 0, math.sin(x), math.cos(x) } }
	local ry = { { math.cos(y), 0, math.sin(y) }, { 0, 1, 0 }, { -math.sin(y), 0, math.cos(y) } }
	local rz = { { math.cos(z), -math.sin(z), 0 }, { math.sin(z), math.cos(z), 0 }, { 0, 0, 1 } }
	return WorldMath.mul(WorldMath.mul(rx, ry), rz)
end

-- a turn about the vertical: the matrix of `deg` degrees of yaw; quarter turns are exact
function WorldMath.turnMatrix(deg: number): { { number } }
	local c, sn = math.cos(math.rad(deg)), math.sin(math.rad(deg))
	if deg % 90 == 0 then
		c, sn = math.round(c), math.round(sn)
	end
	return { { c, 0, sn }, { 0, 1, 0 }, { -sn, 0, c } }
end

-- the point (x, z) turned `deg` degrees about (px, pz)
function WorldMath.turnPoint(x: number, z: number, px: number, pz: number, deg: number): (number, number)
	local m = WorldMath.turnMatrix(deg)
	local dx, dz = x - px, z - pz
	return px + m[1][1] * dx + m[1][3] * dz, pz + m[3][1] * dx + m[3][3] * dz
end

function WorldMath.isIdentity(m: { { number } }): boolean
	for i = 1, 3 do
		for j = 1, 3 do
			if math.abs(m[i][j] - (if i == j then 1 else 0)) > 1e-6 then
				return false
			end
		end
	end
	return true
end

-- deterministic RNG (scatter must give the same layout every compile)
function WorldMath.lcg(seed: number): () -> number
	local state = (seed or 1) % 2147483647
	if state <= 0 then
		state += 2147483646
	end
	return function()
		state = (state * 48271) % 2147483647
		return state / 2147483647
	end
end

function WorldMath.smooth(t: number): number
	t = math.clamp(t, 0, 1)
	return t * t * (3 - 2 * t)
end

-- lay a floor/wall plan of cells (dungeons, caves)
function WorldMath.layCells(
	add: (string, any, { number }, { number }) -> any,
	path: string,
	plan: any,
	c: { number },
	h: number,
	t: number,
	spec: any,
	floorName: string
)
	for _, r in Dungeon.floors(plan) do
		local x0, z0, x1, z1 = Dungeon.studs(plan, c, r[1], r[2], r[3], r[4])
		add(
			path,
			{ name = floorName, mat = spec.floor },
			{ x1 - x0, 1, z1 - z0 },
			{ (x0 + x1) / 2, c[2] - 0.5, (z0 + z1) / 2 }
		)
		if spec.roof then
			add(
				path,
				{ name = "Roof", mat = spec.roof },
				{ x1 - x0, 1, z1 - z0 },
				{ (x0 + x1) / 2, c[2] + h + 0.5, (z0 + z1) / 2 }
			)
		end
	end
	for _, w in Dungeon.walls(plan) do
		if w.side == "N" or w.side == "S" then
			local x0, z0, x1, z1 = Dungeon.studs(plan, c, w.i0, w.j, w.i1, w.j)
			local lo = x0 - (if w.extend.low then t else 0)
			local hi = x1 + (if w.extend.high then t else 0)
			local z = if w.side == "N" then z0 - t / 2 else z1 + t / 2
			add(path, { name = "Wall", mat = spec.mat }, { hi - lo, h, t }, { (lo + hi) / 2, c[2] + h / 2, z })
		else
			local x0, z0, x1, z1 = Dungeon.studs(plan, c, w.i, w.j0, w.i, w.j1)
			local x = if w.side == "W" then x0 - t / 2 else x1 + t / 2
			local lo = z0 + (if w.trim.low then t else 0)
			local hi = z1 - (if w.trim.high then t else 0)
			if hi - lo > 1e-6 then
				add(path, { name = "Wall", mat = spec.mat }, { t, h, hi - lo }, { x, c[2] + h / 2, (lo + hi) / 2 })
			end
		end
	end
end

return WorldMath
