-- VfxStageMath (ReplicatedStorage.kit.VfxStageMath) — pure sequence, curve, easing, and spin math
-- extracted from VfxStage.luau for clean core-vs-engine separation and pure Lune unit testing.
local VfxStageMath = {}

local C1 = 1.70158
local EASES: { [string]: (number) -> number } = {
	linear = function(t: number): number
		return t
	end,
	quadIn = function(t: number): number
		return t * t
	end,
	quadOut = function(t: number): number
		return 1 - (1 - t) * (1 - t)
	end,
	quadInOut = function(t: number): number
		return if t < 0.5 then 2 * t * t else 1 - (-2 * t + 2) ^ 2 / 2
	end,
	cubicIn = function(t: number): number
		return t * t * t
	end,
	cubicOut = function(t: number): number
		return 1 - (1 - t) ^ 3
	end,
	cubicInOut = function(t: number): number
		return if t < 0.5 then 4 * t * t * t else 1 - (-2 * t + 2) ^ 3 / 2
	end,
	expoIn = function(t: number): number
		return if t <= 0 then 0 else 2 ^ (10 * t - 10)
	end,
	expoOut = function(t: number): number
		return if t >= 1 then 1 else 1 - 2 ^ (-10 * t)
	end,
	expoInOut = function(t: number): number
		if t <= 0 then
			return 0
		elseif t >= 1 then
			return 1
		elseif t < 0.5 then
			return 2 ^ (20 * t - 10) / 2
		end
		return (2 - 2 ^ (-20 * t + 10)) / 2
	end,
	backIn = function(t: number): number
		return (C1 + 1) * t ^ 3 - C1 * t * t
	end,
	backOut = function(t: number): number
		return 1 + (C1 + 1) * (t - 1) ^ 3 + C1 * (t - 1) ^ 2
	end,
	elasticOut = function(t: number): number
		if t <= 0 or t >= 1 then
			return t
		end
		return 2 ^ (-10 * t) * math.sin((t * 10 - 0.75) * (2 * math.pi / 3)) + 1
	end,
	bounceOut = function(t: number): number
		local n, d = 7.5625, 2.75
		if t < 1 / d then
			return n * t * t
		elseif t < 2 / d then
			t -= 1.5 / d
			return n * t * t + 0.75
		elseif t < 2.5 / d then
			t -= 2.25 / d
			return n * t * t + 0.9375
		end
		t -= 2.625 / d
		return n * t * t + 0.984375
	end,
	snap = function(t: number): number
		return if t >= 1 then 1 else 1 - 2 ^ (-18 * t)
	end,
	anticipate = function(t: number): number
		local s = 2.6
		return (s + 1) * t ^ 3 - s * t * t
	end,
	settle = function(t: number): number
		if t >= 1 then
			return 1
		end
		return 1 - math.exp(-7 * t) * math.cos(9 * t)
	end,
	smooth = function(t: number): number
		return t * t * (3 - 2 * t)
	end,
}

VfxStageMath.EASES = EASES

function VfxStageMath.evalEase(t: number, name: string?): number
	local u = math.clamp(t, 0, 1)
	if type(name) ~= "string" then
		return u
	end
	local fn = EASES[name]
	if not fn then
		return u
	end
	return fn(u)
end

local function segEase(a: any, b: any): string?
	if type(a[3]) == "string" then
		return a[3]
	elseif type(b[3]) == "string" then
		return b[3]
	end
	return nil
end

function VfxStageMath.isSeq(v: any): boolean
	return type(v) == "table" and type(v[1]) == "table"
end

function VfxStageMath.numAt(v: any, u: number, default: number, e: number?): number
	if v == nil then
		return default
	end
	if type(v) == "number" then
		return v
	end
	local function valOf(q: any): number
		if e ~= nil and type(q[3]) == "number" then
			return q[2] + q[3] * e
		end
		return q[2]
	end
	for i = 1, #v - 1 do
		local a, b = v[i], v[i + 1]
		if u <= b[1] then
			local rawK = math.clamp(if b[1] > a[1] then (u - a[1]) / (b[1] - a[1]) else 0, 0, 1)
			local en = segEase(a, b)
			local k = if en then VfxStageMath.evalEase(rawK, en) else rawK
			local va, vb = valOf(a), valOf(b)
			return va + (vb - va) * k
		end
	end
	return valOf(v[#v])
end

local function makeVec3(x: number, y: number, z: number): any
	if typeof ~= nil and Vector3 ~= nil then
		return Vector3.new(x, y, z)
	end
	return { X = x, Y = y, Z = z }
end

function VfxStageMath.vecAt(v: any, u: number): any
	local function toVec(x: any): { number }
		return if type(x) == "number" then { x, x, x } else { x[1], x[2], x[3] }
	end
	if type(v) == "number" or (type(v) == "table" and type(v[1]) == "number") then
		local p = toVec(v)
		return makeVec3(p[1], p[2], p[3])
	end
	for i = 1, #v - 1 do
		local a, b = v[i], v[i + 1]
		if u <= b[1] then
			local rawK = math.clamp(if b[1] > a[1] then (u - a[1]) / (b[1] - a[1]) else 0, 0, 1)
			local en = segEase(a, b)
			local k = if en then VfxStageMath.evalEase(rawK, en) else rawK
			local pa, pb = toVec(a[2]), toVec(b[2])
			return makeVec3(pa[1] + (pb[1] - pa[1]) * k, pa[2] + (pb[2] - pa[2]) * k, pa[3] + (pb[3] - pa[3]) * k)
		end
	end
	local p = toVec(v[#v][2])
	return makeVec3(p[1], p[2], p[3])
end

function VfxStageMath.vec2At(v: any, u: number, default: { number }?): { number }
	if v == nil then
		local d = default or { 0, 0 }
		return { d[1] or 0, d[2] or 0 }
	end
	local function toPair(x: any): { number }
		if type(x) == "number" then
			return { x, x }
		end
		return { x[1] or 0, x[2] or 0 }
	end
	if type(v) == "number" or (type(v) == "table" and type(v[1]) == "number") then
		return toPair(v)
	end
	for i = 1, #v - 1 do
		local a, b = v[i], v[i + 1]
		if u <= b[1] then
			local rawK = math.clamp(if b[1] > a[1] then (u - a[1]) / (b[1] - a[1]) else 0, 0, 1)
			local en = segEase(a, b)
			local k = if en then VfxStageMath.evalEase(rawK, en) else rawK
			local pa, pb = toPair(a[2]), toPair(b[2])
			return { pa[1] + (pb[1] - pa[1]) * k, pa[2] + (pb[2] - pa[2]) * k }
		end
	end
	return toPair(v[#v][2])
end

local function hasNonLinearEase(seq: any): boolean
	for i = 1, #seq - 1 do
		local en = segEase(seq[i], seq[i + 1])
		if en ~= nil and en ~= "linear" then
			return true
		end
	end
	return false
end

function VfxStageMath.spinAngle(spin: any, age: number, life: number): any
	if spin == nil then
		return makeVec3(0, 0, 0)
	end
	if type(spin) == "number" then
		return makeVec3(0, spin * age, 0)
	end
	if type(spin[1]) == "number" then
		return makeVec3((spin[1] or 0) * age, (spin[2] or 0) * age, (spin[3] or 0) * age)
	end
	local u = if life > 0 then math.clamp(age / life, 0, 1) else 0
	local pts = { 0 }
	for _, k in spin do
		if k[1] > 0 and k[1] < u then
			table.insert(pts, k[1])
		end
	end
	table.insert(pts, u)
	local subSteps = if hasNonLinearEase(spin) then 8 else 1
	local isScalarSeq = type(spin[1][2]) == "number"
	local ox, oy, oz = 0, 0, 0
	for i = 1, #pts - 1 do
		local u0, u1 = pts[i], pts[i + 1]
		for s = 0, subSteps - 1 do
			local sa = u0 + (u1 - u0) * (s / subSteps)
			local sb = u0 + (u1 - u0) * ((s + 1) / subSteps)
			local w = (sb - sa) * life / 2
			if isScalarSeq then
				oy += (VfxStageMath.numAt(spin, sa, 0) + VfxStageMath.numAt(spin, sb, 0)) * w
			else
				local a = VfxStageMath.vecAt(spin, sa)
				local b = VfxStageMath.vecAt(spin, sb)
				ox += (a.X + b.X) * w
				oy += (a.Y + b.Y) * w
				oz += (a.Z + b.Z) * w
			end
		end
	end
	return makeVec3(ox, oy, oz)
end

function VfxStageMath.decalSpinAngle(spin: any, age: number, life: number): number
	if spin == nil then
		return 0
	end
	if type(spin) == "number" then
		return spin * age
	end
	if type(spin) == "table" and type(spin[1]) == "number" then
		return (spin[2] or spin[1] or 0) * age
	end
	return VfxStageMath.spinAngle(spin, age, life).Y
end

function VfxStageMath.rgbRaw(c: any, palette: any): (number, number, number)
	if type(c) == "string" then
		c = palette and palette[c] or { 255, 0, 255 }
	end
	return c[1] / 255, c[2] / 255, c[3] / 255
end

return VfxStageMath
