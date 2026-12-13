-- vfxshells.spec.luau — verifies VfxShells static-first MeshPart routing, deformation fallback,
-- VfxStage integration, and VfxValidate3's hard ban on runtime mesh `erode`.
local frk = require("../frk")
local fs = require("@lune/fs")
local serde = require("@lune/serde")
local test, check = frk.test, frk.check

local VfxShells = require("../../../src/kit/VfxShells")
local VfxValidate3 = require("../../../src/kit/VfxValidate3")

local function makeMockPart(name: string)
	local p = {
		Name = name,
		Anchored = false,
		CanCollide = true,
		CanQuery = true,
		CanTouch = true,
		CastShadow = true,
		Massless = false,
		Size = { X = 2, Y = 1, Z = 2 },
		Destroyed = false,
		textures = { { OffsetStudsU = 0, OffsetStudsV = 0 } },
	}
	function p:Clone()
		local c = table.clone(self)
		c.textures = { { OffsetStudsU = 0, OffsetStudsV = 0 } }
		c.Destroyed = false
		return c
	end
	function p:Destroy()
		self.Destroyed = true
	end
	return p
end

return function()
	test.suite("VfxShells", function()
		test.case("resolves static shell aliases and prefers explicit el.shell", function()
			check.equal(VfxShells.resolveName({ shape = "arc" }), "slash_crescent")
			check.equal(VfxShells.resolveName({ shape = "cone" }), "beam_cone")
			check.equal(VfxShells.resolveName({ shape = "ring" }), "shockwave_ring")
			check.equal(VfxShells.resolveName({ shape = "dome" }), "shockwave_dome")
			check.equal(VfxShells.resolveName({ shape = "spiral" }), "vortex_spiral")
			check.equal(VfxShells.resolveName({ shape = "bolt" }), "lightning_bolt")
			check.equal(VfxShells.resolveName({ shape = "spikes" }), "aura_crown")
			check.equal(VfxShells.resolveName({ shape = "disc" }), "ground_crack_disc")
			check.equal(VfxShells.resolveName({ shape = "ring", shell = "slash_crescent" }), "slash_crescent")
		end)

		test.case("routes non-deforming layers to static shells and falls back when deforming", function()
			VfxShells.clear()
			VfxShells.register({
				slash_crescent = { part = makeMockPart("slash_crescent"), native = { X = 2.4, Y = 0.05, Z = 1.4 } },
			})

			check.is_true(VfxShells.canUseStatic({ kind = "mesh", shape = "arc" }))
			check.is_true(not VfxShells.canUseStatic({ kind = "mesh", shape = "arc", wobble = { 0.1, 4, 8 } }))
			check.is_true(not VfxShells.canUseStatic({ kind = "mesh", shape = "arc", sweep = { tail = 0, head = 1 } }))
			check.is_true(not VfxShells.canUseStatic({ kind = "mesh", shape = "seq" }))

			local built, why = VfxShells.acquire("slash_crescent")
			check.equal(why, nil)
			check.is_true(built ~= nil and built.isStatic == true)
			if built then
				built.scroll({ X = 0.25, Y = -0.5 })
				check.equal(built.part._scrollU, 0.25)
				check.equal(built.part._scrollV, -0.5)
				check.is_true(built.part.Anchored == true and built.part.CanCollide == false)
				built.destroy()
				-- Pooled by default: part is reset & returned to pool (not destroyed until clear/eviction)
				check.is_true(built.part.Destroyed == false)
				check.equal(built.part.Parent, nil)
				check.equal(built.part.Transparency, 1)
				check.equal(built.part._scrollU, 0)
				check.equal(built.part._scrollV, 0)

				-- Re-acquiring reuses the exact idle pooled MeshPart with a poolHit
				local reused = VfxShells.acquire("slash_crescent")
				check.is_true(reused ~= nil and reused.part == built.part)
				if reused then
					reused.destroy()
				end
			end
			local st = VfxShells.stats()
			check.equal(st.acquired, 2)
			check.equal(st.released, 2)
			check.equal(st.staticHits, 2)
			check.equal(st.poolMisses, 1)
			check.equal(st.poolHits, 1)
			check.equal(st.active, 0)
			check.equal(st.idle, 1)
			VfxShells.clear()
			if built then
				check.is_true(built.part.Destroyed == true)
			end
		end)

		test.case("VfxShells.setPoolCap evicts and destroys overflow clones cleanly", function()
			VfxShells.clear()
			VfxShells.setPoolCap(2)
			VfxShells.register({
				shockwave_ring = { part = makeMockPart("shockwave_ring"), native = { X = 2, Y = 0.05, Z = 2 } },
			})
			local a = VfxShells.acquire("shockwave_ring")
			local b = VfxShells.acquire("shockwave_ring")
			local c = VfxShells.acquire("shockwave_ring")
			check.is_true(a ~= nil and b ~= nil and c ~= nil)
			if a and b and c then
				a.destroy()
				b.destroy()
				c.destroy() -- exceeds cap 2 -> evicted & destroyed
				check.is_true(a.part.Destroyed == false)
				check.is_true(b.part.Destroyed == false)
				check.is_true(c.part.Destroyed == true)
			end
			local ps = VfxShells.poolStats()
			check.equal(ps.cap, 2)
			check.equal(ps.idle, 2)
			check.equal(ps.active, 0)
			check.equal(ps.evicted, 1)
			VfxShells.clear()
		end)

		test.case("VfxStage routes static shells before EditableMesh VfxMesh.build", function()
			local stage = fs.readFile("src/kit/VfxStage.luau")
			local staticPos = string.find(stage, "VfxShells.acquire(", 1, true)
			local dynamicPos = string.find(stage, "VfxMesh.build(", 1, true)
			check.is_true(staticPos ~= nil and dynamicPos ~= nil and staticPos < dynamicPos)
		end)

		test.case("VfxValidate3 hard-errors on runtime mesh erode and accepts static shell field", function()
			local bad = {
				version = 3,
				duration = 1,
				layers = {
					{ name = "eroding", kind = "mesh", shape = "ring", erode = { 0.5, 1.0 }, life = 0.4 },
				},
			}
			local issues = VfxValidate3.preset("bad", bad, {})
			local hasErr = false
			for _, issue in issues do
				if issue.severity == "error" and string.find(issue.message, "erode", 1, true) then
					hasErr = true
				end
			end
			check.is_true(hasErr)

			local good = {
				version = 3,
				duration = 1,
				layers = {
					{ name = "static_arc", kind = "mesh", shape = "arc", shell = "slash_crescent", life = 0.4 },
				},
			}
			local goodIssues = VfxValidate3.preset("good", good, {})
			check.equal(#goodIssues, 0)
		end)

		test.case("defines all 25 canonical shells matching _shells.json and resolves all aliases", function()
			local manifest = serde.decode("json", fs.readFile("assets/effects/_shells.json"))
			local expected = {
				"slash_crescent",
				"slash_double_arc",
				"slash_thrust_lance",
				"beam_cone",
				"beam_cylinder_ribbed",
				"shockwave_ring",
				"shockwave_dome",
				"shockwave_torus",
				"vortex_spiral",
				"lightning_bolt",
				"aura_crown",
				"ground_crack_disc",
				"ground_crater_bowl",
				"impact_starburst",
				"energy_sphere_layered",
				"wind_ribbon_wrap",
				"crystal_spire_cluster",
				"claw_rake_triple",
				"wave_crest_curl",
				"meteor_boulder",
				"tendril_whip",
				"chain_link_helix",
				"portal_rift_tear",
				"shield_hex_dome",
				"wing_feather_fan",
			}
			check.equal(#expected, 25)
			local specCount = 0
			for _ in VfxShells.SHELL_SPECS do
				specCount += 1
			end
			check.equal(specCount, 25)
			for _, name in expected do
				local spec = VfxShells.SHELL_SPECS[name]
				check.is_true(spec ~= nil)
				check.equal(VfxShells.resolveName({ shape = name }), name)
				if manifest and manifest.shells and manifest.shells[name] then
					local m = manifest.shells[name]
					check.equal(spec.pivot, m.pivot)
					check.equal(spec.uvScrollAxis, m.uvScrollAxis)
					if type(m.native) == "table" and #m.native == 3 then
						check.is_true(math.abs(spec.native[1] - m.native[1]) < 1e-3)
						check.is_true(math.abs(spec.native[2] - m.native[2]) < 1e-3)
						check.is_true(math.abs(spec.native[3] - m.native[3]) < 1e-3)
					end
				end
			end
			check.equal(VfxShells.resolveName({ shape = "double_arc" }), "slash_double_arc")
			check.equal(VfxShells.resolveName({ shape = "lance" }), "slash_thrust_lance")
			check.equal(VfxShells.resolveName({ shape = "tube" }), "beam_cylinder_ribbed")
			check.equal(VfxShells.resolveName({ shape = "torus" }), "shockwave_torus")
			check.equal(VfxShells.resolveName({ shape = "crown" }), "aura_crown")
			check.equal(VfxShells.resolveName({ shape = "crater" }), "ground_crater_bowl")
			check.equal(VfxShells.resolveName({ shape = "corona" }), "impact_starburst")
			check.equal(VfxShells.resolveName({ shape = "sphere" }), "energy_sphere_layered")
			check.equal(VfxShells.resolveName({ shape = "ribbon" }), "wind_ribbon_wrap")
			check.equal(VfxShells.resolveName({ shape = "crystal" }), "crystal_spire_cluster")
			check.equal(VfxShells.resolveName({ shape = "claw" }), "claw_rake_triple")
			check.equal(VfxShells.resolveName({ shape = "wave" }), "wave_crest_curl")
			check.equal(VfxShells.resolveName({ shape = "meteor" }), "meteor_boulder")
			check.equal(VfxShells.resolveName({ shape = "tendril" }), "tendril_whip")
			check.equal(VfxShells.resolveName({ shape = "chain" }), "chain_link_helix")
			check.equal(VfxShells.resolveName({ shape = "rift" }), "portal_rift_tear")
			check.equal(VfxShells.resolveName({ shape = "hex_dome" }), "shield_hex_dome")
			check.equal(VfxShells.resolveName({ shape = "wing" }), "wing_feather_fan")

			-- Verify zero-GC pool reuse works cleanly for one of the 9 new shells too
			VfxShells.clear()
			VfxShells.register({
				crystal_spire_cluster = {
					part = makeMockPart("crystal_spire_cluster"),
					native = { X = 1.5592, Y = 2.0, Z = 1.3574 },
				},
			})
			local c1 = VfxShells.acquire("crystal_spire_cluster")
			check.is_true(c1 ~= nil)
			if c1 then
				c1.destroy()
				local c2 = VfxShells.acquire("crystal_spire_cluster")
				check.is_true(c2 ~= nil and c2.part == c1.part)
				if c2 then
					c2.destroy()
				end
			end
			check.equal(VfxShells.stats().poolHits, 1)
			VfxShells.clear()
		end)

		test.case(
			"cell() safely swaps SurfaceAppearance EmissiveTint and ColorMap without crashing on locked ColorMap",
			function()
				VfxShells.clear()
				local sa = { EmissiveTint = "white", ColorMap = "rbxassetid://0" }
				local p = makeMockPart("shockwave_ring")
				p.surfaceAppearance = sa
				VfxShells.register({
					shockwave_ring = {
						clone = function()
							local c = p:Clone()
							c.surfaceAppearance = { EmissiveTint = "white", ColorMap = "rbxassetid://0" }
							return c
						end,
						native = { X = 2, Y = 0.05, Z = 2 },
					},
				})
				local built = VfxShells.acquire("shockwave_ring", {
					surfaceFrames = {
						[1] = { emissiveTint = "gold", colorMap = "rbxassetid://101" },
						[2] = { emissiveTint = "cyan", colorMap = "rbxassetid://102" },
					},
				})
				check.is_true(built ~= nil)
				if built then
					built.cell(0, 0, 2, 2)
					check.equal(built.part.surfaceAppearance.EmissiveTint, "gold")
					check.equal(built.part.surfaceAppearance.ColorMap, "rbxassetid://101")
					built.cell(1, 0, 2, 2)
					check.equal(built.part.surfaceAppearance.EmissiveTint, "cyan")
					check.equal(built.part.surfaceAppearance.ColorMap, "rbxassetid://102")
					-- Locked ColorMap (live game plugin-security error) must never throw
					built.part.surfaceAppearance = setmetatable({}, {
						__newindex = function(self, k, v)
							if k == "ColorMap" then
								error("ColorMap is Plugin-security only")
							end
							rawset(self, k, v)
						end,
					})
					built.cell(0, 1, 2, 2, { emissiveTint = "magenta", colorMap = "rbxassetid://999" })
					check.equal(built.part.surfaceAppearance.EmissiveTint, "magenta")
					built.destroy()
				end
				VfxShells.clear()
			end
		)

		test.case("Vfx.luau and booth.luau auto-bind ReplicatedStorage.VfxShells and expose telemetry", function()
			local kit = fs.readFile("src/kit/Vfx.luau")
			check.is_true(string.find(kit, 'ReplicatedStorage:FindFirstChild("VfxShells")', 1, true) ~= nil)
			check.is_true(string.find(kit, "ReplicatedStorage.ChildAdded:Connect(", 1, true) ~= nil)
			check.is_true(string.find(kit, "VfxShells.setFolder(", 1, true) ~= nil)

			local booth = fs.readFile("kit/vfx/booth.luau")
			check.is_true(string.find(booth, "VfxShells.setFolder(", 1, true) ~= nil)
			check.is_true(string.find(booth, "final.shells = VfxShells.stats()", 1, true) ~= nil)
			check.is_true(string.find(booth, "final.pools = VfxStage.poolStats()", 1, true) ~= nil)
		end)
	end)
end
