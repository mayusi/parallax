-- terrain_tiled.spec.luau — verifies chunked/tiled heightmaps past 2000x2000 studs / 250k columns
-- compile cleanly in Environment.compile while untiled ground ops keep their 250k cap.
local fs = require("@lune/fs")
local serde = require("@lune/serde")

local frk = require("../frk")
local test, check = frk.test, frk.check

local Environment = require("../../lib/environment")
local TerrainField = require("../../core/world/terrain_field")

local function rm(dir: string)
	if fs.isDir(dir) then
		fs.removeDir(dir)
	end
end

return function()
	test.suite("terrain_tiled: chunked heightmaps beyond 250k columns", function()
		test.case("compiles 2x2 tiled_heightmap (409,600 total columns) and preserves untiled 250k cap", function()
			local root = "build/selftest/_spec_tiled_terrain"
			rm(root)
			fs.writeDir(root)

			-- Build 4 adjacent 1280x1280 tiles covering [-1280..1280]^2 = 2560x2560 studs (409,600 columns)
			local tnx, tnz, step = 17, 17, 80
			local centers = {
				{ id = "r0_c0", r = 0, c = 0, cx = -640, cz = -640 },
				{ id = "r0_c1", r = 0, c = 1, cx = -640, cz = 640 },
				{ id = "r1_c0", r = 1, c = 0, cx = 640, cz = -640 },
				{ id = "r1_c1", r = 1, c = 1, cx = 640, cz = 640 },
			}
			local manifestTiles = {}
			for _, tc in centers do
				local hs = table.create(tnx * tnz)
				for ix = 0, tnx - 1 do
					local wx = (tc.cx - 640) + ix * step
					for iz = 0, tnz - 1 do
						local wz = (tc.cz - 640) + iz * step
						hs[ix * tnz + iz + 1] = 20 + 0.01 * wx + 0.005 * wz
					end
				end
				local fname = `world_{tc.id}.hm.json`
				fs.writeFile(
					`{root}/{fname}`,
					serde.encode("json", {
						nx = tnx,
						nz = tnz,
						step = step,
						tile_id = tc.id,
						heights = hs,
					})
				)
				table.insert(manifestTiles, {
					id = tc.id,
					row = tc.r,
					col = tc.c,
					center = { tc.cx, 0, tc.cz },
					size = { 1280, 1280 },
					nx = tnx,
					nz = tnz,
					step = step,
					file = fname,
				})
			end
			local manifestPath = `{root}/world.tiles.json`
			fs.writeFile(
				manifestPath,
				serde.encode("json", {
					tiled = true,
					nx = 33,
					nz = 33,
					step = step,
					size = { 2560, 2560 },
					center = { 0, 0, 0 },
					tiles = manifestTiles,
				})
			)

			local env, issues = Environment.compile({
				terrain = {
					{ tiled_heightmap = { material = "Grass", source = manifestPath } },
				},
			})
			check.equal(#issues, 0)
			check.truthy(env ~= nil)
			check.equal(#env.terrain, 4)
			for _, op in env.terrain do
				check.equal(op.kind, "ground")
				check.equal(op.spec.tiled, true)
			end

			-- Verify TerrainField samples seam continuity across tiles cleanly
			local hWest = TerrainField.groundHeight(env.terrain[1].spec, 0, 0)
			local hEast = TerrainField.groundHeight(env.terrain[4].spec, 0, 0)
			check.truthy(math.abs(hWest - 20) < 0.01)
			check.truthy(math.abs(hEast - 20) < 0.01)

			-- Verify an untiled ground op > 250k columns is STILL rejected
			local _, badIssues = Environment.compile({
				terrain = {
					{ ground = { center = { 0, 0, 0 }, size = { 2048, 2048 }, material = "Grass" } },
				},
			})
			check.truthy(#badIssues > 0)

			rm(root)
		end)
	end)
end
