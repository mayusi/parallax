--!strict
-- ui_v9_compiler.spec.luau — Pillar 0 compiler, prebuild, and CLI inspection regression tests:
--   1. plate + layout collision isolation (Content wrapper keeps Shadow/Plate out of UIListLayout/UIGridLayout)
--   2. lettered button skips false text-contrast error when runtime Text is ""
--   3. compass cardinal labels size >= 48x24 with AutomaticSize = X so RobotoMono 18px does not 1px overflow
--   4. number node optional "cells" pre-allocates hidden C(k+1)..C(cells) and sets Kit_DigitCells
--   5. Prebuild.heroBudgetWarning warns clearly when hero/aaa spec lacks owner approval
--   6. Content.uiInspect handles empty compiled screen list without aborting
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Content = require("../../cmd/content")
local Prebuild = require("../../lib/prebuild")
local UI = require("../../lib/ui")

local function findIn(inst: any, name: string): any?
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
	for _, c in inst.Children or {} do
		if c.Name == name then
			return c
		end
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

local PAPER_IDENTITY = {
	paper = {
		name = "paper",
		tokens = {
			bg = "#efe4cd",
			panel = "#efe4cd",
			panel2 = "#dfd0b0",
			line = "#191716",
			line2 = "#5a4e40",
			accent = "#c93628",
			accent2 = "#c98c1e",
			text = "#191716",
			muted = "#54473a",
			danger = "#c93628",
			good = "#2a6f44",
			warn = "#9c6b12",
			focus = "#c93628",
			shadow = "#191716",
		},
		fonts = { font = "RobotoCondensed", titleFont = "Bangers", monoFont = "RobotoMono" },
		shape = { line = "#191716", line2 = "#5a4e40", fill = "#efe4cd", glow = "#c93628", shadow = 4 },
	},
}

local ART_META = {
	["paper/frame"] = { size = { 64, 64 }, slice = { 16, 16, 48, 48 } },
	["paper/w_buy_now"] = { size = { 180, 48 } },
	["paper/dg_0"] = { size = { 32, 48 } },
	["paper/dg_1"] = { size = { 32, 48 } },
	["paper/dg_2"] = { size = { 32, 48 } },
	["paper/dg_3"] = { size = { 32, 48 } },
	["paper/dg_4"] = { size = { 32, 48 } },
	["paper/dg_5"] = { size = { 32, 48 } },
	["paper/dg_6"] = { size = { 32, 48 } },
	["paper/dg_7"] = { size = { 32, 48 } },
	["paper/dg_8"] = { size = { 32, 48 } },
	["paper/dg_9"] = { size = { 32, 48 } },
}

return function()
	test.suite("UI v9 Pillar 0 compiler & plumbing fixes", function()
		test.case(
			"plate + list layout isolates Padding/Layout/children in Content so Plate/Shadow are not stacked",
			function()
				local model, issues = UI.compile({
					name = "SlipShop",
					identity = "paper",
					firstFocus = "Root.Slip.Buy",
					focus = "Root.Slip.Buy",
					root = {
						type = "panel",
						name = "Root",
						size = { "100%", "100%" },
						children = {
							{
								type = "panel",
								name = "Slip",
								plate = "frame",
								shadow = true,
								padding = 16,
								size = { 420, 520 },
								pos = { 40, 80 },
								motion = { stagger = 0.06 },
								layout = { dir = "vertical", gap = 10, align = "center" },
								children = {
									{
										type = "button",
										name = "Buy",
										text = "BUY",
										color = "accent",
										textColor = "#ffffff",
										size = { 240, 48 },
										nav = { down = "Root.Slip.Close" },
										motion = { enter = "fade" },
									},
									{
										type = "button",
										name = "Close",
										text = "CLOSE",
										color = "panel2",
										textColor = "text",
										size = { 240, 48 },
										nav = { up = "Root.Slip.Buy" },
										motion = { enter = "fade" },
									},
								},
							},
						},
					},
				}, nil, ART_META, PAPER_IDENTITY)

				check.equal(#errorsOf(issues), 0)
				local slip = findIn(model, "Slip")
				check.is_true(slip ~= nil)
				-- Shadow and Plate stay direct children of Slip; Layout & Padding do NOT live on Slip!
				check.is_true(directChild(slip, "Shadow") ~= nil)
				check.is_true(directChild(slip, "Plate") ~= nil)
				check.equal(directChild(slip, "Layout"), nil)
				check.equal(directChild(slip, "Padding"), nil)
				-- Content wrapper holds Padding, UIListLayout, stagger, and the buttons
				local content = directChild(slip, "Content")
				check.is_true(content ~= nil)
				check.equal(content.ClassName, "Frame")
				check.equal(content.Properties.BackgroundTransparency, 1)
				check.equal(directChild(content, "Layout").ClassName, "UIListLayout")
				check.equal(directChild(content, "Padding").ClassName, "UIPadding")
				check.is_true(directChild(content, "Buy") ~= nil)
				check.is_true(directChild(content, "Close") ~= nil)
				check.equal(content.Properties.Attributes.Attributes.Motion_stagger.Float64, 0.06)
				-- Logical nav / focus / firstFocus paths resolve cleanly to runtime paths through Content
				local rootAttrs = model.Properties.Attributes.Attributes
				check.equal(rootAttrs.Kit_FirstFocus.String, "Root.Slip.Content.Buy")
				check.equal(rootAttrs.Kit_Focus.String, "Root.Slip.Content.Buy")
				local buy = directChild(content, "Buy")
				check.equal(buy.Properties.Attributes.Attributes.Kit_NavDown.String, "Root.Slip.Content.Close")
			end
		)

		test.case("plate + grid layout also isolates UIGridLayout inside Content", function()
			local model, issues = UI.compile({
				name = "GridShop",
				identity = "paper",
				root = {
					type = "panel",
					name = "Root",
					size = { "100%", "100%" },
					children = {
						{
							type = "panel",
							name = "Tray",
							plate = "frame",
							size = { 360, 360 },
							layout = { grid = { 96, 96 }, gap = 8 },
							children = {
								{ type = "panel", name = "Slot1", color = "panel2" },
								{ type = "panel", name = "Slot2", color = "panel2" },
							},
						},
					},
				},
			}, nil, ART_META, PAPER_IDENTITY)

			check.equal(#errorsOf(issues), 0)
			local tray = findIn(model, "Tray")
			check.is_true(directChild(tray, "Plate") ~= nil)
			check.equal(directChild(tray, "Layout"), nil)
			local content = directChild(tray, "Content")
			check.is_true(content ~= nil)
			check.equal(directChild(content, "Layout").ClassName, "UIGridLayout")
			check.is_true(directChild(content, "Slot1") ~= nil)
		end)

		test.case("lettered button skips false text-contrast error when compiled Text is empty", function()
			-- Dark sumi button on light paper identity: theme.text is ALSO #191716 (1:1 against #191716!).
			-- Because lettering replaces runtime Text with "" and renders art:paper/w_buy_now, contrast must NOT fail.
			local model, issues = UI.compile({
				name = "LetterBtn",
				identity = "paper",
				root = {
					type = "panel",
					name = "Root",
					size = { "100%", "100%" },
					children = {
						{
							type = "button",
							name = "BuyBtn",
							text = "BUY NOW",
							lettering = true,
							color = "#191716",
							size = { 200, 56 },
							pos = { 40, 80 },
						},
					},
				},
			}, nil, ART_META, PAPER_IDENTITY)

			check.equal(#errorsOf(issues), 0)
			local btn = findIn(model, "BuyBtn")
			check.equal(btn.Properties.Text, "")
			check.is_true(directChild(btn, "Word") ~= nil)
		end)

		test.case("compass cardinal labels are sized >= 48x24 with AutomaticSize X", function()
			local model, issues = UI.compile({
				name = "NavHud",
				root = {
					type = "panel",
					name = "Root",
					size = { "100%", "100%" },
					children = {
						{ type = "compass", name = "Compass", size = { 600, 44 }, degrees = 180 },
					},
				},
			})

			check.equal(#errorsOf(issues), 0)
			local north = findIn(findIn(model, "Strip"), "L360")
			check.is_true(north ~= nil)
			check.equal(north.Properties.Text, "N")
			check.equal(north.Properties.AutomaticSize, "X")
			check.is_true(north.Properties.Size.UDim2[1][2] >= 48)
			check.is_true(north.Properties.Size.UDim2[2][2] >= 24)
		end)

		test.case("number node supports optional cells capacity with hidden pre-allocated cells", function()
			local model, issues = UI.compile({
				name = "DepthHud",
				identity = "paper",
				root = {
					type = "panel",
					name = "Root",
					size = { "100%", "100%" },
					children = {
						{
							type = "number",
							name = "Depth",
							digits = "paper/dg",
							text = "125",
							cells = 6,
							size = { 220, 48 },
							pos = { 40, 80 },
						},
					},
				},
			}, nil, ART_META, PAPER_IDENTITY)

			check.equal(#errorsOf(issues), 0)
			local depth = findIn(model, "Depth")
			check.equal(depth.Properties.Attributes.Attributes.Kit_DigitCells.Float64, 6)
			check.is_true(directChild(depth, "C1") ~= nil)
			check.is_true(directChild(depth, "C3") ~= nil)
			check.equal(directChild(depth, "C1").Properties.Visible, nil)
			check.is_true(directChild(depth, "C4") ~= nil)
			check.equal(directChild(depth, "C4").Properties.Visible, false)
			check.is_true(directChild(depth, "C6") ~= nil)
			check.equal(directChild(depth, "C6").Properties.Visible, false)

			-- Invalid cells (< #text) is a compile error
			local _, bad = UI.compile({
				name = "BadDepth",
				identity = "paper",
				root = {
					type = "panel",
					name = "Root",
					size = { "100%", "100%" },
					children = {
						{
							type = "number",
							name = "Depth",
							digits = "paper/dg",
							text = "1250",
							cells = 2,
							size = { 220, 48 },
						},
					},
				},
			}, nil, ART_META, PAPER_IDENTITY)
			check.is_true(#errorsOf(bad) > 0)
		end)

		test.case("Prebuild.heroBudgetWarning warns clearly when hero spec lacks owner approval", function()
			local tmp = "build/_test_p0_prebuild"
			fs.writeDir(tmp)
			fs.writeFile(`{tmp}/HeroHud.json`, serde.encode("json", { name = "HeroHud", quality = "hero" }, true))
			fs.writeFile(`{tmp}/SimpleHud.json`, serde.encode("json", { name = "SimpleHud", quality = "simple" }, true))

			local wHero = Prebuild.heroBudgetWarning("ui", tmp, "HeroHud", false)
			check.is_true(type(wHero) == "string" and string.find(wHero, "complex", 1, true) ~= nil)
			check.is_true(type(wHero) == "string" and string.find(wHero, "kit approve", 1, true) ~= nil)
			check.equal(Prebuild.heroBudgetWarning("ui", tmp, "HeroHud", true), nil)
			check.equal(Prebuild.heroBudgetWarning("ui", tmp, "SimpleHud", false), nil)

			pcall(fs.removeDir, tmp)
		end)

		test.case("Content.uiInspect succeeds cleanly when no screens are compiled", function()
			local step = Content.uiInspect({}, "build/nonexistent.rbxlx")
			check.equal(step.ok, true)
		end)
	end)
end
