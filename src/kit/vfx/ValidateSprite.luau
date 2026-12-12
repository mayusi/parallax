-- ValidateSprite.luau — sprite, beam, trail, light, sound, highlight, and glow layer checks for VfxValidate3.
local Schema = require("./ValidateSchema")

local ValidateSprite = {}

function ValidateSprite.check(
	ctx: any,
	kind: string,
	p: string,
	el: any,
	at: number,
	life: any,
	mode: string,
	samples: { number },
	ends: number
): number
	local err, warn = ctx.err, ctx.warn
	local isNum, isVec, rangeMax = ctx.isNum, ctx.isVec, ctx.rangeMax
	local seq, num, range, pair, point, texture, colorSeq =
		ctx.seq, ctx.num, ctx.range, ctx.pair, ctx.point, ctx.texture, ctx.colorSeq

	if kind == "sprite" then
		if el.spreadAngle ~= nil then
			warn(
				p .. ".spreadAngle",
				"`spreadAngle` is not read: the emitter's cone key is `spread` (degrees, or [x, y]) - this layer emits with no spread"
			)
		end
		local tex = texture(p .. ".texture", el.texture, true)
		point(p .. ".point", el.point)
		point(p .. ".aim", el.aim)
		if el.lit ~= nil then
			if type(el.lit) ~= "table" then
				err(p .. ".lit", "lit is { left, right, top, back, front } -> textures baked lit from that side")
			else
				for side, key in el.lit do
					if side ~= "left" and side ~= "right" and side ~= "top" and side ~= "back" and side ~= "front" then
						err(p .. ".lit." .. tostring(side), "a lit side is left | right | top | back | front")
					else
						texture(p .. ".lit." .. side, key, true)
					end
				end
			end
		end
		local biggest = 0
		if isNum(el.size) then
			biggest = el.size
		elseif type(el.size) == "table" then
			for _, kv in el.size do
				if type(kv) == "table" and isNum(kv[2]) then
					biggest = math.max(biggest, kv[2])
				end
			end
		end
		local pt = if isVec(el.point)
			then el.point
			elseif type(el.point) == "string" and type(ctx.preset.points) == "table" then ctx.preset.points[el.point]
			else nil
		local onGround = isVec(pt) and pt[2] - biggest / 2 <= 1
		local opaque = not isNum(el.lightEmission) or el.lightEmission < 0.5
		if biggest >= 40 and onGround and opaque and (el.orientation == nil or el.orientation == "FacingCamera") then
			warn(
				p .. ".orientation",
				`a {biggest}-stud camera-facing card tilts back and lifts off the ground when the camera looks up: "orientation": "FacingCameraWorldUp" keeps it standing`
			)
		end
		if el.views ~= nil then
			if type(el.views) ~= "table" then
				err(
					p .. ".views",
					'views is { "0": tex, "90": tex, ... } - yaw degrees -> the cloud seen from that side'
				)
			else
				for yaw, key in el.views do
					if tonumber(yaw) == nil then
						err(p .. ".views", `"{tostring(yaw)}" is not a yaw in degrees`)
					else
						texture(p .. ".views." .. tostring(yaw), key, true)
					end
				end
			end
		end
		if el.wind ~= nil and type(el.wind) ~= "boolean" then
			err(p .. ".wind", "wind: true = drift with Workspace.GlobalWind (needs drag > 0)")
		elseif el.wind == true and not (isNum(el.drag) and el.drag > 0) then
			err(p .. ".wind", "wind needs drag > 0 (Roblox only lets wind act through drag)")
		end
		local count, rate, for_ = el.count or 0, el.rate or 0, el["for"] or 0
		if not isNum(count) or count < 0 or count > 200 or count % 1 ~= 0 then
			err(p .. ".count", "count (particles emitted at `at`) must be a whole number 0..200")
			count = 0
		end
		if mode == "attach" and isNum(rate) and rate > 0 and for_ == 0 then
			for_ = 1e9
		end
		if not isNum(rate) or rate < 0 or rate > 400 then
			err(p .. ".rate", "rate must be 0..400 per second")
			rate = 0
		elseif rate > 0 and (not isNum(for_) or for_ <= 0) then
			err(p .. ".for", 'rate needs "for": seconds of emission from `at`')
			for_ = 0
		end
		if count == 0 and rate == 0 then
			err(p, "emits nothing — set count > 0 (a burst) or rate + for")
		end
		range(p .. ".lifetime", el.lifetime, 0.01, 20)
		local maxLife = rangeMax(el.lifetime or 1)
		local ts = el.timeScale or 1
		if not isNum(ts) or ts <= 0 or ts > 1 then
			err(p .. ".timeScale", "timeScale must be 0 < timeScale <= 1 (slower lingering layers)")
			ts = 1
		end
		ends = at + for_ + maxLife / ts
		range(p .. ".speed", el.speed, 0, 5000)
		range(p .. ".rotation", el.rotation, -3600, 3600)
		range(p .. ".rotSpeed", el.rotSpeed, -3600, 3600)
		if el.spread ~= nil and not (isNum(el.spread) or (type(el.spread) == "table" and #el.spread == 2)) then
			err(p .. ".spread", "spread is a cone angle 0..180 or [x, y]")
		end
		seq(p .. ".size", el.size or 1, num(0, 2048), 20)
		seq(p .. ".transparency", el.transparency, num(0, 1), 20)
		seq(p .. ".squash", el.squash, num(-20, 20), 20)
		colorSeq(p .. ".color", el.color)
		num(0, 1000)(p .. ".brightness", el.brightness or 1)
		num(-10, 1)(p .. ".lightEmission", el.lightEmission or 0)
		num(0, 2)(p .. ".lightInfluence", el.lightInfluence or 0)
		num(-500, 500)(p .. ".zOffset", el.zOffset or 0)
		if el.groundLift ~= nil then
			num(0, 64)(p .. ".groundLift", el.groundLift)
		end
		if el.acceleration ~= nil and not isVec(el.acceleration) then
			err(p .. ".acceleration", "acceleration is [x, y, z] studs/s²")
		end
		if el.orientation ~= nil and not Schema.ORIENTATIONS[el.orientation] then
			err(
				p .. ".orientation",
				"orientation: FacingCamera | FacingCameraWorldUp | VelocityParallel | VelocityPerpendicular"
			)
		end
		if el.direction ~= nil and not Schema.DIRECTIONS[el.direction] then
			err(p .. ".direction", "direction: Top | Bottom | Left | Right | Front | Back")
		end
		if el.orientation == "VelocityPerpendicular" and rangeMax(el.speed or 0) <= 0 then
			err(p .. ".speed", "a VelocityPerpendicular sprite needs a speed (0.001 is enough) or it is never drawn")
		end
		local sh = el.shape
		if sh ~= nil then
			if type(sh) ~= "table" or not Schema.SHAPES[sh.type or "Sphere"] then
				err(p .. ".shape", 'shape is { "type": "Box" | "Sphere" | "Cylinder" | "Disc", "size": [x, y, z] }')
			else
				if sh.size ~= nil and not isVec(sh.size) then
					err(p .. ".shape.size", "size is [x, y, z] studs")
				end
				if sh.inOut ~= nil and not Schema.IN_OUT[sh.inOut] then
					err(p .. ".shape.inOut", "inOut: Outward | Inward | InAndOut")
				end
				if sh.style ~= nil and sh.style ~= "Volume" and sh.style ~= "Surface" then
					err(p .. ".shape.style", "style: Volume | Surface")
				end
				if sh.partial ~= nil then
					num(0, 1)(p .. ".shape.partial", sh.partial)
				end
			end
		end
		local fb = el.flipbook
		if fb == nil and tex and type(tex.grid) == "number" and tex.grid > 1 then
			err(
				p .. ".flipbook",
				`texture "{el.texture}" is a {tostring(tex.grid)}x{tostring(tex.grid)} sheet — add a flipbook (layout, fps, mode) or every frame shows at once`
			)
		end
		if fb ~= nil then
			if type(fb) ~= "table" then
				err(p .. ".flipbook", 'flipbook is { "layout": "4x4", "fps": 24, "mode": "OneShot" }')
			else
				local layout = fb.layout or "4x4"
				local cells = 0
				if type(layout) == "string" and Schema.GRIDS[layout] then
					cells = Schema.GRIDS[layout]
					if tex and tex.grid ~= nil and tex.grid ~= cells then
						err(
							p .. ".flipbook.layout",
							`texture "{el.texture}" is a {tostring(tex.grid)} grid, layout says {layout}`
						)
					end
				elseif type(layout) == "table" and #layout == 2 and isNum(layout[1]) and isNum(layout[2]) then
					cells = layout[1]
				else
					err(p .. ".flipbook.layout", 'layout is "2x2" | "4x4" | "8x8" or [columns, rows]')
				end
				if cells > 0 and tex and (tex.grid == nil or tex.grid == 1) then
					err(p .. ".flipbook", `texture "{el.texture}" is a single image, not a sheet — drop the flipbook`)
				end
				num(1, 30)(p .. ".flipbook.fps", fb.fps or 24)
				if fb.mode ~= nil and not Schema.FLIP_MODES[fb.mode] then
					err(p .. ".flipbook.mode", "mode: Loop | OneShot | PingPong | Random")
				end
			end
		end
		if el.field ~= nil then
			if type(el.field) == "string" then
				if not string.match(el.field, "^[a-z][a-z0-9_]*$") then
					err(p .. ".field", "field name must be lowercase letters, digits, _")
				end
			elseif type(el.field) == "table" then
				if el.field.elements ~= nil and (type(el.field.elements) ~= "table" or #el.field.elements == 0) then
					err(p .. ".field.elements", "field.elements must be a non-empty list of force elements")
				elseif el.field.elements == nil and (type(el.field.name) ~= "string" or el.field.name == "") then
					err(p .. ".field", "field table needs name or elements")
				end
			else
				err(p .. ".field", "field is a field name or { name?, elements?, gain?, follow? }")
			end
		end
		if el.curl ~= nil then
			if isNum(el.curl) then
				num(0, 500)(p .. ".curl", el.curl)
			elseif type(el.curl) == "table" then
				if el.curl.strength ~= nil then
					num(0, 500)(p .. ".curl.strength", el.curl.strength)
				end
				if el.curl.scale ~= nil then
					num(0.05, 500)(p .. ".curl.scale", el.curl.scale)
				end
				if el.curl.speed ~= nil then
					num(-100, 100)(p .. ".curl.speed", el.curl.speed)
				end
			else
				err(p .. ".curl", "curl is a strength number or { strength?, scale?, speed? }")
			end
		end
		if el.curlFreq ~= nil then
			num(0.01, 100)(p .. ".curlFreq", el.curlFreq)
		end
		local twin = el.twin
		local tCount, tRate, tLife = 0, 0, 1
		if twin ~= nil and type(twin) ~= "table" then
			err(p .. ".twin", 'twin is { "color": [0, 0, 0], "brightness": 0.01, "zOffset": -0.5, "lifeScale": 1.1 }')
			twin = nil
		elseif twin then
			colorSeq(p .. ".twin.color", twin.color)
			seq(p .. ".twin.transparency", twin.transparency, num(0, 1), 20)
			num(0, 1000)(p .. ".twin.brightness", twin.brightness or 1)
			num(-10, 1)(p .. ".twin.lightEmission", twin.lightEmission or 0)
			num(-500, 500)(p .. ".twin.zOffset", twin.zOffset or 0)
			num(0.1, 10)(p .. ".twin.lifeScale", twin.lifeScale or 1)
			num(0.1, 10)(p .. ".twin.sizeScale", twin.sizeScale or 1)
			tCount = if count > 0 then twin.count or count else 0
			tRate = if rate > 0 then twin.rate or rate else 0
			tLife = if isNum(twin.lifeScale) then twin.lifeScale else 1
			if not isNum(tCount) or tCount < 0 or tCount > 200 or tCount % 1 ~= 0 then
				err(p .. ".twin.count", "twin count must be a whole number 0..200")
				tCount = 0
			end
			if not isNum(tRate) or tRate < 0 or tRate > 400 then
				err(p .. ".twin.rate", "twin rate must be 0..400 per second")
				tRate = 0
			end
			ends = math.max(ends, at + for_ + maxLife * tLife / ts)
		end
		local function alive(t: number, c: number, r: number, span: number): number
			local n = 0
			if c > 0 and t >= at and t <= at + span then
				n += c
			end
			if r > 0 and t >= at then
				n += r * math.max(0, math.min(t, at + for_) - math.max(at, t - span))
			end
			return n
		end
		for s = 1, #samples do
			local t = (s - 1) / 10
			samples[s] += alive(t, count, rate, maxLife / ts)
			if twin then
				samples[s] += alive(t, tCount, tRate, maxLife * tLife / ts)
			end
		end
	elseif kind == "beam" then
		point(p .. ".from", el.from, true)
		point(p .. ".to", el.to, true)
		texture(p .. ".texture", el.texture)
		seq(p .. ".width", el.width or 1, num(0, 500))
		seq(p .. ".brightness", el.brightness, num(0, 1000))
		seq(p .. ".fade", el.fade, num(0, 1))
		seq(p .. ".transparency", el.transparency, num(0, 1), 20)
		if el.softEnds ~= nil then
			num(0, 0.5)(p .. ".softEnds", el.softEnds)
		end
		colorSeq(p .. ".color", el.color)
		range(p .. ".textureSpeed", el.textureSpeed, -200, 200)
		num(0.01, 5000)(p .. ".textureLength", el.textureLength or 10)
		num(1, 100)(p .. ".segments", el.segments or 10)
		num(1, 8)(p .. ".copies", el.copies or 1)
		if el.grow ~= nil then
			num(0.001, 30)(p .. ".grow", el.grow)
		end
		pair(p .. ".taper", el.taper, 0, 20)
		pair(p .. ".curve", el.curve, -500, 500)
		for _, mvKey in { "fromMove", "toMove" } do
			if el[mvKey] ~= nil then
				seq(p .. "." .. mvKey, el[mvKey], function(q: string, x: any)
					if not isVec(x) then
						err(q, `{mvKey} is [x, y, z] or [[u, [x, y, z], ease?], ...] offset in studs`)
					end
				end)
			end
		end
		if el.curveAxis ~= nil then
			if type(el.curveAxis) ~= "table" or #el.curveAxis ~= 3 then
				err(p .. ".curveAxis", "curveAxis is [x, y, z] (the direction the curve bends)")
			end
		end
		num(0, 500)(p .. ".jitter", el.jitter or 0)
		num(-5, 5)(p .. ".widthSpread", el.widthSpread or 0)
		num(-10, 10)(p .. ".zStep", el.zStep or 0.05)
		if el.plane ~= nil and el.plane ~= "camera" and el.plane ~= "up" and el.plane ~= "flat" then
			err(p .. ".plane", "plane: camera (faces the camera) | up (a standing wall along the path) | flat (lying)")
		end
		if el.plane ~= nil and el.plane ~= "camera" and el.curve ~= nil then
			err(
				p .. ".curve",
				"a wall / flat beam cannot curve (its two faces would bend apart) — drop curve or plane"
			)
		end
		if el.growEase ~= nil and el.growEase ~= "in" and el.growEase ~= "out" and el.growEase ~= "linear" then
			err(p .. ".growEase", "growEase: in | out | linear")
		end
		if
			el.textureMode ~= nil
			and el.textureMode ~= "Wrap"
			and el.textureMode ~= "Stretch"
			and el.textureMode ~= "Static"
		then
			err(p .. ".textureMode", "textureMode: Wrap | Stretch | Static")
		end
		if el.raycast ~= nil and type(el.raycast) ~= "boolean" then
			err(p .. ".raycast", "raycast is true or false (terminate beam at hit geometry)")
		end
		if el.onHit ~= nil then
			if type(el.onHit) ~= "boolean" and type(el.onHit) ~= "table" and type(el.onHit) ~= "string" then
				err(
					p .. ".onHit",
					"onHit is true, a splash table { count, size, color, texture, lifetime, speed }, or a preset name"
				)
			elseif type(el.onHit) == "table" then
				if el.onHit.texture ~= nil then
					texture(p .. ".onHit.texture", el.onHit.texture, true)
				end
				if el.onHit.color ~= nil then
					colorSeq(p .. ".onHit.color", el.onHit.color)
				end
				if el.onHit.count ~= nil then
					num(0, 200)(p .. ".onHit.count", el.onHit.count)
				end
				if el.onHit.size ~= nil then
					seq(p .. ".onHit.size", el.onHit.size, num(0, 500))
				end
				if el.onHit.lifetime ~= nil then
					range(p .. ".onHit.lifetime", el.onHit.lifetime, 0.01, 20)
				end
				if el.onHit.speed ~= nil then
					range(p .. ".onHit.speed", el.onHit.speed, 0, 5000)
				end
			end
		end
	elseif kind == "light" then
		point(p .. ".point", el.point)
		point(p .. ".aim", el.aim)
		seq(p .. ".range", el.range or 16, num(0, 60))
		seq(p .. ".brightness", el.brightness or 1, num(0, 100))
		colorSeq(p .. ".color", el.color)
		if el.type ~= nil and el.type ~= "point" and el.type ~= "spot" and el.type ~= "surface" then
			err(p .. ".type", "type: point | spot (a cone along +Y: aim / rotate) | surface (a size [w, d] panel)")
		end
		if el.angle ~= nil then
			num(0, 180)(p .. ".angle", el.angle)
		end
		if el.size ~= nil and not (type(el.size) == "table" and isNum(el.size[1])) then
			err(p .. ".size", "size: [width, depth] studs of a surface light's panel")
		end
	elseif kind == "sound" then
		if type(el.sound) ~= "string" then
			err(p .. ".sound", "sound is the name of a kit sound (assets/sounds/<name>.json)")
		end
		ends = at
	elseif kind == "trail" then
		if el.target ~= nil then
			local tPrefix = if type(el.target) == "string" then string.sub(el.target, 1, 1) else ""
			if tPrefix ~= "@" and tPrefix ~= "#" then
				err(p .. ".target", 'target is "@<anchor>" or "#<layer_name>" (the trail rides it), or use from / to')
			end
		end
		if el.target == nil then
			point(p .. ".from", el.from, true)
			point(p .. ".to", el.to, true)
		end
		if
			el.span ~= nil
			and not (type(el.span) == "table" and #el.span == 2 and isVec(el.span[1]) and isVec(el.span[2]))
		then
			err(p .. ".span", "span is two local offsets on the target part: [[x, y, z], [x, y, z]]")
		end
		range(p .. ".lifetime", el.lifetime, 0.01, 20)
		texture(p .. ".texture", el.texture)
		seq(p .. ".transparency", el.transparency, num(0, 1), 20)
		seq(p .. ".widthScale", el.widthScale, num(0, 100), 20)
		if el.mesh ~= nil and type(el.mesh) ~= "boolean" then
			err(
				p .. ".mesh",
				"mesh: true draws the trail as a ribbon of real geometry (VfxMesh.ribbon), false / absent = a Roblox Trail"
			)
		end
		if el.mesh == true and el.target == nil then
			err(p .. ".mesh", 'a mesh trail rides a part: target "@<anchor>" + span')
		end
		if el.surface ~= nil then
			num(0, 100)(p .. ".surface", el.surface)
		end
		if el.samples ~= nil then
			num(4, 120)(p .. ".samples", el.samples)
		end
		colorSeq(p .. ".color", el.color)
		num(0, 1000)(p .. ".brightness", el.brightness or 1)
		num(0, 1)(p .. ".lightEmission", el.lightEmission or 1)
		if
			el.textureMode ~= nil
			and el.textureMode ~= "Wrap"
			and el.textureMode ~= "Stretch"
			and el.textureMode ~= "Static"
		then
			err(p .. ".textureMode", "textureMode: Wrap | Stretch | Static")
		end
		if el.groundConform ~= nil and type(el.groundConform) ~= "boolean" then
			err(p .. ".groundConform", "groundConform is true or false (conform trail points to ground geometry)")
		end
		ends = at + (if isNum(life) then life else 1) + rangeMax(el.lifetime or 0.5)
	elseif kind == "highlight" then
		if type(el.target) ~= "string" or string.sub(el.target, 1, 1) ~= "@" then
			err(p .. ".target", 'target is "@<anchor>" — the model or part the caller passes in (e.g. "@body")')
		end
		colorSeq(p .. ".fill", el.fill)
		colorSeq(p .. ".outline", el.outline)
		seq(p .. ".fillTransparency", el.fillTransparency, num(0, 1))
		seq(p .. ".outlineTransparency", el.outlineTransparency, num(0, 1))
		if el.depthMode ~= nil and el.depthMode ~= "Occluded" and el.depthMode ~= "AlwaysOnTop" then
			err(p .. ".depthMode", "depthMode: Occluded | AlwaysOnTop")
		end
	elseif kind == "glow" then
		if type(el.target) ~= "string" or string.sub(el.target, 1, 1) ~= "@" then
			err(p .. ".target", 'target is "@<anchor>" — a part the caller passes in (e.g. the blade)')
		end
		colorSeq(p .. ".color", el.color)
		seq(p .. ".transparency", el.transparency, num(0, 1))
		if el.material ~= nil and not Schema.MATERIALS[el.material] then
			err(p .. ".material", `"{tostring(el.material)}" is not a Roblox material (Neon, ForceField, Glass, ...)`)
		end
	end
	return ends
end

return ValidateSprite
