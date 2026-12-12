--!strict
-- ui_v11_archetype_slots.spec.luau — Parallax UI v11 Pillar 3 (Art-First Archetypes) specs:
--   1. All 6 archetypes (radial, skilltree, card, drum, slider, inspect3d) accept first-class
--      authored art-slot properties and emit Kit_HasAuthoredArt = true + art image children.
--   2. chrome = "minimal" | "none" removes clunky box borders / strokes and propagates Kit_Chrome.
--   3. Bare archetypes without art slots do NOT emit Kit_HasAuthoredArt (so coherence.py distinguishes
--      authored archetypes from bare wireframes) and stay 100% backwards-compatible.
--   4. Invalid chrome values are rejected cleanly by UI.compile.

local frk = require("../frk")
local test, check = frk.test, frk.check

local UI = require("../../lib/ui")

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

local function hasClassChild(inst: any, cls: string): boolean
	for _, c in (inst and inst.Children) or {} do
		if c.ClassName == cls then
			return true
		end
	end
	return false
end

local function attrOf(inst: any, key: string): any
	local attrs = inst and inst.Properties and inst.Properties.Attributes and inst.Properties.Attributes.Attributes
	local entry = attrs and attrs[key]
	if type(entry) == "table" then
		if entry.Bool ~= nil then
			return entry.Bool
		end
		return entry.String or entry.Float64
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
		name = "ArchV11Test",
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
	test.suite("UI v11 Archetype Art Slots & Chrome", function()
		test.case(
			"radial wires ringArt/wedgeArt/activeWedgeArt/hubArt, drops slice box borders, and sets Kit_HasAuthoredArt",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "radial",
						name = "ForgeWheel",
						pos = { "50%", "50%" },
						anchor = "center",
						radius = 120,
						innerRadius = 46,
						active = 2,
						ringArt = "art:forge/radial_ring",
						wedgeArt = "art:forge/radial_wedge",
						activeWedgeArt = "art:forge/radial_wedge",
						hubArt = "art:forge/radial_hub",
						slices = {
							{ name = "temper", label = "Temper", color = "#ff9e3d" },
							{ name = "quench", label = "Quench", color = "#4fd8ff" },
							{ name = "engrave", label = "Engrave", color = "#ffd97d" },
							{ name = "hone", label = "Hone", color = "#ff4d5e" },
						},
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local wheel = findIn(model, "ForgeWheel")
				check.is_true(wheel ~= nil)
				check.equal(attrOf(wheel, "Kit_HasAuthoredArt"), true)
				check.equal(attrOf(wheel, "Kit_Chrome"), "minimal")
				check.equal(attrOf(wheel, "Kit_RingArt"), "art:forge/radial_ring")
				check.equal(attrOf(wheel, "Kit_HubArt"), "art:forge/radial_hub")

				local ringImg = directChild(wheel, "RingArt")
				check.is_true(ringImg ~= nil and ringImg.ClassName == "ImageLabel")
				check.equal(attrOf(ringImg, "KitArt"), "forge/radial_ring")

				local wedgeImg = directChild(wheel, "WedgeArt")
				check.is_true(wedgeImg ~= nil and wedgeImg.ClassName == "ImageLabel")
				check.equal(attrOf(wedgeImg, "KitArt"), "forge/radial_wedge")

				-- Clunky dark rectangular button borders must be omitted on slices
				local s1 = directChild(wheel, "Slice_1")
				check.is_true(s1 ~= nil)
				check.equal(s1.Properties.BackgroundTransparency, 1)
				check.is_false(hasClassChild(s1, "UIStroke"))
				check.is_true(directChild(s1, "SliceLabel") ~= nil)

				local center = directChild(wheel, "Center")
				check.is_true(center ~= nil)
				check.equal(center.Properties.BackgroundTransparency, 1)
				local hubImg = directChild(center, "HubArt")
				check.is_true(hubImg ~= nil and hubImg.ClassName == "ImageLabel")
				check.equal(attrOf(hubImg, "KitArt"), "forge/radial_hub")
			end
		)

		test.case(
			"skilltree supports per-state nodeArt table, string nodeArt, edgeGlow, chrome=none, and Kit_HasAuthoredArt",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "skilltree",
						name = "ForgeTree",
						size = { 600, 380 },
						pos = { 40, 80 },
						chrome = "none",
						edgeGlow = "#ff9e3d",
						nodeArt = {
							locked = "art:forge/node_locked",
							available = "art:forge/node_available",
							unlocked = "art:forge/node_unlocked",
							maxed = "art:forge/node_maxed",
						},
						nodes = {
							{ id = "core", label = "Core", pos = { 120, 190 }, state = "maxed" },
							{ id = "ember", label = "Ember", pos = { 300, 110 }, state = "unlocked" },
							{ id = "spark", label = "Spark", pos = { 300, 270 }, state = "available" },
							{ id = "abyss", label = "Abyss", pos = { 480, 110 }, state = "locked" },
						},
						edges = {
							{ "core", "ember" },
							{ "core", "spark" },
							{ "ember", "abyss" },
						},
					},
					{
						type = "skilltree",
						name = "SingleArtTree",
						size = { 320, 220 },
						pos = { 680, 80 },
						nodeArt = "art:forge/node_unlocked",
						nodes = {
							{ id = "root", label = "Root", pos = { 160, 110 }, state = "unlocked" },
						},
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local tree = findIn(model, "ForgeTree")
				check.is_true(tree ~= nil)
				check.equal(attrOf(tree, "Kit_HasAuthoredArt"), true)
				check.equal(attrOf(tree, "Kit_Chrome"), "none")
				check.equal(attrOf(tree, "Kit_EdgeGlow"), "#ff9e3d")
				check.equal(tree.Properties.BackgroundTransparency, 1)
				check.is_false(hasClassChild(tree, "UIStroke"))

				local nCore = directChild(tree, "Node_core")
				local nAbyss = directChild(tree, "Node_abyss")
				check.is_true(nCore ~= nil and nAbyss ~= nil)
				check.equal(nCore.Properties.BackgroundTransparency, 1)
				check.is_false(hasClassChild(nCore, "UIStroke"))
				check.equal(attrOf(directChild(nCore, "NodeArt"), "KitArt"), "forge/node_maxed")
				check.equal(attrOf(directChild(nAbyss, "NodeArt"), "KitArt"), "forge/node_locked")
				check.equal(directChild(nCore, "NodeLabel").Properties.Text, "Core")

				local edges = directChild(tree, "Edges")
				check.is_true(edges ~= nil)
				check.equal(attrOf(edges.Children[1], "Kit_PathGlow"), "#ff9e3d")

				local singleTree = findIn(model, "SingleArtTree")
				check.equal(attrOf(singleTree, "Kit_HasAuthoredArt"), true)
				local nRoot = directChild(singleTree, "Node_root")
				check.equal(attrOf(directChild(nRoot, "NodeArt"), "KitArt"), "forge/node_unlocked")
			end
		)

		test.case(
			"card wires frameArt, vignetteArt, foilArt in ascending depth order and sets Kit_HasAuthoredArt",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "card",
						name = "GreatswordCard",
						size = { 260, 360 },
						pos = { 40, 80 },
						rarity = "legendary",
						frameArt = "art:forge/card_frame",
						vignetteArt = "art:forge/card_vignette",
						foilArt = "art:forge/card_foil",
						chrome = "minimal",
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local card = findIn(model, "GreatswordCard")
				check.is_true(card ~= nil)
				check.equal(attrOf(card, "Kit_HasAuthoredArt"), true)
				check.equal(attrOf(card, "Kit_Chrome"), "minimal")
				check.equal(attrOf(card, "Kit_FrameArt"), "art:forge/card_frame")
				check.equal(attrOf(card, "Kit_VignetteArt"), "art:forge/card_vignette")
				check.equal(attrOf(card, "Kit_FoilArt"), "art:forge/card_foil")

				local expectedOrder = { "Bg", "Vignette", "Mid", "Fg", "Foil", "Frame" }
				local lastDepth = -math.huge
				for _, lname in expectedOrder do
					local layer = directChild(card, lname)
					check.is_true(layer ~= nil)
					local d = attrOf(layer, "Kit_Depth")
					check.is_true(type(d) == "number" and d > lastDepth)
					lastDepth = d
				end
				check.equal(directChild(card, "Vignette").ClassName, "ImageLabel")
				check.equal(attrOf(directChild(card, "Vignette"), "KitArt"), "forge/card_vignette")
				check.equal(directChild(card, "Frame").ClassName, "ImageLabel")
				check.equal(attrOf(directChild(card, "Frame"), "KitArt"), "forge/card_frame")
				check.equal(directChild(card, "Foil").ClassName, "ImageLabel")
				check.equal(attrOf(directChild(card, "Foil"), "KitArt"), "forge/card_foil")
				check.equal(directChild(card, "Mid").Properties.BackgroundTransparency, 1)
			end
		)

		test.case(
			"drum wires housingArt and glassArt, omits boxy column strokes, and sets Kit_HasAuthoredArt",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "drum",
						name = "ForgeTempDrum",
						pos = { 40, 80 },
						digits = 4,
						value = 1480,
						suffix = " K",
						housingArt = "art:forge/drum_housing",
						glassArt = "art:forge/drum_glass",
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local drum = findIn(model, "ForgeTempDrum")
				check.is_true(drum ~= nil)
				check.equal(attrOf(drum, "Kit_HasAuthoredArt"), true)
				check.equal(attrOf(drum, "Kit_Chrome"), "minimal")
				check.is_false(hasClassChild(drum, "UIStroke"))

				local housing = directChild(drum, "HousingArt")
				local glass = directChild(drum, "GlassArt")
				check.is_true(housing ~= nil and housing.ClassName == "ImageLabel")
				check.equal(attrOf(housing, "KitArt"), "forge/drum_housing")
				check.is_true(glass ~= nil and glass.ClassName == "ImageLabel")
				check.equal(attrOf(glass, "KitArt"), "forge/drum_glass")
				check.is_false(hasClassChild(directChild(drum, "Col_1"), "UIStroke"))
			end
		)

		test.case(
			"slider wires trackArt and knobArt while preserving UIDragDetector and setting Kit_HasAuthoredArt",
			function()
				local model, issues = UI.compile(wrapScreen({
					{
						type = "slider",
						name = "HeatSlider",
						pos = { 40, 80 },
						min = 0,
						max = 100,
						value = 72,
						trackArt = "art:forge/slider_track",
						knobArt = "art:forge/slider_knob",
					},
				}))
				check.equal(#errorsOf(issues), 0)
				local sl = findIn(model, "HeatSlider")
				check.is_true(sl ~= nil)
				check.equal(attrOf(sl, "Kit_HasAuthoredArt"), true)
				check.equal(attrOf(sl, "Kit_Chrome"), "minimal")

				local track = directChild(sl, "Track")
				check.is_true(track ~= nil)
				check.equal(track.Properties.BackgroundTransparency, 1)
				check.equal(attrOf(directChild(track, "TrackArt"), "KitArt"), "forge/slider_track")

				local thumb = directChild(track, "Thumb")
				check.is_true(thumb ~= nil)
				check.equal(thumb.Properties.BackgroundTransparency, 1)
				check.equal(attrOf(directChild(thumb, "KnobArt"), "KitArt"), "forge/slider_knob")
				local drag = directChild(thumb, "Drag")
				check.is_true(drag ~= nil and drag.ClassName == "UIDragDetector")
				check.equal(drag.Properties.DragStyle, "TranslateLine")
			end
		)

		test.case("inspect3d wires pedestalArt, drops default box stroke, and respects chrome=minimal/none", function()
			local model, issues = UI.compile(wrapScreen({
				{
					type = "inspect3d",
					name = "SanctumBlade",
					pos = { 40, 80 },
					size = { 420, 480 },
					model = "IronOrderGreatsword",
					pedestalArt = "art:forge/stage_pedestal",
				},
				{
					type = "inspect3d",
					name = "MinimalStage",
					pos = { 500, 80 },
					size = { 320, 380 },
					model = "IronOrderGreatsword",
					chrome = "none",
				},
			}))
			check.equal(#errorsOf(issues), 0)
			local blade = findIn(model, "SanctumBlade")
			check.is_true(blade ~= nil and blade.ClassName == "ViewportFrame")
			check.equal(attrOf(blade, "Kit_HasAuthoredArt"), true)
			check.equal(attrOf(blade, "Kit_Chrome"), "minimal")
			check.equal(attrOf(blade, "Kit_PedestalArt"), "art:forge/stage_pedestal")
			check.is_false(hasClassChild(blade, "UIStroke"))
			local ped = directChild(blade, "PedestalArt")
			check.is_true(ped ~= nil and ped.ClassName == "ImageLabel")
			check.equal(attrOf(ped, "KitArt"), "forge/stage_pedestal")

			local minimal = findIn(model, "MinimalStage")
			check.is_true(minimal ~= nil)
			check.equal(attrOf(minimal, "Kit_HasAuthoredArt"), nil)
			check.equal(attrOf(minimal, "Kit_Chrome"), "none")
			check.is_false(hasClassChild(minimal, "UIStroke"))
		end)

		test.case("bare archetypes omit Kit_HasAuthoredArt and invalid chrome fails compilation", function()
			local bareModel, bareIssues = UI.compile(wrapScreen({
				{
					type = "radial",
					name = "BareWheel",
					slices = { { name = "a" }, { name = "b" } },
				},
				{
					type = "card",
					name = "BareCard",
				},
				{
					type = "drum",
					name = "BareDrum",
				},
				{
					type = "slider",
					name = "BareSlider",
				},
				{
					type = "inspect3d",
					name = "BareInspect",
					model = "sword",
				},
			}))
			check.equal(#errorsOf(bareIssues), 0)
			for _, nm in { "BareWheel", "BareCard", "BareDrum", "BareSlider", "BareInspect" } do
				local node = findIn(bareModel, nm)
				check.is_true(node ~= nil)
				check.equal(attrOf(node, "Kit_HasAuthoredArt"), nil)
			end

			local _, badChrome = UI.compile(wrapScreen({
				{
					type = "inspect3d",
					name = "BadChromeInspect",
					model = "sword",
					chrome = "wireframe",
				},
			}))
			check.is_true(#errorsOf(badChrome) > 0)
		end)
	end)
end
