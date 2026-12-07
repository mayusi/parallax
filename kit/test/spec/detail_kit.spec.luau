-- detail_kit.spec.luau — verifies truss_bridge, console_bank, and vitrine architectural micro-detail generators.
local frk = require("../frk")
local test, check = frk.test, frk.check

local World = require("../../lib/world")

local PALETTE = {
	steel = { material = "Metal", color = { 42, 46, 54 } },
	deck = { material = "DiamondPlate", color = { 54, 58, 64 } },
	accent = { material = "Metal", color = { 76, 86, 98 } },
	screen = { material = "Neon", color = { 80, 190, 255 } },
	glass = { material = "Glass", color = { 165, 210, 240 }, transparency = 0.72 },
	halo = { material = "Neon", color = { 210, 235, 255 } },
}

local MOCK_MESHES = {
	hud_1 = { size = { 3.6, 3.0, 0.2 }, min = { -1.8, 0, -0.1 }, tris = 12 },
	hud_2 = { size = { 3.6, 3.0, 0.2 }, min = { -1.8, 0, -0.1 }, tris = 12 },
	hud_3 = { size = { 3.6, 3.0, 0.2 }, min = { -1.8, 0, -0.1 }, tris = 12 },
	armor_statue = { size = { 3.2, 8.0, 2.2 }, min = { -1.6, 0, -1.1 }, tris = 600 },
}

local function hasIssue(issues: { World.Issue }, severity: string?, pattern: string?): boolean
	for _, iss in issues do
		if (not severity or iss.severity == severity) and (not pattern or string.find(iss.message, pattern)) then
			return true
		end
	end
	return false
end

local function countByName(parts: { World.Part }, name: string): number
	local n = 0
	for _, p in parts do
		if p.name == name then
			n += 1
		end
	end
	return n
end

return function()
	test.suite("detail_kit: architectural micro-detail generators", function()
		test.case("truss_bridge builds girders, Warren diagonals, rails, conduits with zero z-fighting", function()
			local bp = {
				name = "DetailBridgeTest",
				palette = PALETTE,
				build = {
					{
						truss_bridge = {
							name = "MainCatwalk",
							from = { -20, 0 },
							to = { 20, 0 },
							y = 12,
							width = 8,
							trussDepth = 3.2,
							bayLength = 8,
							mat = "steel",
							deckMat = "deck",
							accentMat = "accent",
							underLights = { color = { 140, 200, 255 }, range = 20, brightness = 1.5 },
						},
					},
				},
			}
			local model, parts, issues = World.compile(bp, { meshes = MOCK_MESHES, ids = {} })
			check.truthy(model ~= nil, "bridge compiled into Rojo model")
			check.truthy(not hasIssue(issues, "error"), "zero compiler errors")
			check.truthy(not hasIssue(issues, "warn", "z%-fighting"), "zero z-fighting warnings on truss_bridge")
			check.equal(countByName(parts, "TrussDeck"), 1)
			check.truthy(countByName(parts, "TrussDiag") >= 8, "Warren diagonal struts built on both sides")
			check.equal(countByName(parts, "ConduitPipe"), 2)
			check.equal(countByName(parts, "HandrailTop"), 2)
			check.truthy(countByName(parts, "BridgeLight") >= 1, "under-deck architectural lights built")
		end)

		test.case("console_bank builds curved monitors, unique screenMeshes, and SurfaceLight", function()
			local bp = {
				name = "DetailConsoleTest",
				palette = PALETTE,
				build = {
					{
						console_bank = {
							name = "OpsConsole",
							center = { 0, 0, 0 },
							yaw = 15,
							panels = 3,
							panelWidth = 4.2,
							panelHeight = 3.2,
							arcDeg = 36,
							mat = "steel",
							deskMat = "deck",
							accentMat = "accent",
							screenMat = "screen",
							screenMeshes = { "hud_1", "hud_2", "hud_3" },
							light = { color = { 90, 200, 255 }, range = 28, brightness = 2.4 },
						},
					},
				},
			}
			local model, parts, issues = World.compile(bp, { meshes = MOCK_MESHES, ids = {} })
			check.truthy(model ~= nil, "console_bank compiled")
			check.truthy(not hasIssue(issues, "error"), "zero compiler errors")
			check.truthy(not hasIssue(issues, "warn", "z%-fighting"), "zero z-fighting warnings on console_bank")
			check.equal(countByName(parts, "ConsoleDesk"), 3)
			check.equal(countByName(parts, "MonitorBezel"), 3)

			local placedMeshes = {}
			local hasSurfaceLight = false
			for _, p in parts do
				if p.mesh then
					placedMeshes[p.mesh] = true
				end
				for _, ch in p.children or {} do
					if ch.kind == "light" and ch.spec and ch.spec.type == "surface" then
						hasSurfaceLight = true
					end
				end
			end
			check.truthy(
				placedMeshes.hud_1 and placedMeshes.hud_2 and placedMeshes.hud_3,
				"all 3 unique screenMeshes placed"
			)
			check.truthy(hasSurfaceLight, "console_bank emits SurfaceLight")
		end)

		test.case("vitrine builds stepped plinth, mullions, thin glass, SpotLight, and interior displayMesh", function()
			local bp = {
				name = "DetailVitrineTest",
				palette = PALETTE,
				build = {
					{
						vitrine = {
							name = "ArmorCase",
							center = { 0, 0, 0 },
							radius = 3.8,
							height = 12,
							sides = 8,
							mat = "steel",
							glassMat = "glass",
							accentMat = "accent",
							haloMat = "halo",
							displayMesh = "armor_statue",
							displayHeight = 8.4,
							turn = 45,
						},
					},
				},
			}
			local model, parts, issues = World.compile(bp, { meshes = MOCK_MESHES, ids = {} })
			check.truthy(model ~= nil, "vitrine compiled")
			check.truthy(not hasIssue(issues, "error"), "zero compiler errors")
			check.truthy(not hasIssue(issues, "warn", "z%-fighting"), "zero z-fighting warnings on vitrine")
			check.equal(countByName(parts, "VitrineMullion"), 8)
			check.equal(countByName(parts, "VitrineGlass"), 8)

			local hasSpot = false
			local hasDisplay = false
			for _, p in parts do
				if p.mesh == "armor_statue" then
					hasDisplay = true
				end
				for _, ch in p.children or {} do
					if ch.kind == "light" and ch.spec and ch.spec.type == "spot" then
						hasSpot = true
					end
				end
			end
			check.truthy(hasSpot, "vitrine canopy emits downward SpotLight")
			check.truthy(hasDisplay, "vitrine placed interior displayMesh on pedestal")
		end)
	end)
end
