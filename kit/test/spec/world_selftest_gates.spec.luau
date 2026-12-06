-- world_selftest_gates.spec.luau — Phase 10A verification for v3.2 world pipeline selftest gates:
-- nav_audit (R15-only tight doorway, low stairwell/doorway lintel, >45 deg WedgePart ramp, per-cell perf hotspot, clean),
-- terrain_stamp (river erosion undercutting town plateau without --protect vs preserved flat with --protect),
-- street_dresser (footpath-blocking prop caught vs clean vignettes),
-- hlod_baker (<=2000 tris/cell, <=2048 studs/cell, oversized horizon rejected vs valid horizon pass).
local frk = require("../frk")
local test, check = frk.test, frk.check

local Qa = require("../../cmd/qa")

local V32 = Qa.worldV32

local function contains(haystack: string, needle: string): boolean
	return string.find(haystack, needle, 1, true) ~= nil
end

return function()
	test.suite("world v3.2 selftest gates: nav_audit", function()
		test.case("catches R15-only tight doorway (passes R6, fails R15)", function()
			local step = V32.navAudit("r15_tight_doorway")
			check.is_false(step.ok)
			check.not_nil(step.result)
			check.equal(step.result.status, "fail")
			check.is_true(contains(step.result.summary, "r6=pass"), step.result.summary)
			check.is_true(contains(step.result.summary, "r15=fail"), step.result.summary)
			check.is_true(contains(step.result.summary, "too narrow for r15"), step.result.summary)
			check.is_true(step.result.facts.rig_capsule.rigs.r6.passed)
			check.is_false(step.result.facts.rig_capsule.rigs.r15.passed)
		end)

		test.case("catches low stairwell header and low doorway lintel (individually and combined)", function()
			local stair = V32.navAudit("low_stair_header")
			check.is_false(stair.ok)
			check.equal(stair.result.status, "fail")
			check.is_true(contains(stair.result.summary, "LowHeader"), stair.result.summary)

			local door = V32.navAudit("low_door_lintel")
			check.is_false(door.ok)
			check.equal(door.result.status, "fail")
			check.is_true(contains(door.result.summary, "height 4.60 below r6"), door.result.summary)

			local both = V32.navAudit("low_lintel")
			check.is_false(both.ok)
			check.equal(both.result.status, "fail")
			check.is_true(contains(both.result.summary, "LowHeader"), both.result.summary)
			check.is_true(contains(both.result.summary, "height 4.60 below r6"), both.result.summary)
		end)

		test.case("catches > 45 deg WedgePart ramp", function()
			local step = V32.navAudit("steep_ramp")
			check.is_false(step.ok)
			check.equal(step.result.status, "fail")
			check.is_true(contains(step.result.summary, "SteepRamp"), step.result.summary)
			check.is_true(contains(step.result.summary, "exceeds r6 max 45 deg"), step.result.summary)
			check.is_true(contains(step.result.summary, "exceeds r15 max 45 deg"), step.result.summary)
		end)

		test.case("catches over-budget per-cell perf hotspot", function()
			local step = V32.navAudit("perf_hotspot")
			check.is_false(step.ok)
			check.equal(step.result.status, "fail")
			check.is_true(contains(step.result.summary, "perf=fail"), step.result.summary)
			check.is_true(contains(step.result.summary, "over budget"), step.result.summary)
			check.is_true(contains(step.result.summary, "tris"), step.result.summary)
			check.is_true(contains(step.result.summary, "shadow_lights"), step.result.summary)
			check.is_false(step.result.facts.perf_cells.passed)
		end)

		test.case("passes clean doorway, stairwell, gentle WedgePart ramp, and under-budget cell", function()
			local step = V32.navAudit("clean")
			check.is_true(step.ok, step.result and step.result.summary or step.tail)
			check.equal(step.result.status, "pass")
			check.is_true(contains(step.result.summary, "r6=pass"), step.result.summary)
			check.is_true(contains(step.result.summary, "r15=pass"), step.result.summary)
			check.is_true(contains(step.result.summary, "perf=pass"), step.result.summary)
			local checked = step.result.facts.rig_capsule.checked
			check.equal(checked.stairs, 1)
			check.equal(checked.ramps, 1)
			check.truthy(checked.doorways >= 1)
		end)
	end)

	test.suite("world v3.2 selftest gates: terrain_stamp", function()
		test.case(
			"catches river erosion undercutting town plateau without --protect and passes with protection",
			function()
				local unprotected = V32.terrainProtect(false)
				check.is_false(unprotected.ok)
				check.equal(unprotected.result.status, "fail")
				check.is_true(contains(unprotected.result.summary, "undercut"), unprotected.result.summary)
				check.truthy(
					unprotected.result.facts.pad_range > 5.0,
					`expected erosion range > 5, got {unprotected.result.facts.pad_range}`
				)

				local protected = V32.terrainProtect(true)
				check.is_true(protected.ok, protected.result and protected.result.summary or protected.tail)
				check.equal(protected.result.status, "pass")
				check.is_false(contains(protected.result.summary, "undercut"), protected.result.summary)
				check.truthy(
					protected.result.facts.pad_range <= 0.5,
					`expected flat plateau, got {protected.result.facts.pad_range}`
				)
				check.truthy(protected.result.facts.protected_pct > 5.0)
				check.truthy(protected.result.facts.pad_mean > unprotected.result.facts.pad_mean)
			end
		)
	end)

	test.suite("world v3.2 selftest gates: street_dresser", function()
		test.case("catches footpath-blocking street prop and passes clean intersecting vignettes", function()
			local blocked = V32.streetDresser(true)
			check.is_false(blocked.ok)
			check.equal(blocked.result.status, "fail")
			check.is_true(contains(blocked.result.summary, "footpath blocked"), blocked.result.summary)
			check.is_true(contains(blocked.result.summary, "BlockedCart"), blocked.result.summary)
			check.is_false(blocked.result.facts.clearance_passed)
			check.truthy(blocked.result.facts.clearance_violations >= 1)

			local clean = V32.streetDresser(false)
			check.is_true(clean.ok, clean.result and clean.result.summary or clean.tail)
			check.equal(clean.result.status, "pass")
			check.is_true(clean.result.facts.clearance_passed)
			check.is_true(clean.result.facts.zfight_passed)
			check.truthy(clean.result.facts.part_count >= 4)
		end)
	end)

	test.suite("world v3.2 selftest gates: hlod_baker", function()
		test.case("enforces <= 2000 tris/cell and <= 2048 studs/cell on dense oversized cell", function()
			local step = V32.hlodBaker("budget_and_span")
			check.is_true(step.ok, step.result and step.result.summary or step.tail)
			check.equal(step.result.status, "pass")
			local facts = step.result.facts
			check.truthy(facts.source_tris > 2000)
			check.truthy(facts.max_proxy_tris > 0 and facts.max_proxy_tris <= 2000)
			check.truthy(facts.max_span > 0 and facts.max_span <= 2048.001)
		end)

		test.case("rejects horizon quarter exceeding 2048 studs and passes valid <= 2048 horizon", function()
			local bad = V32.hlodBaker("oversized_horizon")
			check.is_false(bad.ok)
			check.equal(bad.result.status, "fail")
			check.is_true(contains(bad.result.summary, "2048"), bad.result.summary)

			local good = V32.hlodBaker("valid_horizon")
			check.is_true(good.ok, good.result and good.result.summary or good.tail)
			check.equal(good.result.status, "pass")
			check.equal(good.result.facts.horizon_quarters, 4)
			check.truthy(good.result.facts.max_proxy_tris <= 2000)
			check.truthy(good.result.facts.max_span <= 2048.001)
		end)
	end)
end
