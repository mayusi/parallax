--!strict
-- ui_v10_archetypes.spec.luau — Parallax UI v10 Pillar D (6 AAA UI Archetypes) tests:
--   1. Compiler + schema validation (valid + error cases) for radial, skilltree, card, drum, slider, draggable, inspect3d
--   2. Every pure-Luau math helper in src/kit/UiArchetypes.luau (radialAngle, radialPositions, skilltreeBezier,
--      cardTiltOffset, drumDigits, sliderNormalize) + safe no-op runtime binders in Lune

local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local A = require("../../../src/kit/UiArchetypes")
local UI = require("../../lib/ui")

local function near(a: number, b: number, eps: number?): boolean
	return math.abs(a - b) <= (eps or 1e-4)
end

local function findIn(inst: any, name: string): any?
	if type(inst) ~= "table" then
		return nil
	end
	if inst.Name == name then
		return inst
	end
	for _, c in inst.Children or {} do
		local hit = findIn(c, name)
		if hit then
			return hit
		end
	end
	return nil
end

local function directChild(inst: any, name: string): any?
	for _, c in (inst and inst.Children) or {} do
		if c.Name == name then
			return c
		end
	end
	return nil
end

local function attrOf(inst: any, key: string): any
	local attrs = inst and inst.Properties and inst.Properties.Attributes and inst.Properties.Attributes.Attributes
	local entry = attrs and attrs[key]
	if type(entry) == "table" then
		return entry.String or entry.Float64 or entry.Bool
	end
	return nil
end

local function errorsOf(issues: { any }): { any }
	local out = {}
	for _, it in issues do
		if it.severity == "error" then
			table.insert(out, it)
		end
	end
	return out
end

local function wrapScreen(children: { any }): any
	return {
		name = "ArchTest",
		skin = "scifi",
		root = {
			type = "panel",
			name = "Root",
			size = { "100%", "100%" },
			children = children,
		},
	}
end

return function()
	test.suite("UI v10 Archetypes: Compiler & Schema", function()
		test.case(
			"radial compiles polar Slice_1..N, Center readout, Kit_RadialSlices JSON, and rejects <2 or >12",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "radial",
						name = "WeaponWheel",
						pos = { "50%", "50%" },
						anchor = "center",
						radius = 120,
						innerRadius = 46,
						active = 2,
						slices = {
							{ name = "sword", label = "Sword", color = "#4fd8ff" },
							{ name = "bow", label = "Bow", color = "#ffb547" },
							{ name = "staff", label = "Staff", color = "#5cf2a0" },
							{ name = "shield", label = "Shield", color = "#ff4d5e" },
						},
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local wheel = findIn(model, "WeaponWheel")
				check.is_true(wheel ~= nil)
				check.equal(wheel.ClassName, "Frame")
				check.equal(attrOf(wheel, "Kit_Archetype"), "radial")
				check.equal(attrOf(wheel, "Kit_RadialActive"), 2)
				local rawJson = attrOf(wheel, "Kit_RadialSlices")
				check.is_true(type(rawJson) == "string")
				local decoded = serde.decode("json" :: any, rawJson)
				check.equal(#decoded, 4)
				check.equal(decoded[2].name, "bow")
				check.is_true(directChild(wheel, "Slice_1") ~= nil)
				check.is_true(directChild(wheel, "Slice_4") ~= nil)
				local s2 = directChild(wheel, "Slice_2")
				check.equal(attrOf(s2, "Kit_SliceActive"), true)
				check.equal(directChild(s2, "Highlight").Properties.Visible, nil)
				local s1 = directChild(wheel, "Slice_1")
				check.equal(directChild(s1, "Highlight").Properties.Visible, false)
				local center = directChild(wheel, "Center")
				check.is_true(center ~= nil)
				check.equal(findIn(center, "Label").Properties.Text, "Bow")

				-- Error cases: < 2 slices and > 12 slices
				local _, tooFew = UI.compile(wrapScreen({
					{ type = "radial", name = "BadFew", slices = { { name = "only" } } },
				}))
				check.is_true(#errorsOf(tooFew) > 0)

				local thirteen = {}
				for i = 1, 13 do
					table.insert(thirteen, { name = `s{i}` })
				end
				local _, tooMany = UI.compile(wrapScreen({
					{ type = "radial", name = "BadMany", slices = thirteen },
				}))
				check.is_true(#errorsOf(tooMany) > 0)
			end
		)

		test.case(
			"skilltree compiles CanvasGroup, UIDragDetector, Edges Folder with Path2D links, Node_<id> states, and rejects unknown edge ids",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "skilltree",
						name = "TalentTree",
						size = { 600, 380 },
						pos = { 40, 80 },
						panZoom = true,
						nodes = {
							{ id = "core", label = "Core", pos = { 120, 190 }, state = "maxed" },
							{ id = "flame", label = "Flame", pos = { 300, 110 }, state = "unlocked" },
							{ id = "frost", label = "Frost", pos = { 300, 270 }, state = "available" },
							{ id = "nova", label = "Nova", pos = { 480, 110 }, state = "locked" },
						},
						edges = {
							{ "core", "flame" },
							{ "core", "frost" },
							{ "flame", "nova" },
						},
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local tree = findIn(model, "TalentTree")
				check.is_true(tree ~= nil)
				check.equal(tree.ClassName, "CanvasGroup")
				check.equal(attrOf(tree, "Kit_Archetype"), "skilltree")
				local pan = directChild(tree, "PanDrag")
				check.is_true(pan ~= nil)
				check.equal(pan.ClassName, "UIDragDetector")
				check.equal(pan.Properties.DragStyle, "TranslatePlane")
				local edges = directChild(tree, "Edges")
				check.is_true(edges ~= nil)
				check.equal(edges.ClassName, "Folder")
				check.equal(#edges.Children, 3)
				local e1 = edges.Children[1]
				check.equal(attrOf(e1, "Kit_From"), "core")
				check.equal(attrOf(e1, "Kit_To"), "flame")
				check.is_true(
					type(attrOf(e1, "Kit_Path")) == "string"
						and string.find(attrOf(e1, "Kit_Path"), ";", 1, true) ~= nil
				)
				local nCore = directChild(tree, "Node_core")
				local nNova = directChild(tree, "Node_nova")
				check.is_true(nCore ~= nil and nCore.ClassName == "TextButton")
				check.equal(attrOf(nCore, "Kit_NodeState"), "maxed")
				check.equal(attrOf(nNova, "Kit_NodeState"), "locked")

				-- Error case: edge referencing unknown node ID
				local _, badEdge = UI.compile(wrapScreen({
					{
						type = "skilltree",
						name = "BadTree",
						nodes = { { id = "a", pos = { 100, 100 } } },
						edges = { { "a", "ghost_node" } },
					},
				}))
				check.is_true(#errorsOf(badEdge) > 0)
			end
		)

		test.case("card compiles clipped container, Kit_CardTilt, 5 depth layers, and Foil UIGradient sheen", function()
			local model, issues = UI.compile(wrapScreen({
				{
					type = "card",
					name = "RelicCard",
					size = { 240, 340 },
					pos = { 40, 80 },
					maxTilt = 14,
					parallax = 12,
					rarity = "legendary",
				},
			}))
			check.equal(#errorsOf(issues), 0)
			local card = findIn(model, "RelicCard")
			check.is_true(card ~= nil)
			check.equal(card.Properties.ClipsDescendants, true)
			check.equal(attrOf(card, "Kit_Archetype"), "card")
			check.equal(attrOf(card, "Kit_CardTilt"), true)
			check.equal(attrOf(card, "Kit_CardMaxTilt"), 14)
			check.equal(attrOf(card, "Kit_CardParallax"), 12)
			check.equal(attrOf(card, "Kit_Rarity"), "legendary")

			local expectedOrder = { "Bg", "Mid", "Fg", "Foil", "Frame" }
			local lastDepth = -math.huge
			for _, lname in expectedOrder do
				local layer = directChild(card, lname)
				check.is_true(layer ~= nil)
				local d = attrOf(layer, "Kit_Depth")
				check.is_true(type(d) == "number" and d > lastDepth)
				lastDepth = d
			end
			local foil = directChild(card, "Foil")
			local sheen = directChild(foil, "FoilSheen")
			check.is_true(sheen ~= nil and sheen.ClassName == "UIGradient")

			-- Error case: invalid maxTilt
			local _, badTilt = UI.compile(wrapScreen({
				{ type = "card", name = "BadCard", maxTilt = 90 },
			}))
			check.is_true(#errorsOf(badTilt) > 0)
		end)

		test.case(
			"drum compiles clipped housing, Col_1..N with vertical 0..9 Strip, suffix, and cylindrical UIGradient shade",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "drum",
						name = "DepthDrum",
						pos = { 40, 80 },
						digits = 4,
						value = 1420,
						suffix = " M",
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local drum = findIn(model, "DepthDrum")
				check.is_true(drum ~= nil)
				check.equal(drum.Properties.ClipsDescendants, true)
				check.equal(attrOf(drum, "Kit_Archetype"), "drum")
				check.equal(attrOf(drum, "Kit_DrumDigits"), 4)
				check.equal(attrOf(drum, "Kit_DrumValue"), 1420)
				for i = 1, 4 do
					local col = directChild(drum, `Col_{i}`)
					check.is_true(col ~= nil and col.Properties.ClipsDescendants == true)
					local strip = directChild(col, "Strip")
					check.is_true(strip ~= nil and #strip.Children == 11)
				end
				check.equal(attrOf(directChild(drum, "Col_1"), "Kit_DrumDigit"), 1)
				check.equal(attrOf(directChild(drum, "Col_2"), "Kit_DrumDigit"), 4)
				check.equal(attrOf(directChild(drum, "Col_3"), "Kit_DrumDigit"), 2)
				check.equal(attrOf(directChild(drum, "Col_4"), "Kit_DrumDigit"), 0)
				local shade = directChild(drum, "Shade")
				check.is_true(shade ~= nil)
				check.equal(directChild(shade, "CylinderShade").ClassName, "UIGradient")
				check.equal(directChild(drum, "Suffix").Properties.Text, " M")

				-- Error case: digits out of bounds
				local _, badDigits = UI.compile(wrapScreen({
					{ type = "drum", name = "BadDrum", digits = 20 },
				}))
				check.is_true(#errorsOf(badDigits) > 0)
			end
		)

		test.case("slider and draggable compile native UIDragDetector with exact DragStyle and attributes", function()
			local model, issues = UI.compile(wrapScreen({
				{
					type = "slider",
					name = "VolumeSlider",
					pos = { 40, 80 },
					min = 0,
					max = 100,
					value = 65,
					step = 5,
				},
				{
					type = "draggable",
					name = "InventoryTile",
					pos = { 340, 80 },
					snapGroup = "hotbar",
				},
			}))
			check.equal(#errorsOf(issues), 0)
			local sl = findIn(model, "VolumeSlider")
			check.is_true(sl ~= nil)
			check.equal(attrOf(sl, "Kit_Archetype"), "slider")
			check.equal(attrOf(sl, "Kit_Min"), 0)
			check.equal(attrOf(sl, "Kit_Max"), 100)
			check.equal(attrOf(sl, "Kit_Value"), 65)
			check.equal(attrOf(sl, "Kit_Step"), 5)
			local thumb = findIn(sl, "Thumb")
			check.is_true(thumb ~= nil)
			local slDrag = directChild(thumb, "Drag")
			check.is_true(slDrag ~= nil and slDrag.ClassName == "UIDragDetector")
			check.equal(slDrag.Properties.DragStyle, "TranslateLine")
			check.equal(slDrag.Properties.DragAxis.Vector2[1], 1)

			local tile = findIn(model, "InventoryTile")
			check.is_true(tile ~= nil)
			check.equal(attrOf(tile, "Kit_Archetype"), "draggable")
			check.equal(attrOf(tile, "Kit_SnapGroup"), "hotbar")
			local tDrag = directChild(tile, "Drag")
			check.is_true(tDrag ~= nil and tDrag.ClassName == "UIDragDetector")
			check.equal(tDrag.Properties.DragStyle, "TranslatePlane")

			-- Error case: slider min >= max
			local _, badSlider = UI.compile(wrapScreen({
				{ type = "slider", name = "BadSlider", min = 50, max = 10 },
			}))
			check.is_true(#errorsOf(badSlider) > 0)
		end)

		test.case(
			"inspect3d compiles ViewportFrame with Kit_Model, Kit_Orbit, Kit_Turntable, scriptable UIDragDetector, and requires model",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "inspect3d",
						name = "SwordPreview",
						pos = { 40, 80 },
						model = "celestial_sword",
						fov = 35,
						orbit = true,
						turntable = 15,
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local vp = findIn(model, "SwordPreview")
				check.is_true(vp ~= nil)
				check.equal(vp.ClassName, "ViewportFrame")
				check.equal(attrOf(vp, "Kit_Archetype"), "inspect3d")
				check.equal(attrOf(vp, "Kit_Model"), "celestial_sword")
				check.equal(attrOf(vp, "Kit_Fov"), 35)
				check.equal(attrOf(vp, "Kit_Orbit"), true)
				check.equal(attrOf(vp, "Kit_Turntable"), 15)
				local orb = directChild(vp, "Orbit")
				check.is_true(orb ~= nil and orb.ClassName == "UIDragDetector")
				check.equal(orb.Properties.DragStyle, "Scriptable")

				-- Error case: missing model
				local _, noModel = UI.compile(wrapScreen({
					{ type = "inspect3d", name = "BadInspect" },
				}))
				check.is_true(#errorsOf(noModel) > 0)
			end
		)
	end)

	test.suite("UI v10 Archetypes: Pure Math (UiArchetypes.luau)", function()
		test.case("radialAngle returns nil in deadzone and exact 1-based slice index clockwise from top", function()
			check.equal(A.radialAngle(0, 0, 4), nil)
			check.equal(A.radialAngle(5, 5, 4, 12), nil)
			check.equal(A.radialAngle(0, -60, 4), 1) -- top (12 o'clock)
			check.equal(A.radialAngle(60, 0, 4), 2) -- right (3 o'clock)
			check.equal(A.radialAngle(0, 60, 4), 3) -- bottom (6 o'clock)
			check.equal(A.radialAngle(-60, 0, 4), 4) -- left (9 o'clock)
			check.equal(A.radialAngle(0, -60, 6), 1)
			check.equal(A.radialAngle(0, 60, 6), 4)
			check.equal(A.radialAngle(60, 0, 0), nil)
		end)

		test.case("radialPositions places N evenly spaced slots on the requested radius", function()
			local pts = A.radialPositions(4, 100)
			check.equal(#pts, 4)
			check.is_true(near(pts[1].x, 0) and near(pts[1].y, -100) and near(pts[1].deg, -90))
			check.is_true(near(pts[2].x, 100) and near(pts[2].y, 0) and near(pts[2].deg, 0))
			check.is_true(near(pts[3].x, 0) and near(pts[3].y, 100) and near(pts[3].deg, 90))
			check.is_true(near(pts[4].x, -100) and near(pts[4].y, 0) and near(pts[4].deg, 180))
			local shifted = A.radialPositions(3, 50, 0)
			check.is_true(near(shifted[1].x, 50) and near(shifted[1].y, 0))
		end)

		test.case(
			"skilltreeBezier produces smooth cubic curve starting at p0, ending at p1, and centered at midpoint",
			function()
				local curve = A.skilltreeBezier({ 0, 0 }, { 200, 100 }, 10)
				check.equal(#curve, 11)
				check.is_true(near(curve[1][1], 0) and near(curve[1][2], 0))
				check.is_true(near(curve[11][1], 200) and near(curve[11][2], 100))
				-- Symmetric S-curve passes through exact midpoint at t = 0.5
				check.is_true(near(curve[6][1], 100) and near(curve[6][2], 50))
				-- Horizontal tangent near start: dy/dx is flatter than diagonal
				check.is_true(curve[2][2] < curve[2][1] * 0.5)
			end
		)

		test.case("cardTiltOffset scales parallax by depth, clamps inputs, and sweeps foil offset", function()
			local center = A.cardTiltOffset(0, 0, 0.5, 10, 12)
			check.is_true(
				near(center.dx, 0) and near(center.dy, 0) and near(center.rot, 0) and near(center.foilOffset, 0)
			)

			local rightFg = A.cardTiltOffset(1, 0, 0.8, 10, 12)
			local rightBg = A.cardTiltOffset(1, 0, -0.5, 10, 12)
			check.is_true(near(rightFg.dx, 8) and near(rightFg.rot, 12))
			check.is_true(near(rightBg.dx, -5)) -- background moves opposite to foreground!
			check.is_true(rightFg.foilOffset > 0.5)

			-- Over-range inputs clamp cleanly to [-1, 1]
			local clamped = A.cardTiltOffset(5, -5, 1, 10, 12)
			check.is_true(near(clamped.dx, 10) and near(clamped.dy, -10) and near(clamped.rot, 12))
		end)

		test.case("drumDigits computes exact per-column digits and mechanical ratchet carry physics", function()
			local exact = A.drumDigits(1420, 4)
			check.equal(#exact, 4)
			check.equal(exact[1].digit, 1)
			check.equal(exact[2].digit, 4)
			check.equal(exact[3].digit, 2)
			check.equal(exact[4].digit, 0)
			check.is_true(near(exact[4].carry, 0))

			-- 19.5 -> ones (9) carries 0.5 AND tens (1) carries 0.5 toward 2, while hundreds (0) stays still!
			local carry19 = A.drumDigits(19.5, 4)
			check.equal(carry19[4].digit, 9)
			check.is_true(near(carry19[4].carry, 0.5))
			check.equal(carry19[3].digit, 1)
			check.is_true(near(carry19[3].carry, 0.5))
			check.equal(carry19[2].digit, 0)
			check.is_true(near(carry19[2].carry, 0))

			-- 999.75 -> all 4 columns carry 0.75 simultaneously (rolling 0999 -> 1000)
			local roll1000 = A.drumDigits(999.75, 4)
			for i = 1, 4 do
				check.is_true(near(roll1000[i].carry, 0.75))
			end
		end)

		test.case("sliderNormalize clamps to track bounds and snaps cleanly to step", function()
			local v0, r0 = A.sliderNormalize(-50, 200, 0, 100)
			check.is_true(near(v0, 0) and near(r0, 0))
			local v1, r1 = A.sliderNormalize(300, 200, 0, 100)
			check.is_true(near(v1, 100) and near(r1, 1))
			local vm, rm = A.sliderNormalize(100, 200, 20, 40)
			check.is_true(near(vm, 30) and near(rm, 0.5))

			-- Stepped snapping: 0..100 step 25; px = 72/200 -> 36 -> snaps to 25 (ratio 0.25)
			local vs, rs = A.sliderNormalize(72, 200, 0, 100, 25)
			check.is_true(near(vs, 25) and near(rs, 0.25))
			-- px = 128/200 -> 64 -> snaps to 75 (ratio 0.75)
			local vs2, rs2 = A.sliderNormalize(128, 200, 0, 100, 25)
			check.is_true(near(vs2, 75) and near(rs2, 0.75))
		end)

		test.case("guarded runtime binders are exported and safe to invoke with nil in headless Lune", function()
			for _, fn in
				{
					A.bindRadial,
					A.bindSkilltree,
					A.bindCardTilt,
					A.bindDrum,
					A.bindDrag,
					A.bindSlider,
					A.bindInspect3d,
				}
			do
				check.equal(type(fn), "function")
				local cleanup = (fn :: any)(nil)
				check.equal(type(cleanup), "function")
				cleanup()
			end
		end)
	end)
end
