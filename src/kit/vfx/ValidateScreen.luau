-- ValidateScreen.luau — screen, impact, lens, world, shake, and fov layer checks for VfxValidate3.
local ValidateScreen = {}

local IMPACT_MODES: { [string]: boolean } = {
	flash = true,
	invert = true,
	bw_ink = true,
	slash_split = true,
}

local LETTERING_RANGES: { [string]: { number } } = {
	skew = { -0.6, 0.6 },
	stagger = { 0, 2 },
	stretch = { 0.3, 3 },
	squash = { 0.3, 3 },
	offset = { -1, 1 },
	bandLines = { 0, 3 },
	split = { 0, 1 },
	glint = { -1, 1.5 },
	trail = { 0, 3 },
	scale = { 0.2, 3 },
	tilt = { -40, 40 },
	bandOffset = { -2, 2 },
	cutAngle = { -90, 90 },
	gap = { 0, 4 },
	slide = { -3, 3 },
	cutFlash = { 0, 4 },
	rough = { 0, 3 },
	drips = { 0, 3 },
	spin = { -60, 60 },
	claws = { 1, 4 },
	clawSpacing = { 0, 0.6 },
	jag = { 0, 4 },
	shatter = { 0, 4 },
	crawl = { 0, 1 },
	distort = { 0, 4 },
	spot = { 0, 3 },
	reveal = { 0, 1 },
}

local DRAW_RANGES: { [string]: { number } } = {
	warp = { 0, 4 },
	grow = { 0, 4 },
	smear = { 0, 4 },
	outline = { 0, 4 },
	hatch = { 0, 1 },
	splatter = { 0, 4 },
	zoom = { 0, 0.3 },
	shake = { 0, 0.05 },
	flash = { 0, 1 },
	rim = { 0, 4 },
	soot = { 0, 4 },
	mass = { 0, 4 },
	wedge = { 0, 4 },
	star = { 0, 2 },
	void = { 0, 2 },
	crack = { 0, 2 },
	bolts = { 0, 3 },
	specks = { 0, 4 },
	smoke = { 0, 4 },
	slash = { 0, 4 },
	split = { 0, 4 },
	slide = { 0, 0.3 },
	cutSmear = { 0, 4 },
	flare = { 0, 3 },
	selective = { 0, 1 },
}

function ValidateScreen.check(ctx: any, kind: string, p: string, el: any, life: any)
	local err, warn, knownKeys = ctx.err, ctx.warn, ctx.knownKeys
	local isNum = ctx.isNum
	local color, seq, num, point, texture, colorSeq = ctx.color, ctx.seq, ctx.num, ctx.point, ctx.texture, ctx.colorSeq

	if kind == "lens" then
		point(p .. ".point", el.point)
		point(p .. ".aim", el.aim)
		seq(p .. ".vignette", el.vignette, num(0, 1))
		seq(p .. ".aberration", el.aberration, num(0, 1))
		seq(p .. ".dirt", el.dirt, num(0, 1))
		seq(p .. ".zoom", el.zoom, num(0, 1))
		seq(p .. ".streaks", el.streaks, num(0, 1))
		if el.streakAngle ~= nil then
			num(-360, 360)(p .. ".streakAngle", el.streakAngle)
		end
		if el.streakSpeed ~= nil then
			num(0, 10)(p .. ".streakSpeed", el.streakSpeed)
		end
		colorSeq(p .. ".color", el.color)
		colorSeq(p .. ".zoomColor", el.zoomColor)
		colorSeq(p .. ".streakColor", el.streakColor)
		if el.dirtTexture ~= nil then
			texture(p .. ".dirtTexture", el.dirtTexture, true)
		end
		if el.flare ~= nil then
			if type(el.flare) ~= "table" then
				err(p .. ".flare", 'flare is a block: "flare": { "strength": 0.8, "ghosts": 5, "streak": 0.6 }')
			else
				local f = el.flare
				local read = {
					strength = true,
					ghosts = true,
					size = true,
					streak = true,
					squeeze = true,
					color = true,
					occlude = true,
				}
				for key in f do
					if not read[key] then
						err(
							`{p}.flare.{tostring(key)}`,
							"a flare reads strength, ghosts, size, streak, squeeze, color and occlude"
						)
					end
				end
				if f.strength == nil then
					err(
						p .. ".flare.strength",
						"say how strong the flare is: a number 0-1 or a curve over the layer's life"
					)
				end
				seq(p .. ".flare.strength", f.strength, num(0, 1))
				if f.occlude ~= nil and type(f.occlude) ~= "boolean" then
					err(
						p .. ".flare.occlude",
						"occlude is true or false: hide the flare while something stands before its light"
					)
				end
				if f.ghosts ~= nil then
					num(0, 8)(p .. ".flare.ghosts", f.ghosts)
				end
				if f.size ~= nil then
					num(0.01, 1)(p .. ".flare.size", f.size)
				end
				if f.streak ~= nil then
					num(0, 2)(p .. ".flare.streak", f.streak)
				end
				if f.squeeze ~= nil then
					num(1, 3)(p .. ".flare.squeeze", f.squeeze)
				end
				colorSeq(p .. ".flare.color", f.color)
				for _, key in { "lens_glow", "lens_ghost", "lens_streak" } do
					if not (ctx.textures and type(ctx.textures[key]) == "table") then
						err(
							p .. ".flare",
							`a flare draws the texture "{key}": python kit/vfx/lens.py lens_glow lens_ghost lens_streak, then lune run kit vfx`
						)
						break
					end
				end
				if el.point == nil then
					warn(p .. ".flare", "a flare with no point answers the effect's own origin: say where the light is")
				else
					point(p .. ".point", el.point)
				end
			end
		end
		if el.radius ~= nil then
			num(0, 5000)(p .. ".radius", el.radius)
		end
		if el.speedLines ~= nil then
			ctx.checkSpeedLines(p, el.speedLines)
		end
	elseif kind == "world" then
		seq(p .. ".exposure", el.exposure, num(-3, 3))
		seq(p .. ".fog", el.fog, num(0, 20))
		seq(p .. ".fogAmount", el.fogAmount, num(0, 1))
		colorSeq(p .. ".fogColor", el.fogColor)
		colorSeq(p .. ".sky", el.sky)
		seq(p .. ".skyAmount", el.skyAmount, num(0, 1))
		seq(p .. ".sun", el.sun, num(0, 10))
		seq(p .. ".ambient", el.ambient, num(0, 10))
		seq(p .. ".sunRays", el.sunRays, num(0, 1))
		seq(p .. ".dof", el.dof, num(0, 1))
		if el.focus ~= nil then
			num(0, 5000)(p .. ".focus", el.focus)
		end
		if el.radius ~= nil then
			num(0, 5000)(p .. ".radius", el.radius)
		end
	elseif kind == "screen" then
		seq(p .. ".brightness", el.brightness, num(-1, 2))
		seq(p .. ".contrast", el.contrast, num(-2, 4))
		seq(p .. ".saturation", el.saturation, num(-1, 2))
		seq(p .. ".blur", el.blur, num(0, 56))
		seq(p .. ".bloom", el.bloom, num(0, 10))
		seq(p .. ".tintAmount", el.tintAmount, num(0, 1))
		colorSeq(p .. ".tint", el.tint)
		if el.radius ~= nil then
			num(0, 5000)(p .. ".radius", el.radius)
		end
		if el.impactMode ~= nil then
			if type(el.impactMode) ~= "string" or not IMPACT_MODES[el.impactMode] then
				err(p .. ".impactMode", 'impactMode must be "flash" | "invert" | "bw_ink" | "slash_split"')
			end
		end
		if el.chroma ~= nil then
			seq(p .. ".chroma", el.chroma, num(0, 1))
		end
	elseif kind == "impact" then
		if el.chroma ~= nil then
			seq(p .. ".chroma", el.chroma, num(0, 1))
		end
		if el.impactMode ~= nil then
			if type(el.impactMode) ~= "string" or not IMPACT_MODES[el.impactMode] then
				err(p .. ".impactMode", 'impactMode must be "flash" | "invert" | "bw_ink" | "slash_split"')
			end
		end
		if
			el.mode ~= nil
			and el.mode ~= "white"
			and el.mode ~= "black"
			and el.mode ~= "mono"
			and el.mode ~= "flash"
			and el.mode ~= "ink"
			and el.mode ~= "invert"
		then
			err(
				p .. ".mode",
				"mode: white (stark: contrast-stretched) | black | mono | flash (a flat white-out) | ink (black world, white silhouette) | invert (the negative frame)"
			)
		end
		if el.style ~= nil and el.style ~= "frame" and el.style ~= "comic" and el.style ~= "anime" then
			err(
				p .. ".style",
				"style: frame (ink-paper, built from the scene) | comic (the lit scene printed as a comic page) | anime (TV-anime cut-ins: look tone | burst | sky)"
			)
		end
		if el.style == "anime" then
			if el.look ~= nil and el.look ~= "tone" and el.look ~= "burst" and el.look ~= "sky" then
				err(
					p .. ".look",
					"anime look: tone (the shot duotoned, hatched, energy glowing) | burst (radial colour + speed lines + white core) | sky"
				)
			end
			for _, k in { "shadow", "light", "hatch", "energy", "core", "edge", "linesColor" } do
				local v = el[k]
				if v ~= nil and v ~= "white" and v ~= "black" then
					color(p .. "." .. k, v)
				end
			end
			seq(p .. ".zoom", el.zoom, num(0.3, 8))
			seq(p .. ".push", el.push, num(0.3, 4))
			seq(p .. ".linesK", el.linesK, num(0, 3))
			seq(p .. ".coreSize", el.coreSize, num(0, 1.5))
		end
		if el.style == "comic" then
			for _, k in { "paper", "ink", "spot", "spot2", "wordColor", "balloonColor" } do
				local v = el[k]
				if v ~= nil and v ~= "white" and v ~= "black" then
					color(p .. "." .. k, v)
				end
			end
			if el.panels ~= nil then
				num(1, 3)(p .. ".panels", el.panels)
			end
			if el.halftone ~= nil then
				num(0.003, 0.05)(p .. ".halftone", el.halftone)
			end
			if el.misreg ~= nil then
				num(0, 0.03)(p .. ".misreg", el.misreg)
			end
			if el.lines ~= nil and el.lines ~= "radial" and el.lines ~= "speed" and el.lines ~= "none" then
				err(p .. ".lines", "comic lines: radial | speed | none")
			end
			seq(p .. ".wordSize", el.wordSize, num(0.02, 1.2))
			seq(p .. ".wordRot", el.wordRot, num(-60, 60))
			seq(p .. ".push", el.push, num(0.3, 4))
			seq(p .. ".slant", el.slant, num(-40, 40))
			seq(p .. ".shake", el.shake, num(0, 0.05))
			point(p .. ".focus2", el.focus2)
		end
		if el.style == "frame" then
			for _, k in { "paper", "ink", "accent", "hot", "mark", "linesColor" } do
				local v = el[k]
				if v ~= nil and v ~= "white" and v ~= "black" then
					color(p .. "." .. k, v)
				end
			end
			if el.text ~= nil then
				if type(el.text) ~= "string" or #el.text == 0 or #el.text > 12 then
					err(p .. ".text", "text: 1-12 characters (DON!!)")
				end
				num(0.1, 1.5)(p .. ".textSize", el.textSize or 0.55)
				num(-60, 60)(p .. ".textRot", el.textRot or -12)
				if el.textColor ~= nil and el.textColor ~= "white" and el.textColor ~= "black" then
					color(p .. ".textColor", el.textColor)
				end
				if el.textAt ~= nil then
					point(p .. ".textAt", el.textAt)
				end
				if el.lettering ~= nil then
					if type(el.lettering) ~= "table" then
						err(
							p .. ".lettering",
							"lettering: { skew, cut, stagger, stretch, squash, offset, band, bandLines, bandColor, sub }"
						)
					else
						for k, v in el.lettering do
							if LETTERING_RANGES[k] then
								seq(p .. ".lettering." .. k, v, num(LETTERING_RANGES[k][1], LETTERING_RANGES[k][2]))
							elseif k == "cut" or k == "band" or k == "cover" then
								if type(v) ~= "boolean" then
									err(p .. ".lettering." .. k, k .. ": true | false")
								end
							elseif k == "sub" then
								if type(v) ~= "string" or #v > 40 then
									err(
										p .. ".lettering.sub",
										"sub: the small line above the name, up to 40 characters"
									)
								end
							elseif k == "ghost" or k == "ghostFont" then
								if type(v) ~= "string" or #v > 60 then
									err(
										p .. ".lettering." .. k,
										k
											.. ": a short string (a kanji or a second word behind the band; the font family)"
									)
								end
							elseif k == "bandColor" or k == "cardColor" or k == "blood" then
								if v ~= "white" and v ~= "black" then
									color(p .. ".lettering." .. k, v)
								end
							else
								err(
									p .. ".lettering." .. tostring(k),
									"unknown lettering knob (skew cut stagger stretch squash offset band bandLines bandColor bandOffset sub ghost ghostFont split glint trail scale tilt cover cardColor cutAngle cutFlash gap slide rough drips blood spin claws clawSpacing jag shatter crawl distort spot reveal)"
								)
							end
						end
					end
				end
				if el.textPos ~= nil and el.textPos ~= "center" and el.textPos ~= "band" then
					err(
						p .. ".textPos",
						'textPos: "center" | "band" (the third away from the hit); else the word sits above the hit, or at textAt'
					)
				end
				if el.textFont ~= nil and (type(el.textFont) ~= "string" or #el.textFont > 60) then
					err(
						p .. ".textFont",
						"textFont: a font family name installed on the machine that bakes the plates (Chiller, Showcard Gothic, Stencil, Impact)"
					)
				end
			end
			if
				el.lines ~= nil
				and el.lines ~= "none"
				and el.lines ~= "fine"
				and el.lines ~= "bold"
				and el.lines ~= "both"
				and el.lines ~= "perspective"
				and el.lines ~= "cut"
			then
				texture(p .. ".lines", el.lines)
			end
			if el.camera ~= nil then
				if type(el.camera) == "table" then
					for k, v in el.camera do
						if
							not (
								k == "az"
								or k == "el"
								or k == "k"
								or k == "min"
								or k == "fov"
								or k == "roll"
								or k == "look"
							)
						then
							err(
								p .. ".camera." .. tostring(k),
								"camera: closeup | low | wide | none, or { az, el, k, min, fov, roll, look }"
							)
						elseif not isNum(v) then
							err(p .. ".camera." .. tostring(k), "a number")
						end
					end
				elseif
					el.camera ~= "closeup"
					and el.camera ~= "low"
					and el.camera ~= "wide"
					and el.camera ~= "none"
					and el.camera ~= "cut"
					and el.camera ~= "subject"
				then
					err(
						p .. ".camera",
						"camera: closeup | low | wide | cut (square to the slash's arc) | subject (a close-up of the effect's own drawn shape) | none, or { az, el, k, min, fov, roll, look }"
					)
				end
			end
			if el.fill ~= nil then
				num(0.3, 0.98)(p .. ".fill", el.fill)
			end
			if el.roll ~= nil then
				num(-45, 45)(p .. ".roll", el.roll)
			end
			if el.focus ~= nil then
				point(p .. ".focus", el.focus)
			end
			if el.subject ~= nil and el.subject ~= "actor" and el.subject ~= "all" then
				err(p .. ".subject", "subject: actor (the rig + flying debris) | all (rocks and walls too)")
			end
			num(0.2, 6)(p .. ".linesScale", el.linesScale or 1.6)
			num(0, 3)(p .. ".linesStrength", el.linesStrength or 1)
			num(0, 1)(p .. ".linesHole", el.linesHole or 0.08)
			num(0, 4)(p .. ".exaggeration", el.exaggeration or 1)
			if el.draw ~= nil then
				if type(el.draw) ~= "table" then
					err(
						p .. ".draw",
						"draw: { warp, grow, smear, outline, hatch, splatter, zoom, shake, flash, lineart, boil }"
					)
				else
					for k, v in el.draw do
						if DRAW_RANGES[k] then
							num(DRAW_RANGES[k][1], DRAW_RANGES[k][2])(p .. ".draw." .. k, v)
						elseif k == "lineart" or k == "boil" or k == "semantic" or k == "abstract" then
							if type(v) ~= "boolean" then
								err(p .. ".draw." .. k, k .. ": true | false")
							end
						else
							err(
								p .. ".draw." .. k,
								"unknown draw knob (warp grow smear outline hatch splatter zoom shake flash lineart boil rim soot mass wedge star specks smoke semantic abstract void crack bolts slash split slide cutSmear flare selective)"
							)
						end
					end
				end
			end
			if el.energy ~= nil then
				if type(el.energy) ~= "table" or #el.energy ~= 2 then
					err(
						p .. ".energy",
						"energy: [markThreshold, hotThreshold] in 0..1 (the effect's brightness that becomes an ink mark / the hot colour)"
					)
				else
					num(0, 1)(p .. ".energy[1]", el.energy[1])
					num(0, 1)(p .. ".energy[2]", el.energy[2])
				end
			end
		end
		if el.image ~= nil then
			texture(p .. ".image", el.image)
			num(0, 1)(p .. ".imageTransparency", el.imageTransparency or 0)
		end
		if el.speedLines ~= nil then
			ctx.checkSpeedLines(p, el.speedLines)
		end
		if el.distortion ~= nil then
			ctx.checkDistortion(p, el.distortion)
		end
		local maxLife = if el.style == "frame"
				or el.style == "comic"
				or el.style == "anime"
				or el.image ~= nil
			then 0.6
			else 0.3
		if isNum(life) and life > maxLife then
			err(
				p .. ".life",
				"an impact frame lasts a few frames: life <= 0.3 s (a drawn frame, style frame / image: <= 0.6 s)"
			)
		end
	elseif kind == "shake" then
		if el.frequency ~= nil then
			warn(p .. ".frequency", "legacy `frequency` is not read: the shake runs at a fixed rate (drop the key)")
		end
		knownKeys(p, el, { amplitude = true, radius = true, kick = true, kickCurve = true, frequency = true })
		seq(p .. ".amplitude", el.amplitude or 1, num(0, 10))
		if el.kick ~= nil and not (type(el.kick) == "table" and isNum(el.kick[1]) and isNum(el.kick[2])) then
			err(p .. ".kick", "kick is [x, y]: degrees the picture jolts with the strike (x right, y up)")
		elseif el.kick ~= nil and (math.abs(el.kick[1]) > 20 or math.abs(el.kick[2]) > 20) then
			err(p .. ".kick", "a kick over 20 degrees throws the camera off the action: a bump is 1-6")
		end
		seq(p .. ".kickCurve", el.kickCurve, num(0, 1))
	elseif kind == "fov" then
		if el.fov ~= nil then
			warn(
				p .. ".fov",
				"legacy `fov`: the engine reads `delta` - this FOV punch never plays (rename it to delta to switch it on)"
			)
		end
		knownKeys(p, el, { delta = true, radius = true, fov = true })
		seq(p .. ".delta", el.delta or 0, num(-40, 40))
	end
end

return ValidateScreen
