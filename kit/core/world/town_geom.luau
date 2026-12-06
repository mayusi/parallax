--!strict
-- town_geom.luau — engine-agnostic 2D town geometry, lot subdivision, rigid rotation, and SAT quad collision helpers.
local TownGeom = {}

export type Rect = { x0: number, x1: number, z0: number, z1: number }
export type Street = {
	name: string,
	rank: string, -- "main" | "lane" | "alley"
	axis: string, -- "x" (runs east-west: z fixed) | "z" (runs north-south: x fixed)
	at: number, -- the centre line's fixed coordinate
	from: number, -- the centre line's span along its axis
	to: number,
	width: number,
	gate: string?, -- the side ("N" | "E" | "S" | "W") whose gate it leaves the town by
}

-- deterministic RNG (LCG skipping first 2 draws so low seeds diverge cleanly)
function TownGeom.lcg(seed: number): () -> number
	local state = (seed or 1) % 2147483647
	if state <= 0 then
		state += 2147483646
	end
	state = (state * 48271) % 2147483647
	state = (state * 48271) % 2147483647
	return function()
		state = (state * 48271) % 2147483647
		return state / 2147483647
	end
end

function TownGeom.pair(v: any, fallback: { number }, what: string?, complain: ((string, string) -> ())?): { number }
	if type(v) == "table" and type(v[1]) == "number" and type(v[2]) == "number" then
		return { v[1], v[2] }
	end
	if v ~= nil and what and complain then
		complain(
			"error",
			`{what} needs two numbers [a, b] (got {if type(v) == "table" then `a list of {#v}` else tostring(v)})`
		)
	end
	return { fallback[1], fallback[2] }
end

-- a street's strip on the ground
function TownGeom.strip(s: Street): Rect
	if s.axis == "z" then
		return { x0 = s.at - s.width / 2, x1 = s.at + s.width / 2, z0 = s.from, z1 = s.to }
	end
	return { x0 = s.from, x1 = s.to, z0 = s.at - s.width / 2, z1 = s.at + s.width / 2 }
end

-- two rectangles share ground or an edge longer than `least` (a corner touch is no connection)
function TownGeom.touch(a: Rect, b: Rect, least: number): boolean
	local ox = math.min(a.x1, b.x1) - math.max(a.x0, b.x0)
	local oz = math.min(a.z1, b.z1) - math.max(a.z0, b.z0)
	return (ox > least and oz > -0.01) or (oz > least and ox > -0.01)
end

-- subdivide frontage `len` into lots whose widths are whole `grid` steps inside [lo, hi] summing to `len`
function TownGeom.cut(len: number, lo: number, hi: number, rnd: () -> number, grid: number?): { number }
	local g = grid or 1
	local n = math.max(1, math.floor(len / ((lo + hi) / 2) + 0.5))
	while n > 1 and n * lo > len + 1e-6 do
		n -= 1
	end
	while n * hi < len - 1e-6 do
		n += 1
	end
	local out = table.create(n, lo)
	if n * lo > len + 1e-6 then
		n = math.max(1, n - 1)
		out = table.create(n, lo)
		out[n] = len - (n - 1) * lo
		return out
	end
	local rest = len - n * lo
	while rest > 1e-6 do
		local step = math.min(g, rest)
		local k = math.min(n, math.floor(rnd() * n) + 1)
		local tried = 0
		while out[k] + step > hi + 1e-6 and tried < n do
			k = k % n + 1
			tried += 1
		end
		if tried >= n then
			out[k] += rest
			break
		end
		out[k] += step
		rest -= step
	end
	return out
end

-- turn point (x, z) by `deg` degrees about (px, pz) matching CFrame Y rotation
function TownGeom.turnPoint(x: number, z: number, px: number, pz: number, deg: number): (number, number)
	local c, sn = math.cos(math.rad(deg)), math.sin(math.rad(deg))
	local dx, dz = x - px, z - pz
	return px + c * dx + sn * dz, pz - sn * dx + c * dz
end

-- convex quad (NW, NE, SE, SW) of rigid rect turned `deg` about its middle, placed at (cx, cz)
function TownGeom.quadOf(r: Rect, cx: number, cz: number, deg: number): { { number } }
	local ox, oz = (r.x0 + r.x1) / 2, (r.z0 + r.z1) / 2
	local out = {}
	for _, c in { { r.x0, r.z0 }, { r.x1, r.z0 }, { r.x1, r.z1 }, { r.x0, r.z1 } } do
		local x, z = TownGeom.turnPoint(c[1], c[2], ox, oz, deg)
		table.insert(out, { x + cx - ox, z + cz - oz })
	end
	return out
end

function TownGeom.pointSeg(px: number, pz: number, a: { number }, b: { number }): number
	local vx, vz = b[1] - a[1], b[2] - a[2]
	local t = math.clamp(((px - a[1]) * vx + (pz - a[2]) * vz) / math.max(vx * vx + vz * vz, 1e-12), 0, 1)
	return math.sqrt((px - a[1] - vx * t) ^ 2 + (pz - a[2] - vz * t) ^ 2)
end

-- shortest distance and unit separation direction between two convex quads (0 when overlapping)
function TownGeom.quadsApart(a: { { number } }, b: { { number } }): (number, number, number)
	local apart = false
	for _, q in { a, b } do
		for i = 1, 4 do
			local p1, p2 = q[i], q[i % 4 + 1]
			local nx, nz = p2[2] - p1[2], -(p2[1] - p1[1])
			local amin, amax, bmin, bmax = math.huge, -math.huge, math.huge, -math.huge
			for _, v in a do
				local d = v[1] * nx + v[2] * nz
				amin, amax = math.min(amin, d), math.max(amax, d)
			end
			for _, v in b do
				local d = v[1] * nx + v[2] * nz
				bmin, bmax = math.min(bmin, d), math.max(bmax, d)
			end
			if amax < bmin or bmax < amin then
				apart = true
			end
		end
	end
	if not apart then
		local ax, az = (a[1][1] + a[3][1]) / 2, (a[1][2] + a[3][2]) / 2
		local bx, bz = (b[1][1] + b[3][1]) / 2, (b[1][2] + b[3][2]) / 2
		local d = math.max(math.sqrt((bx - ax) ^ 2 + (bz - az) ^ 2), 1e-9)
		return 0, (bx - ax) / d, (bz - az) / d
	end
	local best, ux, uz = math.huge, 0, 0
	local function try(px: number, pz: number, e1: { number }, e2: { number }, flip: number)
		local vx, vz = e2[1] - e1[1], e2[2] - e1[2]
		local t = math.clamp(((px - e1[1]) * vx + (pz - e1[2]) * vz) / math.max(vx * vx + vz * vz, 1e-12), 0, 1)
		local qx, qz = e1[1] + vx * t, e1[2] + vz * t
		local d = math.sqrt((px - qx) ^ 2 + (pz - qz) ^ 2)
		if d < best then
			best = d
			local n = math.max(d, 1e-9)
			ux, uz = flip * (qx - px) / n, flip * (qz - pz) / n
		end
	end
	for i = 1, 4 do
		for j = 1, 4 do
			try(a[i][1], a[i][2], b[j], b[j % 4 + 1], 1)
			try(b[i][1], b[i][2], a[j], a[j % 4 + 1], -1)
		end
	end
	return best, ux, uz
end

function TownGeom.rectsApart(a: Rect, b: Rect): number
	local dx = math.max(a.x0 - b.x1, b.x0 - a.x1, 0)
	local dz = math.max(a.z0 - b.z1, b.z0 - a.z1, 0)
	return math.sqrt(dx * dx + dz * dz)
end

-- true if segment a-b crosses or enters convex quad q
function TownGeom.segmentHits(a: { number }, b: { number }, q: { { number } }): boolean
	local function side(p: { number }, u: { number }, v: { number }): number
		return (v[1] - u[1]) * (p[2] - u[2]) - (v[2] - u[2]) * (p[1] - u[1])
	end
	local function inside(pt: { number }): boolean
		local pos, neg = false, false
		for i = 1, 4 do
			local d = side(pt, q[i], q[i % 4 + 1])
			pos = pos or d > 1e-9
			neg = neg or d < -1e-9
		end
		return not (pos and neg)
	end
	if inside(a) or inside(b) then
		return true
	end
	for i = 1, 4 do
		local u, v = q[i], q[i % 4 + 1]
		local d1, d2 = side(a, u, v), side(b, u, v)
		local d3, d4 = side(u, a, b), side(v, a, b)
		if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)) then
			return true
		end
	end
	return false
end

return TownGeom
