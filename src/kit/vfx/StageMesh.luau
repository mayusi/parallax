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

-- Returns true if the mesh layer requests v4.0/v4.5/v5.0 procedural shading (erodeEdge, iridescence, rimLight, colorRamp, alphaCutout, refract).
function StageMesh.hasV4Shading(el: any): boolean
	return el.erodeEdge ~= nil
		or el.iridescence ~= nil
		or el.rimLight ~= nil
		or el.colorRamp ~= nil
		or el.alphaCutout ~= nil
		or el.refract ~= nil
end

-- Evaluates v4.0 burn-edge dissolve parity for Roblox MeshPart (smooth frontier transparency + incandescent burn color).
-- Returns (transparency, {r, g, b}, emissiveBoost). Zero-op when el.erodeEdge is nil.
function StageMesh.evalErodeEdge(
	el: any,
	u: number,
	baseTransp: number,
	baseRgb: { number },
	palette: any,
	numAtFn: (any, number, number) -> number,
	rgbRawFn: (any, any) -> (number, number, number)
): (number, { number }, number)
	local ee = el.erodeEdge
	if type(ee) ~= "table" then
		return math.clamp(baseTransp, 0, 1), baseRgb, 0
	end
	local prog = math.clamp(numAtFn(ee.progress, u, 0), 0, 1)
	local width = math.clamp(if type(ee.width) == "number" then ee.width else 0.08, 0.01, 0.5)
	local intensity = if type(ee.intensity) == "number" then math.max(ee.intensity, 0) else 2.6
	local alpha = 1 - StageMesh.smoothstep(0, 1, prog)
	local frontier = (math.sin(math.pi * prog) ^ 0.65) * math.clamp(width / 0.08, 0.5, 2.0)
	local blend = math.clamp(frontier * 0.75, 0, 1)
	local br, bg, bb = rgbRawFn(ee.color or { 255, 180, 60 }, palette)
	local outRgb = {
		baseRgb[1] + (br - baseRgb[1]) * blend,
		baseRgb[2] + (bg - baseRgb[2]) * blend,
		baseRgb[3] + (bb - baseRgb[3]) * blend,
	}
	local outTransp = math.clamp(1 - (1 - math.clamp(baseTransp, 0, 1)) * alpha, 0, 1)
	return outTransp, outRgb, frontier * intensity
end

-- Evaluates v4.0 view-angle Fresnel cosine thin-film iridescence (matching browser fragment shader).
-- Returns {r, g, b} in [0, 1]. Zero-op when el.iridescence is nil or strength <= 0.
function StageMesh.evalIridescence(el: any, ndotv: number, baseRgb: { number }): { number }
	local ir = el.iridescence
	if ir == nil then
		return baseRgb
	end
	local strength = if type(ir) == "number"
		then math.clamp(ir, 0, 1)
		elseif type(ir) == "table" and type(ir.strength) == "number" then math.clamp(ir.strength, 0, 1)
		else 0.65
	if strength <= 0 then
		return baseRgb
	end
	local shift = if type(ir) == "table" and type(ir.shift) == "number" then ir.shift else 1.4
	local fres = math.clamp(1 - math.abs(ndotv), 0, 1)
	local phase = fres * 6.2831853 * shift
	local irR = 0.5 + 0.5 * math.cos(phase)
	local irG = 0.5 + 0.5 * math.cos(phase + 2.0943951)
	local irB = 0.5 + 0.5 * math.cos(phase + 4.1887902)
	local w = math.clamp(strength * (0.25 + 0.75 * (fres ^ 1.5)), 0, 1)
	return {
		baseRgb[1] + (irR - baseRgb[1]) * w,
		baseRgb[2] + (irG - baseRgb[2]) * w,
		baseRgb[3] + (irB - baseRgb[3]) * w,
	}
end

-- Evaluates v4.5 colored Fresnel rimLight boost (matching browser fragment shader: pow(1 - |ndotv|, power) * color * intensity).
-- Returns {r, g, b} clamped to [0, 1]. Zero-op when el.rimLight is nil or intensity <= 0.
function StageMesh.evalRimLight(
	el: any,
	ndotv: number,
	baseRgb: { number },
	palette: any,
	rgbRawFn: (any, any) -> (number, number, number)
): { number }
	local rl = el.rimLight
	if type(rl) ~= "table" then
		return baseRgb
	end
	local intensity = if type(rl.intensity) == "number" then rl.intensity else 1.2
	if intensity <= 0 then
		return baseRgb
	end
	local power = math.max(if type(rl.power) == "number" then rl.power else 2.6, 0.1)
	local fres = math.clamp(1 - math.abs(ndotv), 0, 1)
	local boost = (fres ^ power) * intensity
	local rr, rg, rb = rgbRawFn(rl.color or { 255, 255, 255 }, palette)
	return {
		math.clamp(baseRgb[1] + rr * boost, 0, 1),
		math.clamp(baseRgb[2] + rg * boost, 0, 1),
		math.clamp(baseRgb[3] + rb * boost, 0, 1),
	}
end

-- Evaluates a v5.0 2..4-stop colorRamp [[t0, col0], [t1, col1], ...] at normalized t in [0, 1].
-- Returns {r, g, b} in [0, 1].
function StageMesh.evalColorRamp(
	ramp: any,
	t: number,
	palette: any,
	rgbRawFn: (any, any) -> (number, number, number)
): { number }
	if type(ramp) ~= "table" or #ramp == 0 then
		return { 1, 1, 1 }
	end
	local u = math.clamp(t, 0, 1)
	if #ramp == 1 then
		local r, g, b = rgbRawFn(ramp[1][2], palette)
		return { r, g, b }
	end
	for i = 1, #ramp - 1 do
		local a, b = ramp[i], ramp[i + 1]
		if u <= b[1] or i == #ramp - 1 then
			local span = b[1] - a[1]
			local k = if span > 1e-6 then math.clamp((u - a[1]) / span, 0, 1) else 0
			local ar, ag, ab = rgbRawFn(a[2], palette)
			local br, bg, bb = rgbRawFn(b[2], palette)
			return {
				ar + (br - ar) * k,
				ag + (bg - ag) * k,
				ab + (bb - ab) * k,
			}
		end
	end
	local lr, lg, lb = rgbRawFn(ramp[#ramp][2], palette)
	return { lr, lg, lb }
end

-- Evaluates v5.0 alphaCutout procedural erosion parity for Roblox MeshPart.
-- Returns (transparency, {r, g, b}, emissiveBoost). Zero-op when cfg is nil.
function StageMesh.evalAlphaCutout(
	cfg: any,
	u: number,
	baseTransp: number,
	baseRgb: { number },
	palette: any,
	numAtFn: (any, number, number) -> number,
	rgbRawFn: (any, any) -> (number, number, number)
): (number, { number }, number)
	if type(cfg) ~= "table" then
		return math.clamp(baseTransp, 0, 1), baseRgb, 0
	end
	local prog = math.clamp(numAtFn(cfg.progress, u, 0), 0, 1)
	local width = math.clamp(if type(cfg.edgeWidth) == "number" then cfg.edgeWidth else 0.08, 0.005, 0.5)
	local intensity = if type(cfg.edgeIntensity) == "number" then math.max(cfg.edgeIntensity, 0) else 2.2
	local alpha = 1 - StageMesh.smoothstep(0, 1, prog)
	local frontier = (math.sin(math.pi * prog) ^ 0.65) * math.clamp(width / 0.08, 0.5, 2.0)
	local blend = math.clamp(frontier * 0.75, 0, 1)
	local er, eg, eb = rgbRawFn(cfg.edgeColor or { 255, 190, 80 }, palette)
	local outRgb = {
		baseRgb[1] + (er - baseRgb[1]) * blend,
		baseRgb[2] + (eg - baseRgb[2]) * blend,
		baseRgb[3] + (eb - baseRgb[3]) * blend,
	}
	local outTransp = math.clamp(1 - (1 - math.clamp(baseTransp, 0, 1)) * alpha, 0, 1)
	return outTransp, outRgb, frontier * intensity
end

-- Applies native Roblox Glass screen-space refraction parity for v5.0 `refract` meshes.
-- Sets Enum.Material.Glass, Transparency ~0.96, and Reflectance cleanly.
function StageMesh.applyRefractGlass(part: any, cfg: any): boolean
	if part == nil or cfg == nil or cfg == false then
		return false
	end
	local strength = if type(cfg) == "table" and type(cfg.strength) == "number"
		then math.clamp(cfg.strength, 0, 1)
		else 0.5
	local fresnel = if type(cfg) == "table" and type(cfg.fresnel) == "number"
		then math.clamp(cfg.fresnel, 0, 4)
		else 1.0
	pcall(function()
		if Enum ~= nil and Enum.Material ~= nil then
			part.Material = Enum.Material.Glass
		end
	end)
	part.Transparency = math.clamp(0.96 + (0.5 - strength) * 0.04, 0.94, 0.99)
	part.Reflectance = math.clamp(fresnel * 0.12, 0, 0.5)
	return true
end

-- Applies v4.0/v4.5/v5.0 erodeEdge, alphaCutout, colorRamp, iridescence, rimLight, & refract parity on a Roblox BasePart/MeshPart.
function StageMesh.applyV4Shading(
	mp: BasePart,
	el: any,
	u: number,
	cf: CFrame,
	camPos: Vector3?,
	baseTransp: number,
	baseColor: Color3,
	palette: any,
	numAtFn: (any, number, number) -> number,
	rgbRawFn: (any, any) -> (number, number, number)
): (number, Color3)
	if not StageMesh.hasV4Shading(el) then
		return baseTransp, baseColor
	end
	local rgb = { baseColor.R, baseColor.G, baseColor.B }
	local transp = baseTransp
	local emissiveBoost = 0
	if el.colorRamp ~= nil then
		rgb = StageMesh.evalColorRamp(el.colorRamp, u, palette, rgbRawFn)
	end
	if el.erodeEdge ~= nil then
		transp, rgb, emissiveBoost = StageMesh.evalErodeEdge(el, u, transp, rgb, palette, numAtFn, rgbRawFn)
	end
	if el.alphaCutout ~= nil then
		local acBoost: number
		transp, rgb, acBoost = StageMesh.evalAlphaCutout(el.alphaCutout, u, transp, rgb, palette, numAtFn, rgbRawFn)
		emissiveBoost += acBoost
	end
	local ndotv = 0.5
	if (el.iridescence ~= nil or el.rimLight ~= nil) and camPos ~= nil then
		local toCam = camPos - cf.Position
		if toCam.Magnitude > 1e-4 then
			ndotv = StageMesh.shellViewDot(el.shape, cf, toCam.Unit)
		end
	end
	if el.iridescence ~= nil then
		rgb = StageMesh.evalIridescence(el, ndotv, rgb)
	end
	if el.rimLight ~= nil then
		rgb = StageMesh.evalRimLight(el, ndotv, rgb, palette, rgbRawFn)
	end
	if el.refract ~= nil and el.refract ~= false then
		StageMesh.applyRefractGlass(mp, el.refract)
		transp = mp.Transparency
	end
	local finalColor = Color3.new(math.clamp(rgb[1], 0, 1), math.clamp(rgb[2], 0, 1), math.clamp(rgb[3], 0, 1))
	if emissiveBoost > 0 and el.surface ~= nil then
		local sa = mp:FindFirstChildOfClass("SurfaceAppearance")
		if sa then
			pcall(function()
				local baseStrength = if type(el.surface) == "number" then el.surface else 5
				(sa :: any).EmissiveStrength = baseStrength + emissiveBoost
			end)
		end
	end
	return transp, finalColor
end

return StageMesh
