-- town_bend.luau — rigid block bend/settling and bent-lot quad projection for town plans.
-- Pure Luau: no Roblox APIs, no file access; deterministic from plan seed.
local TownGeom = require("./town_geom")

local TownBend = {}

export type Rect = TownGeom.Rect

TownBend.BEND_MAX = 8
TownBend.BEND_PULL = 100
TownBend.BEND_ROUNDS = 4000

local lcg = TownGeom.lcg
local quadOf = TownGeom.quadOf
local rectsApart = TownGeom.rectsApart
local turnPoint = TownGeom.turnPoint

-- the bend of a plan: the twist's field, each block's rigid move, the spread that keeps every street's width
function TownBend.bendOf(plan: any, deg: number, problem: (string, string) -> ()): any
	local S: Rect, A: Rect = plan.square, plan.area
	local cx, cz = (S.x0 + S.x1) / 2, (S.z0 + S.z1) / 2
	local r0 = math.min(S.x1 - S.x0, S.z1 - S.z0) / 2
	local r1 = 0
	for _, c in { { A.x0, A.z0 }, { A.x1, A.z0 }, { A.x1, A.z1 }, { A.x0, A.z1 } } do
		r1 = math.max(r1, math.sqrt((c[1] - cx) ^ 2 + (c[2] - cz) ^ 2))
	end
	local span = math.max(r1 - r0, 1)
	local rnd = lcg((plan.seed or 1) + 4801)
	local sign = if rnd() < 0.5 then -1 else 1
	local phase = rnd() * 2 * math.pi
	-- (the twist's angle at a point, and half its shear there: together a rigid piece's own turn), in degrees
	local function field(x: number, z: number): (number, number)
		local dx, dz = x - cx, z - cz
		local r = math.sqrt(dx * dx + dz * dz)
		local t = math.clamp((r - r0) / span, 0, 1)
		local amp = sign * deg * (1 + 0.3 * math.sin(2 * math.atan2(dz, dx) + phase))
		return amp * t * t * (3 - 2 * t), 0.5 * r * amp * 6 * t * (1 - t) / span
	end
	local bent: any = { deg = deg, cx = cx, cz = cz, sign = sign, blocks = {} }
	-- each block: turned by the twist's own rotation at its middle, set where the twist carries its middle
	for bi, B in plan.blocks do
		local bx, bz = (B.x0 + B.x1) / 2, (B.z0 + B.z1) / 2
		local phi, half = field(bx, bz)
		local px, pz = turnPoint(bx, bz, cx, cz, phi)
		bent.blocks[bi] = { ox = bx, oz = bz, x = px, z = pz, turn = phi + half, quad = quadOf(B, px, pz, phi + half) }
	end
	-- SETTLE. The pieces: every block, and the square's inside (its rect drawn in by SQUARE_IN studs: it does not
	-- move, and a block that fronts the square stays that far from it - on the square's edge, not in it). The
	-- pairs: every two pieces the plan set within a main street's width and a half of each other, with that
	-- distance. Each round moves the two blocks of a pair along the line of their nearest points by a share of how
	-- far their distance is from the plan's; then rounds that only push apart, until no pair stands nearer than
	-- planned.
	-- The square's four EDGES do not move: each is a strip drawn SQUARE_IN studs inside the square, and a block that
	-- fronts that edge stays SQUARE_IN from the strip - on the square's edge, not in it.
	local SQUARE_IN = 6
	local fixed: { { rect: Rect, quad: { { number } } } } = {}
	for _, r in
		{
			{ x0 = S.x0, x1 = S.x1, z0 = S.z0 + SQUARE_IN, z1 = S.z0 + SQUARE_IN + 1 }, -- north edge
			{ x0 = S.x0, x1 = S.x1, z0 = S.z1 - SQUARE_IN - 1, z1 = S.z1 - SQUARE_IN }, -- south
			{ x0 = S.x0 + SQUARE_IN, x1 = S.x0 + SQUARE_IN + 1, z0 = S.z0, z1 = S.z1 }, -- west
			{ x0 = S.x1 - SQUARE_IN - 1, x1 = S.x1 - SQUARE_IN, z0 = S.z0, z1 = S.z1 }, -- east
		}
	do
		table.insert(fixed, { rect = r, quad = quadOf(r, (r.x0 + r.x1) / 2, (r.z0 + r.z1) / 2, 0) })
	end
	local reach = 0
	for _, st in plan.streets do
		reach = math.max(reach, st.width)
	end
	reach *= 1.5
	-- { block, other (a block; -k = the square's k-th edge), the planned distance, do they FACE each other }
	local near = {}
	for i = 1, #plan.blocks do
		local A2: Rect = plan.blocks[i]
		for j = i + 1, #plan.blocks do
			local B2: Rect = plan.blocks[j]
			local d0 = rectsApart(A2, B2)
			if d0 <= reach then
				-- (facing: across a street from each other, not corner to corner over a crossing)
				local facing = (A2.x0 < B2.x1 and B2.x0 < A2.x1) or (A2.z0 < B2.z1 and B2.z0 < A2.z1)
				table.insert(near, { i, j, d0, facing })
			end
		end
		for k, piece in fixed do
			local dS = rectsApart(A2, piece.rect)
			if dS <= SQUARE_IN + 0.01 then -- (only a block that fronts that edge of the square)
				table.insert(near, { i, -k, dS, false })
			end
		end
	end
	local function quadAt(i: number): { { number } }
		return if i < 0 then fixed[-i].quad else bent.blocks[i].quad
	end
	local function shift(i: number, dx: number, dz: number)
		if i < 0 then
			return
		end
		local blk = bent.blocks[i]
		blk.x += dx
		blk.z += dz
		blk.quad = quadOf(plan.blocks[i], blk.x, blk.z, blk.turn)
	end
	local settled, rounds = false, 0
	for round = 1, TownBend.BEND_ROUNDS do
		rounds = round
		local pushOnly = round > TownBend.BEND_PULL
		local worst = 0
		for _, pr in near do
			local d, ux, uz = TownGeom.quadsApart(quadAt(pr[1]), quadAt(pr[2]))
			local e = d - pr[3] -- (under 0: nearer than planned)
			if e < 0 then
				worst = math.max(worst, -e)
			end
			if e < -1e-7 or (not pushOnly and e > 0.05) then
				-- (a fixed piece moves nothing: the block takes the whole step)
				local step = if e < 0 then e - 1e-4 else e * 0.5
				local whole = pr[2] < 0
				shift(pr[1], ux * step * (if whole then 1 else 0.5), uz * step * (if whole then 1 else 0.5))
				shift(pr[2], -ux * step * 0.5, -uz * step * 0.5)
			end
		end
		if pushOnly and worst <= 1e-6 then
			settled = true
			break
		end
	end
	bent.rounds = rounds
	if not settled then
		problem(
			"error",
			`bend {deg}: the town's {#plan.blocks} blocks did not settle to their streets' widths in {TownBend.BEND_ROUNDS} rounds (a fault of the kit's settling, not of the blueprint: put it on the board with this town's numbers; "bend": 0 builds it straight)`
		)
	end
	-- how much wider than planned the STREETS are at their narrowest, on average and at most (studs): over the
	-- blocks that face each other across a street (two blocks corner to corner over a crossing are no street)
	local sum, most, count = 0, 0, 0
	for _, pr in near do
		if pr[2] > 0 and pr[4] then
			local e = TownGeom.quadsApart(quadAt(pr[1]), quadAt(pr[2])) - pr[3]
			sum += e
			most = math.max(most, e)
			count += 1
		end
	end
	bent.wider = { mean = if count > 0 then sum / count else 0, most = most }
	-- a point of block bi's own (a lot's corner, a yard wall's end), moved with its block
	function bent.place(bi: number, x: number, z: number): (number, number)
		local blk = bent.blocks[bi]
		local tx, tz = turnPoint(x, z, blk.ox, blk.oz, blk.turn)
		return tx + blk.x - blk.ox, tz + blk.z - blk.oz
	end
	-- where a point of the STREETS stands (a junction, a street's middle line): between where the blocks near it
	-- carry it, each weighed by how near it is - a block as near as the nearest counts whole, one WARP_FADE studs
	-- farther not at all, smoothly between.
	local WARP_FADE = 24
	function bent.warp(x: number, z: number): (number, number)
		local least = math.huge
		local ds = table.create(#plan.blocks)
		for bi, B in plan.blocks do
			local dx = math.max(B.x0 - x, x - B.x1, 0)
			local dz = math.max(B.z0 - z, z - B.z1, 0)
			ds[bi] = math.sqrt(dx * dx + dz * dz)
			least = math.min(least, ds[bi])
		end
		local sx, sz, n = 0, 0, 0
		for bi in plan.blocks do
			local w = 1 - (ds[bi] - least) / WARP_FADE
			if w > 0 then
				w = w * w
				local px, pz = bent.place(bi, x, z)
				sx, sz, n = sx + px * w, sz + pz * w, n + w
			end
		end
		local wx, wz = sx / n, sz / n
		-- ... and never in a block: where blocks round a crossing have turned far against each other, the mean can
		-- fall under a corner that has swung in. The point is moved out of any block it stands in or nearer than
		-- `clear` to (as near as the plan had it to its nearest block, 1.5 studs at most)
		local clear = math.min(least, 1.5)
		if clear > 0 then
			for bi in plan.blocks do
				if ds[bi] <= least + WARP_FADE then
					local q = bent.blocks[bi].quad
					local mx, mz = (q[1][1] + q[3][1]) / 2, (q[1][2] + q[3][2]) / 2
					local within, edgeD, enx, enz = true, -math.huge, 0, 0
					for i = 1, 4 do
						local a, b = q[i], q[i % 4 + 1]
						local nx, nz = b[2] - a[2], -(b[1] - a[1])
						local len = math.max(math.sqrt(nx * nx + nz * nz), 1e-9)
						nx, nz = nx / len, nz / len
						if (mx - a[1]) * nx + (mz - a[2]) * nz > 0 then -- (the normal that points away from the middle)
							nx, nz = -nx, -nz
						end
						local d = (wx - a[1]) * nx + (wz - a[2]) * nz
						if d > 0 then
							within = false
						end
						if d > edgeD then
							edgeD, enx, enz = d, nx, nz
						end
					end
					if within then
						wx, wz = wx + enx * (clear - edgeD), wz + enz * (clear - edgeD)
					else
						local best, px, pz = math.huge, wx, wz
						for i = 1, 4 do
							local a, b = q[i], q[i % 4 + 1]
							local vx, vz = b[1] - a[1], b[2] - a[2]
							local t = math.clamp(
								((wx - a[1]) * vx + (wz - a[2]) * vz) / math.max(vx * vx + vz * vz, 1e-12),
								0,
								1
							)
							local ex, ez = a[1] + vx * t, a[2] + vz * t
							local d = math.sqrt((wx - ex) ^ 2 + (wz - ez) ^ 2)
							if d < best then
								best, px, pz = d, ex, ez
							end
						end
						if best < clear and best > 1e-9 then
							wx, wz = px + (wx - px) / best * clear, pz + (wz - pz) / best * clear
						end
					end
				end
			end
		end
		return wx, wz
	end
	return bent
end

-- a lot's four corners as the town stands (NW, NE, SE, SW of its rect; moved with its block when the town is bent)
function TownBend.lotQuad(plan: any, lot: any): { { number } }
	local r: Rect = lot.rect
	local out = {}
	for _, c in { { r.x0, r.z0 }, { r.x1, r.z0 }, { r.x1, r.z1 }, { r.x0, r.z1 } } do
		if plan.bent then
			local x, z = plan.bent.place(lot.block, c[1], c[2])
			table.insert(out, { x, z })
		else
			table.insert(out, c)
		end
	end
	return out
end

return TownBend
