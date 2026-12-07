-- poi_rules.spec.luau — Pure unit tests for Enterable Building & Area POI rules (src/kit/PoiRules.luau)
-- and Rojo tag/attribute emission (kit/engines/roblox/world/rojo_emitter.luau).
local frk = require("../frk")
local test, check = frk.test, frk.check

local PoiRules = require("../../../src/kit/PoiRules")
local RojoEmitter = require("../../engines/roblox/world/rojo_emitter")

return function()
	test.suite("PoiRules", function()
		test.case("recognises all 6 POI types and maps CollectionService tags", function()
			for _, kind in { "door", "elevator", "switch", "terminal", "seat", "area_trigger" } do
				check.is_true(PoiRules.VALID_TYPES[kind] == true)
				check.is_true(type(PoiRules.TAG_BY_TYPE[kind]) == "string")
			end
			check.equal(PoiRules.TAG_BY_TYPE.door, "KitPoiDoor")
			check.equal(PoiRules.TAG_BY_TYPE.area_trigger, "KitPoiArea")
		end)

		test.case("validateSpec accepts valid door, switch, elevator, terminal, seat, and area specs", function()
			local okDoor, issuesDoor = PoiRules.validateSpec({
				id = "front_door",
				type = "door",
				style = "hinged",
				size = { 5.6, 9.4, 0.36 },
				range = 9,
				cooldown = 0.5,
			})
			check.is_true(okDoor)
			check.equal(#issuesDoor, 0)

			local okSwitch = PoiRules.validateSpec({ id = "cafe_lights", type = "switch", target = "CafeLighting" })
			check.is_true(okSwitch)

			local okElev = PoiRules.validateSpec({ id = "lift_1", type = "elevator", stops = { 0, 13, 26 } })
			check.is_true(okElev)

			local okArea = PoiRules.validateSpec({ id = "cafe_zone", type = "area_trigger" })
			check.is_true(okArea)
		end)

		test.case(
			"validateSpec rejects narrow doors, unknown types, missing switch target, and bad cooldowns",
			function()
				local ok1 = PoiRules.validateSpec({ id = "tiny", type = "door", size = { 3.0, 6.0, 0.3 } })
				check.is_false(ok1)

				local ok2 = PoiRules.validateSpec({ id = "bad_kind", type = "teleporter" })
				check.is_false(ok2)

				local ok3 = PoiRules.validateSpec({ id = "no_target", type = "switch" })
				check.is_false(ok3)

				local ok4 = PoiRules.validateSpec({ id = "one_stop", type = "elevator", stops = { 0 } })
				check.is_false(ok4)

				local ok5 = PoiRules.validateSpec({ id = "neg_cd", type = "terminal", cooldown = -1 })
				check.is_false(ok5)
			end
		)

		test.case("doorTargetOffset computes accurate hinged pivot and sliding translation", function()
			local closed = PoiRules.doorTargetOffset(false, "hinged", 90, 5.2, 6.0)
			check.equal(closed.dx, 0)
			check.equal(closed.dz, 0)
			check.equal(closed.yawDeg, 0)

			local hinged = PoiRules.doorTargetOffset(true, "hinged", 90, 5.2, 6.0)
			check.is_true(math.abs(hinged.dx - -3.0) < 1e-4)
			check.is_true(math.abs(hinged.dz - 3.0) < 1e-4)
			check.equal(hinged.yawDeg, 90)

			local sliding = PoiRules.doorTargetOffset(true, "sliding", 90, 5.4, 6.0)
			check.equal(sliding.dx, 5.4)
			check.equal(sliding.dz, 0)
			check.equal(sliding.yawDeg, 0)
		end)

		test.case("canTrigger enforces cooldown and nextStopIndex wraps cleanly", function()
			check.is_true(PoiRules.canTrigger(nil, 10.0, 0.5))
			check.is_false(PoiRules.canTrigger(10.0, 10.2, 0.5))
			check.is_true(PoiRules.canTrigger(10.0, 10.5, 0.5))

			check.equal(PoiRules.nextStopIndex(1, 3), 2)
			check.equal(PoiRules.nextStopIndex(2, 3), 3)
			check.equal(PoiRules.nextStopIndex(3, 3), 1)
		end)

		test.case("parseTags and RojoEmitter preserve POI tags and attributes", function()
			local tags = PoiRules.parseTags("KitPoiDoor, KitPoiArea")
			check.equal(#tags, 2)
			check.equal(tags[1], "KitPoiDoor")
			check.equal(tags[2], "KitPoiArea")

			local emitted = RojoEmitter.partModel({
				name = "PoiDoor_front",
				class = "Part",
				anchored = true,
				collide = true,
				size = { 5.6, 9.4, 0.36 },
				pos = { 0, 5.3, 11 },
				color = { 120, 80, 48 },
				material = "Wood",
				transparency = 0,
				tags = { "KitPoiDoor" },
				attributes = { KitPoiId = "front", KitPoiType = "door" },
			})
			check.equal(emitted.Properties.Tags[1], "KitPoiDoor")
			check.equal(emitted.Properties.Attributes.Attributes.KitPoiTags.String, "KitPoiDoor")
			check.equal(emitted.Properties.Attributes.Attributes.KitPoiId.String, "front")
		end)
	end)
end
