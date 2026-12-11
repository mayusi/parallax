-- StageMesh.luau — Roblox-native vertical fade (tipFade / rootFade) and grazing Fresnel modulation for VfxStage mesh layers.
local StageMesh = {}

-- Shapes whose primary surface is a vertical or radial shell around local +Y (side-viewed from eye level, pole-viewed from above).
local RADIAL_SHELLS: { [string]: boolean } = {
	flame = true,
	tube = true,
	crown = true,
	cone = true,
	dome = true,
	sphere = true,
	spikes = true,
	corona = true,
	bolt = true,
	rock = true,
}

-- Shapes whose surface normal faces local +Z / -Z (vertical ribbon or crossed card).
local FORWARD_RIBBONS: { [string]: boolean } = {
	tongue = true,
	cards = true,
}

function StageMesh.smoothstep(a: number, b: number, x: number): number
	local t = math.clamp((x - a) / math.max(b - a, 1e-6), 0, 1)
	return t * t * (3 - 2 * t)
end

-- Soft vertical gradient alpha along normalized height v in [0, 1]:
-- rootFade fades in smoothly from v = 0 -> rootFade; tipFade fades out smoothly from v = (1 - tipFade) -> 1.
function StageMesh.gradientAlpha(v: number, rootFade: number?, tipFade: number?): number
	local a = 1
	local vv = math.clamp(v, 0, 1)
	if type(rootFade) == "number" and rootFade > 0 then
		a *= StageMesh.smoothstep(0, math.clamp(rootFade, 1e-4, 1), vv)
	end
	if type(tipFade) == "number" and tipFade > 0 then
		a *= 1 - StageMesh.smoothstep(1 - math.clamp(tipFade, 1e-4, 1), 1, vv)
	end
	return a
end

-- Grazing/rim Fresnel opacity multiplier from |dot(N, V)| in [0, 1] and fresnelFade in [0, 1].
-- Exact 1:1 parity with browser player: mix(1.0, smoothstep(0.0, 0.55, |ndotv|), fresnelFade).
-- Returns 1 unchanged when fresnelFade is nil or <= 0.
function StageMesh.fresnelAlpha(ndotv: number, fresnelFade: number?): number
	if type(fresnelFade) ~= "number" or fresnelFade <= 0 then
		return 1
	end
	local f = math.clamp(fresnelFade, 0, 1)
	local d = math.clamp(math.abs(ndotv), 0, 1)
	local s = StageMesh.smoothstep(0, 0.55, d)
	return (1 - f) + f * s
end

-- Modulates Roblox BasePart.Transparency [0, 1] using Fresnel alpha; zero-op when fresnelFade is nil or <= 0.
function StageMesh.fresnelTransparency(baseTransp: number, ndotv: number, fresnelFade: number?): number
	local t = math.clamp(baseTransp, 0, 1)
	if type(fresnelFade) ~= "number" or fresnelFade <= 0 then
		return t
	end
	local k = StageMesh.fresnelAlpha(ndotv, fresnelFade)
	return math.clamp(1 - (1 - t) * k, 0, 1)
end

-- Representative view dot for a part-level Roblox MeshPart fallback so radial vertical shells (flame/tube/spikes)
-- stay crisp from eye-level side views and only soften gently when looking straight down their open pole.
function StageMesh.shellViewDot(shape: string?, cf: CFrame, viewDir: Vector3): number
	local key = shape or "ring"
	if RADIAL_SHELLS[key] then
		local axial = math.clamp(math.abs(cf.UpVector:Dot(viewDir)), 0, 1)
		local lateral = math.sqrt(math.max(0, 1 - axial * axial))
		return math.max(0.25, lateral)
	elseif FORWARD_RIBBONS[key] then
		return math.clamp(math.abs(cf.LookVector:Dot(viewDir)), 0, 1)
	end
	return math.clamp(math.abs(cf.UpVector:Dot(viewDir)), 0, 1)
end

-- Returns true if the mesh layer requests any of the Stage A soft fade / Fresnel keys.
function StageMesh.hasFade(el: any): boolean
	return (type(el.tipFade) == "number" and el.tipFade > 0)
		or (type(el.rootFade) == "number" and el.rootFade > 0)
		or (type(el.fresnelFade) == "number" and el.fresnelFade > 0)
end

-- Injects layer-level tipFade / rootFade / fresnelFade into a cloned params table for VfxMesh.build without mutating the preset.
function StageMesh.mergeFadeParams(el: any, params: any?): any?
	if not StageMesh.hasFade(el) then
		return params
	end
	local merged = if type(params) == "table" then table.clone(params) else {}
	if type(el.tipFade) == "number" and el.tipFade > 0 then
		merged.tipFade = math.clamp(el.tipFade, 0, 1)
	end
	if type(el.rootFade) == "number" and el.rootFade > 0 then
		merged.rootFade = math.clamp(el.rootFade, 0, 1)
	end
	if type(el.fresnelFade) == "number" and el.fresnelFade > 0 then
		merged.fresnelFade = math.clamp(el.fresnelFade, 0, 1)
	end
	return merged
end

-- Applies Roblox-native Fresnel / fade modulation on a mesh layer each frame.
-- Uses per-vertex smooth-normal Fresnel on dynamic EditableMesh layers when available, or safe part-level
-- Fresnel attenuation on static MeshPart shells / primitives. Zero regression when all fade keys are omitted.
function StageMesh.applyMeshFade(
	_mp: BasePart,
	el: any,
	baseTransp: number,
	cf: CFrame,
	camPos: Vector3?,
	built: any?
): number
	if not StageMesh.hasFade(el) then
		return baseTransp
	end
	local fresnelFade = if type(el.fresnelFade) == "number" and el.fresnelFade > 0 then el.fresnelFade else 0
	if fresnelFade > 0 and camPos ~= nil then
		local toCam = camPos - cf.Position
		if toCam.Magnitude > 1e-4 then
			local viewDir = toCam.Unit
			if built and type(built.fresnel) == "function" then
				local localView = cf:VectorToObjectSpace(viewDir)
				if localView.Magnitude > 1e-4 then
					built.fresnel(localView.Unit, fresnelFade)
				end
			else
				local ndotv = StageMesh.shellViewDot(el.shape, cf, viewDir)
				return StageMesh.fresnelTransparency(baseTransp, ndotv, fresnelFade)
			end
		end
	end
	return math.clamp(baseTransp, 0, 1)
end

return StageMesh
