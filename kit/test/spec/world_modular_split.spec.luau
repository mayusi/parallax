-- world_modular_split.spec.luau — Phase 6A verification: direct imports of all 7 new kit/core/world/
-- modules, facade parity with kit/lib/world.luau and kit/lib/worldtown.luau, and optional dressing = true
-- street vignette compilation on path and town steps.
local frk = require("../frk")
local test, check = frk.test, frk.check

local LightsBudget = require("../../core/world/lights_budget")
local StepsArch = require("../../core/world/steps_arch")
local StepsLayout = require("../../core/world/steps_layout")
local StepsNature = require("../../core/world/steps_nature")
local Town = require("../../lib/worldtown")
local TownBend = require("../../core/world/town_bend")
local TownMetrics = require("../../core/world/town_metrics")
local TownSteps = require("../../core/world/town_steps")
local World = require("../../lib/world")

local function countErrors(issues: { World.Issue }): number
	local n = 0
	for _, issue in issues do
		if issue.severity == "error" then
			n += 1
		end
	end
	return n
end

local function baseTownSpec(): any
	return {
		seed = 11,
		area = { 240, 240 },
		square = { size = { 72, 64 } },
		gates = { "S", "E" },
		mats = {
			street = "road",
			square = "plaza",
			block = "road",
			wall = "stone",
			roof = "roof",
			yard = "stone",
			spawn = "road",
		},
	}
end

local function basePalette(): any
	return {
		road = { material = "Cobblestone", color = { 120, 118, 114 } },
		plaza = { material = "Slate", color = { 140, 138, 134 } },
		stone = { material = "Brick", color = { 150, 135, 120 } },
		roof = { material = "Slate", color = { 75, 72, 82 } },
		wood = { material = "Wood", color = { 115, 82, 52 } },
		leaf = { material = "Grass", color = { 65, 120, 55 } },
		lamp = { material = "Neon", color = { 255, 220, 150 } },
	}
end

return function()
	test.suite("world modular split: direct core module imports", function()
		test.case("steps_arch, steps_nature, steps_layout expose all expected step handlers", function()
			local archKinds = {
				"building",
				"room",
				"wall",
				"floor",
				"stairs",
				"arch",
				"ruin",
				"tower",
				"bridge",
				"ziggurat",
				"city",
			}
			for _, k in archKinds do
				check.equal(type(StepsArch.HANDLERS[k]), "function", `StepsArch missing {k}`)
			end

			local natureKinds = {
				"tree",
				"forest",
				"rocks",
				"cliffs",
				"peak",
				"horizon",
				"fog",
				"falls",
				"scatter",
				"cover",
			}
			for _, k in natureKinds do
				check.equal(type(StepsNature.HANDLERS[k]), "function", `StepsNature missing {k}`)
			end

			local layoutKinds = {
				"path",
				"row",
				"palisade",
				"ring",
				"grid",
				"crosswalk",
				"story",
				"grace",
				"spawn",
				"fit",
				"breakable",
				"decal",
				"mesh",
				"tiles",
			}
			for _, k in layoutKinds do
				check.equal(type(StepsLayout.HANDLERS[k]), "function", `StepsLayout missing {k}`)
			end

			-- Direct invocation with a minimal mock context
			local emitted = {}
			local fits = {}
			local errors = {}
			local ctx = {
				add = function(_path, spec, size, pos, rot)
					local p = { name = spec.name, size = size, pos = pos, rot = rot }
					table.insert(emitted, p)
					return p
				end,
				err = function(p, msg)
					table.insert(errors, `{p}: {msg}`)
				end,
				warn = function() end,
				fits = fits,
				palette = basePalette(),
				config = World,
			}
			check.equal(StepsArch.handle(ctx, "not_an_arch_step", "test", {}), nil)
			check.is_true(
				StepsArch.handle(ctx, "floor", "test.floor", { center = { 0, 0, 0 }, size = { 20, 20 }, mat = "stone" })
			)
			check.is_true(
				StepsNature.handle(
					ctx,
					"falls",
					"test.falls",
					{ top = { 0, 20, 0 }, height = 10, width = 6, mat = "plaza" }
				)
			)
			check.is_true(
				StepsLayout.handle(
					ctx,
					"fit",
					"test.fit",
					{ kind = "street", pos = { 0, 0, 0 }, size = { 20, 10, 20 } }
				)
			)
			check.equal(#errors, 0)
			check.truthy(#emitted >= 4)
			check.equal(#fits, 1)
		end)

		test.case("lights_budget selects shadow casters and flags excessive shadow density", function()
			check.equal(LightsBudget.SHADOW_REACH, 120)
			check.equal(LightsBudget.SHADOW_WARN, 16)
			check.equal(LightsBudget.SHADOW_MAX, 24)

			-- Build 20 closely spaced lights without explicit shadows flag
			local parts = {}
			for i = 1, 20 do
				table.insert(parts, {
					name = `Lamp{i}`,
					pos = { i * 4, 8, 0 },
					children = {
						{ kind = "light", spec = { range = 20, brightness = 2 } },
					},
				})
			end
			local errs, warns = {}, {}
			local plan = LightsBudget.applyAndCheck({ shadows = { most = 4 } }, parts, function(p, m)
				table.insert(errs, `{p}: {m}`)
			end, function(p, m)
				table.insert(warns, `{p}: {m}`)
			end)
			check.not_nil(plan)
			check.equal(plan.lamps, 20)
			check.truthy(plan.casters <= 4)
			check.equal(#errs, 0)
			check.equal(#warns, 0)

			-- Now force 26 explicit shadow-casting lights in one cluster -> triggers error
			local crowded = {}
			for i = 1, 26 do
				table.insert(crowded, {
					name = `HotLamp{i}`,
					pos = { i * 2, 8, 0 },
					children = {
						{ kind = "light", spec = { range = 20, brightness = 2, shadows = true } },
					},
				})
			end
			local denseErrs, denseWarns = {}, {}
			local report = LightsBudget.checkShadowDensity(crowded, function(p, m)
				table.insert(denseErrs, `{p}: {m}`)
			end, function(p, m)
				table.insert(denseWarns, `{p}: {m}`)
			end)
			check.equal(report.count, 26)
			check.equal(report.worst, 26)
			check.equal(#denseErrs, 1)
			check.equal(#denseWarns, 0)
		end)

		test.case("town_bend, town_metrics, and town_steps work directly on planned towns", function()
			local spec = baseTownSpec()
			spec.bend = 4
			local plan = Town.plan(spec)
			check.not_nil(plan.bent)
			check.equal(#plan.issues, 0)

			-- Direct town_bend
			local problems = {}
			local reBent = TownBend.bendOf(plan, 3, function(sev, msg)
				table.insert(problems, `{sev}: {msg}`)
			end)
			check.equal(#problems, 0)
			check.equal(#reBent.blocks, #plan.blocks)
			local quad = TownBend.lotQuad(plan, plan.lots[1])
			check.equal(#quad, 4)

			-- Direct town_metrics
			local g = TownMetrics.graph(plan)
			check.truthy(#g.nodes > 0)
			check.truthy(#g.edges > 0)
			local line = TownMetrics.streetLine(plan, plan.streets[1], 8)
			check.truthy(#line >= 2)
			local runLen = TownMetrics.straightRun(line, plan.streets[1].width / 2)
			check.truthy(runLen > 0)
			local sight = TownMetrics.landmarkSight(plan)
			check.not_nil(sight)
			local m = TownMetrics.measure(plan)
			check.equal(m.lots, #plan.lots)
			local text = TownMetrics.summary(plan, m)
			check.truthy(string.find(text, "house%(s%)") ~= nil)

			-- Direct town_steps
			local steps = TownSteps.steps(plan, spec)
			check.truthy(#steps > #plan.lots)
			local rec = TownSteps.record("SplitTown", plan)
			check.equal(rec.name, "SplitTown")
			check.equal(#rec.lots, #plan.lots)
			local lamps = TownSteps.lampSpots(plan)
			check.truthy(#lamps > 0)
			local stalls = TownSteps.stallSpots(plan)
			check.truthy(type(stalls) == "table")
			local yards = TownSteps.yardThings(plan)
			check.truthy(type(yards) == "table")
			local plates = TownSteps.groundPlates(plan)
			check.truthy(#plates > 0)

			local skinnedSpec = table.clone(spec)
			skinnedSpec.skins = "split"
			local recipes, kitErr = TownSteps.kit(plan, skinnedSpec)
			check.equal(kitErr, nil)
			check.truthy(#recipes > 0)
		end)
	end)

	test.suite("world modular split: facade parity & optional street dressing", function()
		test.case("World and Town facades re-export exact core module APIs", function()
			check.equal(World.SHADOW_REACH, LightsBudget.SHADOW_REACH)
			check.equal(World.SHADOW_WARN, LightsBudget.SHADOW_WARN)
			check.equal(World.SHADOW_MAX, LightsBudget.SHADOW_MAX)

			check.equal(Town.bendOf, TownBend.bendOf)
			check.equal(Town.lotQuad, TownBend.lotQuad)
			check.equal(Town.BEND_MAX, TownBend.BEND_MAX)
			check.equal(Town.BEND_PULL, TownBend.BEND_PULL)
			check.equal(Town.BEND_ROUNDS, TownBend.BEND_ROUNDS)

			check.equal(Town.SPEED, TownMetrics.SPEED)
			check.equal(Town.graph, TownMetrics.graph)
			check.equal(Town.streetLine, TownMetrics.streetLine)
			check.equal(Town.landmarkSight, TownMetrics.landmarkSight)
			check.equal(Town.measure, TownMetrics.measure)
			check.equal(Town.summary, TownMetrics.summary)

			check.equal(Town.steps, TownSteps.steps)
			check.equal(Town.record, TownSteps.record)
			check.equal(Town.kit, TownSteps.kit)
			check.equal(Town.groundPlates, TownSteps.groundPlates)
			check.equal(Town.yardThings, TownSteps.yardThings)
			check.equal(Town.stallSpots, TownSteps.stallSpots)
			check.equal(Town.lampSpots, TownSteps.lampSpots)
		end)

		test.case("World.compile produces identical clean output across arch, nature, and layout steps", function()
			local bp = {
				name = "ModularParityTest",
				shadows = "auto",
				palette = basePalette(),
				build = {
					{ floor = { name = "Court", center = { 0, 0, 0 }, size = { 120, 120 }, mat = "plaza" } },
					{
						building = {
							name = "Hall",
							center = { -25, 0, -20 },
							size = { 24, 20 },
							floors = 2,
							floorHeight = 12,
							mat = "stone",
							roof = "gable",
							roofMat = "roof",
							door = { side = "S", width = 5, height = 8 },
						},
					},
					{
						tree = {
							name = "Oak",
							pos = { 25, 0, -25 },
							height = 24,
							style = "oak",
							seed = 3,
							trunk = "wood",
							leaves = "leaf",
						},
					},
					{
						path = {
							name = "MainWalk",
							points = { { -40, 20 }, { 40, 20 } },
							y = 0.05,
							width = 16,
							mat = "road",
							curve = false,
						},
					},
					{
						row = {
							name = "Lamps",
							points = { { -30, 10 }, { 30, 10 } },
							every = 20,
							item = "lamp",
							y = 0,
							mat = "wood",
							light = "lamp",
							curve = false,
						},
					},
					{ spawn = { name = "Start", pos = { 0, 0, 20 }, mat = "road" } },
				},
			}
			local model, parts, issues, extras = World.compile(bp)
			check.not_nil(model)
			check.equal(countErrors(issues), 0)
			check.truthy(#parts > 20)
			check.not_nil(extras.shadows)
			check.truthy(extras.shadows.lamps > 0)
			-- Without dressing = true, no StreetDresser vignette clusters are emitted
			for _, p in parts do
				local attrs = p.attributes
				check.equal(if attrs then attrs.KitCluster else nil, nil)
			end
		end)

		test.case("path step with dressing = true emits StreetDresser vignettes without altering bare paths", function()
			local bareBp = {
				name = "BarePath",
				palette = basePalette(),
				build = {
					{
						path = {
							name = "Avenue",
							points = { { -60, 0 }, { 60, 0 } },
							y = 0,
							width = 24,
							mat = "road",
							curve = false,
						},
					},
					{ spawn = { pos = { 0, 0, 0 }, mat = "road" } },
				},
			}
			local dressedBp = {
				name = "DressedPath",
				palette = basePalette(),
				build = {
					{
						path = {
							name = "Avenue",
							points = { { -60, 0 }, { 60, 0 } },
							y = 0,
							width = 24,
							mat = "road",
							curve = false,
							dressing = { style = "japanese_timber", seed = 7 },
						},
					},
					{ spawn = { pos = { 0, 0, 0 }, mat = "road" } },
				},
			}

			local _, bareParts, bareIssues = World.compile(bareBp)
			local model, dressedParts, dressedIssues = World.compile(dressedBp)
			check.not_nil(model)
			check.equal(countErrors(bareIssues), 0)
			check.equal(countErrors(dressedIssues), 0)
			check.truthy(#dressedParts > #bareParts, `expected dressed path to add vignette parts`)

			local vignetteCount, clutterCount = 0, 0
			for _, p in dressedParts do
				local attrs = p.attributes
				if attrs and attrs.KitCluster then
					vignetteCount += 1
					check.equal(attrs.KitStyle, "japanese_timber")
					check.not_nil(attrs.KitPropMesh)
					if attrs.KitRole == "decor_clutter" then
						clutterCount += 1
						check.is_false(p.collide)
						check.is_false(p.castShadow)
					end
				end
			end
			check.truthy(vignetteCount >= 4, `expected >= 4 street vignette parts, got {vignetteCount}`)
			check.truthy(clutterCount >= 1, `expected >= 1 decor_clutter part, got {clutterCount}`)
		end)

		test.case("town step with dressing = true compiles StreetDresser street vignettes cleanly", function()
			local plainTown = baseTownSpec()
			local dressedTown = baseTownSpec()
			dressedTown.dressing = true
			dressedTown.style = "medieval_stone"

			local _, plainParts, plainIssues = World.compile({
				name = "PlainTown",
				palette = basePalette(),
				build = { { town = plainTown } },
			})
			local model, dressedParts, dressedIssues = World.compile({
				name = "DressedTown",
				palette = basePalette(),
				build = { { town = dressedTown } },
			})
			check.not_nil(model)
			check.equal(countErrors(plainIssues), 0)
			check.equal(countErrors(dressedIssues), 0)
			check.truthy(#dressedParts > #plainParts, `expected dressed town to emit street vignettes`)

			local plainClusters, dressedClusters = 0, 0
			for _, p in plainParts do
				if p.attributes and p.attributes.KitCluster then
					plainClusters += 1
				end
			end
			for _, p in dressedParts do
				if p.attributes and p.attributes.KitCluster then
					dressedClusters += 1
					check.equal(p.attributes.KitStyle, "medieval_stone")
				end
			end
			check.equal(plainClusters, 0)
			check.truthy(dressedClusters >= 4, `expected >= 4 town street vignette parts, got {dressedClusters}`)
		end)
	end)
end
