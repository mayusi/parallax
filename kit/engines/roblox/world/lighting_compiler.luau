-- lighting_compiler.luau — compile neutral lighting intent (blueprint lighting + REFS.md/identity.json +
-- colorscript zone moods + sky + depth-of-field) into Roblox Lighting/Atmosphere/Clouds/Sky/Post-FX Rojo trees,
-- smooth LightingZone crossfade descriptors, and Environment-compatible tables.
local Environment = require("../../../lib/environment")

local LightingCompiler = {}

local function clamp(x: number, lo: number, hi: number): number
	return math.max(lo, math.min(hi, x))
end

local function cloneTable(t: any): any
	if type(t) ~= "table" then
		return t
	end
	local out = {}
	for k, v in t do
		out[k] = cloneTable(v)
	end
	return out
end

local function merge(base: any, over: any): any
	if type(base) ~= "table" or type(over) ~= "table" then
		return if over ~= nil then cloneTable(over) else cloneTable(base)
	end
	local out = cloneTable(base)
	for k, v in over do
		out[k] = merge(base[k], v)
	end
	return out
end

local function rgb255To01(c: { number }): { number }
	return {
		math.round(clamp((c[1] or 255) / 255, 0, 1) * 10000) / 10000,
		math.round(clamp((c[2] or 255) / 255, 0, 1) * 10000) / 10000,
		math.round(clamp((c[3] or 255) / 255, 0, 1) * 10000) / 10000,
	}
end

local function lerpRgb(a: { number }, b: { number }, t: number): { number }
	local k = clamp(t, 0, 1)
	return {
		math.round((a[1] + (b[1] - a[1]) * k) * 100) / 100,
		math.round((a[2] + (b[2] - a[2]) * k) * 100) / 100,
		math.round((a[3] + (b[3] - a[3]) * k) * 100) / 100,
	}
end

-- Parse either a structured identity.json table (from kit/world/refs.py) or REFS.md markdown text.
function LightingCompiler.parseRefs(refs: any): { [string]: any }?
	if type(refs) == "table" then
		return refs
	end
	if type(refs) ~= "string" then
		return nil
	end
	local sky = tonumber(string.match(refs, "sky%s+(%d+%.?%d*)"))
	local far = tonumber(string.match(refs, "far%s+(%d+%.?%d*)"))
	local mid = tonumber(string.match(refs, "mid%s+(%d+%.?%d*)"))
	local near = tonumber(string.match(refs, "near%s+(%d+%.?%d*)"))
	local haze = tonumber(string.match(refs, "haze%s+(%d+%.?%d*)"))
	local horizon = tonumber(string.match(refs, "horizon%s+(%d+%.?%d*)"))
	local palette = {}
	for r, g, b, share in string.gmatch(refs, "rgb%((%d+),%s*(%d+),%s*(%d+)%)%s*(%d+)%s*%%") do
		table.insert(palette, {
			rgb = { tonumber(r) :: number, tonumber(g) :: number, tonumber(b) :: number },
			share = (tonumber(share) :: number) / 100,
		})
	end
	if sky == nil and far == nil and near == nil and haze == nil and #palette == 0 then
		return nil
	end
	return {
		horizon_pct = horizon,
		haze = haze,
		values = { sky = sky, far = far, mid = mid, near = near },
		palette = palette,
	}
end

local function applyRefsCalibration(spec: { [string]: any }, rawLighting: any, ident: { [string]: any })
	local userHas = if type(rawLighting) == "table" then rawLighting else {}
	local userAtm = if type(userHas.atmosphere) == "table" then userHas.atmosphere else {}
	local userCc = if type(userHas.colorCorrection) == "table" then userHas.colorCorrection else {}

	local atm = spec.atmosphere or {}
	local cc = spec.colorCorrection or {}
	local vals = if type(ident.values) == "table" then ident.values else {}
	local sats = if type(ident.saturation) == "table" then ident.saturation else {}

	if type(ident.haze) == "number" then
		local hz = clamp(ident.haze, 0, 1)
		if userAtm.density == nil then
			atm.density = clamp(0.18 + hz * 0.44, 0.12, 0.72)
		end
		if userAtm.haze == nil then
			atm.haze = clamp(0.5 + hz * 3.5, 0, 10)
		end
	end

	if type(vals.near) == "number" and userHas.exposure == nil then
		-- Map target foreground luminance (0..1) gently into exposure compensation (-0.6 .. +0.6)
		spec.exposure = clamp((spec.exposure or 0) + (vals.near - 0.35) * 0.8, -0.75, 0.75)
	end

	if type(sats.near) == "number" and userCc.saturation == nil then
		cc.saturation = clamp((sats.near - 0.35) * 0.65, -0.5, 0.45)
	end

	if type(ident.palette) == "table" and #ident.palette > 0 then
		local dom = ident.palette[1].rgb
		if type(dom) == "table" and #dom >= 3 then
			if userAtm.color == nil then
				local baseColor = atm.color or { 200, 210, 225 }
				atm.color = lerpRgb(baseColor, dom, 0.35)
			end
			if userHas.outdoorAmbient == nil then
				local baseOut = spec.outdoorAmbient or { 120, 124, 134 }
				spec.outdoorAmbient = lerpRgb(baseOut, dom, 0.25)
			end
			if userCc.tint == nil then
				local baseTint = cc.tint or { 255, 255, 255 }
				cc.tint = lerpRgb(baseTint, dom, 0.15)
			end
		end
	end

	if type(vals.far) == "number" and userAtm.decay == nil then
		local scale = clamp(0.45 + vals.far * 0.8, 0.25, 1.1)
		local d = atm.decay or { 108, 112, 126 }
		atm.decay = {
			math.round(clamp(d[1] * scale, 10, 255)),
			math.round(clamp(d[2] * scale, 10, 255)),
			math.round(clamp(d[3] * scale, 10, 255)),
		}
	end

	spec.atmosphere = atm
	spec.colorCorrection = cc
end

local function normalizeDof(dof: any, ident: { [string]: any }?): { [string]: any }?
	if dof == false then
		return nil
	end
	if type(dof) == "table" then
		return {
			enabled = dof.enabled ~= false,
			farIntensity = clamp(dof.farIntensity or 0.18, 0, 1),
			focusDistance = math.max(0, dof.focusDistance or 65),
			inFocusRadius = math.max(0, dof.inFocusRadius or 45),
			nearIntensity = clamp(dof.nearIntensity or 0, 0, 1),
		}
	end
	if ident and type(ident.haze) == "number" and ident.haze >= 0.45 then
		return {
			enabled = true,
			farIntensity = clamp(ident.haze * 0.28, 0.05, 0.35),
			focusDistance = 85,
			inFocusRadius = 55,
			nearIntensity = 0,
		}
	end
	return nil
end

local function compileZoneFromColorscript(entry: any, baseSpec: { [string]: any }): { [string]: any }
	local value = clamp(tonumber(entry.value) or 0.45, 0, 1)
	local warmth = clamp(tonumber(entry.warmth) or 0, -1, 1)
	local baseAtm = baseSpec.atmosphere or {}
	local baseCc = baseSpec.colorCorrection or {}
	local baseBloom = baseSpec.bloom or {}

	local warmTint = if warmth >= 0
		then lerpRgb({ 255, 255, 255 }, { 255, 224, 186 }, math.min(1, warmth * 2.2))
		else lerpRgb({ 255, 255, 255 }, { 196, 218, 255 }, math.min(1, -warmth * 2.2))

	local pal = if type(entry.palette) == "table" and type(entry.palette[1]) == "table" then entry.palette[1] else nil
	local atmColor = if pal
		then lerpRgb(baseAtm.color or { 200, 210, 225 }, pal, 0.4)
		else cloneTable(baseAtm.color or { 200, 210, 225 })

	return {
		name = tostring(entry.name or entry.piece or "Zone"),
		kind = entry.kind,
		center = entry.center,
		radius = entry.radius,
		ease = clamp(tonumber(entry.ease) or 2.0, 0.1, 15),
		atmosphere = {
			density = clamp((baseAtm.density or 0.35) + (0.45 - value) * 0.18, 0.1, 0.8),
			offset = baseAtm.offset or 0.2,
			glare = baseAtm.glare or 0.2,
			haze = clamp((baseAtm.haze or 1.8) + (0.45 - value) * 1.2, 0, 10),
			color = atmColor,
			decay = cloneTable(baseAtm.decay or { 110, 115, 130 }),
		},
		colorCorrection = {
			brightness = clamp((value - 0.48) * 0.22, -0.25, 0.25),
			contrast = clamp((baseCc.contrast or 0.08) + (0.5 - value) * 0.12, -0.4, 0.5),
			saturation = clamp((baseCc.saturation or 0) + warmth * 0.18, -0.75, 0.6),
			tint = warmTint,
		},
		bloom = {
			intensity = clamp((baseBloom.intensity or 0.7) + math.max(0, value - 0.5) * 0.5, 0, 2),
			size = baseBloom.size or 28,
			threshold = clamp((baseBloom.threshold or 1.2) - math.max(0, warmth) * 0.15, 0.7, 2.5),
		},
		depthOfField = cloneTable(entry.depthOfField or baseSpec.depthOfField),
	}
end

local function normalizeZone(z: any, baseSpec: { [string]: any }): { [string]: any }
	local out = compileZoneFromColorscript(z, baseSpec)
	if type(z.atmosphere) == "table" then
		out.atmosphere = merge(out.atmosphere, z.atmosphere)
	end
	if type(z.colorCorrection) == "table" then
		out.colorCorrection = merge(out.colorCorrection, z.colorCorrection)
	end
	if type(z.bloom) == "table" then
		out.bloom = merge(out.bloom, z.bloom)
	end
	if type(z.depthOfField) == "table" then
		out.depthOfField = merge(out.depthOfField or {}, z.depthOfField)
	end
	return out
end

function LightingCompiler.compile(input: any): {
	lightingService: { [string]: any },
	clouds: { [string]: any }?,
	zones: { { [string]: any } },
	environmentSpec: { [string]: any },
}
	local cfg = if type(input) == "string" then { lighting = input } elseif type(input) == "table" then input else {}

	local rawLighting = cfg.lighting
	local presetName = if type(rawLighting) == "string"
		then rawLighting
		elseif type(rawLighting) == "table" and type(rawLighting.preset) == "string" then rawLighting.preset
		else "noon"
	local base = Environment.LIGHTING[presetName] or Environment.LIGHTING.noon
	local spec = if type(rawLighting) == "table" then merge(base, rawLighting) else cloneTable(base)
	spec.preset = nil

	local ident = LightingCompiler.parseRefs(cfg.refs)
	if ident then
		applyRefsCalibration(spec, rawLighting, ident)
	end

	local sky = cfg.sky or spec.sky
	if type(sky) == "table" then
		spec.sky = cloneTable(sky)
	end
	local dof = normalizeDof(if cfg.dof ~= nil then cfg.dof else spec.depthOfField, ident)
	if dof then
		spec.depthOfField = dof
	end
	if type(cfg.clouds) == "table" then
		spec.clouds = merge(spec.clouds or {}, cfg.clouds)
	end

	local lightingStyle = if type(spec.lightingStyle) == "string" then spec.lightingStyle else "Realistic"

	local props: { [string]: any } = {
		Technology = "Future",
		LightingStyle = lightingStyle,
		GlobalShadows = true,
		ClockTime = spec.clockTime or 13,
		Brightness = spec.brightness or 2.5,
		Ambient = rgb255To01(spec.ambient or { 40, 44, 52 }),
		OutdoorAmbient = rgb255To01(spec.outdoorAmbient or { 128, 132, 140 }),
		ExposureCompensation = spec.exposure or 0,
		GeographicLatitude = spec.geographicLatitude or 41.7,
		EnvironmentDiffuseScale = 1,
		EnvironmentSpecularScale = 1,
	}

	local lightingService: { [string]: any } = {
		["$className"] = "Lighting",
		["$properties"] = props,
	}

	if type(spec.atmosphere) == "table" then
		local a = spec.atmosphere
		lightingService.KitAtmosphere = {
			["$className"] = "Atmosphere",
			["$properties"] = {
				Density = a.density or 0.3,
				Offset = a.offset or 0.2,
				Color = rgb255To01(a.color or { 199, 215, 235 }),
				Decay = rgb255To01(a.decay or { 106, 112, 125 }),
				Glare = a.glare or 0.2,
				Haze = a.haze or 1.2,
			},
		}
	end

	if type(spec.bloom) == "table" then
		local b = spec.bloom
		lightingService.KitBloom = {
			["$className"] = "BloomEffect",
			["$properties"] = {
				Intensity = b.intensity or 0.5,
				Size = b.size or 24,
				Threshold = b.threshold or 1.2,
			},
		}
	end

	if type(spec.sunRays) == "table" then
		local s = spec.sunRays
		lightingService.KitSunRays = {
			["$className"] = "SunRaysEffect",
			["$properties"] = {
				Intensity = s.intensity or 0.1,
				Spread = s.spread or 0.5,
			},
		}
	end

	if type(spec.colorCorrection) == "table" then
		local cc = spec.colorCorrection
		lightingService.KitColorCorrection = {
			["$className"] = "ColorCorrectionEffect",
			["$properties"] = {
				Brightness = cc.brightness or 0,
				Contrast = cc.contrast or 0,
				Saturation = cc.saturation or 0,
				TintColor = rgb255To01(cc.tint or { 255, 255, 255 }),
			},
		}
	end

	if dof then
		lightingService.KitDepthOfField = {
			["$className"] = "DepthOfFieldEffect",
			["$properties"] = {
				Enabled = dof.enabled ~= false,
				FarIntensity = dof.farIntensity,
				FocusDistance = dof.focusDistance,
				InFocusRadius = dof.inFocusRadius,
				NearIntensity = dof.nearIntensity,
			},
		}
	end

	if type(spec.sky) == "table" then
		local faces = spec.sky.faces or spec.sky
		local skyProps: { [string]: any } = {}
		local hasAny = false
		for _, face in Environment.FACES do
			if type(faces[face]) == "string" and faces[face] ~= "" then
				skyProps[face] = faces[face]
				hasAny = true
			end
		end
		if spec.sky.celestialBodiesShown ~= nil then
			skyProps.CelestialBodiesShown = spec.sky.celestialBodiesShown == true
			hasAny = true
		elseif hasAny then
			skyProps.CelestialBodiesShown = false
		end
		if type(spec.sky.starCount) == "number" then
			skyProps.StarCount = spec.sky.starCount
			hasAny = true
		end
		if type(spec.sky.sunAngularSize) == "number" then
			skyProps.SunAngularSize = spec.sky.sunAngularSize
			hasAny = true
		end
		if type(spec.sky.moonAngularSize) == "number" then
			skyProps.MoonAngularSize = spec.sky.moonAngularSize
			hasAny = true
		end
		if hasAny then
			lightingService.KitSky = {
				["$className"] = "Sky",
				["$properties"] = skyProps,
			}
		end
	end

	local cloudsNode: { [string]: any }? = nil
	if type(spec.clouds) == "table" then
		local cl = spec.clouds
		cloudsNode = {
			["$className"] = "Clouds",
			["$properties"] = {
				Cover = cl.cover or 0.5,
				Density = cl.density or 0.5,
				Color = rgb255To01(cl.color or { 255, 255, 255 }),
			},
		}
	end

	local zones: { { [string]: any } } = {}
	if type(cfg.colorscript) == "table" then
		for _, entry in cfg.colorscript do
			if type(entry) == "table" then
				table.insert(zones, compileZoneFromColorscript(entry, spec))
			end
		end
	end
	if type(cfg.zones) == "table" then
		for _, z in cfg.zones do
			if type(z) == "table" then
				table.insert(zones, normalizeZone(z, spec))
			end
		end
	end
	if #zones > 0 then
		spec.zones = zones
	end

	return {
		lightingService = lightingService,
		clouds = cloudsNode,
		zones = zones,
		environmentSpec = spec,
	}
end

return LightingCompiler
