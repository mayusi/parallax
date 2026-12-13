-- StageDebris (ReplicatedStorage.kit.vfx.StageDebris) — fracture plan loading, async rock builders, chunk spawners,
-- tilt warning, and non-rest chunk kinematics for VfxStage's debris layer.
local StageHelpers = require("./StageHelpers")
local VfxDebris = require("../VfxDebris")
local VfxMesh = require("../VfxMesh")

local StageDebris = {}

local colorAt = StageHelpers.colorAt
local tiltSaid: { [string]: boolean } = {}

local function applyYutaponStyle(c: BasePart, el: any, palette: any)
	c.Material = Enum.Material.SmoothPlastic
	if c:IsA("Part") then
		(c :: Part).Shape = Enum.PartType.Block
	end
	local box = Instance.new("SelectionBox")
	box.Name = "YutaponOutline"
	box.LineThickness = 0.04
	box.SurfaceTransparency = 1
	box.Color3 = if el.outline ~= nil then colorAt(el.outline, 0, palette) else Color3.fromRGB(10, 8, 16)
	box.Adornee = c
	box.Parent = c
end

function StageDebris.pair(v: any, default: { number }): { number }
	if type(v) == "number" then
		return { v, v }
	end
	return if type(v) == "table" then v else default
end

function StageDebris.loadPlan(el: any, o: any): (any, boolean)
	local plan: any = nil
	if type(el.pieces) == "string" then
		plan = if o.fracture then o.fracture(el.pieces) else nil
		if type(plan) ~= "table" or type(plan.pieces) ~= "table" or type(plan.size) ~= "table" then
			warn(`[VfxStage] debris layer "{tostring(el.name)}": no fracture plan "{el.pieces}" (kit vfx fracture)`)
			plan = nil
		end
	end
	local lost = type(el.pieces) == "string" and plan == nil
	return plan, lost
end

function StageDebris.spawnRocks(el: any, rocks: { VfxMesh.Built }, isFinished: () -> boolean, isStarted: () -> boolean)
	task.spawn(function()
		for i = 1, el.count or 6 do
			local b = VfxMesh.build("rock", {
				seed = i + (el.seed or 0) * 37,
				cuts = el.cuts,
				jag = el.jag,
				spike = el.spike,
				flat = el.flat,
			})
			if not b then
				break
			end
			if isFinished() or isStarted() then
				b.destroy()
				break
			end
			b.part.Parent = nil
			table.insert(rocks, b)
		end
	end)
end

function StageDebris.warnIfTilted(o: any, el: any, plan: any, cf: CFrame)
	local said = `{tostring(o.name)}/{tostring(el.name)}`
	if plan and el.rest == true and el.floor ~= "world" and not tiltSaid[said] and cf.UpVector.Y < 0.985 then
		tiltSaid[said] = true
		warn(
			`[VfxStage] debris layer "{tostring(el.name)}": played on a surface tilted {math.floor(
				math.deg(math.acos(math.clamp(cf.UpVector.Y, -1, 1))) + 0.5
			)} degrees - its pieces come to rest on a LEVEL floor; "floor": "world" lays them on the real slope`
		)
	end
end

function StageDebris.makePlanChunk(
	ctx: any,
	el: any,
	i: number,
	pc: any,
	thick: number,
	push: number,
	cf: CFrame,
	shards: { [number]: VfxMesh.Built },
	rng: Random,
	debrisStartFn: (any, number, number, number) -> ({ number }, number, number, { number })
): (any, { number }, { number }, BasePart)
	local x0, x1, z0, z1 = math.huge, -math.huge, math.huge, -math.huge
	for _, q in pc.points do
		x0, x1, z0, z1 = math.min(x0, q[1]), math.max(x1, q[1]), math.min(z0, q[2]), math.max(z1, q[2])
	end
	local c: BasePart = if shards[i] then shards[i].part else ctx.plainPart("Debris", ctx.root)
	c.Parent = if el.outline ~= nil then ctx.outlined(el.outline) else ctx.root
	c.Transparency = 0
	c.Material = (Enum.Material :: any)[if el.toon or el.style == "yutapon"
		then "SmoothPlastic"
		else (el.material or "Slate")]
	c.Color = colorAt(el.color or { 70, 60, 52 }, rng:NextNumber(), ctx.palette)
	c.Size = Vector3.new(math.max(x1 - x0, 0.05), thick, math.max(z1 - z0, 0.05)) * ctx.scale
	if el.style == "yutapon" then
		applyYutaponStyle(c, el, ctx.palette)
	end
	local s0, _, _, s0shape = debrisStartFn(pc, thick, ctx.scale, push)
	local mid = Vector3.new(s0[1], s0[2], s0[3])
	local ch: any = {
		part = c,
		pos = cf:PointToWorldSpace(mid),
		vel = cf:VectorToWorldSpace(Vector3.new(s0[4], s0[5], s0[6])),
		rot = cf.Rotation,
		spin = Vector3.new(pc.spin[1], pc.spin[2], pc.spin[3]) * push,
		size = c.Size,
		floor = ctx.getWhere().Position.Y,
		wait = pc.delay,
		shard = i,
	}
	return ch, s0, s0shape, c
end

function StageDebris.makeFreeChunk(
	ctx: any,
	el: any,
	i: number,
	cf: CFrame,
	size: { number },
	speed: { number },
	spread: number,
	world: boolean,
	rocks: { VfxMesh.Built },
	rng: Random
): any
	local isYutapon = el.style == "yutapon"
	local c: BasePart = if not isYutapon and rocks[i] then rocks[i].part else ctx.plainPart("Debris", ctx.root)
	c.Parent = if el.outline ~= nil then ctx.outlined(el.outline) else ctx.root
	c.Transparency = 0
	c.Material = (Enum.Material :: any)[if isYutapon or el.toon then "SmoothPlastic" else (el.material or "Slate")]
	c.Color = colorAt(el.color or { 70, 60, 52 }, rng:NextNumber(), ctx.palette)
	local s = rng:NextNumber(size[1], size[2]) * ctx.scale
	if isYutapon then
		c.Size = Vector3.new(s, s * rng:NextNumber(0.65, 1.15), s * rng:NextNumber(0.65, 1.15))
		applyYutaponStyle(c, el, ctx.palette)
	else
		c.Size = Vector3.new(s, s * rng:NextNumber(0.5, 1), s * rng:NextNumber(0.6, 1.2))
	end
	local yaw = rng:NextNumber(0, math.pi * 2)
	local tilt = rng:NextNumber(0, spread)
	local dir = cf:VectorToWorldSpace(
		Vector3.new(math.sin(tilt) * math.cos(yaw), math.cos(tilt), math.sin(tilt) * math.sin(yaw))
	)
	local ch = {
		part = c,
		pos = cf.Position,
		vel = dir * rng:NextNumber(speed[1], speed[2]) * ctx.scale,
		rot = CFrame.Angles(rng:NextNumber(0, 6), rng:NextNumber(0, 6), 0),
		spin = Vector3.new(rng:NextNumber(-6, 6), rng:NextNumber(-6, 6), rng:NextNumber(-6, 6)),
		size = c.Size,
		floor = ctx.getWhere().Position.Y,
	}
	if world then
		c.Anchored = false
		c.CanCollide = true
		VfxDebris.mark(c)
		c.Massless = false
		c.CustomPhysicalProperties = PhysicalProperties.new(0.7, 0.4, 0.35)
		c.CFrame = CFrame.new(ch.pos + dir * s * 0.75) * ch.rot
		c.AssemblyLinearVelocity = ch.vel
		c.AssemblyAngularVelocity = ch.spin
	end
	return ch
end

function StageDebris.stepFreeChunk(ch: any, dt: number, g: number, u: number)
	ch.vel -= Vector3.new(0, g * dt, 0)
	ch.pos += ch.vel * dt
	if ch.pos.Y < ch.floor + ch.size.Y / 2 then
		ch.pos = Vector3.new(ch.pos.X, ch.floor + ch.size.Y / 2, ch.pos.Z)
		ch.vel = Vector3.new(ch.vel.X * 0.5, -ch.vel.Y * 0.25, ch.vel.Z * 0.5)
	end
	ch.rot *= CFrame.Angles(ch.spin.X * dt, ch.spin.Y * dt, ch.spin.Z * dt)
	local shrink = 1 - math.clamp((u - 0.7) / 0.3, 0, 1)
	ch.part.Size = ch.size * math.max(shrink, 0.01)
	ch.part.CFrame = CFrame.new(ch.pos) * ch.rot
end

return StageDebris
