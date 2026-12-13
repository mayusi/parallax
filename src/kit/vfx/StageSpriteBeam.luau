-- StageSpriteBeam (ReplicatedStorage.kit.vfx.StageSpriteBeam) — ParticleEmitter configuration, Beam copy/orientation/splash
-- builders, Trail builder setup, and Light layer builder for VfxStage.
local StageHelpers = require("./StageHelpers")
local VfxStageMath = require("../VfxStageMath")

local StageSpriteBeam = {}

local numAt = VfxStageMath.numAt
local colorAt = StageHelpers.colorAt
local range = StageHelpers.range
local numberSeq = StageHelpers.numberSeq
local colorSeq = StageHelpers.colorSeq
local fadedSeq = StageHelpers.fadedSeq
local softEnds = StageHelpers.softEnds
local textureId = StageHelpers.textureId
local pickLit = StageHelpers.pickLit
local pickView = StageHelpers.pickView

function StageSpriteBeam.buildSpriteEmitter(
	ctx: any,
	el: any,
	over: any,
	parentFor: Instance,
	follow: boolean
): ParticleEmitter
	local function pick(key: string): any
		if over[key] ~= nil then
			return over[key]
		end
		return el[key]
	end
	local pe = ctx.stageEmitter(el.name or "Sprite")
	local tex = el.texture
	if type(el.views) == "table" then
		tex = pickView(el.views, ctx.getWhere()) or tex
	elseif type(el.lit) == "table" then
		tex = pickLit(el.lit) or tex
	end
	pe.Texture = textureId(ctx.textures, tex)
	local life = el.lifetime or { 1, 1 }
	local lifeK = over.lifeScale or 1
	pe.Lifetime = if type(life) == "number"
		then NumberRange.new(life * lifeK)
		else NumberRange.new(life[1] * lifeK, life[2] * lifeK)
	pe.Speed = range(el.speed or 0, ctx.scale)
	local spread = el.spread or 0
	pe.SpreadAngle = if type(spread) == "number" then Vector2.new(spread, spread) else Vector2.new(spread[1], spread[2])
	pe.Size = numberSeq(el.size or 1, ctx.scale * (over.sizeScale or 1))
	pe.Transparency = numberSeq(pick("transparency") or 0, 1)
	if el.squash then
		pe.Squash = numberSeq(el.squash, 1)
	end
	pe.Color = colorSeq(pick("color") or { 255, 255, 255 }, ctx.palette)
	pe.Brightness = pick("brightness") or 1
	pe.LightEmission = pick("lightEmission") or 0
	pe.LightInfluence = el.lightInfluence or 0
	pe.ZOffset = (el.zOffset or 0) * ctx.scale + (over.zOffset or 0) * ctx.scale
	pe.Drag = el.drag or 0
	pe.WindAffectsDrag = el.wind == true
	local acc = el.acceleration or { 0, 0, 0 }
	pe.Acceleration = Vector3.new(acc[1], acc[2], acc[3]) * ctx.scale
	pe.Rotation = range(el.rotation or 0, 1)
	pe.RotSpeed = range(el.rotSpeed or 0, 1)
	pe.Orientation = (Enum.ParticleOrientation :: any)[el.orientation or "FacingCamera"]
	pe.EmissionDirection = (Enum.NormalId :: any)[el.direction or "Top"]
	pe.LockedToPart = el.lockedToPart == true or follow
	pe.VelocityInheritance = el.velocityInheritance or 0
	if el.shape then
		pe.Shape = (Enum.ParticleEmitterShape :: any)[el.shape.type or "Sphere"]
		pe.ShapeStyle = (Enum.ParticleEmitterShapeStyle :: any)[el.shape.style or "Volume"]
		pe.ShapeInOut = (Enum.ParticleEmitterShapeInOut :: any)[el.shape.inOut or "Outward"]
		pe.ShapePartial = el.shape.partial or 1
	end
	local fb = el.flipbook
	if fb then
		local layout = fb.layout or "4x4"
		if type(layout) == "table" then
			pe.FlipbookLayout = Enum.ParticleFlipbookLayout.Custom
			pe.FlipbookSizeX = layout[1]
			pe.FlipbookSizeY = layout[2]
		else
			pe.FlipbookLayout = (Enum.ParticleFlipbookLayout :: any)["Grid" .. layout]
		end
		pe.FlipbookMode = (Enum.ParticleFlipbookMode :: any)[fb.mode or "OneShot"]
		pe.FlipbookFramerate = range(fb.fps or 24, 1)
		pe.FlipbookStartRandom = fb.startRandom == true
		pe.FlipbookBlendFrames = fb.blend ~= false
	end
	pe.Parent = parentFor
	table.insert(ctx.emitters, { pe = pe, scale = el.timeScale or 1, want = false })
	return pe
end

function StageSpriteBeam.buildBeamInstances(ctx: any, el: any, rng: Random): ({ any }, number, string)
	local copies = math.max(1, el.copies or 1)
	local made = {}
	local id = textureId(ctx.textures, el.texture)
	local plane = el.plane or "camera"
	local faces: { number } = if plane == "camera" then { 0 } else { 1, -1 }
	for c = 1, copies do
		local jitter = (el.jitter or 0) * ctx.scale
		local off = Vector3.new(rng:NextNumber(-1, 1), rng:NextNumber(-1, 1), rng:NextNumber(-1, 1)) * jitter
		local speeds = el.textureSpeed or 1
		local speed = if type(speeds) == "table" then speeds[1] + (speeds[2] - speeds[1]) * rng:NextNumber() else speeds
		for _, face in faces do
			local a0 = ctx.stageAttachment("Beam0", ctx.base)
			local a1 = ctx.stageAttachment("Beam1", ctx.base)
			local b = ctx.stageBeam(el.name or "Beam")
			b.Attachment0 = a0
			b.Attachment1 = a1
			b.Texture = id
			b.TextureMode = (Enum.TextureMode :: any)[el.textureMode or "Wrap"]
			b.TextureLength = (el.textureLength or 10) * ctx.scale
			b.TextureSpeed = speed
			b.FaceCamera = plane == "camera"
			b.LightEmission = el.lightEmission or 1
			b.LightInfluence = el.lightInfluence or 0
			b.Segments = el.segments or 10
			b.ZOffset = (el.zOffset or 0) + (c - 1) * (el.zStep or 0.05)
			b.Color = colorSeq(el.color or { 255, 255, 255 }, ctx.palette)
			b.Enabled = false
			b.Parent = ctx.base
			table.insert(made, { b = b, a0 = a0, a1 = a1, off = off, face = face, copy = c })
			table.insert(ctx.scrolling, { beam = b, speed = b.TextureSpeed })
		end
	end
	return made, copies, plane
end

function StageSpriteBeam.spawnBeamSplash(ctx: any, el: any, splashPoint: Vector3)
	if not (el.onHit == true or (type(el.onHit) == "table" and el.onHit.splash ~= false)) then
		return
	end
	local hc = if type(el.onHit) == "table" then el.onHit else {}
	local sp = ctx.plainPart("BeamSplash_" .. tostring(el.name or ""), ctx.root)
	sp.CFrame = CFrame.new(splashPoint)
	local pe = ctx.stageEmitter("BeamSplashEmitter")
	pe.Texture = textureId(ctx.textures, hc.texture or el.texture)
	pe.Color = colorSeq(hc.color or el.color or { 255, 255, 255 }, ctx.palette)
	pe.Size = numberSeq(hc.size or 0.6, ctx.scale)
	pe.Lifetime = range(hc.lifetime or { 0.15, 0.3 }, 1)
	pe.Speed = range(hc.speed or { 8, 18 }, ctx.scale)
	pe.SpreadAngle = Vector2.new(60, 60)
	pe.LightEmission = 1
	pe.Parent = sp
	local emitScale = ctx.getLod().emitScale
	if emitScale > 0 then
		local n = math.max(1, math.floor((hc.count or 10) * emitScale + 0.5))
		pe:Emit(n)
	end
end

function StageSpriteBeam.orientBeamCopies(
	made: { any },
	el: any,
	p0: Vector3,
	p1: Vector3,
	plane: string,
	copies: number,
	grow: number,
	w: number,
	taper: { number },
	curve: { number },
	bright: number,
	vis: number,
	where: CFrame,
	scale: number,
	col: Color3?
)
	local dir = p1 - p0
	dir = if dir.Magnitude > 1e-4 then dir.Unit else Vector3.zAxis
	local vY: Vector3, vZ: Vector3
	if plane == "flat" then
		vY = dir:Cross(Vector3.yAxis)
		vY = if vY.Magnitude > 1e-4 then vY.Unit else Vector3.xAxis
		vZ = dir:Cross(vY).Unit
	else
		local w0 = if math.abs(dir.Y) < 0.95 then Vector3.yAxis else Vector3.xAxis
		vY = (w0 - dir * dir:Dot(w0)).Unit
		vZ = dir:Cross(vY).Unit
	end
	for _, m in made do
		local k = if copies > 1 then (m.copy - 1) / (copies - 1) else 0
		local q0 = p0 + m.off * 0.25
		local q1 = p0:Lerp(p1, grow) + m.off
		if m.face == 0 and el.curveAxis then
			local ax = where:VectorToWorldSpace(Vector3.new(el.curveAxis[1], el.curveAxis[2], el.curveAxis[3]))
			ax = if ax.Magnitude > 1e-4 then ax.Unit else Vector3.xAxis
			local up = if math.abs(ax.Y) < 0.95 then Vector3.yAxis else Vector3.xAxis
			local z = ax:Cross(up).Unit
			local y = z:Cross(ax)
			m.a0.WorldCFrame = CFrame.fromMatrix(q0, ax, y, z)
			m.a1.WorldCFrame = CFrame.fromMatrix(q1, ax, y, z)
		elseif m.face == 0 then
			m.a0.WorldPosition = q0
			m.a1.WorldPosition = q1
		else
			local z = vZ * m.face
			local x = dir
			local y = z:Cross(x)
			m.a0.WorldCFrame = CFrame.fromMatrix(q0, x, y, z)
			m.a1.WorldCFrame = CFrame.fromMatrix(q1, x, y, z)
		end
		local wk = 1 + (el.widthSpread or 0) * (k - 0.5) * 2
		m.b.Width0 = w * taper[1] * wk
		m.b.Width1 = w * taper[2] * wk
		m.b.CurveSize0 = curve[1] * scale
		m.b.CurveSize1 = curve[2] * scale
		m.b.Brightness = bright
		if col ~= nil then
			m.b.Color = ColorSequence.new(col)
		end
		m.b.Transparency = softEnds(fadedSeq(el.transparency, vis), if el.softEnds == nil then 0.12 else el.softEnds)
	end
end

function StageSpriteBeam.createFlatTrail(ctx: any, el: any, host: BasePart): (Trail, Attachment, Attachment)
	local a0 = ctx.stageAttachment("KitTrail0", host)
	local a1 = ctx.stageAttachment("KitTrail1", host)
	local span = el.span or { { 0, -1, 0 }, { 0, 1, 0 } }
	if host ~= ctx.base then
		a0.Position = Vector3.new(span[1][1], span[1][2], span[1][3]) * ctx.scale
		a1.Position = Vector3.new(span[2][1], span[2][2], span[2][3]) * ctx.scale
	end
	if el.mesh then
		el = table.clone(el)
		el.faceCamera = false
		el.lightInfluence = 0
		el.lightEmission = if (el.surface or 0) > 0 then 1 else 0
		el.brightness = math.max(el.surface or 1, 1)
		el.transparency = el.trailTransparency or { { 0, 0 }, { 0.6, 0.25 }, { 1, 1 } }
	end
	local trail = Instance.new("Trail")
	trail.Name = el.name or "Trail"
	trail.Attachment0 = a0
	trail.Attachment1 = a1
	trail.Lifetime = el.lifetime or 0.5
	trail.Texture = textureId(ctx.textures, el.texture)
	trail.TextureLength = el.textureLength or 1
	trail.TextureMode = (Enum.TextureMode :: any)[el.textureMode or "Stretch"]
	trail.Color = colorSeq(el.color or { 255, 255, 255 }, ctx.palette)
	trail.Transparency = numberSeq(el.transparency or 0, 1)
	trail.LightEmission = el.lightEmission or 1
	trail.LightInfluence = el.lightInfluence or 0
	trail.Brightness = el.brightness or 1
	trail.FaceCamera = el.faceCamera ~= false
	trail.MinLength = el.minLength or 0
	trail.WidthScale = numberSeq(el.widthScale or 1, 1)
	trail.Enabled = false
	trail.Parent = host
	return trail, a0, a1
end

function StageSpriteBeam.buildLight(ctx: any, el: any)
	local life = ctx.lifeOf(el)
	local kind = el.type or "point"
	local holder: Instance
	local light: Light
	if kind == "surface" then
		local panel = ctx.plainPart("Light_" .. tostring(el.name or ""), ctx.root)
		local sz = el.size or { 6, 6 }
		panel.Size = Vector3.new(sz[1], 0.2, sz[2] or sz[1]) * ctx.scale
		local sl = Instance.new("SurfaceLight")
		sl.Face = Enum.NormalId.Top
		sl.Angle = el.angle or 90
		holder, light = panel, sl
	else
		local att = ctx.stageAttachment("Light_" .. tostring(el.name or ""), ctx.base)
		if kind == "spot" then
			local sp = Instance.new("SpotLight")
			sp.Face = Enum.NormalId.Top
			sp.Angle = el.angle or 60
			light = sp
		else
			light = ctx.stagePointLight()
		end
		holder = att
	end
	light.Shadows = el.shadows == true
	light.Color = colorAt(el.color, 0, ctx.palette)
	light.Enabled = false
	light.Parent = holder
	table.insert(ctx.updaters, function(t: number)
		local at = el.at or 0
		local u = (t - at) / life
		local alive = t >= at and u <= 1
		light.Enabled = alive
		if not alive then
			return
		end
		if kind == "point" then
			(holder :: Attachment).WorldPosition = ctx.worldPoint(el.point or { 0, 0, 0 })
		elseif kind == "spot" then
			(holder :: Attachment).WorldCFrame = ctx.frameAt(el.point or { 0, 0, 0 }, el.aim, el.rotate)
		else
			(holder :: BasePart).CFrame = ctx.frameAt(el.point or { 0, 0, 0 }, el.aim, el.rotate)
		end
		light.Brightness = numAt(el.brightness, u, 1)
		local lit: any = light
		lit.Range = math.min(numAt(el.range, u, 16) * ctx.scale, 60)
		light.Color = colorAt(el.color, u, ctx.palette)
	end)
end

return StageSpriteBeam
