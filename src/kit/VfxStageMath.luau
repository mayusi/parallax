-- VfxStageMath (ReplicatedStorage.kit.VfxStageMath) — pure sequence, curve, and spin math
-- extracted from VfxStage.luau for clean core-vs-engine separation and pure Lune unit testing.
local VfxStageMath = {}

function VfxStageMath.isSeq(v: any): boolean
	return type(v) == "table" and type(v[1]) == "table"
end

function VfxStageMath.numAt(v: any, u: number, default: number): number
	if v == nil then
		return default
	end
	if type(v) == "number" then
		return v
	end
	for i = 1, #v - 1 do
		local a, b = v[i], v[i + 1]
		if u <= b[1] then
			local k = if b[1] > a[1] then (u - a[1]) / (b[1] - a[1]) else 0
			return a[2] + (b[2] - a[2]) * math.clamp(k, 0, 1)
		end
	end
	return v[#v][2]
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
			local k = math.clamp(if b[1] > a[1] then (u - a[1]) / (b[1] - a[1]) else 0, 0, 1)
			local pa, pb = toVec(a[2]), toVec(b[2])
			return makeVec3(pa[1] + (pb[1] - pa[1]) * k, pa[2] + (pb[2] - pa[2]) * k, pa[3] + (pb[3] - pa[3]) * k)
		end
	end
	local p = toVec(v[#v][2])
	return makeVec3(p[1], p[2], p[3])
end

function VfxStageMath.spinAngle(spin: any, age: number, life: number): any
	if spin == nil then
		return makeVec3(0, 0, 0)
	end
	if type(spin[1]) == "number" then
		return makeVec3(spin[1] * age, spin[2] * age, spin[3] * age)
	end
	local u = if life > 0 then age / life else 0
	local pts = { 0 }
	for _, k in spin do
		if k[1] > 0 and k[1] < u then
			table.insert(pts, k[1])
		end
	end
	table.insert(pts, u)
	local ox, oy, oz = 0, 0, 0
	for i = 1, #pts - 1 do
		local a = VfxStageMath.vecAt(spin, pts[i])
		local b = VfxStageMath.vecAt(spin, pts[i + 1])
		local w = (pts[i + 1] - pts[i]) * life / 2
		ox += (a.X + b.X) * w
		oy += (a.Y + b.Y) * w
		oz += (a.Z + b.Z) * w
	end
	return makeVec3(ox, oy, oz)
end

function VfxStageMath.rgbRaw(c: any, palette: any): (number, number, number)
	if type(c) == "string" then
		c = palette and palette[c] or { 255, 0, 255 }
	end
	return c[1] / 255, c[2] / 255, c[3] / 255
end

return VfxStageMath
