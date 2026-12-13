-- StagePost (ReplicatedStorage.kit.vfx.StagePost) — shared Bloom/PostStack I/O, camera feel coordinator
-- (shake/kick/FOV/bloom), speed-lines overlay renderer, and screen/shake/fov/glow/lens layer builders.
local Lighting = game:GetService("Lighting")
local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local Workspace = game:GetService("Workspace")

local StageHelpers = require("./StageHelpers")
local VfxImpactV2 = require("../VfxImpactV2")
local VfxStageMath = require("../VfxStageMath")

local StagePost = {}

local numAt = VfxStageMath.numAt
local rgb = StageHelpers.rgb
local colorAt = StageHelpers.colorAt
local textureId = StageHelpers.textureId
local falloff = StageHelpers.falloff

local sharedBloom: BloomEffect? = nil
function StagePost.getSharedBloom(create: boolean): BloomEffect?
	if sharedBloom and sharedBloom.Parent then
		return sharedBloom
	end
	local existing = Lighting:FindFirstChildOfClass("BloomEffect")
	if existing then
		sharedBloom = existing
		return existing
	end
	if not create then
		return nil
	end
	local b = Instance.new("BloomEffect")
	b.Name = "KitVfxPostBloom"
	b.Intensity = 0
	b.Parent = Lighting
	sharedBloom = b
	return b
end

function StagePost.readPostKey(key: string, mood: any, getSharedCC: (boolean) -> ColorCorrectionEffect?): any
	if key == "exposure" then
		local baseExp = mood:baseOf("exposure")
		return if baseExp ~= nil then baseExp else 0
	elseif key == "bloomIntensity" then
		local b = StagePost.getSharedBloom(false)
		return if b then b.Intensity else 0
	elseif key == "bloomThreshold" then
		local b = StagePost.getSharedBloom(false)
		return if b then b.Threshold else 2
	elseif key == "bloomSize" then
		local b = StagePost.getSharedBloom(false)
		return if b then b.Size else 24
	elseif key == "brightness" then
		local cc = getSharedCC(false)
		return if cc then cc.Brightness else 0
	elseif key == "contrast" then
		local cc = getSharedCC(false)
		return if cc then cc.Contrast else 0
	elseif key == "saturation" then
		local cc = getSharedCC(false)
		return if cc then cc.Saturation else 0
	elseif key == "tintColor" then
		local cc = getSharedCC(false)
		return if cc then cc.TintColor else Color3.new(1, 1, 1)
	end
	return nil
end

function StagePost.writePostKey(
	key: string,
	value: any,
	postStack: any,
	mood: any,
	postExposureToken: any,
	getSharedCC: (boolean) -> ColorCorrectionEffect?
)
	if key == "exposure" then
		if not postStack:hasKey("exposure") then
			mood:pop(postExposureToken)
		else
			mood:push(postExposureToken, 5, { exposure = value })
		end
	elseif key == "bloomIntensity" or key == "bloomThreshold" or key == "bloomSize" then
		local b = StagePost.getSharedBloom(postStack:holders() > 0)
		if b then
			if key == "bloomIntensity" then
				b.Intensity = value
			elseif key == "bloomThreshold" then
				b.Threshold = value
			elseif key == "bloomSize" then
				b.Size = value
			end
		end
	elseif key == "brightness" or key == "contrast" or key == "saturation" or key == "tintColor" then
		local hasCC = postStack:hasKey("brightness")
			or postStack:hasKey("contrast")
			or postStack:hasKey("saturation")
			or postStack:hasKey("tintColor")
		local cc = getSharedCC(hasCC)
		if cc then
			cc.Enabled = hasCC
			if key == "brightness" then
				cc.Brightness = value
			elseif key == "contrast" then
				cc.Contrast = value
			elseif key == "saturation" then
				cc.Saturation = value
			elseif key == "tintColor" then
				cc.TintColor = value
			end
		end
	end
end

function StagePost.newFeel(live: { [any]: boolean })
	local feel = {
		appliedFov = 0,
		t = 0,
		bound = false,
		lastShake = CFrame.identity,
		shakenCF = nil :: CFrame?,
		bloomEffect = nil :: BloomEffect?,
		bloomBase = 0,
	}

	local function totals(): (number, number, number, number, number)
		local shake, fov, bloom, kx, ky = 0, 0, 0, 0, 0
		local now = os.clock()
		for st in live do
			local idle = now - st.lastTick
			if idle > 10 then
				live[st] = nil
			elseif idle <= 0.5 and not st.finished then
				shake += st.contrib.shake
				fov += st.contrib.fov
				bloom += st.contrib.bloom
				kx += st.contrib.kickX
				ky += st.contrib.kickY
			end
		end
		return shake, fov, bloom, kx, ky
	end

	local function applyBloom()
		local _, _, boost = totals()
		if boost > 1e-4 then
			local b = feel.bloomEffect
			if not b or not b.Parent then
				b = Lighting:FindFirstChildOfClass("BloomEffect")
				feel.bloomEffect = b
				feel.bloomBase = if b then b.Intensity else 0
			end
			if b then
				b.Intensity = feel.bloomBase + boost
			end
		elseif feel.bloomEffect then
			feel.bloomEffect.Intensity = feel.bloomBase
			feel.bloomEffect = nil
		end
	end

	local function applyFeel(dt: number)
		applyBloom()
		local camera = Workspace.CurrentCamera
		if not camera then
			return
		end
		feel.t += dt
		local shake, fov, _, kx, ky = totals()
		if shake > 0.001 or math.abs(kx) + math.abs(ky) > 0.001 then
			local s = math.rad(shake)
			local t = feel.t * 22
			local offset = CFrame.Angles(math.rad(ky), math.rad(kx), 0)
				* CFrame.Angles(math.noise(t, 0.3) * s, math.noise(t, 4.1) * s, math.noise(t, 9.7) * s * 0.6)
			camera.CFrame = camera.CFrame * offset
			feel.lastShake = offset
			feel.shakenCF = camera.CFrame
		end
		if math.abs(fov - feel.appliedFov) > 1e-3 then
			camera.FieldOfView += fov - feel.appliedFov
			feel.appliedFov = fov
		end
	end

	local function bindFeel()
		if feel.bound or not RunService:IsClient() then
			return
		end
		feel.bound = true
		RunService:BindToRenderStep("KitVfxStageUnshake", Enum.RenderPriority.Camera.Value - 1, function()
			local camera = Workspace.CurrentCamera
			local shaken = feel.shakenCF
			if camera and shaken and feel.lastShake ~= CFrame.identity then
				local c = camera.CFrame
				if
					(c.Position - shaken.Position).Magnitude < 1e-3
					and c.LookVector:Dot(shaken.LookVector) > 0.999999
				then
					camera.CFrame = c * feel.lastShake:Inverse()
				end
			end
			feel.lastShake = CFrame.identity
			feel.shakenCF = nil
		end)
		RunService:BindToRenderStep("KitVfxStageFeel", Enum.RenderPriority.Camera.Value + 1, applyFeel)
	end

	local function applyBoothCamera(o: any, t: number, d: number)
		local camera = Workspace.CurrentCamera
		if camera and o.cameraBase then
			if type(o.cameraBase) == "function" then
				local cf, fov = o.cameraBase(t)
				camera.CFrame = cf
				camera.FieldOfView = fov or o.cameraFov or 70
			else
				camera.CFrame = o.cameraBase
				camera.FieldOfView = o.cameraFov or 70
			end
			feel.appliedFov = 0
		end
		applyFeel(d)
	end

	return {
		feel = feel,
		applyBloom = applyBloom,
		applyFeel = applyFeel,
		bindFeel = bindFeel,
		applyBoothCamera = applyBoothCamera,
	}
end

function StagePost.createSpeedLinesGui(
	el: any,
	defaultColor: Color3,
	palette: any,
	isClient: boolean,
	cleanups: { () -> () }
)
	local slCfg = if type(el.speedLines) == "table" then el.speedLines else {}
	local gui = Instance.new("ScreenGui")
	gui.Name = "KitVfxSpeedLines"
	gui.IgnoreGuiInset = true
	gui.DisplayOrder = 998
	gui.ResetOnSpawn = false
	gui.Enabled = false
	local lp = if isClient then Players.LocalPlayer else nil
	local pg = if lp then lp:FindFirstChildOfClass("PlayerGui") else game:GetService("StarterGui")
	if not pg then
		gui:Destroy()
		return nil, nil, nil
	end
	gui.Parent = pg
	local rayColor = if slCfg.color ~= nil then rgb(slCfg.color, palette) else defaultColor
	local rayFrames: { Frame } = {}
	table.insert(cleanups, function()
		gui:Destroy()
	end)
	local function renderProjection(proj: any)
		if not proj.visible then
			gui.Enabled = false
			return
		end
		gui.Enabled = true
		for i, ray in proj.rays do
			local fr = rayFrames[i]
			if not fr then
				fr = Instance.new("Frame")
				fr.BorderSizePixel = 0
				fr.AnchorPoint = Vector2.new(0, 0.5)
				fr.BackgroundColor3 = rayColor
				fr.Parent = gui
				rayFrames[i] = fr
			end
			local len = math.max(0.01, ray.outer - ray.inner)
			local ox = proj.originU + math.cos(ray.angle) * ray.inner
			local oy = proj.originV + math.sin(ray.angle) * ray.inner
			fr.Position = UDim2.fromScale(ox, oy)
			fr.Size = UDim2.fromScale(len, ray.thickness)
			fr.Rotation = math.deg(ray.angle)
		end
	end
	return gui, slCfg, renderProjection
end

function StagePost.makeImpactModeDriver(
	postStack: any,
	el: any,
	defaultPriority: number,
	tintAtFn: ((number) -> any)?,
	cleanups: { () -> () }
): ((boolean, number, number, number) -> ())?
	if type(el.impactMode) ~= "string" or not VfxImpactV2.IMPACT_MODES[el.impactMode] then
		return nil
	end
	local flashHandle: any = nil
	local fired = false
	local function cancelFlash()
		if flashHandle then
			flashHandle.cancel()
			flashHandle = nil
		end
	end
	table.insert(cleanups, cancelFlash)
	return function(activeNow: boolean, t: number, at: number, u: number)
		if t < at then
			fired = false
			cancelFlash()
			return
		end
		if activeNow then
			if not fired then
				fired = true
				local tintCol = if tintAtFn and el.tint ~= nil then tintAtFn(u) else nil
				flashHandle = VfxImpactV2.triggerFlash(postStack, {
					mode = el.impactMode,
					frames = VfxImpactV2.MAX_FLASH_FRAMES,
					priority = (el.priority or defaultPriority) + 40,
					tintColor = tintCol,
				})
			elseif flashHandle and flashHandle.isActive() then
				flashHandle.step()
			end
		else
			cancelFlash()
		end
	end
end

function StagePost.buildScreen(ctx: any, el: any)
	if not (ctx.isClient or ctx.booth) then
		return
	end
	local life = ctx.lifeOf(el)
	local postToken = {}
	local blur: BlurEffect? = nil
	if el.blur then
		local b = Instance.new("BlurEffect")
		b.Name = "KitVfxStage"
		b.Size = 0
		b.Parent = Lighting
		blur = b
	end
	local driveImpactMode = StagePost.makeImpactModeDriver(ctx.postStack, el, 10, function(u: number)
		return colorAt(el.tint, u, ctx.palette)
	end, ctx.cleanups)
	table.insert(ctx.cleanups, function()
		ctx.postStack:pop(postToken)
		if blur then
			blur:Destroy()
		end
	end)
	table.insert(ctx.updaters, function(t: number)
		local at = el.at or 0
		local u = (t - at) / life
		local alive = t >= at and u <= 1
		local k = if alive then falloff(ctx.getWhere().Position, el.radius) else 0
		if driveImpactMode then
			driveImpactMode(alive and k > 0, t, at, math.clamp(u, 0, 1))
		end
		if alive and k > 0 then
			local vals: { [string]: any } = {
				brightness = numAt(el.brightness, u, 0) * k,
				contrast = numAt(el.contrast, u, 0) * k,
				saturation = numAt(el.saturation, u, 0) * k,
				tintColor = Color3.new(1, 1, 1):Lerp(colorAt(el.tint, u, ctx.palette), k * numAt(el.tintAmount, u, 1)),
			}
			if el.bloom then
				local baseI = ctx.postStack:baseOf("bloomIntensity") or 0
				vals.bloomIntensity = baseI + numAt(el.bloom, u, 0) * k
			end
			if el.exposure then
				vals.exposure = numAt(el.exposure, u, 0) * k
			end
			ctx.postStack:push(postToken, el.priority or 10, vals)
		else
			ctx.postStack:pop(postToken)
		end
		if blur then
			blur.Size = if alive then numAt(el.blur, u, 0) * k else 0
		end
	end)
end

function StagePost.buildShake(ctx: any, el: any)
	if not (ctx.isClient or ctx.booth) then
		return
	end
	local life = ctx.lifeOf(el)
	local current, curX, curY = 0, 0, 0
	local kick = if type(el.kick) == "table" then el.kick else nil
	local env = el.kickCurve or { { 0, 0 }, { 0.06, 1 }, { 0.35, 0.3 }, { 1, 0 } }
	table.insert(ctx.cleanups, function()
		ctx.self.contrib.shake -= current
		ctx.self.contrib.kickX -= curX
		ctx.self.contrib.kickY -= curY
	end)
	table.insert(ctx.updaters, function(t: number)
		local at = el.at or 0
		local u = (t - at) / life
		local alive = t >= at and u <= 1
		local fall = if alive then falloff(ctx.getWhere().Position, el.radius) else 0
		local want = if alive then numAt(el.amplitude, u, 0) * fall else 0
		local wx, wy = 0, 0
		if kick and alive then
			local k = numAt(env, u, 0) * fall
			wx, wy = (kick[1] or 0) * k, -(kick[2] or 0) * k
		end
		if ctx.booth and ctx.o.noShake then
			want, wx, wy = 0, 0, 0
		end
		ctx.self.contrib.shake += want - current
		ctx.self.contrib.kickX += wx - curX
		ctx.self.contrib.kickY += wy - curY
		current, curX, curY = want, wx, wy
	end)
end

function StagePost.buildFov(ctx: any, el: any)
	if not (ctx.isClient or ctx.booth) then
		return
	end
	local life = ctx.lifeOf(el)
	local current = 0
	table.insert(ctx.cleanups, function()
		ctx.self.contrib.fov -= current
	end)
	table.insert(ctx.updaters, function(t: number)
		local at = el.at or 0
		local u = (t - at) / life
		local want = if t >= at and u <= 1
			then numAt(el.delta, u, 0) * falloff(ctx.getWhere().Position, el.radius)
			else 0
		ctx.self.contrib.fov += want - current
		current = want
	end)
end

function StagePost.buildGlow(ctx: any, el: any)
	local a = ctx.anchors[string.sub(tostring(el.target or ""), 2)]
	if not (a and a:IsA("BasePart")) then
		return
	end
	local part = a :: BasePart
	local life = ctx.lifeOf(el)
	local saved = { color = part.Color, material = part.Material, transparency = part.Transparency }
	local on = false
	local function restore()
		if on then
			on = false
			part.Color, part.Material, part.Transparency = saved.color, saved.material, saved.transparency
		end
	end
	table.insert(ctx.cleanups, restore)
	table.insert(ctx.updaters, function(t: number)
		local at = el.at or 0
		local u = (t - at) / life
		if t < at or u > 1 then
			restore()
			return
		end
		on = true
		part.Material = (Enum.Material :: any)[el.material or "Neon"]
		part.Color = colorAt(el.color, u, ctx.palette)
		part.Transparency = numAt(el.transparency, u, saved.transparency)
	end)
end

local flareBinds = 0

function StagePost.buildLens(ctx: any, el: any, flareMarksFn: (number, number, number, any) -> { any })
	local player = Players.LocalPlayer
	if not ctx.isClient or not player then
		return
	end
	local pg = player:FindFirstChildOfClass("PlayerGui")
	if not pg then
		return
	end
	local life = ctx.lifeOf(el)
	local gui = Instance.new("ScreenGui")
	gui.Name = "KitVfxLens"
	gui.IgnoreGuiInset = true
	gui.ResetOnSpawn = false
	gui.DisplayOrder = 40
	gui.Parent = pg
	local function img(key: string, color: Color3, z: number): ImageLabel
		local i = Instance.new("ImageLabel")
		i.BackgroundTransparency = 1
		i.AnchorPoint = Vector2.new(0.5, 0.5)
		i.Position = UDim2.fromScale(0.5, 0.5)
		i.Size = UDim2.fromScale(1, 1)
		i.Image = textureId(ctx.textures, key)
		i.ImageColor3 = color
		i.ImageTransparency = 1
		i.ZIndex = z
		i.Parent = gui
		return i
	end
	local vig = if el.vignette then img("lens_vignette", Color3.new(0, 0, 0), 4) else nil
	local red = if el.aberration then img("lens_fringe", Color3.fromRGB(255, 50, 40), 2) else nil
	local cyan = if el.aberration then img("lens_fringe", Color3.fromRGB(40, 210, 255), 2) else nil
	local dirt = if el.dirt then img(el.dirtTexture or "lens_dirt", Color3.new(1, 1, 1), 3) else nil
	local zoom = if el.zoom then img("lens_zoom", Color3.new(1, 1, 1), 1) else nil
	local streaks = if el.streaks then img("lens_streaks", Color3.new(1, 1, 1), 1) else nil
	if streaks then
		streaks.Rotation = -(el.streakAngle or 0)
		streaks.ImageRectSize = Vector2.new(512, 1024)
	end
	local flare: any = if type(el.flare) == "table" then el.flare else nil
	local flareImgs: { ImageLabel } = {}
	local flareStrength = 0
	if flare then
		flareImgs[1] = img("lens_glow", Color3.new(1, 1, 1), 5)
		flareImgs[2] = img("lens_streak", Color3.new(1, 1, 1), 5)
		for i = 1, math.clamp(math.floor(if type(flare.ghosts) == "number" then flare.ghosts else 5), 0, 8) do
			flareImgs[2 + i] = img("lens_ghost", Color3.new(1, 1, 1), 5)
		end
		flareBinds += 1
		local flareRay = RaycastParams.new()
		flareRay.FilterType = Enum.RaycastFilterType.Exclude
		local bound = "KitVfxFlare" .. flareBinds
		RunService:BindToRenderStep(bound, Enum.RenderPriority.Camera.Value + 2, function()
			local cam = Workspace.CurrentCamera
			local marks: { any } = {}
			local aspect = 16 / 9
			if cam and flareStrength > 0 then
				local vp = cam.ViewportSize
				if vp.X >= 1 and vp.Y >= 1 then
					aspect = vp.X / vp.Y
					local light = ctx.frameAt(el.point, el.aim, el.rotate).Position
					local v = cam:WorldToViewportPoint(light)
					local hidden = false
					if flare.occlude == true and v.Z > 0 then
						local skip: { Instance } = { ctx.root }
						local me = Players.LocalPlayer
						if me and me.Character then
							table.insert(skip, me.Character)
						end
						if ctx.followPart then
							table.insert(skip, ctx.followPart:FindFirstAncestorOfClass("Model") or ctx.followPart)
						end
						local from = cam.CFrame.Position
						for _ = 1, 4 do
							flareRay.FilterDescendantsInstances = skip
							local hit = Workspace:Raycast(from, light - from, flareRay)
							if not hit then
								break
							end
							if hit.Instance.Transparency < 0.5 then
								hidden = true
								break
							end
							table.insert(skip, hit.Instance)
						end
					end
					if v.Z > 0 and not hidden then
						marks = flareMarksFn(v.X / vp.X, v.Y / vp.Y, aspect, flare)
					end
				end
			end
			local shown: { [number]: boolean } = {}
			for _, m in marks do
				local slot = if m.kind == 1 then 1 elseif m.kind == 2 then 2 else 2 + m.i
				local im = flareImgs[slot]
				if im then
					shown[slot] = true
					im.Position = UDim2.fromScale(m.x, m.y)
					im.Size = UDim2.fromScale(m.w / aspect, m.h)
					im.ImageTransparency = 1 - math.clamp(m.a * flareStrength, 0, 1)
					im.ImageColor3 = colorAt(flare.color or { 255, 240, 220 }, m.c, ctx.palette)
				end
			end
			for slot, im in flareImgs do
				if not shown[slot] then
					im.ImageTransparency = 1
				end
			end
		end)
		table.insert(ctx.cleanups, function()
			RunService:UnbindFromRenderStep(bound)
		end)
	end
	local updateSpeedLines = ctx.makeSpeedLinesOverlay(
		el,
		if el.streakColor ~= nil then colorAt(el.streakColor, 0, ctx.palette) else Color3.new(1, 1, 1)
	)
	table.insert(ctx.cleanups, function()
		gui:Destroy()
	end)
	table.insert(ctx.updaters, function(t: number)
		local at = el.at or 0
		local u = (t - at) / life
		local alive = t >= at and u <= 1
		gui.Enabled = alive
		if updateSpeedLines then
			updateSpeedLines(alive and falloff(ctx.getWhere().Position, el.radius) > 0)
		end
		if not alive then
			flareStrength = 0
			return
		end
		local k = falloff(ctx.getWhere().Position, el.radius)
		if vig then
			vig.ImageTransparency = 1 - math.clamp(numAt(el.vignette, u, 0) * k, 0, 1)
		end
		if red and cyan then
			local ab = math.clamp(numAt(el.aberration, u, 0) * k, 0, 1)
			red.ImageTransparency, cyan.ImageTransparency = 1 - ab, 1 - ab
			red.Size = UDim2.fromScale(1 + 0.03 * ab, 1 + 0.03 * ab)
			cyan.Size = UDim2.fromScale(1 - 0.015 * ab, 1 - 0.015 * ab)
		end
		if dirt then
			dirt.ImageTransparency = 1 - math.clamp(numAt(el.dirt, u, 0) * k, 0, 1)
			dirt.ImageColor3 = colorAt(el.color or { 255, 240, 220 }, u, ctx.palette)
		end
		if zoom then
			local z = math.clamp(numAt(el.zoom, u, 0) * k, 0, 1)
			zoom.ImageTransparency = 1 - z
			zoom.ImageColor3 = colorAt(el.zoomColor or { 255, 255, 255 }, u, ctx.palette)
			zoom.Size = UDim2.fromScale(1.25 - 0.25 * u, 1.25 - 0.25 * u)
		end
		if streaks then
			local cam = Workspace.CurrentCamera
			local vp = if cam then cam.ViewportSize else Vector2.new(1920, 1080)
			local side = math.sqrt(vp.X * vp.X + vp.Y * vp.Y) * 1.02
			streaks.Size = UDim2.fromOffset(side, side)
			local aspect = vp.X / math.max(vp.Y, 1)
			local uOff = (((el.streakSpeed or 1.5) * (t - at) * aspect / (side / math.max(vp.Y, 1))) * 0.5) % 0.5
			streaks.ImageRectOffset = Vector2.new(uOff * 1024, 0)
			streaks.ImageTransparency = 1 - math.clamp(numAt(el.streaks, u, 0) * k, 0, 1)
			streaks.ImageColor3 = colorAt(el.streakColor or { 255, 255, 255 }, u, ctx.palette)
		end
		if flare then
			flareStrength = math.clamp(numAt(flare.strength, u, 1) * k, 0, 1)
		end
	end)
end

return StagePost
