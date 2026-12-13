-- VfxInteract (ReplicatedStorage.kit.VfxInteract) — world-reactive VFX utilities:
--   1. traceBeam: raycast-terminated beams with hit-point splash coordinates
--   2. alignToSurface: surface-normal-aligned basis for craters, decals, and impacts
--   3. groundConformPath: terrain/geometry-hugging shockwave and lightning paths
local VfxInteract = {}

export type Vec3 = { X: number, Y: number, Z: number }

local function toVec3(v: any): Vec3
	if type(v) == "table" then
		return { X = v.X or v[1] or 0, Y = v.Y or v[2] or 0, Z = v.Z or v[3] or 0 }
	end
	return { X = v.X, Y = v.Y, Z = v.Z }
end

local function makeVec3(x: number, y: number, z: number): any
	if typeof ~= nil and Vector3 ~= nil then
		return Vector3.new(x, y, z)
	end
	return { X = x, Y = y, Z = z }
end

local function normalize(v: Vec3): Vec3
	local m = math.sqrt(v.X * v.X + v.Y * v.Y + v.Z * v.Z)
	if m < 1e-8 then
		return { X = 0, Y = 1, Z = 0 }
	end
	return { X = v.X / m, Y = v.Y / m, Z = v.Z / m }
end

local function cross(a: Vec3, b: Vec3): Vec3
	return {
		X = a.Y * b.Z - a.Z * b.Y,
		Y = a.Z * b.X - a.X * b.Z,
		Z = a.X * b.Y - a.Y * b.X,
	}
end

local function dot(a: Vec3, b: Vec3): number
	return a.X * b.X + a.Y * b.Y + a.Z * b.Z
end

local function getWorkspace(): any
	if game ~= nil then
		local ok, ws = pcall(function()
			return game:GetService("Workspace")
		end)
		if ok then
			return ws
		end
	end
	return nil
end

function VfxInteract.traceBeam(
	origin: any,
	direction: any,
	maxRange: number,
	raycastFn: ((orig: Vec3, dirVec: Vec3) -> any)?
)
	local o = toVec3(origin)
	local d = normalize(toVec3(direction))
	local range = math.max(0.01, maxRange)
	local rayVec = { X = d.X * range, Y = d.Y * range, Z = d.Z * range }

	local res: any = nil
	if raycastFn then
		res = raycastFn(o, rayVec)
	elseif typeof ~= nil then
		local ws = getWorkspace()
		if ws ~= nil then
			res = ws:Raycast(Vector3.new(o.X, o.Y, o.Z), Vector3.new(rayVec.X, rayVec.Y, rayVec.Z))
		end
	end

	if res ~= nil then
		local hp = toVec3(res.Position)
		local nrm = normalize(toVec3(res.Normal or { X = -d.X, Y = -d.Y, Z = -d.Z }))
		local dx, dy, dz = hp.X - o.X, hp.Y - o.Y, hp.Z - o.Z
		local dist = math.sqrt(dx * dx + dy * dy + dz * dz)
		return {
			hit = true,
			endPoint = makeVec3(hp.X, hp.Y, hp.Z),
			distance = dist,
			normal = makeVec3(nrm.X, nrm.Y, nrm.Z),
			material = res.Material,
			splashPoint = makeVec3(hp.X + nrm.X * 0.05, hp.Y + nrm.Y * 0.05, hp.Z + nrm.Z * 0.05),
		}
	end

	local endPt = makeVec3(o.X + rayVec.X, o.Y + rayVec.Y, o.Z + rayVec.Z)
	return {
		hit = false,
		endPoint = endPt,
		distance = range,
		normal = makeVec3(-d.X, -d.Y, -d.Z),
		material = nil,
		splashPoint = nil,
	}
end

function VfxInteract.alignToSurface(hitPoint: any, normal: any, yawRad: number?, offset: number?)
	local hp = toVec3(hitPoint)
	local up = normalize(toVec3(normal))
	local ref = if math.abs(up.Y) > 0.98 then { X = 0, Y = 0, Z = 1 } else { X = 0, Y = 1, Z = 0 }
	local right = normalize(cross(ref, up))
	local back = normalize(cross(right, up))

	if yawRad and math.abs(yawRad) > 1e-6 then
		local c, s = math.cos(yawRad), math.sin(yawRad)
		local r2 = {
			X = right.X * c + back.X * s,
			Y = right.Y * c + back.Y * s,
			Z = right.Z * c + back.Z * s,
		}
		local b2 = {
			X = -right.X * s + back.X * c,
			Y = -right.Y * s + back.Y * c,
			Z = -right.Z * s + back.Z * c,
		}
		right, back = normalize(r2), normalize(b2)
	end

	local off = offset or 0.03
	local pos = { X = hp.X + up.X * off, Y = hp.Y + up.Y * off, Z = hp.Z + up.Z * off }
	local cframe: any = nil
	if typeof ~= nil and CFrame ~= nil and Vector3 ~= nil then
		cframe = CFrame.fromMatrix(
			Vector3.new(pos.X, pos.Y, pos.Z),
			Vector3.new(right.X, right.Y, right.Z),
			Vector3.new(up.X, up.Y, up.Z),
			Vector3.new(back.X, back.Y, back.Z)
		)
	end

	return {
		position = makeVec3(pos.X, pos.Y, pos.Z),
		right = makeVec3(right.X, right.Y, right.Z),
		up = makeVec3(up.X, up.Y, up.Z),
		back = makeVec3(back.X, back.Y, back.Z),
		cframe = cframe,
		orthoError = math.max(math.abs(dot(right, up)), math.abs(dot(up, back)), math.abs(dot(right, back))),
	}
end

function VfxInteract.groundConformPath(
	points: { any },
	raycastDownFn: ((orig: Vec3, dirVec: Vec3) -> any)?,
	lift: number?,
	reach: number?
)
	local yLift = lift or 0.12
	local span = reach or 24
	local out = {}
	for _, pt in points do
		local p = toVec3(pt)
		local orig = { X = p.X, Y = p.Y + span * 0.5, Z = p.Z }
		local dir = { X = 0, Y = -span, Z = 0 }
		local hit: any = nil
		if raycastDownFn then
			hit = raycastDownFn(orig, dir)
		elseif typeof ~= nil then
			local ws = getWorkspace()
			if ws ~= nil then
				hit = ws:Raycast(Vector3.new(orig.X, orig.Y, orig.Z), Vector3.new(dir.X, dir.Y, dir.Z))
			end
		end
		if hit ~= nil then
			local hp = toVec3(hit.Position)
			local nrm = normalize(toVec3(hit.Normal or { X = 0, Y = 1, Z = 0 }))
			table.insert(out, {
				position = makeVec3(hp.X + nrm.X * yLift, hp.Y + nrm.Y * yLift, hp.Z + nrm.Z * yLift),
				normal = makeVec3(nrm.X, nrm.Y, nrm.Z),
				grounded = true,
			})
		else
			table.insert(out, {
				position = makeVec3(p.X, p.Y + yLift, p.Z),
				normal = makeVec3(0, 1, 0),
				grounded = false,
			})
		end
	end
	return out
end

return VfxInteract
