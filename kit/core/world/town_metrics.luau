-- town_metrics.luau — street graph construction, sightline analysis, walk-time measures, and human-readable summary.
-- Pure Luau: no Roblox APIs, no file access.
local TownBend = require("./town_bend")
local TownGeom = require("./town_geom")

local TownMetrics = {}

export type Rect = TownGeom.Rect
export type Street = TownGeom.Street

TownMetrics.SPEED = 16 -- the R6 walk, studs a second (kit/world/worldcheck.py PLAYER.speed)

local pointSeg = TownGeom.pointSeg
local touch = TownGeom.touch

-- nodes: where two streets meet, where a street enters the square, a gate, a dead end. edges: the street between two
-- neighbouring nodes. The square is one more node, joined to each of its entries (open ground: walked straight).
function TownMetrics.graph(plan: any): any
	local nodes: { any } = {}
	local byKey: { [string]: number } = {}
	local function node(x: number, z: number, kind: string, name: string?): number
		local key = `{math.floor(x * 2 + 0.5)}:{math.floor(z * 2 + 0.5)}`
		local id = byKey[key]
		if id then
			-- a gate or a square entry outranks a plain junction at the same spot
			if kind ~= "junction" then
				nodes[id].kind = kind
				nodes[id].name = name or nodes[id].name
			end
			return id
		end
		table.insert(nodes, { x = x, z = z, kind = kind, name = name, degree = 0 })
		byKey[key] = #nodes
		return #nodes
	end
	local streets: { Street } = plan.streets
	local S: Rect = plan.square
	local A: Rect = plan.area
	local strips: { Rect } = {}
	local on: { { { t: number, id: number } } } = {}
	for k, s in streets do
		strips[k] = TownGeom.strip(s)
		on[k] = {}
	end
	local function put(k: number, id: number)
		local s = streets[k]
		local t = if s.axis == "z" then nodes[id].z else nodes[id].x
		for _, e in on[k] do
			if e.id == id then
				return
			end
		end
		table.insert(on[k], { t = t, id = id })
	end
	for a = 1, #streets do
		for b = a + 1, #streets do
			local sa, sb = streets[a], streets[b]
			if not touch(strips[a], strips[b], 0.5) then
				continue
			end
			if sa.axis ~= sb.axis then
				local x = if sa.axis == "z" then sa.at else sb.at
				local z = if sa.axis == "x" then sa.at else sb.at
				local id = node(x, z, "junction")
				put(a, id)
				put(b, id)
			elseif math.abs(sa.at - sb.at) < (sa.width + sb.width) / 2 then
				-- two streets end to end: one walk
				local t = if math.abs(sa.to - sb.from) < math.abs(sb.to - sa.from) then sa.to else sa.from
				local id = if sa.axis == "z" then node(sa.at, t, "junction") else node(t, sa.at, "junction")
				put(a, id)
				put(b, id)
			end
		end
	end
	local square = node((S.x0 + S.x1) / 2, (S.z0 + S.z1) / 2, "square", "Square")
	local edges: { any } = {}
	local function edge(a: number, b: number, rank: string, street: string?)
		if a == b then
			return
		end
		local dx, dz = nodes[a].x - nodes[b].x, nodes[a].z - nodes[b].z
		table.insert(edges, { a = a, b = b, length = math.sqrt(dx * dx + dz * dz), rank = rank, street = street })
		nodes[a].degree += 1
		nodes[b].degree += 1
	end
	for k, s in streets do
		if touch(strips[k], S, 0.5) then
			-- the end of the street that lies on the square's edge
			local nearFrom = if s.axis == "z"
				then math.abs(s.from - S.z1) < math.abs(s.to - S.z0)
				else math.abs(s.from - S.x1) < math.abs(s.to - S.x0)
			local t = if nearFrom then s.from else s.to
			local id = if s.axis == "z" then node(s.at, t, "entry", s.name) else node(t, s.at, "entry", s.name)
			put(k, id)
			edge(id, square, "square", nil)
		end
		-- an end on the town's edge: a gate, or (no wall street) a way out
		for _, t in { s.from, s.to } do
			local atEdge = if s.axis == "z"
				then (math.abs(t - A.z0) < 0.01 or math.abs(t - A.z1) < 0.01)
				else (math.abs(t - A.x0) < 0.01 or math.abs(t - A.x1) < 0.01)
			if atEdge then
				local isGate = false
				if s.gate then
					local side = s.gate
					isGate = (side == "N" and math.abs(t - A.z0) < 0.01)
						or (side == "S" and math.abs(t - A.z1) < 0.01)
						or (side == "W" and math.abs(t - A.x0) < 0.01)
						or (side == "E" and math.abs(t - A.x1) < 0.01)
				end
				if isGate or not plan.ring then
					local kind = if isGate then "gate" else "exit"
					local name = if isGate then `{s.gate} gate` else nil
					local id = if s.axis == "z" then node(s.at, t, kind, name) else node(t, s.at, kind, name)
					put(k, id)
				end
			end
		end
	end
	for k, s in streets do
		local list = on[k]
		table.sort(list, function(p, q)
			return p.t < q.t
		end)
		-- an end no street, square or gate takes up is a dead end
		local first = if #list > 0 then list[1].t else math.huge
		local last = if #list > 0 then list[#list].t else -math.huge
		if first - s.from > s.width then
			local id = if s.axis == "z"
				then node(s.at, s.from, "deadend", s.name)
				else node(s.from, s.at, "deadend", s.name)
			table.insert(list, 1, { t = s.from, id = id })
		end
		if s.to - last > s.width then
			local id = if s.axis == "z"
				then node(s.at, s.to, "deadend", s.name)
				else node(s.to, s.at, "deadend", s.name)
			table.insert(list, { t = s.to, id = id })
		end
		for i = 1, #list - 1 do
			edge(list[i].id, list[i + 1].id, s.rank, s.name)
		end
	end
	-- where each node STANDS (px, pz): its plan place, carried by the twist when the town is bent - an edge is as
	-- long as the walk between where its ends stand
	for _, nd in nodes do
		nd.px, nd.pz = nd.x, nd.z
		if plan.bent then
			nd.px, nd.pz = plan.bent.warp(nd.x, nd.z)
		end
	end
	if plan.bent then
		for _, ed in edges do
			local a, b = nodes[ed.a], nodes[ed.b]
			ed.length = math.sqrt((a.px - b.px) ^ 2 + (a.pz - b.pz) ^ 2)
		end
	end
	return { nodes = nodes, edges = edges, square = square }
end

-- a street's middle line as the town stands: points every `every` studs from its `from` to its `to` (two points
-- when the town is straight)
function TownMetrics.streetLine(plan: any, st: any, every: number?): { { number } }
	local out = {}
	local n = if plan.bent then math.max(1, math.ceil((st.to - st.from) / (every or 8))) else 1
	for i = 0, n do
		local t = st.from + (st.to - st.from) * i / n
		local x, z = if st.axis == "z" then st.at else t, if st.axis == "z" then t else st.at
		if plan.bent then
			x, z = plan.bent.warp(x, z)
		end
		table.insert(out, { x, z })
	end
	return out
end

-- the longest stretch of a line of points you can see along: its ends no farther apart than the line strays
-- `slack` from the straight between them
function TownMetrics.straightRun(line: { { number } }, slack: number): (number, number, number)
	local best, from, to = 0, 1, 1
	for i = 1, #line - 1 do
		for j = #line, i + 1, -1 do
			local ok = true
			for m = i + 1, j - 1 do
				if pointSeg(line[m][1], line[m][2], line[i], line[j]) > slack then
					ok = false
					break
				end
			end
			if ok then
				local len = math.sqrt((line[j][1] - line[i][1]) ^ 2 + (line[j][2] - line[i][2]) ^ 2)
				if len > best then
					best, from, to = len, i, j
				end
				break
			end
		end
	end
	return best, from, to
end

-- from where the LANDMARK is seen: its front's middle from the main gate, and from how much of the main street
-- (a line of sight no other house's lot stands in). nil when the plan has no landmark or no main street.
function TownMetrics.landmarkSight(plan: any): any?
	local landmark, street = nil, nil
	for _, lot in plan.lots do
		if lot.landmark then
			landmark = lot
		end
	end
	for _, st in plan.streets do
		if st.gate == plan.mainGate and st.rank == "main" then
			street = st
		end
	end
	if not landmark or not street then
		return nil
	end
	local q = TownBend.lotQuad(plan, landmark)
	local EDGE = { N = { 1, 2 }, E = { 2, 3 }, S = { 3, 4 }, W = { 4, 1 } }
	local e = EDGE[landmark.front]
	local target = { (q[e[1]][1] + q[e[2]][1]) / 2, (q[e[1]][2] + q[e[2]][2]) / 2 }
	-- (a hair off the front, so the landmark's own lot is never in the way of its own face)
	local mx, mz = (q[1][1] + q[3][1]) / 2, (q[1][2] + q[3][2]) / 2
	local off = math.sqrt((target[1] - mx) ^ 2 + (target[2] - mz) ^ 2)
	target = { target[1] + (target[1] - mx) / off * 0.5, target[2] + (target[2] - mz) / off * 0.5 }
	local others = {}
	for _, lot in plan.lots do
		if lot ~= landmark then
			table.insert(others, TownBend.lotQuad(plan, lot))
		end
	end
	local function seen(from: { number }): boolean
		for _, quad in others do
			if TownGeom.segmentHits(from, target, quad) then
				return false
			end
		end
		return true
	end
	local line = TownMetrics.streetLine(plan, street, 8)
	if not plan.bent then -- (a straight street is two points: walk it in steps all the same)
		line = {}
		local n = math.max(1, math.ceil((street.to - street.from) / 8))
		for i = 0, n do
			local t = street.from + (street.to - street.from) * i / n
			table.insert(line, if street.axis == "z" then { street.at, t } else { t, street.at })
		end
	end
	-- the gate's end of the street is the one farther from the square
	local S: Rect = plan.square
	local sx, sz = (S.x0 + S.x1) / 2, (S.z0 + S.z1) / 2
	local function far(pt: { number }): number
		return (pt[1] - sx) ^ 2 + (pt[2] - sz) ^ 2
	end
	local gate = if far(line[1]) > far(line[#line]) then line[1] else line[#line]
	local count = 0
	for _, pt in line do
		if seen(pt) then
			count += 1
		end
	end
	return { fromGate = seen(gate), share = count / #line }
end

function TownMetrics.measure(plan: any): any
	local g = TownMetrics.graph(plan)
	local n, e = #g.nodes, #g.edges
	-- components (union-find) and the loops a walker can make: E - N + C
	local parent = {}
	for i = 1, n do
		parent[i] = i
	end
	local function find(i: number): number
		while parent[i] ~= i do
			parent[i] = parent[parent[i]]
			i = parent[i]
		end
		return i
	end
	for _, ed in g.edges do
		parent[find(ed.a)] = find(ed.b)
	end
	local comps = 0
	for i = 1, n do
		if find(i) == i then
			comps += 1
		end
	end
	local tees, crossings, dead = 0, 0, 0
	for _, nd in g.nodes do
		if nd.kind == "deadend" then
			dead += 1
		elseif nd.kind == "junction" then
			if nd.degree == 3 then
				tees += 1
			elseif nd.degree >= 4 then
				crossings += 1
			end
		end
	end
	-- the walk from the square to everywhere (Dijkstra over a few dozen nodes)
	local dist = table.create(n, math.huge)
	local done = table.create(n, false)
	dist[g.square] = 0
	local adj: { { { to: number, len: number } } } = {}
	for i = 1, n do
		adj[i] = {}
	end
	for _, ed in g.edges do
		table.insert(adj[ed.a], { to = ed.b, len = ed.length })
		table.insert(adj[ed.b], { to = ed.a, len = ed.length })
	end
	for _ = 1, n do
		local best, at = math.huge, 0
		for i = 1, n do
			if not done[i] and dist[i] < best then
				best, at = dist[i], i
			end
		end
		if at == 0 then
			break
		end
		done[at] = true
		for _, link in adj[at] do
			if dist[at] + link.len < dist[link.to] then
				dist[link.to] = dist[at] + link.len
			end
		end
	end
	local walks, farthest, cut = {}, 0, 0
	for i, nd in g.nodes do
		if dist[i] == math.huge then
			cut += 1
		else
			farthest = math.max(farthest, dist[i])
			if nd.kind == "gate" then
				table.insert(walks, { gate = nd.name, studs = dist[i], seconds = dist[i] / TownMetrics.SPEED })
			end
		end
	end
	-- the longest straight view down one street between houses, and whether a house front ends it (open = it runs
	-- out of the town: by a gate, or - with no wall street - off the edge). The wall street itself is left out.
	local A: Rect = plan.area
	local vista = { length = 0, street = "", closed = true }
	local byRank: { [string]: { count: number, length: number } } = {}
	for _, s in plan.streets do
		local len = s.to - s.from
		local r = byRank[s.rank] or { count = 0, length = 0 }
		r.count += 1
		r.length += len
		byRank[s.rank] = r
		local out = if s.axis == "z"
			then (math.abs(s.from - A.z0) < 0.01 or math.abs(s.to - A.z1) < 0.01)
			else (math.abs(s.from - A.x0) < 0.01 or math.abs(s.to - A.x1) < 0.01)
		if plan.bent then
			local line = TownMetrics.streetLine(plan, s, 8)
			local run, i, j = TownMetrics.straightRun(line, s.width / 2)
			len = run
			local outFrom = math.abs(s.from - (if s.axis == "z" then A.z0 else A.x0)) < 0.01
			local outTo = math.abs(s.to - (if s.axis == "z" then A.z1 else A.x1)) < 0.01
			out = (outFrom and i == 1) or (outTo and j == #line)
		end
		if s.name:sub(1, 11) ~= "Wall street" and len > vista.length then
			vista = { length = len, street = s.name, closed = not out }
		end
	end
	local seen, typeCount = {}, 0
	for _, lot in plan.lots do
		if lot.type and not seen[lot.type] then
			seen[lot.type] = true
			typeCount += 1
		end
	end
	local squarePerimeter = 2 * ((plan.square.x1 - plan.square.x0) + (plan.square.z1 - plan.square.z0))
	local mouths = 0
	for _, s in plan.streets do
		if touch(TownGeom.strip(s), plan.square, 0.5) then
			mouths += s.width
		end
	end
	return {
		nodes = n,
		edges = e,
		parts = comps,
		loops = e - n + comps,
		tees = tees,
		crossings = crossings,
		deadEnds = dead,
		cutOff = cut,
		walks = walks,
		farthestSeconds = farthest / TownMetrics.SPEED,
		vista = vista,
		streets = byRank,
		blocks = #plan.blocks,
		lots = #plan.lots,
		types = typeCount,
		frontageBuilt = if plan.frontage.total > 0 then plan.frontage.built / plan.frontage.total else 0,
		squareClosed = if squarePerimeter > 0 then 1 - mouths / squarePerimeter else 0,
		bend = plan.bend or 0,
		wider = if plan.bent then plan.bent.wider else nil,
		landmarkSeen = TownMetrics.landmarkSight(plan),
		graph = g,
	}
end

-- one line a session can read the layout by
function TownMetrics.summary(_plan: any, m: any): string
	local walk = {}
	for _, w in m.walks do
		table.insert(walk, `{w.gate} {math.floor(w.seconds + 0.5)} s`)
	end
	return `{m.lots} house(s) of {m.types} type(s) in {m.blocks} block(s); {m.loops} loop(s), {m.deadEnds} dead end(s), {m.tees} T-junction(s), {m.crossings} crossing(s); square {math.floor(
		m.squareClosed * 100 + 0.5
	)}% walled; gate to square: {if #walk > 0 then table.concat(walk, ", ") else "no gate reaches it"}; longest straight view {math.floor(
		m.vista.length + 0.5
	)} studs ({m.vista.street}, {if m.vista.closed then "ends inside the town" else "runs out of a gate"}){if (
			m.bend or 0
		) > 0
		then `; streets bent {m.bend} degrees round the square`
		else ""}`
end

return TownMetrics
