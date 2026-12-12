--!strict
-- ui_core_seam.spec.luau — Wave 3 / Pillar G2 verification:
-- Direct unit tests exercising kit/core/ui/{tokens,layout,gates}.luau and
-- kit/engines/roblox/ui/rojo_emitter.luau independently, plus 100% facade parity with kit/lib/ui.luau.

local frk = require("../frk")
local test, check = frk.test, frk.check

local Gates = require("../../core/ui/gates")
local Layout = require("../../core/ui/layout")
local RojoEmitter = require("../../engines/roblox/ui/rojo_emitter")
local Tokens = require("../../core/ui/tokens")
local UI = require("../../lib/ui")

local function near(a: number, b: number, eps: number?): boolean
	return math.abs(a - b) <= (eps or 1e-3)
end

return function()
	test.suite("kit/core/ui/tokens — pure color, contrast, distance & theme core", function()
		test.case("hex / toHex round-trip and validation", function()
			local c = Tokens.hex("#4fd8ff")
			check.is_true(c ~= nil)
			if c then
				check.is_true(near(c[1], 0x4f / 255))
				check.is_true(near(c[2], 0xd8 / 255))
				check.is_true(near(c[3], 1))
				check.equal(Tokens.toHex(c), "#4fd8ff")
			end
			check.equal(Tokens.hex("not-a-hex"), nil)
			check.equal(Tokens.hex("#fff"), nil)
			check.equal(Tokens.toHex({ -0.2, 0.5, 1.4 }), "#0080ff")
		end)

		test.case("sRGB luminance, WCAG 2.1 contrast, RGB & CIE Lab distance", function()
			local black = { 0, 0, 0 }
			local white = { 1, 1, 1 }
			local mid = { 0.5, 0.5, 0.5 }
			check.is_true(near(Tokens.luminance(black), 0))
			check.is_true(near(Tokens.luminance(white), 1))
			check.is_true(near(Tokens.contrast(black, white), 21, 0.01))
			check.is_true(near(Tokens.contrast(white, black), 21, 0.01))
			check.is_true(near(Tokens.contrast(mid, mid), 1, 0.001))

			-- sRGB <-> linear transfer round-trip
			check.is_true(near(Tokens.linearToSrgb(Tokens.srgbToLinear(0.02)), 0.02, 1e-4))
			check.is_true(near(Tokens.linearToSrgb(Tokens.srgbToLinear(0.65)), 0.65, 1e-4))

			-- Euclidean RGB & CIE76 Delta-E distance
			check.is_true(near(Tokens.rgbDistance(black, black), 0))
			check.is_true(near(Tokens.rgbDistance(black, white), math.sqrt(3), 1e-4))
			check.is_true(near(Tokens.cieDistance(black, black), 0, 1e-3))
			check.is_true(near(Tokens.cieDistance(black, white), 100, 0.5))
			check.is_true(Tokens.cieDistance(black, mid) < Tokens.cieDistance(black, white))
		end)

		test.case("lighten, darken, hsv, CVD hueOnly, and AI-tell accent detection", function()
			local base = { 0.5, 0.25, 0.0 }
			local lit = Tokens.lighten(base, 0.5)
			local dark = Tokens.darken(base, 0.5)
			check.is_true(near(lit[1], 0.75) and near(lit[2], 0.625) and near(lit[3], 0.5))
			check.is_true(near(dark[1], 0.25) and near(dark[2], 0.125) and near(dark[3], 0))

			local hRed, sRed, vRed = Tokens.hsv({ 1, 0, 0 })
			check.is_true(near(hRed, 0) and near(sRed, 1) and near(vRed, 1))
			local hGray, sGray = Tokens.hsv({ 0.4, 0.4, 0.4 })
			check.is_true(near(hGray, 0) and near(sGray, 0))

			-- CVD hue-only: isoluminant red vs green collapses; dark vs light does not
			local isoRed = Tokens.hex("#d64040") :: { number }
			local isoGreen = Tokens.hex("#4a8540") :: { number }
			check.is_true(Tokens.hueOnly(isoRed, isoGreen))
			check.is_false(Tokens.hueOnly({ 0.1, 0.1, 0.1 }, { 0.9, 0.9, 0.9 }))

			-- AI-tell purple/indigo accent detector
			local indigo = Tokens.hex("#7b4dff") :: { number }
			local gold = Tokens.hex("#d8c27a") :: { number }
			local mutedSlate = Tokens.hex("#5a5870") :: { number }
			check.is_true(Tokens.isAiTellAccent(indigo))
			check.is_false(Tokens.isAiTellAccent(gold))
			check.is_false(Tokens.isAiTellAccent(mutedSlate))

			check.is_true(Tokens.hasAccentEvidence({
				accent_evidence = "refs/p5.png: sampled violet neon sign",
				references = { { image = "refs/p5.png" } },
			}))
			check.is_false(Tokens.hasAccentEvidence({
				accent_evidence = "trust me",
				references = { { image = "refs/p5.png" } },
			}))
		end)

		test.case("buildTheme precedence, resolveColor and resolveRadius", function()
			local theme = Tokens.buildTheme("scifi", {
				tokens = { accent = "#ffaa00", custom = "#112233" },
				fonts = { font = "Oswald" },
				radius = { s = 3, m = 9, l = 18 },
			}, {
				accent = "#00ff88",
			})
			check.equal(theme.bg, "#0a0e14") -- from scifi skin
			check.equal(theme.custom, "#112233") -- from identity
			check.equal(theme.font, "Oswald") -- from identity fonts
			check.equal(theme.accent, "#00ff88") -- spec.theme wins
			check.equal(theme.radius.m, 9)

			local c1 = Tokens.resolveColor(theme, "accent")
			check.is_true(c1 ~= nil and Tokens.toHex(c1 :: { number }) == "#00ff88")
			local c2 = Tokens.resolveColor(theme, "#abcdef")
			check.is_true(c2 ~= nil and Tokens.toHex(c2 :: { number }) == "#abcdef")
			check.equal(Tokens.resolveColor(theme, "missingToken"), nil)

			check.equal(Tokens.resolveRadius(theme.radius, "pill"), 999)
			check.equal(Tokens.resolveRadius(theme.radius, "m"), 9)
			check.equal(Tokens.resolveRadius(theme.radius, 12), 12)
			check.equal(Tokens.resolveRadius(theme.radius, "xl"), nil)
		end)
	end)

	test.suite("kit/core/ui/layout — expressions, slots, anchors, responsive at & safe_inset", function()
		test.case("parseAxis and parsePair handle pixels, percents, expressions and rounding", function()
			local a1 = Layout.parseAxis(120)
			check.is_true(a1 ~= nil and a1[1] == 0 and a1[2] == 120)
			local a2 = Layout.parseAxis("50%")
			check.is_true(a2 ~= nil and near(a2[1], 0.5) and a2[2] == 0)
			local a3 = Layout.parseAxis("100% - 24")
			check.is_true(a3 ~= nil and near(a3[1], 1) and a3[2] == -24)
			local a4 = Layout.parseAxis("50%+12.6")
			check.is_true(a4 ~= nil and near(a4[1], 0.5) and near(a4[2], 12.6))
			check.equal(Layout.parseAxis("bad"), nil)

			local pair, perr = Layout.parsePair({ "100%-24.4", "50%+10.6" }, nil, true)
			check.equal(perr, nil)
			check.is_true(pair ~= nil)
			if pair then
				check.equal(pair[1][1], 1)
				check.equal(pair[1][2], -24)
				check.equal(pair[2][1], 0.5)
				check.equal(pair[2][2], 11)
			end
			local badPair, badErr = Layout.parsePair({ "nope", 10 })
			check.equal(badPair, nil)
			check.is_true(badErr ~= nil)
		end)

		test.case("SLOTS, ANCHORS, resolveRect, blocksCenter, spansScreen", function()
			local topLeft, serr = Layout.resolveSlot("topLeft")
			check.equal(serr, nil)
			check.is_true(topLeft ~= nil and topLeft.anchor == "topleft")
			-- topLeft must clear Roblox top-bar buttons (58px) -> 72px
			check.is_true(topLeft ~= nil and topLeft.pos[2] >= 72)

			local badSlot, badSerr = Layout.resolveSlot("middleLeft")
			check.equal(badSlot, nil)
			check.is_true(badSerr ~= nil)

			local centerAnchor = Layout.resolveAnchor("center")
			check.is_true(centerAnchor ~= nil and centerAnchor[1] == 0.5 and centerAnchor[2] == 0.5)

			local rect = Layout.resolveRect(
				{ { 0, 200 }, { 0, 100 } },
				{ { 0.5, 0 }, { 0.5, 0 } },
				{ 0.5, 0.5 },
				1920,
				1080
			)
			check.equal(rect.x0, 860)
			check.equal(rect.y0, 490)
			check.equal(rect.x1, 1060)
			check.equal(rect.y1, 590)

			check.is_true(Layout.blocksCenter({ { 0, 200 }, { 0, 100 } }, { { 0.5, 0 }, { 0.5, 0 } }, { 0.5, 0.5 }))
			check.is_false(Layout.blocksCenter({ { 0, 200 }, { 0, 60 } }, { { 0, 24 }, { 1, -24 } }, { 0, 1 }))
			check.is_true(Layout.spansScreen({ { 1, 0 }, { 1, 0 } }))
			check.is_false(Layout.spansScreen({ { 0.5, 0 }, { 1, 0 } }))
		end)

		test.case("safeInsetBox handles uniform, 2-tuple, 4-tuple, keyed and clamped insets", function()
			local b1 = Layout.safeInsetBox(1920, 1080, 40)
			check.equal(b1.x0, 40)
			check.equal(b1.y0, 40)
			check.equal(b1.w, 1840)
			check.equal(b1.h, 1000)

			local b2 = Layout.safeInsetBox(1000, 500, { top = 72, right = 24, bottom = 24, left = 24 })
			check.equal(b2.y0, 72)
			check.equal(b2.h, 404)
			check.equal(b2.w, 952)

			local b3 = Layout.safeInsetBox(1000, 500, { 50, 20 })
			check.equal(b3.x0, 50)
			check.equal(b3.y0, 20)
			check.equal(b3.w, 900)
			check.equal(b3.h, 460)

			local b4 = Layout.safeInsetBox(100, 100, { 80, 80, 80, 80 })
			check.equal(b4.w, 0)
			check.equal(b4.h, 0)

			local inner = Layout.resolveRect({ { 0, 100 }, { 0, 50 } }, { { 0, 50 }, { 0, 80 } }, { 0, 0 }, 1000, 500)
			check.is_true(Layout.isInsideBox(inner, b2))
			local clipped = Layout.resolveRect({ { 0, 100 }, { 0, 50 } }, { { 0, 5 }, { 0, 10 } }, { 0, 0 }, 1000, 500)
			check.is_false(Layout.isInsideBox(clipped, b2))
		end)

		test.case("responsive at.<vp> mergeAtScale, computeScaledAt, encodeAtOverrides", function()
			local errs: { string } = {}
			local function onErr(p: string, m: string)
				table.insert(errs, `{p}: {m}`)
			end
			local parentScale = { phone = 0.5 }
			local nodeAt = {
				phone = { scale = 0.8, anchor = "center" },
				tablet = { size = { "80%", 60 }, visible = false },
			}
			local myScale = Layout.mergeAtScale(parentScale, nodeAt, "Root.Card", onErr)
			check.equal(#errs, 0)
			check.is_true(near(myScale.phone, 0.4))

			local scaled = Layout.computeScaledAt(
				{ { 0, 200 }, { 0, 100 } },
				{ { 0, 40 }, { 0, 20 } },
				myScale,
				parentScale,
				nodeAt,
				{ text = "Hello", textSize = 30, roleSize = nil }
			)
			local encoded = Layout.encodeAtOverrides(nodeAt, scaled, "Root.Card", onErr)
			check.equal(#errs, 0)
			-- phone inherits parentScale (0.5) for Position, uses myScale (0.4) for Size & TextSize, plus explicit Anchor
			check.equal(encoded.phone, "Anchor=0.5,0.5|Position=0,20,0,10|Size=0,80,0,40|TextSize=12")
			check.equal(encoded.tablet, "Size=0.8,0,0,60|Visible=false")

			-- invalid scale & viewport report errors
			Layout.mergeAtScale({}, { phone = { scale = 5 } }, "Root.Bad", onErr)
			Layout.encodeAtOverrides({ watch = { visible = false } }, {}, "Root.Bad", onErr)
			check.equal(#errs, 2)
		end)
	end)

	test.suite("kit/core/ui/gates — static UI gate evaluators", function()
		test.case("banned_components word-splitting & node-type matching", function()
			check.is_true(Gates.banHit("KillFeed", "feed"))
			check.is_true(Gates.banHit("Minimap", "map"))
			check.is_true(Gates.banHit("HUD_Ammo2", "ammo"))
			check.is_false(Gates.banHit("FlashPrompt", "hp"))
			check.is_false(Gates.banHit("HealthPips", "hp"))
			check.is_false(Gates.banHit("Anything", ""))

			local identity = {
				banned_components = { "crosshair", "minimap" },
				banned_components_grandfather = { "LegacyHud" },
			}
			local errs = Gates.checkBannedComponents(
				identity,
				"NewHud",
				"tactical",
				{ crosshair = "NewHud.Root.Reticle" },
				{ { path = "NewHud.Root.MinimapBox", name = "MinimapBox" } }
			)
			check.equal(#errs, 2)
			check.equal(errs[1].severity, "error")
			check.equal(errs[2].severity, "error")

			local warns = Gates.checkBannedComponents(
				identity,
				"LegacyHud",
				"tactical",
				{ crosshair = "LegacyHud.Root.Reticle" },
				{}
			)
			check.equal(#warns, 1)
			check.equal(warns[1].severity, "warn")
		end)

		test.case("typed-hero evidence validation", function()
			check.is_true(Gates.hasTypedHeroEvidence({
				typed_hero_evidence = "refs/tactical.png: plain monospace ammo readout",
				references = { { image = "refs/tactical.png" } },
			}))
			check.is_false(Gates.hasTypedHeroEvidence({
				typed_hero_evidence = "refs/other.png: wrong ref",
				references = { { image = "refs/tactical.png" } },
			}))
			check.is_false(Gates.hasTypedHeroEvidence({
				typed_hero_evidence = ": empty image must not match",
				references = { { image = "" } },
			}))

			local blocked = Gates.checkTypedHero(
				"hero",
				"Hud",
				"Root.Title",
				nil,
				{},
				{ { path = "Hud.Root.Title", size = 48, typed = true } },
				{},
				{}
			)
			check.equal(#blocked, 1)
			check.equal(blocked[1].severity, "error")

			local allowedArt = Gates.checkTypedHero(
				"hero",
				"Hud",
				"Root.Title",
				nil,
				{},
				{ { path = "Hud.Root.Title", size = 48, typed = true } },
				{ "Hud.Root.Title" },
				{}
			)
			check.equal(#allowedArt, 0)
		end)

		test.case("typography hierarchy, scale proximity, text-size, touch-target & contrast gates", function()
			local flat = Gates.checkTypeHierarchy("Menu", "prop", { 16, 17, 18 })
			check.equal(#flat, 1)
			check.is_true(string.find(flat[1].message, "no type hierarchy", 1, true) ~= nil)

			local close = Gates.checkTypeHierarchy("Menu", "hero", { 16, 17, 36 })
			check.equal(#close, 1)
			check.is_true(string.find(close[1].message, "type sizes too close", 1, true) ~= nil)

			local cleanScale = Gates.checkTypeHierarchy("Menu", "hero", { 14, 20, 36 })
			check.equal(#cleanScale, 0)

			-- Text size floors
			check.equal(Gates.checkTextSize("L", 10, false, nil)[1].severity, "error")
			check.equal(Gates.checkTextSize("L", 13, false, nil)[1].severity, "warn")
			check.equal(Gates.checkTextSize("L", 15, false, 18)[1].severity, "warn")
			check.equal(#Gates.checkTextSize("L", 18, false, 18), 0)

			-- Touch target & icon floor
			check.equal(Gates.checkTouchTarget("Btn", { 0, 32 }, nil)[1].severity, "warn")
			check.equal(Gates.checkTouchTarget("Btn", { 0, 48 }, 56)[1].severity, "warn")
			check.equal(#Gates.checkTouchTarget("Btn", { 0, 56 }, 56), 0)
			check.equal(Gates.checkIconFloor("Icon", { 0, 24 }, 40)[1].severity, "warn")

			-- Text & bar contrast
			local badContrast = Gates.checkTextContrast("L", { 0.2, 0.2, 0.2 }, { 0.15, 0.15, 0.15 }, false, false)
			check.equal(badContrast[1].severity, "error")
			local worldNoOutline = Gates.checkTextContrast("L", { 1, 1, 1 }, nil, false, false)
			check.equal(worldNoOutline[1].severity, "warn")
			check.equal(#Gates.checkTextContrast("L", { 1, 1, 1 }, { 0, 0, 0 }, false, false), 0)

			local badBar = Gates.checkBarContrast("Hp", { { 0.2, 0.05, 0.05 } }, { 0.05, 0.05, 0.05 })
			check.equal(badBar[1].severity, "warn")
			check.equal(#Gates.checkBarContrast("Hp", { { 0.9, 0.9, 0.2 } }, { 0.05, 0.05, 0.05 }), 0)
		end)

		test.case("componentProblems, flashCount, AI-tell & uniform radii gates", function()
			check.is_true(#Gates.componentProblems({ type = "radial", slices = { { name = "one" } } }) > 0)
			check.equal(#Gates.componentProblems({
				type = "radial",
				slices = { { name = "a" }, { name = "b" } },
				radius = 120,
				innerRadius = 40,
			}), 0)
			check.is_true(#Gates.componentProblems({ type = "slider", min = 50, max = 10 }) > 0)
			check.is_true(#Gates.componentProblems({ type = "inspect3d", model = "" }) > 0)

			local flashes = Gates.flashCount("shimmer", { period = 0.2 })
			check.is_true(flashes > Gates.FLASH_LIMIT)
			check.is_true(Gates.loopFlashCount("glint", 10) > Gates.FLASH_LIMIT)

			check.equal(#Gates.checkAiTellAccent("S", "#7b4dff", nil), 1)
			check.equal(#Gates.checkAiTellAccent("S", "#d8c27a", nil), 0)
			check.equal(#Gates.checkUniformRadii("S", { 8, 8, 8, 8 }), 1)
			check.equal(#Gates.checkSimultaneousEnters("S", "menu", { 0, 0, 0 }), 1)
		end)
	end)

	test.suite("kit/engines/roblox/ui/rojo_emitter — Rojo .model.json instance builders", function()
		test.case("primitive value builders & attribute typing", function()
			local c = RojoEmitter.color3({ 0.2, 0.4, 0.6 })
			check.equal(c.Color3[2], 0.4)
			local u = RojoEmitter.udim(0.5, 12.6)
			check.equal(u.UDim[1], 0.5)
			check.equal(u.UDim[2], 13)
			local u2 = RojoEmitter.udim2({ 1, -24.4 }, { 0.5, 10.6 })
			check.equal(u2.UDim2[1][1], 1)
			check.equal(u2.UDim2[1][2], -24)
			check.equal(u2.UDim2[2][2], 11)
			local v2 = RojoEmitter.vec2(0.5, 1)
			check.equal(v2.Vector2[1], 0.5)
			check.equal(v2.Vector2[2], 1)

			check.equal(RojoEmitter.attrs({}), nil)
			local attrs = RojoEmitter.attrs({ Count = 4, Enabled = true, Tag = "hero" })
			check.equal(attrs.Attributes.Count.Float64, 4)
			check.equal(attrs.Attributes.Enabled.Bool, true)
			check.equal(attrs.Attributes.Tag.String, "hero")
		end)

		test.case("instance builders emit valid Rojo UI nodes", function()
			local emptyFrame = RojoEmitter.node("Box", "Frame", { BorderSizePixel = 0 }, {})
			check.equal(emptyFrame.ClassName, "Frame")
			check.equal(emptyFrame.Children, nil)

			local corner = RojoEmitter.corner(8.4)
			check.equal(corner.ClassName, "UICorner")
			check.equal(corner.Properties.CornerRadius.UDim[2], 8)

			local stroke = RojoEmitter.stroke({ color = { 1, 1, 1 }, thickness = 2, transparency = 0.25 })
			check.equal(stroke.ClassName, "UIStroke")
			check.equal(stroke.Properties.Thickness, 2)
			check.equal(stroke.Properties.ApplyStrokeMode, "Border")

			local grad = RojoEmitter.gradient({
				name = "Sheen",
				color = RojoEmitter.colorSeq({ 0, 0, 0 }, { 1, 1, 1 }),
				transparency = RojoEmitter.numberSeq({ { 0, 0 }, { 1, 1 } }),
				rotation = 45,
				offset = { -1, 0 },
			})
			check.equal(grad.Name, "Sheen")
			check.equal(grad.ClassName, "UIGradient")
			check.equal(grad.Properties.Rotation, 45)
			check.equal(grad.Properties.Offset.Vector2[1], -1)

			local pad = RojoEmitter.padding(12.2)
			check.equal(pad.ClassName, "UIPadding")
			check.equal(pad.Properties.PaddingTop.UDim[2], 12)
			local asymPad = RojoEmitter.padding({ top = 4, bottom = 8, left = 12, right = 16 })
			check.equal(asymPad.Properties.PaddingRight.UDim[2], 16)

			local list = RojoEmitter.listLayout({
				dir = "Horizontal",
				gap = 10,
				hAlign = "Left",
				vAlign = "Center",
				wraps = true,
				hFlex = "SpaceBetween",
				lineAlign = "Stretch",
			})
			check.equal(list.ClassName, "UIListLayout")
			check.equal(list.Properties.FillDirection, "Horizontal")
			check.equal(list.Properties.HorizontalFlex, "SpaceBetween")
			check.equal(list.Properties.Wraps, true)

			local grid = RojoEmitter.gridLayout({ cellW = 80, cellH = 90, gap = 6 })
			check.equal(grid.ClassName, "UIGridLayout")
			check.equal(grid.Properties.CellSize.UDim2[1][2], 80)
			check.equal(grid.Properties.CellPadding.UDim2[2][2], 6)

			local flex = RojoEmitter.flexItem({ mode = "Custom", grow = 2, shrink = 1, lineAlign = "Center" })
			check.equal(flex.ClassName, "UIFlexItem")
			check.equal(flex.Properties.GrowRatio, 2)
			check.equal(flex.Properties.ItemLineAlignment, "Center")

			local drag = RojoEmitter.dragDetector({ name = "Orbit", style = "TranslateLine", axis = { 1, 0 } })
			check.equal(drag.Name, "Orbit")
			check.equal(drag.ClassName, "UIDragDetector")
			check.equal(drag.Properties.DragStyle, "TranslateLine")
			check.equal(drag.Properties.DragAxis.Vector2[1], 1)

			local aspect = RojoEmitter.aspectRatio(1.5)
			check.equal(aspect.ClassName, "UIAspectRatioConstraint")
			check.equal(aspect.Properties.AspectRatio, 1.5)

			local scale = RojoEmitter.scale(0.85, "Grow")
			check.equal(scale.Name, "Grow")
			check.equal(scale.ClassName, "UIScale")
			check.equal(scale.Properties.Scale, 0.85)
		end)
	end)

	test.suite("kit/lib/ui facade parity with core/ui + engines/roblox/ui seam", function()
		test.case("UI public constants and functions delegate directly to core seam modules", function()
			check.equal(UI.SKINS, Tokens.SKINS)
			check.equal(UI.SLOTS, Layout.SLOTS)
			check.equal(UI.contrast, Tokens.contrast)
			check.equal(UI.componentProblems, Gates.componentProblems)
			check.equal(UI.FLASH_LIMIT, Gates.FLASH_LIMIT)
			check.equal(UI.flashCount, Gates.flashCount)
			check.equal(UI.loopFlashCount, Gates.loopFlashCount)
		end)

		test.case("end-to-end compile routes cleanly through tokens, layout, gates & rojo_emitter", function()
			local model, issues = UI.compile({
				name = "SeamSmoke",
				skin = "scifi",
				root = {
					type = "panel",
					name = "Root",
					size = { "100%", "100%" },
					children = {
						{
							type = "panel",
							name = "Card",
							slot = "topRight",
							size = { 280, 140 },
							style = "card",
							layout = { dir = "vertical", gap = 8, flex = "between" },
							at = { phone = { scale = 0.75 } },
							children = {
								{
									type = "label",
									name = "Heading",
									text = "SYSTEM ONLINE",
									role = "title",
									size = { "100%", 36 },
									flex = "grow",
								},
								{
									type = "button",
									name = "Action",
									text = "ENGAGE",
									style = "primary",
									size = { "100%", 48 },
								},
							},
						},
					},
				},
			})
			local errCount = 0
			for _, it in issues do
				if it.severity == "error" then
					errCount += 1
				end
			end
			check.equal(errCount, 0)
			check.equal(model.ClassName, "ScreenGui")
			local card = model.Children[1].Children[1]
			check.equal(card.Name, "Card")
			check.equal(card.Properties.AnchorPoint.Vector2[1], 1)
			check.equal(card.Properties.Position.UDim2[1][1], 1)
			check.equal(card.Properties.Position.UDim2[1][2], -24)
			check.is_true(type(card.Properties.Attributes.Attributes.Kit_At_phone.String) == "string")
		end)
	end)
end
