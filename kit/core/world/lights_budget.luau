-- lights_budget.luau — shadow-casting light selection and spatial density budgeting.
-- Pure Luau: selects which lights cast shadows via WorldLight.pick and verifies density within SHADOW_REACH.
local WorldLight = require("../../lib/worldlight")

local LightsBudget = {}

-- Lights that cast shadows near one another (cap <= 16-24 active): within SHADOW_REACH studs of any one,
-- more than SHADOW_WARN is a warning, more than SHADOW_MAX an error.
LightsBudget.SHADOW_REACH = 120
LightsBudget.SHADOW_WARN = 16
LightsBudget.SHADOW_MAX = 24

-- Apply blueprint-level "shadows": "auto" | { most: number } selection across lights without explicit shadows flag.
function LightsBudget.applyShadowPlan(
	bp: any,
	parts: { any },
	err: (string, string) -> (),
	reach: number?,
	maxAllowed: number?
): any?
	if bp.shadows == nil then
		return nil
	end
	local shadowReach = reach or LightsBudget.SHADOW_REACH
	local shadowMax = maxAllowed or LightsBudget.SHADOW_MAX
	local most = if bp.shadows == "auto"
		then WorldLight.MOST
		elseif type(bp.shadows) == "table" and type(bp.shadows.most) == "number" then bp.shadows.most
		else nil
	if most == nil or most ~= most or most < 0 or most > shadowMax then
		err(
			"shadows",
			`"shadows" is "auto" or \{ "most": 0..{shadowMax} } (lamps casting shadows within {shadowReach} studs of one)`
		)
		return nil
	end
	local lamps, owners = {}, {}
	for _, p in parts do
		for _, c in p.children or {} do
			if c.kind == "light" and type(c.spec) == "table" and c.spec.shadows == nil then
				table.insert(lamps, {
					x = p.pos[1],
					z = p.pos[3],
					range = c.spec.range or 16,
					brightness = c.spec.brightness or 2,
				})
				table.insert(owners, c)
			end
		end
	end
	local chosen = WorldLight.pick(lamps, most, shadowReach)
	local on = {}
	for _, idx in chosen do
		on[idx] = true
	end
	for idx, c in owners do
		c.spec = table.clone(c.spec) -- (a palette's or a recipe's table is shared: never written on)
		c.spec.shadows = on[idx] == true
	end
	return {
		lamps = #lamps,
		casters = #chosen,
		worst = WorldLight.worst(lamps, chosen, shadowReach),
		most = most,
	}
end

-- Check shadow-casting light density within `reach` studs of any shadow caster; warn > warnAt, err > maxAt.
function LightsBudget.checkShadowDensity(
	parts: { any },
	err: (string, string) -> (),
	warn: (string, string) -> (),
	reach: number?,
	warnAt: number?,
	maxAt: number?
): { worst: number, count: number, at: any? }
	local shadowReach = reach or LightsBudget.SHADOW_REACH
	local shadowWarn = warnAt or LightsBudget.SHADOW_WARN
	local shadowMax = maxAt or LightsBudget.SHADOW_MAX
	local shadowed = {}
	for _, p in parts do
		for _, c in p.children or {} do
			if c.kind == "light" and type(c.spec) == "table" and c.spec.shadows == true then
				table.insert(shadowed, { p = p, x = p.pos[1], z = p.pos[3] })
			end
		end
	end
	local worst, at = 0, nil
	local r2 = shadowReach * shadowReach
	for _, a in shadowed do
		local n = 0
		for _, b in shadowed do
			if (a.x - b.x) ^ 2 + (a.z - b.z) ^ 2 <= r2 then
				n += 1
			end
		end
		if n > worst then
			worst, at = n, a
		end
	end
	if at and worst > shadowWarn then
		local say = if worst > shadowMax then err else warn
		say(
			at.p.name,
			`{worst} lights that cast shadows within {shadowReach} studs of the one near ({math.floor(at.x)}, {math.floor(
				at.z
			)}) - at most {if worst > shadowMax then shadowMax else shadowWarn} (each renders the scene again): give the rest "shadows": false`
		)
	end
	return { worst = worst, count = #shadowed, at = at }
end

-- Run both shadow selection and density budgeting in sequence, returning the shadow plan record (if any).
function LightsBudget.applyAndCheck(
	bp: any,
	parts: { any },
	err: (string, string) -> (),
	warn: (string, string) -> (),
	reach: number?,
	warnAt: number?,
	maxAt: number?
): any?
	local shadowPlan = LightsBudget.applyShadowPlan(bp, parts, err, reach, maxAt)
	LightsBudget.checkShadowDensity(parts, err, warn, reach, warnAt, maxAt)
	return shadowPlan
end

return LightsBudget
