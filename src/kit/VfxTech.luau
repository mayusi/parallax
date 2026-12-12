-- VfxTech.luau — pure (Lune + Roblox): the pro techniques (board/plans/archive/aaa-vfx-research.md, section 7) written as layer
-- KEYS and expanded into the plain layer stack, so the game (VfxStage), the browser player, the validator and the cost
-- line all get them without knowing they exist. Called by VfxCompose.expand once every `at` is a number.
--
--   ease     any curve field may be { "ease": "backOut", "from": a, "to": b, "keys": 12, "over": [u0, u1] }
--            -> keyframes. a / b: numbers, [x, y, z] or colours. Eases: linear quadIn quadOut quadInOut cubicOut
--            expoOut expoIn backOut backIn elasticOut bounceOut snap anticipate settle
--   echo     (mesh) { "count": 4, "lag": 0.035, "fade": 0.45, "shrink": 0.97 } -> afterimages: N copies replaying the
--            mesh `lag` s apart, each fainter (x (1 - fade)) and smaller (x shrink)
--   bursts   (sprite, debris) { "count": 4, "tilt": [20, 70], "cone": 22, "stagger": 0.025, "seed": 7 } -> the
--            emission split into N cones at random tilts (debris and sparks never fly as one even sphere)
--   flicker  (light, mesh, sprite-less) { "amount": 0.35, "rate": 14, "field": "brightness", "seed": 3 } -> the
--            field's curve x (1 + amount * smooth noise), `rate` wobbles a second (living fire)
--   rim      (mesh) { "color": [..], "scale": 1.06, "transparency": 0.35 } -> a ForceField shell round the mesh (an
--            energy edge that glows at grazing angles)
--   boil     (mesh) { "texture": "...", "uvScroll": [u, v], "scale": 1.02, "transparency": .., "color": .. } -> a
--            second shell with its own texture scrolling another way (two noises crossing = boiling energy / fire)
--   path     (mesh) { "points": [p0, p1, p2, p3?], "keys": 16, "ease": "linear" } -> a Bézier `move` (offsets in the
--            layer's frame, studs); (sprite) the same curve walked by short emitter windows (`segments`, default 8)
--            - a sprite emitter cannot move, so the emission point hops along the curve
--   haze     (mesh) { "scale": 1.15, "strength": 0.5, "wobble": [amp, freq, speed] } -> a wobbling Glass shell, strength
--            0..1 = 0.99..0.96 transparent: heat shimmer (Roblox Glass refracts the OPAQUE world behind it - from
--            quality level 16 of 21 up, looked at in Studio 2026-11-15; below that it is plain see-through)
--   onDeath  (sprite) { ...sprite fields..., "ratio": 1 } -> a second sprite layer where the first one's particles die
--            (sub-emitter: each spark ends in a puff). Roblox has no particle events: the children are emitted over
--            the parents' death window, in the shell their speed carried them to
--
--   VfxTech.expand(preset) -> issues   (edits preset.layers in place; preset is an expanded copy)
local VfxStageMath = require("./VfxStageMath")

local VfxTech = {}

type Issue = { path: string, message: string, severity: string }

local function isNum(v: any): boolean
	return type(v) == "number" and v == v
end

local function isVec(v: any): boolean
	return type(v) == "table" and isNum(v[1]) and isNum(v[2]) and isNum(v[3]) and v[4] == nil
end

local function deepCopy(v: any): any
	if type(v) ~= "table" then
		return v
	end
	local out = {}
	for k, x in v do
		out[k] = deepCopy(x)
	end
	return out
end

local function round(x: number, d: number?): number
	local m = 10 ^ (d or 3)
	return math.floor(x * m + 0.5) / m
end

-- ---------------------------------------------------------------- easing (single source of truth in VfxStageMath)
local EASES = VfxStageMath.EASES
VfxTech.EASES = EASES

local function lerpValue(a: any, b: any, k: number): any
	if isNum(a) and isNum(b) then
		return a + (b - a) * k
	end
	if type(a) == "table" and type(b) == "table" and #a == #b then
		local out = {}
		for i = 1, #a do
			out[i] = lerpValue(a[i], b[i], k)
		end
		return out
	end
	return if k < 0.5 then a else b
end

local function roundValue(v: any, isColour: boolean): any
	if isNum(v) then
		return if isColour then math.clamp(math.floor(v + 0.5), 0, 255) else round(v)
	end
	if type(v) == "table" then
		local out = {}
		for i, x in v do
			out[i] = roundValue(x, isColour)
		end
		return out
	end
	return v
end

-- { ease, from, to, keys, over } -> [[u, value], ...]
function VfxTech.easeKeys(spec: any, field: string?): (any?, string?)
	local f = EASES[spec.ease]
	if not f then
		local names = {}
		for k in EASES do
			table.insert(names, k)
		end
		table.sort(names)
		return nil, `unknown ease "{tostring(spec.ease)}" ({table.concat(names, " ")})`
	end
	if spec.from == nil or spec.to == nil then
		return nil, "an ease needs from and to"
	end
	local n = math.clamp(math.floor(if isNum(spec.keys) then spec.keys else 12), 2, 40)
	local over = if type(spec.over) == "table"
			and isNum(spec.over[1])
			and isNum(spec.over[2])
		then spec.over
		else { 0, 1 }
	local u0, u1 = math.clamp(over[1], 0, 1), math.clamp(over[2], 0, 1)
	local colour = field == "color" or field == "tint"
	local keys = {}
	if u0 > 0 then
		table.insert(keys, { 0, roundValue(spec.from, colour) })
	end
	for i = 0, n - 1 do
		local t = i / (n - 1)
		table.insert(keys, { round(u0 + (u1 - u0) * t), roundValue(lerpValue(spec.from, spec.to, f(t)), colour) })
	end
	if u1 < 1 then
		table.insert(keys, { 1, roundValue(spec.to, colour) })
	end
	return keys
end

-- ---------------------------------------------------------------- noise (deterministic, smooth)
local function hash(i: number, seed: number): number
	local x = math.sin(i * 127.1 + seed * 311.7) * 43758.5453
	return x - math.floor(x)
end

local function smoothNoise(x: number, seed: number): number -- -1 .. 1
	local i = math.floor(x)
	local f = x - i
	local a, b = hash(i, seed), hash(i + 1, seed)
	local s = f * f * (3 - 2 * f)
	return (a + (b - a) * s) * 2 - 1
end

local function seedOf(name: any, given: any): number
	if isNum(given) then
		return given
	end
	local h = 7
	for i = 1, #tostring(name) do
		h = (h * 31 + string.byte(tostring(name), i)) % 100003
	end
	return h
end

local function rng(seed: number): () -> number
	local s = seed % 2147483647
	if s <= 0 then
		s += 2147483646
	end
	return function()
		s = (s * 16807) % 2147483647
		return (s - 1) / 2147483646
	end
end

local function numAt(v: any, u: number, default: number): number
	if v == nil then
		return default
	end
	if isNum(v) then
		return v
	end
	if type(v) ~= "table" or type(v[1]) ~= "table" then
		return default
	end
	return VfxStageMath.numAt(v, u, default)
end

local function maxOf(v: any): number
	if isNum(v) then
		return v
	end
	if type(v) == "table" and isNum(v[2]) then
		return v[2]
	end
	return if type(v) == "table" and isNum(v[1]) then v[1] else 0
end

local function minOf(v: any): number
	if isNum(v) then
		return v
	end
	return if type(v) == "table" and isNum(v[1]) then v[1] else 0
end

-- ---------------------------------------------------------------- Bézier & Catmull-Rom Splines
local function bezier(pts: { any }, t: number): { number }
	local work = {}
	for i, p in pts do
		work[i] = { p[1], p[2], p[3] }
	end
	for level = #work - 1, 1, -1 do
		for i = 1, level do
			local a, b = work[i], work[i + 1]
			work[i] = { a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t, a[3] + (b[3] - a[3]) * t }
		end
	end
	return work[1]
end

local function vSub(a: { number }, b: { number }): { number }
	return { a[1] - b[1], a[2] - b[2], a[3] - b[3] }
end

local function vScale(a: { number }, s: number): { number }
	return { a[1] * s, a[2] * s, a[3] * s }
end

local function vDot(a: { number }, b: { number }): number
	return a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
end

local function vCross(a: { number }, b: { number }): { number }
	return {
		a[2] * b[3] - a[3] * b[2],
		a[3] * b[1] - a[1] * b[3],
		a[1] * b[2] - a[2] * b[1],
	}
end

local function vNorm(a: { number }, fallback: { number }?): { number }
	local m = math.sqrt(a[1] * a[1] + a[2] * a[2] + a[3] * a[3])
	if m > 1e-8 then
		return { a[1] / m, a[2] / m, a[3] / m }
	end
	return fallback or { 0, 0, -1 }
end

local function rotateAxis(v: { number }, axis: { number }, theta: number): { number }
	local c, s = math.cos(theta), math.sin(theta)
	local axv = vCross(axis, v)
	local d = vDot(axis, v)
	return {
		v[1] * c + axv[1] * s + axis[1] * d * (1 - c),
		v[2] * c + axv[2] * s + axis[2] * d * (1 - c),
		v[3] * c + axv[3] * s + axis[3] * d * (1 - c),
	}
end

local function catmullRom(
	p0: { number },
	p1: { number },
	p2: { number },
	p3: { number },
	t: number,
	tension: number
): { number }
	local t2 = t * t
	local t3 = t2 * t
	local h00 = 2 * t3 - 3 * t2 + 1
	local h10 = t3 - 2 * t2 + t
	local h01 = -2 * t3 + 3 * t2
	local h11 = t3 - t2
	local out = { 0, 0, 0 }
	for i = 1, 3 do
		local m1 = tension * (p2[i] - p0[i])
		local m2 = tension * (p3[i] - p1[i])
		out[i] = h00 * p1[i] + h10 * m1 + h01 * p2[i] + h11 * m2
	end
	return out
end

function VfxTech.evalSpline(pts: { any }, s: number, closed: boolean?, tension: number?): { number }
	local n = #pts
	if n == 0 then
		return { 0, 0, 0 }
	elseif n == 1 then
		return { pts[1][1], pts[1][2], pts[1][3] }
	end
	local tau = if isNum(tension) then tension :: number else 0.5
	local isClosed = closed == true
	local segs = if isClosed then n else n - 1
	local u = if isClosed then s % 1 else math.clamp(s, 0, 1)
	local scaled = u * segs
	local seg = math.floor(scaled)
	if seg >= segs then
		seg = segs - 1
	end
	local lt = scaled - seg
	local p0, p1, p2, p3
	if isClosed then
		p0 = pts[((seg - 1) % n) + 1]
		p1 = pts[(seg % n) + 1]
		p2 = pts[((seg + 1) % n) + 1]
		p3 = pts[((seg + 2) % n) + 1]
	else
		p1 = pts[seg + 1]
		p2 = pts[seg + 2]
		p0 = if seg == 0 then vSub(vScale(pts[1], 2), pts[2]) else pts[seg]
		p3 = if seg + 2 == n then vSub(vScale(pts[n], 2), pts[n - 1]) else pts[seg + 3]
	end
	return catmullRom(p0, p1, p2, p3, lt, tau)
end

-- Build a 256-sample cumulative Euclidean arc-length LUT for uniform-speed spline parameterization.
local function buildArcLengthLUT(pts: { any }, closed: boolean, tension: number, samples: number?): ({ number }, number)
	local n = samples or 256
	local lut: { number } = table.create(n + 1, 0)
	local prev = VfxTech.evalSpline(pts, 0, closed, tension)
	local total = 0
	for i = 1, n do
		local cur = VfxTech.evalSpline(pts, i / n, closed, tension)
		local dx, dy, dz = cur[1] - prev[1], cur[2] - prev[2], cur[3] - prev[3]
		total += math.sqrt(dx * dx + dy * dy + dz * dz)
		lut[i + 1] = total
		prev = cur
	end
	return lut, total
end

local function arcLengthToParam(lut: { number }, total: number, distFrac: number): number
	local f = math.clamp(distFrac, 0, 1)
	if total <= 1e-8 or f <= 0 then
		return 0
	elseif f >= 1 then
		return 1
	end
	local target = f * total
	local n = #lut - 1
	local lo, hi = 1, n + 1
	while lo + 1 < hi do
		local mid = (lo + hi) // 2
		if lut[mid] < target then
			lo = mid
		else
			hi = mid
		end
	end
	local d0, d1 = lut[lo], lut[hi]
	local frac = if d1 > d0 then (target - d0) / (d1 - d0) else 0
	return ((lo - 1) + frac) / n
end

function VfxTech.splineLength(pts: { any }, closed: boolean?, tension: number?): number
	local _, total = buildArcLengthLUT(pts, closed == true, if isNum(tension) then tension :: number else 0.5, 256)
	return total
end

-- 1:1 with browser curves.js `evalCatmullRom3`: open uniform Catmull-Rom with phantom endpoints.
function VfxTech.evalCatmullRom3(pts: { any }, u: number, closed: boolean?, tension: number?): { number }
	return VfxTech.evalSpline(pts, u, closed == true, if isNum(tension) then tension :: number else 0.5)
end

-- 1:1 with browser curves.js `stepSpring`: unconditionally stable 2nd-order spring-damper.
-- Supports scalar number or 3-element table {x, y, z}. Returns (nextPos, nextVel).
function VfxTech.stepSpring(
	pos: any,
	vel: any,
	target: any,
	dt: number,
	freq: number?,
	damp: number?,
	response: number?
): (any, any)
	local f = math.max(if isNum(freq) then freq :: number else 3.0, 1e-3)
	local z = math.max(if isNum(damp) then damp :: number else 0.5, 0)
	local r = if isNum(response) then response :: number else 0
	local w = 2 * math.pi * f
	local h = math.clamp(dt, 0, 0.05)
	if h <= 0 then
		return pos, vel
	end
	local k1 = z / (math.pi * f)
	local k2 = math.max(1 / (w * w), h * h / 2 + h * k1 / 2, h * k1)
	local gain = 1 + r * 0.25
	if isNum(pos) then
		local v0 = if isNum(vel) then vel else 0
		local tgt = if isNum(target) then target else pos
		local acc = ((tgt - pos) * gain - k1 * v0) / k2
		local v1 = v0 + acc * h
		return pos + v1 * h, v1
	end
	local pOut = { 0, 0, 0 }
	local vOut = { 0, 0, 0 }
	for i = 1, 3 do
		local pi = if type(pos) == "table" and isNum(pos[i]) then pos[i] else 0
		local vi = if type(vel) == "table" and isNum(vel[i]) then vel[i] else 0
		local ti = if type(target) == "table" and isNum(target[i]) then target[i] else pi
		local acc = ((ti - pi) * gain - k1 * vi) / k2
		local v1 = vi + acc * h
		vOut[i] = v1
		pOut[i] = pi + v1 * h
	end
	return pOut, vOut
end

-- Extract intrinsic XYZ Euler angles (degrees) from right-handed basis [R (+X), U (+Y), B (+Z = -T)]
-- matching CFrame.Angles(rad(rx), rad(ry), rad(rz)) and THREE.Euler(rx*DEG, ry*DEG, rz*DEG, "XYZ").
local function basisToEulerXYZ(R: { number }, U: { number }, B: { number }): (number, number, number)
	local ry = math.asin(math.clamp(B[1], -1, 1))
	local rx, rz
	if math.abs(B[1]) < 0.99999 then
		rx = math.atan2(-B[2], B[3])
		rz = math.atan2(-U[1], R[1])
	else
		rx = math.atan2(U[3], U[2])
		rz = 0
	end
	return math.deg(rx), math.deg(ry), math.deg(rz)
end

-- Places interlocking 3D chain links along a spine polyline using Parallel-Transport Bishop frames
-- and optional 90-degree alternating roll twist (`twist90`, default true).
-- Returns array of { position = {x,y,z}, right = R, up = U, forward = T, euler = {rx,ry,rz}, cframe = CFrame? }.
function VfxTech.chainLinks(spinePts: { any }, linkLength: number?, twist90: boolean?, maxCount: number?): { any }
	local nPts = if type(spinePts) == "table" then #spinePts else 0
	if nPts < 2 then
		return {}
	end
	local cum: { number } = table.create(nPts, 0)
	local total = 0
	for i = 2, nPts do
		local a, b = spinePts[i - 1], spinePts[i]
		local dx, dy, dz = b[1] - a[1], b[2] - a[2], b[3] - a[3]
		total += math.sqrt(dx * dx + dy * dy + dz * dz)
		cum[i] = total
	end
	if total <= 1e-6 then
		return {}
	end
	local step = math.max(if isNum(linkLength) then linkLength :: number else 0.45, 0.05)
	local count = math.max(1, math.floor(total / step))
	if isNum(maxCount) and (maxCount :: number) > 0 then
		count = math.min(count, math.floor(maxCount :: number))
	end
	local function samplePoly(dist: number): ({ number }, { number })
		local d = math.clamp(dist, 0, total)
		local seg = 1
		for i = 2, nPts do
			if cum[i] >= d or i == nPts then
				seg = i - 1
				break
			end
		end
		local a, b = spinePts[seg], spinePts[seg + 1]
		local span = cum[seg + 1] - cum[seg]
		local f = if span > 1e-6 then math.clamp((d - cum[seg]) / span, 0, 1) else 0
		local p = { a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f, a[3] + (b[3] - a[3]) * f }
		local t = vNorm(vSub(b, a), { 0, 0, -1 })
		return p, t
	end
	local doTwist = twist90 ~= false
	local out: { any } = table.create(count)
	local prevT: { number }? = nil
	local curU: { number } = { 0, 1, 0 }
	local curR: { number } = { 1, 0, 0 }
	local hasCF = typeof ~= nil and CFrame ~= nil and Vector3 ~= nil
	for k = 1, count do
		local dist = (k - 0.5) * (total / count)
		local pos, T = samplePoly(dist)
		if prevT == nil then
			local ref = if math.abs(T[2]) < 0.95 then { 0, 1, 0 } else { 1, 0, 0 }
			curR = vNorm(vCross(T, ref), { 1, 0, 0 })
			curU = vNorm(vCross(curR, T), { 0, 1, 0 })
		else
			local ax = vCross(prevT, T)
			local axLen = math.sqrt(vDot(ax, ax))
			if axLen > 1e-6 then
				local axUnit = { ax[1] / axLen, ax[2] / axLen, ax[3] / axLen }
				local theta = math.acos(math.clamp(vDot(prevT, T), -1, 1))
				curU = rotateAxis(curU, axUnit, theta)
			end
			curR = vNorm(vCross(T, curU), curR)
			curU = vNorm(vCross(curR, T), curU)
		end
		prevT = T
		local R, U = curR, curU
		if doTwist and (k % 2 == 0) then
			-- Rotate 90 deg around tangent T: R' = U, U' = -R
			R, U = curU, vScale(curR, -1)
		end
		local rx, ry, rz = basisToEulerXYZ(R, U, vScale(T, -1))
		local cf: any = nil
		if hasCF then
			cf = CFrame.fromMatrix(
				Vector3.new(pos[1], pos[2], pos[3]),
				Vector3.new(R[1], R[2], R[3]),
				Vector3.new(U[1], U[2], U[3]),
				Vector3.new(-T[1], -T[2], -T[3])
			)
		end
		out[k] = {
			position = pos,
			right = R,
			up = U,
			forward = T,
			euler = { round(rx, 2), round(ry, 2), round(rz, 2) },
			cframe = cf,
		}
	end
	return out
end

-- Trim a vec3 keyframe curve [[u, [x,y,z], ease?], ...] to [0, keepFrac] and re-normalize u to [0, 1]
-- so syncEnd chain segments preserve exact head velocity while terminating simultaneously at headEnd.
local function trimVecCurve(seq: any, keepFrac: number): any
	if type(seq) ~= "table" or type(seq[1]) ~= "table" then
		return seq
	end
	local f = math.clamp(keepFrac, 1e-4, 1)
	if f >= 1 - 1e-5 then
		return seq
	end
	local out: { any } = {}
	for _, kv in seq do
		if kv[1] < f - 1e-5 then
			local entry: { any } = { round(kv[1] / f), deepCopy(kv[2]) }
			if kv[3] ~= nil then
				entry[3] = kv[3]
			end
			table.insert(out, entry)
		end
	end
	local endV = VfxStageMath.vecAt(seq, f)
	table.insert(out, { 1, { round(endV.X, 3), round(endV.Y, 3), round(endV.Z, 3) } })
	if #out < 2 then
		local startV = VfxStageMath.vecAt(seq, 0)
		out = {
			{ 0, { round(startV.X, 3), round(startV.Y, 3), round(startV.Z, 3) } },
			{ 1, { round(endV.X, 3), round(endV.Y, 3), round(endV.Z, 3) } },
		}
	else
		out[1][1] = 0
	end
	return out
end

local function unwrapDeg(ang: number, prev: number): number
	while ang - prev > 180 do
		ang -= 360
	end
	while ang - prev < -180 do
		ang += 360
	end
	return ang
end

-- Pick whichever equivalent XYZ Euler branch (Branch 1: (rx, ry, rz) vs Branch 2: (rx+180, 180-ry, rz+180))
-- is closest to the previous keyframe so heading smoothly crosses ry = +-90 deg with zero 180-deg flip.
local function continuousEulerXYZ(
	rx: number,
	ry: number,
	rz: number,
	prevRx: number,
	prevRy: number,
	prevRz: number
): (number, number, number)
	local a1 = unwrapDeg(rx, prevRx)
	local b1 = unwrapDeg(ry, prevRy)
	local c1 = unwrapDeg(rz, prevRz)
	local d1 = (a1 - prevRx) ^ 2 + (b1 - prevRy) ^ 2 + (c1 - prevRz) ^ 2

	local a2 = unwrapDeg(rx + 180, prevRx)
	local b2 = unwrapDeg(180 - ry, prevRy)
	local c2 = unwrapDeg(rz + 180, prevRz)
	local d2 = (a2 - prevRx) ^ 2 + (b2 - prevRy) ^ 2 + (c2 - prevRz) ^ 2

	if d2 < d1 then
		return a2, b2, c2
	end
	return a1, b1, c1
end

-- ---------------------------------------------------------------- the techniques
local MESH_ONLY = { echo = true, rim = true, boil = true, haze = true, orbit = true, spline = true, chain = true }
local TECH_KEYS = {
	echo = true,
	rim = true,
	boil = true,
	bursts = true,
	flicker = true,
	path = true,
	onDeath = true,
	orbit = true,
	spline = true,
	chain = true,
}

local function scaleCurve(v: any, k: number): any
	if v == nil then
		return k
	end
	if isNum(v) then
		return v * k
	end
	if isVec(v) then
		return { v[1] * k, v[2] * k, v[3] * k }
	end
	if type(v) == "table" and type(v[1]) == "table" then
		local out = {}
		for i, kv in v do
			if kv[3] ~= nil then
				out[i] = { kv[1], scaleCurve(kv[2], k), kv[3] }
			else
				out[i] = { kv[1], scaleCurve(kv[2], k) }
			end
		end
		return out
	end
	return v
end

local function fadeCurve(v: any, keep: number): any -- transparency t -> 1 - (1 - t) * keep
	if v == nil then
		return round(1 - keep)
	end
	if isNum(v) then
		return round(1 - (1 - v) * keep)
	end
	if type(v) == "table" and type(v[1]) == "table" then
		local out = {}
		for i, kv in v do
			if kv[3] ~= nil then
				out[i] = { kv[1], round(1 - (1 - kv[2]) * keep), kv[3] }
			else
				out[i] = { kv[1], round(1 - (1 - kv[2]) * keep) }
			end
		end
		return out
	end
	return v
end

local function shellOf(el: any, suffix: string, k: number): any
	local c = deepCopy(el)
	c.name = el.name .. suffix
	c.scale = scaleCurve(el.scale, k)
	c.echo, c.rim, c.boil, c.flicker, c.path, c.orbit, c.spline, c.chain = nil, nil, nil, nil, nil, nil, nil, nil
	c.outline, c.outlineWidth, c.toon = nil, nil, nil
	return c
end

function VfxTech.expand(preset: any): { Issue }
	local issues: { Issue } = {}
	if type(preset) ~= "table" or type(preset.layers) ~= "table" then
		return issues
	end
	local function err(path: string, message: string)
		table.insert(issues, { path = path, message = message, severity = "error" })
	end
	local out = {}
	for i, el in preset.layers do
		if type(el) ~= "table" then
			table.insert(out, el)
			continue
		end
		local p = `layers[{i}]({tostring(el.name)})`
		-- ease: any field written as { ease, from, to } (a technique's own `ease`, e.g. path.ease, is not a curve)
		for field, v in el do
			if not TECH_KEYS[field] and type(v) == "table" and type(v.ease) == "string" then
				local keys, why = VfxTech.easeKeys(v, field)
				if keys then
					el[field] = keys
				else
					err(`{p}.{field}`, why or "bad ease")
					el[field] = nil
				end
			end
		end
		-- lit variants: the default texture (what a server-side or camera-less stage shows) is the top-lit one
		if type(el.views) == "table" and el.texture == nil then -- impostors: the default is the 0-degree view
			el.texture = el.views["0"] or el.views[0]
		end
		if type(el.lit) == "table" and el.texture == nil then
			el.texture = el.lit.top or el.lit.left or el.lit.right or el.lit.front or el.lit.back
		end
		for key in MESH_ONLY do
			if el[key] ~= nil and el.kind ~= "mesh" then
				err(`{p}.{key}`, `{key} is a mesh technique (this layer is a {tostring(el.kind)})`)
				el[key] = nil
			end
		end
		local extra = {}
		local consumed = false
		-- flicker
		local fl = el.flicker
		if fl ~= nil then
			el.flicker = nil
			if type(fl) ~= "table" then
				err(`{p}.flicker`, "flicker is { amount, rate, field, seed }")
			elseif el.kind ~= "light" and el.kind ~= "mesh" and el.kind ~= "glow" then
				err(
					`{p}.flicker`,
					"flicker drives a light, mesh or glow curve (sprites are NumberSequences: 20 keys max)"
				)
			else
				local field = if type(fl.field) == "string" then fl.field else "brightness"
				local life = if isNum(el.life) then el.life else 1
				local rate = if isNum(fl.rate) then math.max(fl.rate, 0.5) else 12
				local amount = if isNum(fl.amount) then math.clamp(fl.amount, 0, 1) else 0.3
				local n = math.clamp(math.ceil(life * rate * 2) + 1, 3, 120)
				local seed = seedOf(el.name, fl.seed)
				local base = el[field]
				local keys = {}
				for k = 0, n - 1 do
					local u = k / (n - 1)
					local wob = 1 + amount * smoothNoise(u * life * rate, seed)
					table.insert(keys, { round(u), round(numAt(base, u, 1) * wob) })
				end
				el[field] = keys
			end
		end
		-- path
		local pa = el.path
		if pa ~= nil then
			el.path = nil
			local pts = type(pa) == "table" and pa.points
			local okPts = type(pts) == "table" and #pts >= 2 and #pts <= 6
			if okPts then
				for _, q in pts do
					okPts = okPts and isVec(q)
				end
			end
			if not okPts then
				err(`{p}.path`, "path is { points: 2-6 [x, y, z] (offsets in studs), keys?, ease?, segments? }")
			elseif el.kind == "mesh" then
				if el.move ~= nil then
					err(`{p}.path`, "a mesh has a path OR a move, not both")
				else
					local n = math.clamp(math.floor(if isNum(pa.keys) then pa.keys else 16), 2, 60)
					local f = EASES[pa.ease or "linear"] or EASES.linear
					local mv: { any } = {}
					for k = 0, n - 1 do
						local u = k / (n - 1)
						local b = bezier(pts, f(u))
						local key: { any } = { round(u), { round(b[1], 2), round(b[2], 2), round(b[3], 2) } }
						table.insert(mv, key)
					end
					el.move = mv
				end
			elseif el.kind == "sprite" then
				if not isVec(el.point) then
					err(`{p}.path`, "a sprite path needs a [x, y, z] point (the curve is added to it)")
				else
					local dur = if isNum(el["for"]) then el["for"] else 0.5
					local segs = math.clamp(math.floor(if isNum(pa.segments) then pa.segments else 8), 2, 30)
					local f = EASES[pa.ease or "linear"] or EASES.linear
					local w = dur / segs
					for k = 0, segs - 1 do
						local c = deepCopy(el)
						c.name = `{el.name}_p{k + 1}`
						c.at = round((el.at or 0) + k * w)
						c["for"] = round(w)
						local b = bezier(pts, f((k + 0.5) / segs))
						c.point =
							{ round(el.point[1] + b[1], 2), round(el.point[2] + b[2], 2), round(el.point[3] + b[3], 2) }
						if isNum(el.count) then
							c.count = math.max(1, math.ceil(el.count / segs))
						end
						table.insert(extra, c)
					end
					consumed = true
				end
			else
				err(`{p}.path`, "path moves a mesh or walks a sprite emitter")
			end
		end
		if consumed then
			for _, c in extra do
				table.insert(out, c)
			end
			continue
		end
		-- orbit (mesh): curved 3D helical/orbital path + tangent-banked animated rotate keyframes
		local orb = el.orbit
		if orb ~= nil then
			el.orbit = nil
			if type(orb) ~= "table" then
				err(`{p}.orbit`, "orbit is { radius, height, turns, phase?, tilt?, bank?, ease?, keys? }")
			elseif el.move ~= nil then
				err(`{p}.orbit`, "a mesh has an orbit OR a move, not both")
			elseif orb.ease ~= nil and (type(orb.ease) ~= "string" or not EASES[orb.ease]) then
				err(`{p}.orbit.ease`, `unknown ease "{tostring(orb.ease)}"`)
			else
				local function pairRange(val: any, dflt: number): (number, number)
					if isNum(val) then
						return val, val
					elseif type(val) == "table" and isNum(val[1]) and isNum(val[2]) then
						return val[1], val[2]
					end
					return dflt, dflt
				end
				local r0, r1 = pairRange(orb.radius, 2)
				local h0, h1 = pairRange(orb.height, 0)
				local turns = if isNum(orb.turns) then orb.turns else 1
				local phaseRad = math.rad(if isNum(orb.phase) then orb.phase else 0)
				local tiltRad = math.rad(if isNum(orb.tilt) then orb.tilt else 0)
				local bankDeg = if isNum(orb.bank) then orb.bank else 0
				local cosT, sinT = math.cos(tiltRad), math.sin(tiltRad)
				local n = math.clamp(math.floor(if isNum(orb.keys) then orb.keys else 24), 4, 60)
				local easeFn = if type(orb.ease) == "string" then EASES[orb.ease] else EASES.linear
				local baseRot = if isVec(el.rotate) then el.rotate else { 0, 0, 0 }
				local function orbitPos(s: number): (number, number, number)
					local r = r0 + (r1 - r0) * s
					local py = h0 + (h1 - h0) * s
					local ang = phaseRad + s * turns * (math.pi * 2)
					local px, pz = r * math.cos(ang), r * math.sin(ang)
					return px, py * cosT - pz * sinT, py * sinT + pz * cosT
				end
				local mv: { any } = {}
				local rots: { any } = {}
				local eps = 1e-4
				for k = 0, n - 1 do
					local u = k / (n - 1)
					local s = easeFn(u)
					local x, y, z = orbitPos(s)
					local x0, y0, z0 = orbitPos(s - eps)
					local x1, y1, z1 = orbitPos(s + eps)
					local tx, ty, tz = x1 - x0, y1 - y0, z1 - z0
					local horiz = math.sqrt(tx * tx + tz * tz)
					local yaw = if horiz > 1e-6 then math.deg(math.atan2(-tx, -tz)) else 0
					local pitch = math.deg(math.atan2(ty, math.max(horiz, 1e-5)))
					local uKey = round(u)
					table.insert(mv, { uKey, { round(x, 3), round(y, 3), round(z, 3) } })
					table.insert(rots, {
						uKey,
						{
							round(baseRot[1] + pitch, 1),
							round(baseRot[2] + yaw, 1),
							round(baseRot[3] + bankDeg, 1),
						},
					})
				end
				el.move = mv
				el.rotate = rots
			end
		end
		-- spline (mesh): Catmull-Rom 3D curve (uniform 256-pt arc-length LUT by default) + Parallel-Transport (Bishop) frames + curvature banking -> move + rotate
		local splineTotalLen: number? = nil
		local sp = el.spline
		if sp ~= nil then
			el.spline = nil
			local pts = type(sp) == "table" and sp.points
			local okPts = type(pts) == "table" and #pts >= 2
			if okPts then
				for _, q in pts do
					okPts = okPts and isVec(q)
				end
			end
			if not okPts then
				err(
					`{p}.spline`,
					"spline is { points: >=2 [x, y, z], closed?, tension?, ease?, bank?, keys?, arcLength? }"
				)
			elseif el.move ~= nil then
				err(`{p}.spline`, "a mesh has a spline OR a move, not both")
			elseif sp.ease ~= nil and (type(sp.ease) ~= "string" or not EASES[sp.ease]) then
				err(`{p}.spline.ease`, `unknown ease "{tostring(sp.ease)}"`)
			else
				local closed = sp.closed == true
				local tension = if isNum(sp.tension) then sp.tension else 0.5
				local bankDeg = if isNum(sp.bank) then sp.bank else 0
				local useArc = sp.arcLength ~= false
				local n = math.clamp(math.floor(if isNum(sp.keys) then sp.keys else 32), 4, 120)
				local easeFn = if type(sp.ease) == "string" then EASES[sp.ease] else EASES.linear
				local baseRot = if isVec(el.rotate) then el.rotate else { 0, 0, 0 }
				local lut, totalLen = buildArcLengthLUT(pts, closed, tension, 256)
				splineTotalLen = totalLen
				local eps = 1e-4
				local posList: { { number } } = table.create(n)
				local tanList: { { number } } = table.create(n)
				for k = 1, n do
					local u = (k - 1) / (n - 1)
					local s = easeFn(u)
					local param = if useArc then arcLengthToParam(lut, totalLen, s) else s
					posList[k] = VfxTech.evalSpline(pts, param, closed, tension)
					local pA = if closed then (param - eps) % 1 else math.max(0, param - eps)
					local pB = if closed then (param + eps) % 1 else math.min(1, param + eps)
					local dP =
						vSub(VfxTech.evalSpline(pts, pB, closed, tension), VfxTech.evalSpline(pts, pA, closed, tension))
					tanList[k] = vNorm(dP, if k > 1 then tanList[k - 1] else { 0, 0, -1 })
				end
				-- Parallel-Transport (Bishop) frames: -Z forward = tangent, +X right, +Y up
				local rightList: { { number } } = table.create(n)
				local upList: { { number } } = table.create(n)
				local t0 = tanList[1]
				local ref = if math.abs(t0[2]) < 0.95 then { 0, 1, 0 } else { 1, 0, 0 }
				rightList[1] = vNorm(vCross(t0, ref), { 1, 0, 0 })
				upList[1] = vNorm(vCross(rightList[1], t0), { 0, 1, 0 })
				for k = 2, n do
					local prevT, curT = tanList[k - 1], tanList[k]
					local ax = vCross(prevT, curT)
					local axLen = math.sqrt(vDot(ax, ax))
					local curU = upList[k - 1]
					if axLen > 1e-6 then
						local axUnit = { ax[1] / axLen, ax[2] / axLen, ax[3] / axLen }
						local theta = math.acos(math.clamp(vDot(prevT, curT), -1, 1))
						curU = rotateAxis(curU, axUnit, theta)
					end
					local curR = vNorm(vCross(curT, curU), rightList[k - 1])
					curU = vNorm(vCross(curR, curT), upList[k - 1])
					rightList[k] = curR
					upList[k] = curU
				end
				local mv: { any } = {}
				local rots: { any } = {}
				local prevRx, prevRy, prevRz = nil :: number?, nil :: number?, nil :: number?
				for k = 1, n do
					local u = (k - 1) / (n - 1)
					local R, U, T = rightList[k], upList[k], tanList[k]
					if bankDeg ~= 0 then
						local tPrev = tanList[math.max(1, k - 1)]
						local tNext = tanList[math.min(n, k + 1)]
						local lat = vDot(vSub(tNext, tPrev), R)
						local bankRad = math.rad(bankDeg) * math.clamp(lat * 4, -1, 1)
						if math.abs(bankRad) > 1e-5 then
							R = vNorm(rotateAxis(R, T, bankRad), R)
							U = vNorm(vCross(R, T), U)
						end
					end
					local rx, ry, rz = basisToEulerXYZ(R, U, vScale(T, -1))
					if prevRx ~= nil and prevRy ~= nil and prevRz ~= nil then
						rx, ry, rz = continuousEulerXYZ(rx, ry, rz, prevRx, prevRy, prevRz)
					end
					prevRx, prevRy, prevRz = rx, ry, rz
					local uKey = round(u)
					local pos = posList[k]
					table.insert(mv, { uKey, { round(pos[1], 3), round(pos[2], 3), round(pos[3], 3) } })
					table.insert(rots, {
						uKey,
						{
							round(baseRot[1] + rx, 1),
							round(baseRot[2] + ry, 1),
							round(baseRot[3] + rz, 1),
						},
					})
				end
				el.move = mv
				el.rotate = rots
			end
		end
		-- chain (mesh): articulated staggered tapering spine segments (<name>.seg1..N) riding the same path
		local ch = el.chain
		if ch ~= nil then
			el.chain = nil
			local hasLag = type(ch) == "table" and isNum(ch.lag)
			local hasSpacing = type(ch) == "table" and isNum(ch.spacing)
			if type(ch) ~= "table" or not isNum(ch.count) or (not hasLag and not hasSpacing) then
				err(
					`{p}.chain`,
					"chain is { count: 2..32, lag?: seconds, spacing?: studs, syncEnd?, taper?, fadeTail?, shell?, shape?, params?, scale? }"
				)
			elseif ch.count < 2 or ch.count > 32 then
				err(`{p}.chain.count`, "chain.count must be 2..32")
			elseif hasLag and ch.lag < 0 then
				err(`{p}.chain.lag`, "chain.lag must be >= 0")
			elseif hasSpacing and ch.spacing <= 0 then
				err(`{p}.chain.spacing`, "chain.spacing must be > 0 studs")
			else
				local count = math.clamp(math.floor(ch.count), 2, 32)
				local headAt = if isNum(el.at) then el.at else 0
				local headLife = if isNum(el.life) then math.max(el.life, 0.05) else 1
				local headEnd = headAt + headLife
				local lag: number
				if hasSpacing then
					if splineTotalLen ~= nil and splineTotalLen > 1e-4 then
						lag = (ch.spacing / splineTotalLen) * headLife
					elseif hasLag then
						lag = ch.lag
					else
						lag = ch.spacing * 0.04
					end
				else
					lag = ch.lag
				end
				local syncEnd = ch.syncEnd == true
				local taper0, taper1 = 1.0, 0.25
				if type(ch.taper) == "table" and isNum(ch.taper[1]) and isNum(ch.taper[2]) then
					taper0, taper1 = ch.taper[1], ch.taper[2]
				end
				local fadeTail = if isNum(ch.fadeTail) then math.clamp(ch.fadeTail, 0, 1) else 0
				for k = 1, count do
					local frac = if count > 1 then (k - 1) / (count - 1) else 0
					local taperK = taper0 + (taper1 - taper0) * frac
					local c = deepCopy(el)
					c.name = `{el.name}.seg{k}`
					local segAt = round(headAt + k * lag)
					c.at = segAt
					c.chain, c.spline, c.orbit, c.path, c.echo, c.rim, c.boil, c.haze, c.flicker =
						nil, nil, nil, nil, nil, nil, nil, nil, nil
					if syncEnd then
						local remain = math.max(0.05, headEnd - segAt)
						c.life = round(remain)
						local keepFrac = math.clamp(remain / headLife, 0.05, 1)
						if keepFrac < 1 - 1e-4 then
							c.move = trimVecCurve(c.move, keepFrac)
							c.rotate = trimVecCurve(c.rotate, keepFrac)
						end
					end
					if type(ch.shell) == "string" then
						c.shell = ch.shell
						c.shape = nil
					elseif type(ch.shape) == "string" then
						c.shape = ch.shape
						c.shell = nil
					end
					if type(ch.params) == "table" then
						c.params = deepCopy(ch.params)
					end
					local baseScale = if ch.scale ~= nil then deepCopy(ch.scale) else el.scale
					c.scale = scaleCurve(baseScale, taperK)
					if fadeTail > 0 then
						c.transparency = fadeCurve(el.transparency, math.clamp(1 - fadeTail * frac, 0.02, 1))
					end
					table.insert(extra, c)
				end
			end
		end
		-- onDeath (sub-emitter)
		local od = el.onDeath
		if od ~= nil then
			el.onDeath = nil
			if type(od) ~= "table" or el.kind ~= "sprite" then
				err(`{p}.onDeath`, "onDeath { ...sprite fields, ratio } follows a sprite layer")
			else
				local lo, hi = minOf(el.lifetime or 1), maxOf(el.lifetime or 1)
				local reach = maxOf(el.speed or 0) * (lo + hi) / 2 * (if isNum(el.drag) and el.drag > 0 then 0.5 else 1)
				local c = deepCopy(el)
				for k, v in od do
					c[k] = deepCopy(v)
				end
				c.name = if type(od.name) == "string" then od.name else el.name .. "_death"
				c.ratio = nil
				c.onDeath, c.bursts, c.path = nil, nil, nil
				c.at = round((el.at or 0) + lo)
				c["for"] = round((if isNum(el["for"]) then el["for"] else 0) + math.max(hi - lo, 0.05))
				local ratio = if isNum(od.ratio) then od.ratio else 1
				if isNum(el.count) and od.count == nil then
					c.count = nil
					c.rate = round(el.count * ratio / c["for"], 2)
				elseif isNum(el.rate) and od.rate == nil then
					c.rate = round(el.rate * ratio, 2)
				end
				if od.shape == nil then
					local s = round(math.max(reach * 2, 0.5), 2)
					c.shape = { type = "Sphere", size = { s, s, s }, style = "Surface" }
				end
				if od.speed == nil then
					c.speed = { 0, 1 }
				end
				table.insert(extra, c)
			end
		end
		-- bursts
		local bu = el.bursts
		if bu ~= nil then
			el.bursts = nil
			if type(bu) ~= "table" or (el.kind ~= "sprite" and el.kind ~= "debris") then
				err(
					`{p}.bursts`,
					"bursts { count, tilt: [min, max], cone, stagger, seed } split a sprite or debris layer"
				)
			else
				local n = math.clamp(math.floor(if isNum(bu.count) then bu.count else 4), 2, 8)
				local tilt = if type(bu.tilt) == "table" then bu.tilt else { 20, 70 }
				local cone = if isNum(bu.cone) then bu.cone else 22
				local stagger = if isNum(bu.stagger) then bu.stagger else 0.025
				local r = rng(seedOf(el.name, bu.seed))
				local base = el.rotate or { 0, 0, 0 }
				local yaw0 = r() * 360
				for k = 1, n do
					local c = deepCopy(el)
					c.name = `{el.name}_b{k}`
					c.at = round((el.at or 0) + (k - 1) * stagger)
					local t = minOf(tilt) + (maxOf(tilt) - minOf(tilt)) * r()
					local yaw = yaw0 + (k - 1) * 360 / n + (r() - 0.5) * 360 / n * 0.6
					-- tilt +Y (the emission axis) away by t degrees toward the yaw direction
					c.rotate = {
						round(base[1] + t * math.cos(math.rad(yaw)), 1),
						base[2],
						round(base[3] + t * math.sin(math.rad(yaw)), 1),
					}
					if c.kind == "sprite" then
						c.spread = cone -- the key the stage and the player READ (spreadAngle was never read: every burst flew in a line)
						if isNum(el.count) then
							c.count = math.max(1, math.ceil(el.count / n * (0.6 + 0.8 * r())))
						end
						if isNum(el.rate) then
							c.rate = round(el.rate / n, 2)
						end
					else
						c.count = math.max(1, math.ceil((el.count or 8) / n))
						c.spread = cone
						if c.seed ~= nil then
							c.seed = (c.seed or 0) + k
						end
					end
					table.insert(extra, c)
				end
				for _, c in extra do
					table.insert(out, c)
				end
				continue
			end
		end
		-- echo (afterimages)
		local ec = el.echo
		if ec ~= nil then
			el.echo = nil
			if type(ec) ~= "table" then
				err(`{p}.echo`, "echo is { count, lag, fade, shrink }")
			else
				local n = math.clamp(math.floor(if isNum(ec.count) then ec.count else 4), 1, 8)
				local lag = if isNum(ec.lag) then ec.lag else 0.035
				local fade = if isNum(ec.fade) then math.clamp(ec.fade, 0, 0.95) else 0.45
				local shrink = if isNum(ec.shrink) then ec.shrink else 0.97
				for k = 1, n do
					local c = shellOf(el, `_echo{k}`, shrink ^ k)
					c.at = round((el.at or 0) + k * lag)
					c.transparency = fadeCurve(el.transparency, (1 - fade) ^ k)
					c.glow = if el.glow ~= nil then scaleCurve(el.glow, (1 - fade) ^ k) else nil
					table.insert(extra, c)
				end
			end
		end
		-- rim
		local ri = el.rim
		if ri ~= nil then
			el.rim = nil
			if type(ri) ~= "table" then
				err(`{p}.rim`, "rim is { color, scale, transparency }")
			else
				local c = shellOf(el, "_rim", if isNum(ri.scale) then ri.scale else 1.06)
				c.material, c.texture, c.surface, c.uvScroll, c.flipbook, c.erode, c.glow =
					"ForceField", nil, nil, nil, nil, nil, nil
				c.color = ri.color or el.color
				c.transparency = if ri.transparency ~= nil then ri.transparency else fadeCurve(el.transparency, 0.65)
				table.insert(extra, c)
			end
		end
		-- boil
		local bo = el.boil
		if bo ~= nil then
			el.boil = nil
			if type(bo) ~= "table" or type(bo.texture) ~= "string" then
				err(`{p}.boil`, "boil is { texture, uvScroll, scale, color, transparency }")
			else
				local c = shellOf(el, "_boil", if isNum(bo.scale) then bo.scale else 1.02)
				c.texture = bo.texture
				c.uvScroll = bo.uvScroll or { -(el.uvScroll and el.uvScroll[1] or 0.1), 0.25 }
				c.flipbook = nil
				if bo.color ~= nil then
					c.color = bo.color
				end
				c.transparency = if bo.transparency ~= nil then bo.transparency else fadeCurve(el.transparency, 0.6)
				table.insert(extra, c)
			end
		end
		-- haze: heat shimmer - a slightly larger Glass shell that wobbles (Roblox Glass bends the OPAQUE world behind it:
		-- from quality level 16 of 21 up - looked at in Studio, 2026-11-15: 16, 18, 21 bend; 15, 14, 8, 1 do not - not
		-- particles, not on phones - kit vfx cost --mobile names it)
		local hz = el.haze
		if hz ~= nil then
			el.haze = nil
			if type(hz) ~= "table" then
				err(`{p}.haze`, "haze is { scale, strength, wobble }")
			else
				local c = shellOf(el, "_haze", if isNum(hz.scale) then hz.scale else 1.15)
				c.material, c.texture, c.surface, c.uvScroll, c.flipbook, c.erode, c.glow, c.smooth =
					"Glass", nil, nil, nil, nil, nil, nil, true
				c.color = { 255, 255, 255 }
				local strength = if isNum(hz.strength) then math.clamp(hz.strength, 0, 1) else 0.5
				-- strength 0..1 -> the shell 0.99..0.96 transparent (V4 3.1 / 13.3; the owner, 2026-11-21: "Yes, remap
				-- haze"). Glass that is any less clear reads as a grey bubble, not shimmer; the bend is the material's
				-- own. It was 1 - 0.35 x strength (0.825 at the default), measured in Studio by vfx_stage_parity
				c.transparency = fadeCurve(el.transparency, 0.01 + 0.03 * strength)
				c.wobble = if type(hz.wobble) == "table" then hz.wobble else { 0.08, 6, 9 }
				table.insert(extra, c)
			end
		end
		table.insert(out, el)
		for _, c in extra do
			table.insert(out, c)
		end
	end
	preset.layers = out
	return issues
end

return VfxTech
