-- StagePools (ReplicatedStorage.kit.vfx.StagePools) — factory and reset routines for VfxStage's zero-GC instance pools.
-- Every pooled Part, Attachment, ParticleEmitter, PointLight, and Beam is reset to clean engine defaults on release
-- so state from one layer never leaks into the next.

local StagePools = {}

function StagePools.createPart(): Part
	local p = Instance.new("Part")
	p.Name = "PooledPart"
	p.Anchored = true
	p.CanCollide = false
	p.CanQuery = false
	p.CanTouch = false
	p.CastShadow = false
	p.Massless = true
	p.Transparency = 1
	p.Size = Vector3.one * 0.2
	return p
end

function StagePools.resetPart(p: Part)
	pcall(function()
		p.Parent = nil
		for _, ch in p:GetChildren() do
			ch:Destroy()
		end
		p.Name = "PooledPart"
		p.Shape = Enum.PartType.Block
		p.Material = Enum.Material.SmoothPlastic
		p.MaterialVariant = ""
		p.Color = Color3.new(1, 1, 1)
		p.Reflectance = 0
		p.Transparency = 1
		p.Anchored = true
		p.CanCollide = false
		p.CanQuery = false
		p.CanTouch = false
		p.CastShadow = false
		p.Massless = true
		p.Size = Vector3.one * 0.2
		p.CFrame = CFrame.identity
	end)
end

function StagePools.createAttachment(): Attachment
	local a = Instance.new("Attachment")
	a.Name = "PooledAttachment"
	return a
end

function StagePools.resetAttachment(a: Attachment)
	pcall(function()
		a.Parent = nil
		for _, ch in a:GetChildren() do
			ch:Destroy()
		end
		a.Name = "PooledAttachment"
		a.CFrame = CFrame.identity
	end)
end

function StagePools.createEmitter(): ParticleEmitter
	local pe = Instance.new("ParticleEmitter")
	pe.Name = "PooledEmitter"
	pe.Enabled = false
	pe.Rate = 0
	return pe
end

function StagePools.resetEmitter(pe: ParticleEmitter)
	pcall(function()
		pe.Enabled = false
		pe.Rate = 0
		pe:Clear()
		pe.Parent = nil
		pe.Name = "PooledEmitter"
		pe.Texture = ""
		pe.TimeScale = 1
		pe.Lifetime = NumberRange.new(1)
		pe.Speed = NumberRange.new(0)
		pe.SpreadAngle = Vector2.zero
		pe.Size = NumberSequence.new(1)
		pe.Transparency = NumberSequence.new(0)
		pe.Squash = NumberSequence.new(0)
		pe.Color = ColorSequence.new(Color3.new(1, 1, 1))
		pe.Brightness = 1
		pe.LightEmission = 0
		pe.LightInfluence = 0
		pe.ZOffset = 0
		pe.Drag = 0
		pe.WindAffectsDrag = false
		pe.Acceleration = Vector3.zero
		pe.Rotation = NumberRange.new(0)
		pe.RotSpeed = NumberRange.new(0)
		pe.Orientation = Enum.ParticleOrientation.FacingCamera
		pe.EmissionDirection = Enum.NormalId.Top
		pe.LockedToPart = false
		pe.VelocityInheritance = 0
		pe.Shape = Enum.ParticleEmitterShape.Box
		pe.ShapeStyle = Enum.ParticleEmitterShapeStyle.Volume
		pe.ShapeInOut = Enum.ParticleEmitterShapeInOut.Outward
		pe.ShapePartial = 1
		pe.FlipbookLayout = Enum.ParticleFlipbookLayout.None
		pe.FlipbookMode = Enum.ParticleFlipbookMode.Loop
		pe.FlipbookFramerate = NumberRange.new(1)
		pe.FlipbookStartRandom = false
		pe.FlipbookBlendFrames = true
	end)
end

function StagePools.createLight(): PointLight
	local l = Instance.new("PointLight")
	l.Name = "PooledLight"
	l.Enabled = false
	l.Brightness = 0
	return l
end

function StagePools.resetLight(l: PointLight)
	pcall(function()
		l.Enabled = false
		l.Brightness = 0
		l.Range = 8
		l.Shadows = false
		l.Color = Color3.new(1, 1, 1)
		l.Parent = nil
		l.Name = "PooledLight"
	end)
end

function StagePools.createBeam(): Beam
	local b = Instance.new("Beam")
	b.Name = "PooledBeam"
	b.Enabled = false
	return b
end

function StagePools.resetBeam(b: Beam)
	pcall(function()
		b.Enabled = false
		b.Attachment0 = nil
		b.Attachment1 = nil
		b.Parent = nil
		b.Name = "PooledBeam"
		b.Texture = ""
		b.TextureMode = Enum.TextureMode.Wrap
		b.TextureLength = 10
		b.TextureSpeed = 1
		b.FaceCamera = true
		b.LightEmission = 1
		b.LightInfluence = 0
		b.Segments = 10
		b.ZOffset = 0
		b.Width0 = 1
		b.Width1 = 1
		b.CurveSize0 = 0
		b.CurveSize1 = 0
		b.Brightness = 1
		b.Color = ColorSequence.new(Color3.new(1, 1, 1))
		b.Transparency = NumberSequence.new(0)
	end)
end

return StagePools
