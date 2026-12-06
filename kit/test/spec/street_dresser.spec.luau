-- street_dresser.spec.luau — Phase 5 verification: shared furnish_catalog.json, pure Luau 2-pass junction-safe
-- Z-fight-free StreetDresser across all 6 styles, and Interior expanded roles/styles/propMesh metadata.
local frk = require("../frk")
local test, check = frk.test, frk.check

local Interior = require("../../lib/interior")
local StreetDresser = require("../../core/world/street_dresser")

local ALL_STYLES = {
	"medieval_stone",
	"japanese_timber",
	"cyberpunk_concrete",
	"modern_urban",
	"desert_sandstone",
	"scifi_industrial",
}

local function makeRoom(w: number, d: number, door: string?, clear: { any }?): Interior.Room
	return {
		x0 = 0,
		x1 = w,
		z0 = 0,
		z1 = d,
		y = 10,
		height = 13,
		door = door,
		clear = clear or {},
		windows = {},
	}
end

return function()
	test.suite("StreetDresser & furnish_catalog", function()
		test.case(
			"loads all 6 styles, 12 room roles, and street clusters from furnish_catalog.json with fallback",
			function()
				local cat = StreetDresser.loadCatalog()
				check.truthy(type(cat) == "table")
				check.truthy(type(cat.styles) == "table")
				check.truthy(type(cat.room_roles) == "table")
				check.truthy(type(cat.street_clusters) == "table")
				for _, styleName in ALL_STYLES do
					check.not_nil(cat.styles[styleName], `missing style {styleName}`)
					local pal = StreetDresser.palette(styleName, cat)
					check.equal(#pal.wood, 3)
					check.equal(#pal.metal, 3)
					check.equal(#pal.fabric, 3)
					check.equal(#pal.stone, 3)
				end
				for _, role in
					{
						"tavern",
						"bedroom",
						"study",
						"smithy",
						"shop",
						"shrine",
						"guardroom",
						"kitchen",
						"hall",
						"storage",
						"office",
						"apartment",
					}
				do
					check.not_nil(cat.room_roles[role], `missing room role {role}`)
				end
				-- Fallback path still resolves all 6 palettes cleanly without throwing
				local fallback = StreetDresser.loadCatalog("kit/world/__missing_catalog__.json")
				check.truthy(type(fallback.styles) == "table")
				check.not_nil(StreetDresser.palette("scifi_industrial", fallback).mat_stone)
			end
		)

		test.case(
			"dresses all 6 styles cleanly with cloth/clutter shadow+collide off and deterministic output",
			function()
				local segments: { StreetDresser.StreetSegment } = {
					{
						name = "MainStreet",
						from = { -70, 0 },
						to = { 70, 0 },
						width = 24,
						y = 0,
						doors = { { pos = { -25, -12 }, width = 5 } },
					},
				}
				local seenMats: { [string]: boolean } = {}
				for _, styleName in ALL_STYLES do
					local res = StreetDresser.dress(segments, { style = styleName, seed = 7, footpathWidth = 7.5 })
					check.equal(res.style, styleName)
					check.is_true(res.clearance.passed, `{styleName} clearance`)
					check.is_true(res.zfight.passed, `{styleName} zfight`)
					check.truthy(#res.parts >= 4, `{styleName} placed {#res.parts} parts`)

					local clutterSeen = 0
					for _, p in res.parts do
						check.equal(p.class, "Part")
						check.equal(p.style, styleName)
						check.equal(#p.pos, 3)
						check.equal(#p.size, 3)
						check.equal(#p.rot, 3)
						check.not_nil(p.propMesh, `propMesh on {p.name}`)
						seenMats[p.material] = true
						if p.role == "decor_clutter" then
							clutterSeen += 1
							check.is_false(p.collide, `{p.name} collide`)
							check.is_false(p.canQuery, `{p.name} canQuery`)
							check.is_false(p.canTouch, `{p.name} canTouch`)
							check.is_false(p.castShadow, `{p.name} castShadow`)
						end
					end
					check.truthy(clutterSeen >= 1, `{styleName} should include decor_clutter`)

					-- Deterministic repeatability
					local res2 = StreetDresser.dress(segments, { style = styleName, seed = 7, footpathWidth = 7.5 })
					check.equal(#res.parts, #res2.parts)
					check.equal(res.parts[1].name, res2.parts[1].name)
					check.equal(res.parts[1].pos[1], res2.parts[1].pos[1])
					check.equal(res.parts[1].pos[3], res2.parts[1].pos[3])
				end
				-- Distinct style materials across the 6 palettes (WoodPlanks, Concrete, Sandstone, DiamondPlate, etc.)
				local matCount = 0
				for _ in seenMats do
					matCount += 1
				end
				check.truthy(matCount >= 4, `expected diverse materials across 6 styles, got {matCount}`)
			end
		)

		test.case("2-pass intersecting junction & doorway apron clearance reserves >= 7.5-stud footpaths", function()
			local segments: { StreetDresser.StreetSegment } = {
				{
					name = "EastWestAve",
					from = { -80, 0 },
					to = { 80, 0 },
					width = 24,
					y = 0,
					doors = {
						{ pos = { -30, -12 }, width = 5 },
						{ pos = { 30, 12 }, width = 5 },
					},
				},
				{
					name = "NorthSouthLane",
					from = { 0, -60 },
					to = { 0, 60 },
					width = 22,
					y = 0,
					doors = { { pos = { -11, -24 }, width = 5 } },
				},
				{
					name = "DiagonalSpur",
					from = { 0, 0 },
					to = { 60, 60 },
					width = 22,
					y = 0,
				},
			}
			local res = StreetDresser.dress(segments, "modern_urban", 5, 7.5)
			check.is_true(res.clearance.passed)
			check.is_true(res.zfight.passed)
			check.truthy(#res.parts >= 6)

			-- Every colliding prop must stay strictly outside +-3.75 studs of EastWestAve (z=0) and NorthSouthLane (x=0)
			for _, p in res.parts do
				if p.collide then
					local hx, hz = p.size[1] * 0.5, p.size[3] * 0.5
					local r = p.rot
					local aabbHx = math.abs(r[1][1]) * hx + math.abs(r[1][3]) * hz
					local aabbHz = math.abs(r[3][1]) * hx + math.abs(r[3][3]) * hz
					local x0, x1 = p.pos[1] - aabbHx, p.pos[1] + aabbHx
					local z0, z1 = p.pos[3] - aabbHz, p.pos[3] + aabbHz
					if x1 > -80 and x0 < 80 then
						local clearsEW = (z0 >= 3.75 - 1e-4) or (z1 <= -3.75 + 1e-4)
						if math.abs(p.pos[1]) > 12 then
							check.is_true(clearsEW, `{p.name} intrudes EastWestAve central footpath`)
						end
					end
					if z1 > -60 and z0 < 60 and math.abs(p.pos[3]) > 12 then
						local clearsNS = (x0 >= 3.75 - 1e-4) or (x1 <= -3.75 + 1e-4)
						check.is_true(clearsNS, `{p.name} intrudes NorthSouthLane central footpath`)
					end
				end
			end

			-- Negative test: verifyClearance catches a prop placed inside the central footpath
			local blocker: StreetDresser.StreetPart = {
				name = "BlockedCart",
				pos = { 0, 1.5, 0 },
				size = { 3, 3, 3 },
				rot = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
				class = "Part",
				material = "Wood",
				color = { 120, 80, 50 },
				collide = true,
				canQuery = true,
				canTouch = true,
				castShadow = true,
				role = "street_vignette",
			}
			local bad = StreetDresser.verifyClearance({ blocker }, res.keepouts)
			check.is_false(bad.passed)
			check.equal(bad.violations[1].part, "BlockedCart")
		end)

		test.case("verifyZFight catches coplanar/touching faces and passes >= 0.02-stud spacing", function()
			local base: StreetDresser.StreetPart = {
				name = "BaseCrate",
				pos = { 0, 1.0, 0 },
				size = { 2.0, 2.0, 2.0 },
				rot = { { 1, 0, 0 }, { 0, 1, 0 }, { 0, 0, 1 } },
				class = "Part",
				material = "Wood",
				color = { 120, 80, 50 },
				collide = true,
				canQuery = true,
				canTouch = true,
				castShadow = true,
				role = "street_vignette",
			}
			local coplanar: StreetDresser.StreetPart = table.clone(base)
			coplanar.name = "CoplanarTarp"
			coplanar.pos = { 0, 2.05, 0 }
			coplanar.size = { 1.8, 0.1, 1.8 } -- bottom at 2.00 == top of BaseCrate (gap = 0 -> Z-fight)
			local failRep = StreetDresser.verifyZFight({ base, coplanar })
			check.is_false(failRep.passed)
			check.equal(failRep.violations[1].a, "BaseCrate")
			check.equal(failRep.violations[1].b, "CoplanarTarp")

			local spaced: StreetDresser.StreetPart = table.clone(coplanar)
			spaced.pos = { 0, 2.09, 0 } -- bottom at 2.04 -> gap = 0.04 >= 0.02
			local passRep = StreetDresser.verifyZFight({ base, spaced })
			check.is_true(passRep.passed)
		end)
	end)

	test.suite("Interior: expanded roles, 6 styles & propMesh hints", function()
		test.case("preserves 9 legacy KINDS while adding 5 expanded semantic roles", function()
			check.equal(#Interior.KINDS, 9)
			check.equal(#Interior.EXTENDED_KINDS, 5)
			check.equal(#Interior.ALL_KINDS, 14)
			for _, kind in { "tavern", "shop", "shrine", "office", "apartment" } do
				check.is_true(Interior.hasKind(kind), kind)
			end
			check.is_false(Interior.hasKind("ballroom"))
		end)

		test.case(
			"every expanded role passes Interior.check across sizes, doors, and keeps its anchor piece",
			function()
				local anchors = {
					tavern = "CounterBar",
					shop = "ShopCounter",
					shrine = "Altar",
					office = "ExecutiveDesk",
					apartment = "Sofa",
				}
				for kind, anchorName in anchors do
					for _, sz in { { 18, 16 }, { 24, 20 }, { 36, 26 } } do
						local w, d = sz[1], sz[2]
						local doorClear = { x0 = w / 2 - 3, x1 = w / 2 + 3, z0 = d - 6, z1 = d }
						local r = makeRoom(w, d, "S", { doorClear })
						local pieces = Interior.layout(r, kind, 2)
						check.equal(table.concat(Interior.check(r, pieces), " | "), "", `{kind} {w}x{d}`)
						check.is_true(Interior.spine(r, pieces).held, `{kind} {w}x{d} spine`)
						local foundAnchor = false
						for _, p in pieces do
							check.not_nil(p.propMesh, `propMesh missing on {p.name}`)
							check.not_nil(p.composite, `composite missing on {p.name}`)
							-- Without style arg, material/color/style remain nil for backwards compatibility
							check.equal(p.style, nil)
							if p.name == anchorName then
								foundAnchor = true
							end
						end
						check.is_true(foundAnchor, `{kind} {w}x{d} should keep {anchorName}`)
					end
				end
			end
		)

		test.case("optional style palette resolves all 6 styles onto placed Interior pieces", function()
			local r = makeRoom(28, 22, "S", { { x0 = 11, x1 = 17, z0 = 16, z1 = 22 } })
			for _, styleName in ALL_STYLES do
				local pieces = Interior.layout(r, "tavern", 1, { style = styleName })
				check.equal(#Interior.check(r, pieces), 0)
				check.truthy(#pieces >= 3)
				local expectedPal = Interior.palette(styleName)
				for _, p in pieces do
					check.equal(p.style, styleName)
					check.truthy(type(p.material) == "string")
					check.equal(#(p.color :: { number }), 3)
					if p.role == "wood" then
						check.equal(p.material, expectedPal.mat_wood)
					elseif p.role == "stone" then
						check.equal(p.material, expectedPal.mat_stone)
					end
				end
			end
			-- Also works via room.style and string shorthand
			local rStyled = makeRoom(24, 20, "S")
			rStyled.style = "japanese_timber"
			local viaRoom = Interior.layout(rStyled, "shrine", 0)
			check.truthy(#viaRoom >= 2)
			check.equal(viaRoom[1].style, "japanese_timber")

			local viaArg = Interior.layout(r, "office", 0, "cyberpunk_concrete")
			check.truthy(#viaArg >= 2)
			check.equal(viaArg[1].style, "cyberpunk_concrete")
		end)
	end)
end
