-- world_slice4_e2e.spec.luau — End-to-end Slice 1-4 Luau verification:
-- TownGeom pure extraction, WorldCmd Slice 4 CLI subcommands, and a live `rojo build`
-- combining native MeshPart + SurfaceAppearance, LightingCompiler, and tiled heightmaps.
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Environment = require("../../lib/environment")
local LightingCompiler = require("../../engines/roblox/world/lighting_compiler")
local RojoEmitter = require("../../engines/roblox/world/rojo_emitter")
local TownGeom = require("../../core/world/town_geom")
local WorldCmd = require("../../cmd/world")
local WorldMath = require("../../core/world/math")

local function rm(dir: string)
	if fs.isDir(dir) then
		fs.removeDir(dir)
	end
end

return function()
	test.suite("world_slice4_e2e: TownGeom, CLI verbs, and live Rojo integration", function()
		test.case("TownGeom pure helpers match rigid quad, cut, and intersection math", function()
			local st = { name = "High", rank = "main", axis = "x", at = 0, from = -40, to = 40, width = 32 }
			local rect = TownGeom.strip(st)
			check.equal(rect.x0, -40)
			check.equal(rect.z1, 16)
			check.truthy(TownGeom.touch(rect, { x0 = -20, x1 = 20, z0 = 16, z1 = 40 }, 10))
			local lots = TownGeom.cut(64, 16, 24, TownGeom.lcg(7), 4)
			local sum = 0
			for _, w in lots do
				sum += w
			end
			check.equal(sum, 64)
			local qA = TownGeom.quadOf({ x0 = -10, x1 = 10, z0 = -10, z1 = 10 }, 0, 0, 0)
			local qB = TownGeom.quadOf({ x0 = -10, x1 = 10, z0 = -10, z1 = 10 }, 30, 0, 0)
			local dist = TownGeom.quadsApart(qA, qB)
			check.truthy(math.abs(dist - 10) < 1e-4)
			check.truthy(TownGeom.segmentHits({ -20, 0 }, { 20, 0 }, qA))
		end)

		test.case("WorldCmd registers stamp, nav, arch, dress, and hlod verbs cleanly", function()
			for _, verb in { "stamp", "nav", "arch", "dress", "hlod" } do
				check.truthy(WorldCmd.has(verb))
			end
			local code = WorldCmd.run({ "arch", "list" })
			check.equal(code, 0)
			local dotVerify = ".verify/world-arch.json"
			if fs.isFile(dotVerify) then
				fs.removeFile(dotVerify)
			end
		end)

		test.case("live rojo build compiles tiled heightmap + MeshPart + LightingCompiler place", function()
			local root = "build/selftest/_spec_slice4_e2e"
			rm(root)
			fs.writeDir(root)

			-- 2x2 minimal tile manifest
			local tiles = {}
			for r = 0, 1 do
				for c = 0, 1 do
					local tid = `r{r}_c{c}`
					local fname = `e2e_{tid}.hm.json`
					fs.writeFile(
						`{root}/{fname}`,
						serde.encode("json", {
							nx = 5,
							nz = 5,
							step = 64,
							tile_id = tid,
							heights = table.create(25, 4),
						})
					)
					table.insert(tiles, {
						id = tid,
						row = r,
						col = c,
						center = { (c - 0.5) * 256, 0, (r - 0.5) * 256 },
						size = { 256, 256 },
						nx = 5,
						nz = 5,
						step = 64,
						file = fname,
					})
				end
			end
			local manifestPath = `{root}/e2e.tiles.json`
			fs.writeFile(
				manifestPath,
				serde.encode("json", {
					tiled = true,
					nx = 9,
					nz = 9,
					step = 64,
					size = { 512, 512 },
					center = { 0, 0, 0 },
					tiles = tiles,
				})
			)

			local env, issues = Environment.compile({
				terrain = {
					{ tiled_heightmap = { material = "Grass", source = manifestPath } },
				},
			})
			check.equal(#issues, 0)
			check.equal(#env.terrain, 4)

			local lighting = LightingCompiler.compile({
				lighting = { preset = "golden", clockTime = 16.5 },
				sky = {
					SkyboxBk = "rbxassetid://11",
					SkyboxDn = "rbxassetid://12",
					SkyboxFt = "rbxassetid://13",
					SkyboxLf = "rbxassetid://14",
					SkyboxRt = "rbxassetid://15",
					SkyboxUp = "rbxassetid://16",
				},
				dof = { farIntensity = 0.25, focusDistance = 45, inFocusRadius = 25 },
			})

			local model = RojoEmitter.partModel({
				name = "Slice4Arch",
				pos = { 0, 8, 0 },
				size = { 12, 16, 4 },
				rot = WorldMath.IDENTITY,
				color = { 180, 170, 150 },
				collide = false,
				mesh = "portal_8",
				meshId = "rbxassetid://9001",
				children = {
					{
						kind = "surface",
						maps = {
							ColorMap = "rbxassetid://9002",
							NormalMap = "rbxassetid://9003",
							RoughnessMap = "rbxassetid://9004",
						},
					},
				},
			}, nil)
			check.equal(model.ClassName, "MeshPart")
			check.equal(model.Properties.CanQuery, false)
			check.equal(model.Children[1].ClassName, "SurfaceAppearance")

			fs.writeFile(
				`{root}/Slice4E2E.model.json`,
				serde.encode("json", { Name = "Slice4E2E", ClassName = "Model", Children = { model } }, true)
			)
			fs.writeFile(
				`{root}/default.project.json`,
				serde.encode("json", RojoEmitter.scratchProject("Slice4E2E", nil, "build-1", lighting), true)
			)

			local res = process.exec("rojo", { "build", `{root}/default.project.json`, "-o", `{root}/out.rbxlx` })
			local okBuild = res.ok and fs.isFile(`{root}/out.rbxlx`)
			local rbxlSize = if okBuild then #fs.readFile(`{root}/out.rbxlx`) else 0
			if not okBuild then
				print("ROJO_STDERR:", res.stderr)
				print("MODEL_JSON:", fs.readFile(`{root}/Slice4E2E.model.json`))
			end
			rm(root)
			check.equal(res.code, 0)
			check.truthy(okBuild)
			check.truthy(rbxlSize > 0)
		end)
	end)
end
