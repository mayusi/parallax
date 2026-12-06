--!strict
-- ZoneMood.luau — a colour grade per zone on the client (AAA gap W1: art direction per area): each zone KIND (open,
-- forest, water, stone - the world's ambience zones, derived from its blueprint) has a mood { tint = {r, g, b},
-- saturation, contrast, brightness }; where the player stands the moods blend by how present each kind is
-- (AmbienceRules.presence) and drive ONE local ColorCorrectionEffect (the server's WorldClock owns the sky and the
-- Atmosphere; this grade is the player's own, layered over it). Pure blend: ZoneMood.blend (spec-tested).
--
--   require(ReplicatedStorage.kit.ZoneMood).start(require(ReplicatedStorage.Shared.SampleRegionAmbience))  -- spec.moods
local ZoneMood = {}

ZoneMood.KINDS = { "open", "forest", "water", "stone" }
ZoneMood.TICK = 0.25
ZoneMood.EASE = 2 -- seconds to settle into a new zone's grade

local NEUTRAL = { tint = { 255, 255, 255 }, saturation = 0, contrast = 0, brightness = 0 }

local function finite(x: unknown): boolean
	return type(x) == "number" and x == x and x ~= math.huge and x ~= -math.huge
end

-- the grade where these kinds are this present: a presence-weighted average of the kinds' moods (a kind without a
-- mood counts as neutral; nothing present = neutral)
function ZoneMood.blend(moods: any, presence: { [string]: number }): any
	local tint, sat, con, bri, total = { 0, 0, 0 }, 0, 0, 0, 0
	for _, kind in ZoneMood.KINDS do
		local w = presence[kind]
		if finite(w) and (w :: number) > 0 then
			local m = if type(moods) == "table" and type(moods[kind]) == "table" then moods[kind] else NEUTRAL
			local t = if type(m.tint) == "table" then m.tint else NEUTRAL.tint
			for i = 1, 3 do
				tint[i] += (if finite(t[i]) then t[i] else 255) * (w :: number)
			end
			sat += (if finite(m.saturation) then m.saturation else 0) * (w :: number)
			con += (if finite(m.contrast) then m.contrast else 0) * (w :: number)
			bri += (if finite(m.brightness) then m.brightness else 0) * (w :: number)
			total += w :: number
		end
	end
	if total <= 0 then
		return NEUTRAL
	end
	return {
		tint = { tint[1] / total, tint[2] / total, tint[3] / total },
		saturation = sat / total,
		contrast = con / total,
		brightness = bri / total,
	}
end

-- Compute smooth radial weights in [0, 1] for spatial LightingZones at world coordinates (x, z).
function ZoneMood.zoneWeights(zones: { any }?, x: number, z: number): { [string]: number }
	local out: { [string]: number } = {}
	if type(zones) ~= "table" or not finite(x) or not finite(z) then
		return out
	end
	for _, zone in zones do
		if type(zone) == "table" and type(zone.name) == "string" and type(zone.center) == "table" then
			local cx, cz = zone.center[1], zone.center[3] or zone.center[2]
			local r = zone.radius
			if finite(cx) and finite(cz) and finite(r) and (r :: number) > 0 then
				local dist = math.sqrt((x - (cx :: number)) ^ 2 + (z - (cz :: number)) ^ 2)
				local fade = if finite(zone.fade) and (zone.fade :: number) > 0
					then zone.fade :: number
					else math.max(16, (r :: number) * 0.35)
				if dist <= (r :: number) then
					out[zone.name] = 1
				elseif dist < (r :: number) + fade then
					local t = 1 - (dist - (r :: number)) / fade
					-- Smoothstep falloff across zone boundary
					out[zone.name] = t * t * (3 - 2 * t)
				end
			end
		end
	end
	return out
end

-- Blend full LightingZone tables (atmosphere, colorCorrection, bloom, depthOfField) by zone weights.
function ZoneMood.blendLightingZones(zones: { any }?, weights: { [string]: number }?): any?
	if type(zones) ~= "table" or type(weights) ~= "table" then
		return nil
	end
	local total = 0
	local active: { { z: any, w: number } } = {}
	for _, zone in zones do
		if type(zone) == "table" then
			local w = weights[zone.name] or (if type(zone.kind) == "string" then weights[zone.kind] else nil)
			if finite(w) and (w :: number) > 0 then
				total += w :: number
				table.insert(active, { z = zone, w = w :: number })
			end
		end
	end
	if total <= 0 then
		return nil
	end
	local function accumRgb(acc: { number }, c: any, w: number, fallback: { number })
		local src = if type(c) == "table" then c else fallback
		for i = 1, 3 do
			acc[i] += (if finite(src[i]) then src[i] else fallback[i]) * w
		end
	end
	local atmColor, atmDecay = { 0, 0, 0 }, { 0, 0, 0 }
	local atmDensity, atmOffset, atmGlare, atmHaze = 0, 0, 0, 0
	local ccTint = { 0, 0, 0 }
	local ccBri, ccCon, ccSat = 0, 0, 0
	local blInt, blSize, blThr = 0, 0, 0
	local dofFar, dofFocus, dofRad, dofNear, dofWeight = 0, 0, 0, 0, 0

	for _, item in active do
		local z, w = item.z, item.w / total
		local a = if type(z.atmosphere) == "table" then z.atmosphere else {}
		atmDensity += (if finite(a.density) then a.density else 0.3) * w
		atmOffset += (if finite(a.offset) then a.offset else 0.2) * w
		atmGlare += (if finite(a.glare) then a.glare else 0.2) * w
		atmHaze += (if finite(a.haze) then a.haze else 1.5) * w
		accumRgb(atmColor, a.color, w, { 200, 210, 225 })
		accumRgb(atmDecay, a.decay, w, { 110, 115, 130 })

		local cc = if type(z.colorCorrection) == "table" then z.colorCorrection else {}
		ccBri += (if finite(cc.brightness) then cc.brightness else 0) * w
		ccCon += (if finite(cc.contrast) then cc.contrast else 0) * w
		ccSat += (if finite(cc.saturation) then cc.saturation else 0) * w
		accumRgb(ccTint, cc.tint, w, NEUTRAL.tint)

		local bl = if type(z.bloom) == "table" then z.bloom else {}
		blInt += (if finite(bl.intensity) then bl.intensity else 0.6) * w
		blSize += (if finite(bl.size) then bl.size else 24) * w
		blThr += (if finite(bl.threshold) then bl.threshold else 1.2) * w

		if type(z.depthOfField) == "table" then
			local d = z.depthOfField
			dofFar += (if finite(d.farIntensity) then d.farIntensity else 0) * w
			dofFocus += (if finite(d.focusDistance) then d.focusDistance else 65) * w
			dofRad += (if finite(d.inFocusRadius) then d.inFocusRadius else 45) * w
			dofNear += (if finite(d.nearIntensity) then d.nearIntensity else 0) * w
			dofWeight += w
		end
	end

	return {
		atmosphere = {
			density = atmDensity,
			offset = atmOffset,
			glare = atmGlare,
			haze = atmHaze,
			color = atmColor,
			decay = atmDecay,
		},
		colorCorrection = {
			brightness = ccBri,
			contrast = ccCon,
			saturation = ccSat,
			tint = ccTint,
		},
		bloom = {
			intensity = blInt,
			size = blSize,
			threshold = blThr,
		},
		depthOfField = if dofWeight > 0
			then {
				farIntensity = dofFar / dofWeight,
				focusDistance = dofFocus / dofWeight,
				inFocusRadius = dofRad / dofWeight,
				nearIntensity = dofNear / dofWeight,
			}
			else nil,
	}
end

function ZoneMood.start(spec: any): () -> ()
	local Lighting = game:GetService("Lighting")
	local Players = game:GetService("Players")
	local RunService = game:GetService("RunService")
	local Workspace = game:GetService("Workspace")
	local AmbienceRules = require(script.Parent:WaitForChild("AmbienceRules"))
	assert(RunService:IsClient(), "ZoneMood.start is client-only (a grade is the player's own)")
	local cc = Instance.new("ColorCorrectionEffect")
	cc.Name = "KitZoneMood"
	cc.Parent = Lighting
	local moods = if type(spec) == "table" then spec.moods else nil
	local zones = if type(spec) == "table" and type(spec.zones) == "table" then spec.zones else nil
	local acc = 0
	local conn = RunService.Heartbeat:Connect(function(dt: number)
		acc += dt
		if acc < ZoneMood.TICK then
			return
		end
		local step = acc
		acc = 0
		local ch = Players.LocalPlayer.Character
		local root = ch and ch:FindFirstChild("HumanoidRootPart") :: BasePart?
		local cam = Workspace.CurrentCamera
		local at = if root then root.Position elseif cam then cam.Focus.Position else nil
		if not at then
			return
		end
		local k = math.clamp(step / ZoneMood.EASE, 0, 1)
		local presence = AmbienceRules.presence(spec, at.X, at.Z)
		local g = ZoneMood.blend(moods, presence)
		if zones then
			local zw = ZoneMood.zoneWeights(zones, at.X, at.Z)
			for kind, val in presence do
				if zw[kind] == nil then
					zw[kind] = val
				end
			end
			local blended = ZoneMood.blendLightingZones(zones, zw)
			if blended then
				g = blended.colorCorrection
				local atm = Lighting:FindFirstChild("KitAtmosphere")
				if atm and atm:IsA("Atmosphere") then
					local ta = blended.atmosphere
					atm.Density += (ta.density - atm.Density) * k
					atm.Offset += (ta.offset - atm.Offset) * k
					atm.Glare += (ta.glare - atm.Glare) * k
					atm.Haze += (ta.haze - atm.Haze) * k
					atm.Color = atm.Color:Lerp(Color3.fromRGB(ta.color[1], ta.color[2], ta.color[3]), k)
					atm.Decay = atm.Decay:Lerp(Color3.fromRGB(ta.decay[1], ta.decay[2], ta.decay[3]), k)
				end
				local bl = Lighting:FindFirstChild("KitBloom")
				if bl and bl:IsA("BloomEffect") then
					local tb = blended.bloom
					bl.Intensity += (tb.intensity - bl.Intensity) * k
					bl.Size += (tb.size - bl.Size) * k
					bl.Threshold += (tb.threshold - bl.Threshold) * k
				end
				local dof = Lighting:FindFirstChild("KitDepthOfField")
				if dof and dof:IsA("DepthOfFieldEffect") and blended.depthOfField then
					local td = blended.depthOfField
					dof.FarIntensity += (td.farIntensity - dof.FarIntensity) * k
					dof.FocusDistance += (td.focusDistance - dof.FocusDistance) * k
					dof.InFocusRadius += (td.inFocusRadius - dof.inFocusRadius) * k
					dof.NearIntensity += (td.nearIntensity - dof.NearIntensity) * k
				end
			end
		end
		local c = cc.TintColor
		cc.TintColor = Color3.fromRGB(
			c.R * 255 + (g.tint[1] - c.R * 255) * k,
			c.G * 255 + (g.tint[2] - c.G * 255) * k,
			c.B * 255 + (g.tint[3] - c.B * 255) * k
		)
		cc.Saturation += (g.saturation - cc.Saturation) * k
		cc.Contrast += (g.contrast - cc.Contrast) * k
		cc.Brightness += (g.brightness - cc.Brightness) * k
	end)
	return function()
		conn:Disconnect()
		cc:Destroy()
	end
end

return ZoneMood
