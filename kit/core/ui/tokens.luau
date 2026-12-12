--!strict
-- tokens.luau — pure engine-agnostic color, hex, sRGB luminance, WCAG 2.1 contrast,
-- CIE/RGB distance, CVD hue-only detection, palette/token resolution, and AI-tell accent detection.
-- Zero Roblox or Rojo coupling so any UI engine emitter can share the same design-token core.

local Tokens = {}

Tokens.BASE_THEME = {
	bg = "#101318",
	panel = "#1c212b",
	panel2 = "#151a22",
	line = "#2c3442",
	accent = "#d8c27a",
	accent2 = "#a8954f",
	text = "#f3f5f9",
	muted = "#9aa4b5",
	danger = "#e05a3c",
	good = "#6fbf5a",
	warn = "#e8a83a",
	shadow = "#000000",
}

Tokens.DEFAULT_RADII = { s = 4, m = 8, l = 14 }

-- design systems: every colour/font/radius a screen needs, chosen together (contrast-checked)
Tokens.SKINS = {
	scifi = {
		bg = "#0a0e14",
		panel = "#121a24",
		panel2 = "#0c121a",
		line = "#2a3a4c",
		accent = "#4fd8ff",
		accent2 = "#1f8fd6",
		text = "#eaf6ff",
		muted = "#8fa3b8",
		danger = "#ff4d5e",
		good = "#5cf2a0",
		warn = "#ffb547",
		shadow = "#000000",
		font = "GothamBold",
		titleFont = "Michroma",
		monoFont = "RobotoMono",
		radius = { s = 4, m = 6, l = 10 },
	},
	clean = {
		bg = "#101318",
		panel = "#1c212b",
		panel2 = "#151a22",
		line = "#2c3442",
		accent = "#6c8cff",
		accent2 = "#4a63d8",
		text = "#f3f5f9",
		muted = "#9aa4b5",
		danger = "#ff5c6c",
		good = "#4fd18b",
		warn = "#f5b640",
		shadow = "#000000",
		font = "GothamMedium",
		titleFont = "GothamBlack",
		monoFont = "RobotoMono",
		radius = { s = 6, m = 10, l = 16 },
	},
	military = {
		bg = "#0e0f0c",
		panel = "#1b1d17",
		panel2 = "#141510",
		line = "#3a3d30",
		accent = "#d8c27a",
		accent2 = "#a8954f",
		text = "#eeeadb",
		muted = "#a39f8c",
		danger = "#e05a3c",
		good = "#9ccf6a",
		warn = "#e8a83a",
		shadow = "#000000",
		font = "GothamBold",
		titleFont = "Oswald",
		monoFont = "RobotoMono",
		radius = { s = 2, m = 3, l = 5 },
	},
	cartoon = {
		bg = "#1d1340",
		panel = "#3b2a8a",
		panel2 = "#2a1d66",
		line = "#ffffff",
		accent = "#ffd23f",
		accent2 = "#ff9f1c",
		text = "#ffffff",
		muted = "#d9d2ff",
		danger = "#ff4f6d",
		good = "#4ef28a",
		warn = "#ffb020",
		shadow = "#120a2e",
		font = "FredokaOne",
		titleFont = "LuckiestGuy",
		monoFont = "FredokaOne",
		radius = { s = 10, m = 16, l = 24 },
	},
}

-- roles: the type scale (title clearly bigger than body; hints >= 14 so phones can read them)
Tokens.ROLES = {
	title = { size = 28, font = "titleFont" },
	heading = { size = 20, font = "titleFont" },
	body = { size = 18, font = "font" },
	hint = { size = 14, font = "font", color = "muted" },
	number = { size = 40, font = "titleFont" },
}

-- styles: finished looks, so nobody hand-mixes a flat rectangle
Tokens.STYLES = {
	card = { color = "panel", gradient = "auto", stroke = "line", strokeWidth = 1.5, radius = "m", padding = 16 },
	glass = { color = "bg", transparency = 0.35, stroke = "line", strokeWidth = 1, strokeAlpha = 0.2, radius = "m" },
	primary = {
		color = "accent",
		gradient = { from = "accent", to = "accent2", rot = 90 },
		textColor = "bg",
		radius = "m",
		motion = { hover = "lift", press = "sink" },
	},
	secondary = {
		color = "panel",
		gradient = "auto",
		stroke = "accent",
		strokeAlpha = 0.45,
		textColor = "text",
		radius = "m",
		motion = { hover = "glow", press = "sink" },
	},
	chip = { color = "panel2", stroke = "line", radius = "pill", padding = 6 },
	ghost = { stroke = "line", strokeAlpha = 0.3, radius = "m" },
}

Tokens.CARD_RARITY_HEX = {
	common = "#9aa4b5",
	uncommon = "#5cf2a0",
	rare = "#4fd8ff",
	epic = "#b366ff",
	legendary = "#ffb547",
	mythic = "#ff4d79",
} :: { [string]: string }

-- Parse "#rrggbb" into normalized { r, g, b } in [0, 1]
function Tokens.hex(s: string): { number }?
	if type(s) ~= "string" then
		return nil
	end
	local r, g, b = string.match(s, "^#(%x%x)(%x%x)(%x%x)$")
	if not r or not g or not b then
		return nil
	end
	local rn, gn, bn = tonumber(r, 16), tonumber(g, 16), tonumber(b, 16)
	if not rn or not gn or not bn then
		return nil
	end
	return { rn / 255, gn / 255, bn / 255 }
end

-- Format normalized { r, g, b } in [0, 1] into "#rrggbb"
function Tokens.toHex(c: { number }): string
	return string.format(
		"#%02x%02x%02x",
		math.floor(math.clamp(c[1], 0, 1) * 255 + 0.5),
		math.floor(math.clamp(c[2], 0, 1) * 255 + 0.5),
		math.floor(math.clamp(c[3], 0, 1) * 255 + 0.5)
	)
end

-- IEC 61966-2-1 sRGB <-> linear transfer functions
function Tokens.srgbToLinear(v: number): number
	return if v <= 0.04045 then v / 12.92 else ((v + 0.055) / 1.055) ^ 2.4
end

function Tokens.linearToSrgb(v: number): number
	local clamped = math.clamp(v, 0, 1)
	return if clamped <= 0.0031308 then clamped * 12.92 else 1.055 * clamped ^ (1 / 2.4) - 0.055
end

-- WCAG 2.1 relative luminance (0..1)
function Tokens.luminance(c: { number }): number
	local function ch(v: number): number
		return if v <= 0.03928 then v / 12.92 else ((v + 0.055) / 1.055) ^ 2.4
	end
	return 0.2126 * ch(c[1]) + 0.7152 * ch(c[2]) + 0.0722 * ch(c[3])
end

-- WCAG 2.1 contrast ratio (1..21)
function Tokens.contrast(a: { number }, b: { number }): number
	local la, lb = Tokens.luminance(a), Tokens.luminance(b)
	return (math.max(la, lb) + 0.05) / (math.min(la, lb) + 0.05)
end

-- Euclidean RGB distance in [0, sqrt(3)]
function Tokens.rgbDistance(a: { number }, b: { number }): number
	local dr = a[1] - b[1]
	local dg = a[2] - b[2]
	local db = a[3] - b[3]
	return math.sqrt(dr * dr + dg * dg + db * db)
end

-- Convert normalized sRGB { r, g, b } to CIE L*a*b* (D65 reference white)
function Tokens.toLab(c: { number }): (number, number, number)
	local r = Tokens.srgbToLinear(c[1])
	local g = Tokens.srgbToLinear(c[2])
	local b = Tokens.srgbToLinear(c[3])
	-- sRGB -> XYZ (D65)
	local x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
	local y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
	local z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883
	local function f(t: number): number
		return if t > 0.008856 then t ^ (1 / 3) else (7.787 * t) + (16 / 116)
	end
	local fx, fy, fz = f(x), f(y), f(z)
	return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)
end

-- CIE76 perceptual Delta-E distance in L*a*b* space
function Tokens.cieDistance(a: { number }, b: { number }): number
	local l1, a1, b1 = Tokens.toLab(a)
	local l2, a2, b2 = Tokens.toLab(b)
	local dl, da, db = l1 - l2, a1 - a2, b1 - b2
	return math.sqrt(dl * dl + da * da + db * db)
end

function Tokens.lighten(c: { number }, k: number): { number }
	return {
		math.min(1, c[1] + (1 - c[1]) * k),
		math.min(1, c[2] + (1 - c[2]) * k),
		math.min(1, c[3] + (1 - c[3]) * k),
	}
end

function Tokens.darken(c: { number }, k: number): { number }
	return { c[1] * (1 - k), c[2] * (1 - k), c[3] * (1 - k) }
end

-- Hue (0..360), Saturation (0..1), Value (0..1)
function Tokens.hsv(c: { number }): (number, number, number)
	local r, g, b = c[1], c[2], c[3]
	local mx, mn = math.max(r, g, b), math.min(r, g, b)
	local d = mx - mn
	local s = if mx > 0 then d / mx else 0
	if d == 0 then
		return 0, s, mx
	end
	local h: number
	if mx == r then
		h = (g - b) / d % 6
	elseif mx == g then
		h = (b - r) / d + 2
	else
		h = (r - g) / d + 4
	end
	return h * 60, s, mx
end

-- XAG 103: Machado 2009 severity-1 protanopia / deuteranopia simulation in linear RGB.
-- Returns true when two state colors differ by hue alone and collapse under red/green CVD.
local CVD_MATRICES = {
	{ { 0.152286, 1.052583, -0.204868 }, { 0.114503, 0.786281, 0.099216 }, { -0.003882, -0.048116, 1.051998 } },
	{ { 0.367322, 0.860646, -0.227968 }, { 0.280085, 0.672501, 0.047413 }, { -0.011820, 0.042940, 0.968881 } },
}

function Tokens.hueOnly(a: { number }, b: { number }): boolean
	if Tokens.contrast(a, b) >= 1.25 then
		return false -- a lightness step: everyone sees it
	end
	for _, m in CVD_MATRICES do
		local d = 0
		for row = 1, 3 do
			local va = m[row][1] * Tokens.srgbToLinear(a[1])
				+ m[row][2] * Tokens.srgbToLinear(a[2])
				+ m[row][3] * Tokens.srgbToLinear(a[3])
			local vb = m[row][1] * Tokens.srgbToLinear(b[1])
				+ m[row][2] * Tokens.srgbToLinear(b[2])
				+ m[row][3] * Tokens.srgbToLinear(b[3])
			d += (Tokens.linearToSrgb(va) - Tokens.linearToSrgb(vb)) ^ 2
		end
		if math.sqrt(d) < 0.2 then
			return true
		end
	end
	return false
end

-- AI-tell purple/indigo accent detector (hue 235..290 deg, saturation > 0.35)
function Tokens.isAiTellAccent(c: { number }): boolean
	local h, s = Tokens.hsv(c)
	return h >= 235 and h <= 290 and s > 0.35
end

-- Verify whether an identity documented real reference evidence for its chosen accent color
function Tokens.hasAccentEvidence(identity: any): boolean
	if type(identity) ~= "table" then
		return false
	end
	if type(identity.accent_evidence) ~= "string" or type(identity.references) ~= "table" then
		return false
	end
	for _, r in identity.references do
		local img = if type(r) == "table" then r.image else r
		if type(img) == "string" and string.find(identity.accent_evidence, img, 1, true) then
			return true
		end
	end
	return false
end

-- Build a merged token theme: BASE_THEME -> skin -> identity (tokens/fonts/radius) -> spec.theme
function Tokens.buildTheme(skinName: string?, identity: any?, specTheme: { [string]: any }?): { [string]: any }
	local theme: { [string]: any } = table.clone(Tokens.BASE_THEME)
	if skinName and Tokens.SKINS[skinName] then
		for k, v in Tokens.SKINS[skinName] do
			theme[k] = v
		end
	end
	if type(identity) == "table" then
		for k, v in identity.tokens or {} do
			theme[k] = v
		end
		for k, v in identity.fonts or {} do
			theme[k] = v
		end
		if identity.radius then
			theme.radius = identity.radius
		end
	end
	if type(specTheme) == "table" then
		for k, v in specTheme do
			theme[k] = v
		end
	end
	return theme
end

-- Resolve a theme token name or "#rrggbb" literal into { r, g, b }
function Tokens.resolveColor(theme: { [string]: any }, v: any): { number }?
	if v == nil then
		return nil
	end
	local resolved = if type(v) == "string" and theme[v] ~= nil then theme[v] else v
	if type(resolved) ~= "string" then
		return nil
	end
	return Tokens.hex(resolved)
end

-- Resolve a radius value: "pill" -> 999, "s"|"m"|"l" -> radii[v], or numeric pixels
function Tokens.resolveRadius(radii: { [string]: number }, v: any): number?
	if v == nil then
		return nil
	end
	if v == "pill" then
		return 999
	end
	if type(v) == "string" then
		return radii[v]
	end
	if type(v) == "number" then
		return v
	end
	return nil
end

return Tokens
