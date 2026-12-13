-- StageSwarm (ReplicatedStorage.kit.vfx.StageSwarm) — scripted swarm particle creation, async faceted-rock swapping,
-- field/cloud loading, bounce-spark emitter setup, and per-particle force integration (curl, attract, field, drag, cloud).
local StageHelpers = require("./StageHelpers")
local VfxMesh = require("../VfxMesh")
local VfxShells = require("../VfxShells")
local VfxStageMath = require("../VfxStageMath")

local StageSwarm = {}

local numAt = VfxStageMath.numAt
local rgb = StageHelpers.rgb
local curl3 = StageHelpers.curl3

function StageSwarm.createParticles(
	el: any,
	count: number,
	scale: number,
	folder: Folder
): ({ BasePart }, { any }, Random)
	local rngS = Random.new(el.seed or 1)
	local parts: { BasePart } = {}
	local state: { any } = {}
	local lo, hi = 1, 1
	if type(el.lifetime) == "table" then
		lo, hi = el.lifetime[1], el.lifetime[2]
	elseif type(el.lifetime) == "number" then
		lo, hi = el.lifetime, el.lifetime
	end
	local sp = el.speed or { 4, 8 }
	local spLo, spHi = if type(sp) == "number" then sp else sp[1], if type(sp) == "number" then sp else sp[2]
	for i = 1, count do
		local part = Instance.new("Part")
		part.Name = "P" .. i
		part.Anchored, part.CanCollide, part.CanQuery, part.CanTouch, part.CastShadow = true, false, false, false, false
		part.Shape = if el.shape == "Block" or el.shape == "Rock" then Enum.PartType.Block else Enum.PartType.Ball
		part.Material = (Enum.Material :: any)[el.material or (if el.shape == "Rock" then "Slate" else "Neon")]
		if el.reflectance then
			part.Reflectance = el.reflectance
		end
		part.Transparency = 1
		part.Size = Vector3.one * 0.2
		part.Parent = folder
		if el.trail then
			local a0, a1 = Instance.new("Attachment"), Instance.new("Attachment")
			a0.Position, a1.Position = Vector3.new(0, 0.05, 0), Vector3.new(0, -0.05, 0)
			a0.Parent, a1.Parent = part, part
			local tr = Instance.new("Trail")
			tr.Attachment0, tr.Attachment1 = a0, a1
			tr.Lifetime = el.trail.lifetime or 0.25
			tr.WidthScale = NumberSequence.new(1, 0)
			tr.LightEmission = if (el.material or "Neon") == "Neon" then 1 else 0
			tr.FaceCamera = true
			tr.Parent = part
		end
		parts[i] = part
		local dir = rngS:NextUnitVector()
		state[i] = {
			born = (el.at or 0) + (el.spawn or 0) * (i - 1) / math.max(count - 1, 1),
			life = lo + (hi - lo) * rngS:NextNumber(),
			off = dir * (el.radius or 1) * rngS:NextNumber() ^ (1 / 3) * scale,
			vel = dir * (spLo + (spHi - spLo) * rngS:NextNumber()) * scale,
			seed = rngS:NextNumber() * 100,
			pos = nil :: Vector3?,
		}
	end
	return parts, state, rngS
end

function StageSwarm.spawnRocks(
	el: any,
	count: number,
	parts: { BasePart },
	state: { any },
	rngS: Random,
	folder: Folder,
	native: { [number]: Vector3 },
	stones: { VfxMesh.Built },
	isFinished: () -> boolean
)
	local tum = if type(el.tumble) == "table" then el.tumble else { 2, 6 }
	for i = 1, count do
		state[i].axis = rngS:NextUnitVector()
		state[i].rate = tum[1] + (tum[2] - tum[1]) * rngS:NextNumber()
	end
	local rock: any = if type(el.rock) == "table" then el.rock else {}
	task.spawn(function()
		for i = 1, count do
			local b = VfxMesh.build("rock", {
				seed = 500 + ((i - 1) % 8) + (el.seed or 0) * 37,
				cuts = rock.cuts,
				jag = rock.jag,
				spike = rock.spike,
				flat = rock.flat,
			})
			if not b then
				break
			end
			if isFinished() then
				b.destroy()
				break
			end
			local old = parts[i]
			native[i] = b.native
			b.part.Material = old.Material
			b.part.Reflectance = old.Reflectance
			b.part.Color = old.Color
			b.part.Transparency = old.Transparency
			b.part.CFrame = old.CFrame
			b.part.Parent = folder
			parts[i] = b.part
			old:Destroy()
			table.insert(stones, b)
		end
	end)
end

function StageSwarm.spawnShells(
	el: any,
	count: number,
	parts: { BasePart },
	state: { any },
	rngS: Random,
	folder: Folder,
	native: { [number]: Vector3 },
	builtShells: { any },
	textures: any,
	isFinished: () -> boolean
)
	local tum = if type(el.tumble) == "table" then el.tumble else { 2, 6 }
	for i = 1, count do
		state[i].axis = rngS:NextUnitVector()
		state[i].rate = tum[1] + (tum[2] - tum[1]) * rngS:NextNumber()
	end
	local shellName = el.shell
	if type(shellName) ~= "string" or shellName == "" then
		return
	end
	for i = 1, count do
		local b = VfxShells.acquire(shellName)
		if not b then
			break
		end
		if isFinished() then
			b.destroy()
			break
		end
		local old = parts[i]
		local mp = b.part
		native[i] = b.native
		StageHelpers.configureMeshPart(mp, el, textures, folder)
		mp.Color = old.Color
		mp.Transparency = old.Transparency
		mp.CFrame = old.CFrame
		parts[i] = mp
		old:Destroy()
		table.insert(builtShells, b)
	end
end

function StageSwarm.loadField(el: any, o: any): any
	if type(el.field) == "string" and el.field ~= "" then
		local f: any = if o.field then o.field(el.field) else nil
		if type(f) == "table" and type(f.elements) == "table" and #f.elements > 0 then
			return f.elements
		end
		warn(`[VfxStage] swarm layer "{tostring(el.name)}": no field "{el.field}" (kit vfx field)`)
	elseif type(el.field) == "table" then
		if type(el.field.elements) == "table" and #el.field.elements > 0 then
			return el.field.elements
		elseif type(el.field.name) == "string" then
			local f: any = if o.field then o.field(el.field.name) else nil
			if type(f) == "table" and type(f.elements) == "table" and #f.elements > 0 then
				return f.elements
			end
			warn(`[VfxStage] swarm layer "{tostring(el.name)}": no field "{el.field.name}" (kit vfx field)`)
		end
	end
	return nil
end

function StageSwarm.loadCloud(el: any, o: any): any
	if type(el.cloud) == "table" and type(el.cloud.name) == "string" then
		local c: any = if o.cloud then o.cloud(el.cloud.name) else nil
		if type(c) == "table" and type(c.points) == "table" and #c.points > 0 then
			return c.points
		end
		warn(`[VfxStage] swarm layer "{tostring(el.name)}": no cloud "{el.cloud.name}" (kit vfx points)`)
	end
	return nil
end

function StageSwarm.createBounceEmitter(
	onBounce: any,
	scale: number,
	palette: any,
	folder: Folder,
	stageEmitter: (string) -> ParticleEmitter
): (Attachment, ParticleEmitter)
	local anchor = Instance.new("Part")
	anchor.Name = "BounceSparks"
	anchor.Anchored, anchor.CanCollide, anchor.CanQuery, anchor.CanTouch = true, false, false, false
	anchor.Transparency, anchor.Size = 1, Vector3.one * 0.1
	anchor.Parent = folder
	local at = Instance.new("Attachment")
	at.Parent = anchor
	local em = stageEmitter("BounceSparksEmitter")
	local sp2 = onBounce.speed or { 4, 10 }
	em.Speed = NumberRange.new(sp2[1] * scale, sp2[2] * scale)
	em.Lifetime = NumberRange.new((onBounce.life or 0.35) * 0.7, onBounce.life or 0.35)
	em.SpreadAngle = Vector2.new(onBounce.spread or 35, onBounce.spread or 35)
	em.EmissionDirection = Enum.NormalId.Top
	em.Acceleration = Vector3.new(0, -(onBounce.gravity or 40) * scale, 0)
	em.Size = NumberSequence.new((onBounce.size or 0.15) * scale, 0)
	em.Color = ColorSequence.new(rgb(onBounce.color or { 255, 236, 190 }, palette))
	em.LightEmission = 1
	em.Transparency = NumberSequence.new(0, 1)
	em.Parent = at
	return at, em
end

function StageSwarm.stepForces(
	q: any,
	i: number,
	pos: Vector3,
	v: Vector3,
	t: number,
	dt: number,
	el: any,
	scale: number,
	curl: any,
	att: any,
	fieldEls: any,
	cloudPts: any,
	grav: number,
	drag: any,
	worldPoint: (any) -> Vector3,
	fieldAtFn: ({ any }, number, number, number) -> { number },
	cloudPullFn: (number, number, number, number) -> number
): Vector3
	if curl then
		local sc = (curl.scale or 4) * scale
		local c = curl3(pos.X / sc + q.seed * 0.01, pos.Y / sc + t * (curl.speed or 0.3), pos.Z / sc)
		v += c * (curl.strength or 10) * scale * dt
	end
	if att then
		local lu = math.clamp((t - (el.at or 0)) / math.max(el.life or 1, 1e-3), 0, 1)
		local to = worldPoint(att.point or el.point or { 0, 0, 0 }) - pos
		local d = math.max(to.Magnitude, 0.5)
		v += to.Unit * numAt(att.strength, lu, 20) * scale * dt
		local swirl = numAt(att.swirl, lu, 0)
		if swirl ~= 0 then
			v += to.Unit:Cross(Vector3.yAxis) * (swirl * scale / math.sqrt(d)) * dt
		end
	end
	if fieldEls then
		local fu = math.clamp((t - (el.at or 0)) / math.max(el.life or 1, 1e-3), 0, 1)
		local fieldBase = worldPoint(el.point or { 0, 0, 0 })
		local fv = fieldAtFn(
			fieldEls,
			(pos.X - fieldBase.X) / scale,
			(pos.Y - fieldBase.Y) / scale,
			(pos.Z - fieldBase.Z) / scale
		)
		local want = Vector3.new(fv[1], fv[2], fv[3]) * (scale * numAt(el.field.gain, fu, 1))
		v += (want - v) * (1 - math.exp(-(if type(el.field.follow) == "number" then el.field.follow else 6) * dt))
	end
	v += Vector3.new(0, -grav * dt, 0)
	local dg = numAt(drag, math.clamp((t - (el.at or 0)) / math.max(el.life or 1, 1e-3), 0, 1), 0)
	if dg > 0 then
		v *= math.exp(-dg * 0.693 * dt)
	end
	if cloudPts then
		local cu = math.clamp((t - (el.at or 0)) / math.max(el.life or 1, 1e-3), 0, 1)
		local w = numAt(el.cloud.pull, cu, 8)
		if w > 0 then
			local pt = cloudPts[(i - 1) % #cloudPts + 1]
			local reach = (if type(el.cloud.size) == "number" then el.cloud.size else 4) * scale
			local to = worldPoint(el.point or { 0, 0, 0 }) + Vector3.new(pt[1], pt[2], pt[3]) * reach
			v = Vector3.new(
				cloudPullFn(pos.X - to.X, v.X, w, dt),
				cloudPullFn(pos.Y - to.Y, v.Y, w, dt),
				cloudPullFn(pos.Z - to.Z, v.Z, w, dt)
			)
		end
	end
	return v
end

return StageSwarm
