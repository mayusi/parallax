--!strict
-- gates.luau — pure engine-agnostic static UI gate evaluators:
-- banned_components word-splitting & node-type matching, typed-hero evidence validation,
-- typography hierarchy & scale proximity checks, touch-target & text-size floor checks,
-- WCAG contrast checks, photosensitivity flash counting, composition & AI-tell checks,
-- and component schema validation helpers.

local Tokens = require("./tokens")

local Gates = {}

export type GateIssue = { path: string, message: string, severity: string }

Gates.FLASH_LIMIT = 3

Gates.SKILL_STATES = {
	locked = true,
	available = true,
	unlocked = true,
	maxed = true,
} :: { [string]: boolean }

-- Photosensitivity (WCAG 2.3.1): worst-case flashes in any 1-second window
function Gates.eventsPerSecond(gap: number): number
	if gap <= 0 then
		return math.huge
	end
	return math.floor(1 / gap + 1e-9) + 1
end

function Gates.flashCount(kind: string, v: { [string]: number }): (number, string?)
	if kind == "shimmer" or kind == "ping" then
		return Gates.eventsPerSecond(v.period or 0), "a longer period (>= 0.34 s)"
	elseif kind == "split" then
		return Gates.eventsPerSecond(0.7 * (v.every or 0) + (v.dur or 0)),
			"a longer every (the runtime waits 0.7..1.3 x every)"
	elseif kind == "flicker" then
		local dips = math.ceil(math.ceil(30 * (v.dur or 0) - 1e-9) / 2)
		local bursts = Gates.eventsPerSecond(0.6 * (v.every or 0) + (v.dur or 0))
		return math.min(15, bursts * math.max(1, dips)),
			"a shorter dur (<= 0.2 s: at most 3 dips a burst) or a longer every"
	end
	return 0, nil
end

function Gates.loopFlashCount(kind: string, speed: number): number
	if kind == "glint" then
		return Gates.eventsPerSecond(3 / math.max(speed, 1e-6))
	end
	return 0
end

-- Component schema validation (Combat Feedback Kit + v10 AAA UI Archetypes) -> { { field, message } }
function Gates.componentProblems(n: any): { { string } }
	local out: { { string } } = {}
	if type(n) ~= "table" then
		return out
	end
	if n.type == "marker" then
		local s = if type(n.size) == "table" then n.size[1] else (n.size or 44)
		local m = n.margin
		if m ~= nil then
			if type(m) ~= "number" then
				table.insert(
					out,
					{ "margin", "margin is the pixels a pinned marker keeps from the screen edge (a number)" }
				)
			elseif type(s) == "number" and m < s then
				table.insert(out, {
					"margin",
					`a pinned marker hangs off the screen edge: margin {m} px is under its own half-size {s} px (the pin and its arrow); use margin >= {s}`,
				})
			elseif m >= 195 then
				table.insert(out, {
					"margin",
					`margin {m} px leaves the pinned marker nowhere to travel on a phone (390 px tall: half is 195)`,
				})
			end
		end
	elseif n.type == "ladder" then
		if n.rungs ~= nil then
			local ok = type(n.rungs) == "table" and #n.rungs >= 1 and #n.rungs <= 12
			if ok then
				for _, r in n.rungs do
					if type(r) ~= "string" or string.match(r, "^%s*$") then
						ok = false
					end
				end
			end
			if not ok then
				table.insert(out, {
					"rungs",
					'rungs are 1-12 words for 2, 3 ... kills in a chain (the identity\'s own: ["Double", "Triple"]), none empty',
				})
			end
		end
		local max = n.max
		if max ~= nil and (type(max) ~= "number" or max ~= math.floor(max) or max < 1 or max > 6) then
			table.insert(out, { "max", "max is how many banners stack at once: a whole number 1-6" })
		end
		for _, k in { "killWindow", "hitWindow" } do
			local v = n[k]
			if v ~= nil and (type(v) ~= "number" or v < 0.5 or v > 10) then
				table.insert(out, { k, `{k} is the seconds a chain stays open: 0.5-10` })
			end
		end
		local step = n.hitStep
		if step ~= nil and (type(step) ~= "number" or step ~= math.floor(step) or step < 2) then
			table.insert(out, { "hitStep", "hitStep is a whole number >= 2 (a combo banner every hitStep hits)" })
		end
	elseif n.type == "tooltip" then
		if n.drag ~= nil and type(n.drag) ~= "boolean" then
			table.insert(out, { "drag", "drag is true (the player can pull a held tooltip aside) or false" })
		end
	elseif n.type == "radial" then
		if type(n.slices) ~= "table" or #n.slices < 2 or #n.slices > 12 then
			table.insert(out, {
				"slices",
				"radial requires 2..12 slices: [{ name, label?, icon?, color? }, ...]",
			})
		else
			for i, s in n.slices do
				if
					type(s) ~= "table"
					or ((type(s.name) ~= "string" or s.name == "") and (type(s.label) ~= "string" or s.label == ""))
				then
					table.insert(out, { `slices[{i}]`, "each radial slice needs a non-empty name or label" })
				end
			end
			if n.active ~= nil then
				if
					type(n.active) ~= "number"
					or n.active ~= math.floor(n.active)
					or n.active < 1
					or n.active > #n.slices
				then
					table.insert(out, { "active", `active must be a slice index 1..{#n.slices}` })
				end
			end
		end
		if n.radius ~= nil and (type(n.radius) ~= "number" or n.radius <= 0) then
			table.insert(out, { "radius", "radius must be a positive number of pixels" })
		end
		if n.innerRadius ~= nil then
			local rad = if type(n.radius) == "number" and n.radius > 0 then n.radius else 120
			if type(n.innerRadius) ~= "number" or n.innerRadius < 0 or n.innerRadius >= rad then
				table.insert(out, { "innerRadius", `innerRadius must be a number in [0, {rad})` })
			end
		end
	elseif n.type == "skilltree" then
		local nodeIds: { [string]: boolean } = {}
		if type(n.nodes) ~= "table" or #n.nodes < 1 then
			table.insert(out, { "nodes", "skilltree requires at least 1 node: [{ id, pos: [x, y], ... }]" })
		else
			for i, nd in n.nodes do
				if type(nd) ~= "table" or type(nd.id) ~= "string" or not string.match(nd.id, "^[%w_]+$") then
					table.insert(out, { `nodes[{i}].id`, "each skilltree node needs an alphanumeric/_ id" })
				elseif nodeIds[nd.id] then
					table.insert(out, { `nodes[{i}].id`, `duplicate skilltree node id "{nd.id}"` })
				else
					nodeIds[nd.id] = true
				end
				if
					type(nd) ~= "table"
					or type(nd.pos) ~= "table"
					or type(nd.pos[1]) ~= "number"
					or type(nd.pos[2]) ~= "number"
				then
					table.insert(out, { `nodes[{i}].pos`, "each skilltree node needs pos: [x, y] in pixels" })
				end
				if type(nd) == "table" and nd.state ~= nil and not Gates.SKILL_STATES[nd.state] then
					table.insert(
						out,
						{ `nodes[{i}].state`, "skilltree node state must be locked | available | unlocked | maxed" }
					)
				end
			end
		end
		if n.edges ~= nil then
			if type(n.edges) ~= "table" then
				table.insert(out, { "edges", "edges must be a list of [fromId, toId] pairs" })
			else
				for i, e in n.edges do
					if type(e) ~= "table" or type(e[1]) ~= "string" or type(e[2]) ~= "string" then
						table.insert(out, { `edges[{i}]`, "each edge must be [fromId, toId]" })
					else
						if not nodeIds[e[1]] then
							table.insert(out, { `edges[{i}]`, `edge references unknown node id "{e[1]}"` })
						end
						if not nodeIds[e[2]] then
							table.insert(out, { `edges[{i}]`, `edge references unknown node id "{e[2]}"` })
						end
					end
				end
			end
		end
		if n.panZoom ~= nil and type(n.panZoom) ~= "boolean" then
			table.insert(out, { "panZoom", "panZoom must be true or false" })
		end
	elseif n.type == "card" then
		if n.layers ~= nil and type(n.layers) ~= "table" then
			table.insert(out, { "layers", "card layers must be an object { bg?, mid?, fg?, foil?, frame? }" })
		end
		if n.maxTilt ~= nil and (type(n.maxTilt) ~= "number" or n.maxTilt < 0 or n.maxTilt > 45) then
			table.insert(out, { "maxTilt", "maxTilt must be a number in 0..45 degrees" })
		end
		if n.parallax ~= nil and (type(n.parallax) ~= "number" or n.parallax < 0 or n.parallax > 60) then
			table.insert(out, { "parallax", "parallax must be a number in 0..60 px" })
		end
	elseif n.type == "drum" then
		if
			n.digits ~= nil
			and (type(n.digits) ~= "number" or n.digits ~= math.floor(n.digits) or n.digits < 1 or n.digits > 12)
		then
			table.insert(out, { "digits", "drum digits must be a whole number 1..12" })
		end
		if n.value ~= nil and type(n.value) ~= "number" then
			table.insert(out, { "value", "drum value must be a number" })
		end
		if n.format ~= nil and (type(n.format) ~= "string" or n.format == "") then
			table.insert(out, { "format", 'drum format must be a non-empty pattern string (e.g. "0000")' })
		end
		if n.suffix ~= nil and type(n.suffix) ~= "string" then
			table.insert(out, { "suffix", "drum suffix must be a string" })
		end
	elseif n.type == "slider" then
		local lo = if n.min ~= nil then n.min else 0
		local hi = if n.max ~= nil then n.max else 100
		if type(lo) ~= "number" then
			table.insert(out, { "min", "slider min must be a number" })
		end
		if type(hi) ~= "number" then
			table.insert(out, { "max", "slider max must be a number" })
		end
		if type(lo) == "number" and type(hi) == "number" and lo >= hi then
			table.insert(out, { "max", `slider max ({hi}) must be greater than min ({lo})` })
		end
		if n.value ~= nil and type(n.value) ~= "number" then
			table.insert(out, { "value", "slider value must be a number" })
		end
		if n.step ~= nil and (type(n.step) ~= "number" or n.step <= 0) then
			table.insert(out, { "step", "slider step must be a number > 0" })
		end
		if n.axis ~= nil then
			local okAxis = n.axis == "x"
				or n.axis == "y"
				or (type(n.axis) == "table" and type(n.axis[1]) == "number" and type(n.axis[2]) == "number")
			if not okAxis then
				table.insert(out, { "axis", 'slider axis must be "x", "y", or [ax, ay]' })
			end
		end
	elseif n.type == "draggable" then
		if n.snapGroup ~= nil and type(n.snapGroup) ~= "string" then
			table.insert(out, { "snapGroup", "snapGroup must be a string" })
		end
	elseif n.type == "inspect3d" then
		if type(n.model) ~= "string" or n.model == "" then
			table.insert(out, { "model", 'inspect3d requires a non-empty "model" name (e.g. "celestial_sword")' })
		end
		if n.fov ~= nil and (type(n.fov) ~= "number" or n.fov < 10 or n.fov > 120) then
			table.insert(out, { "fov", "inspect3d fov must be a number 10..120 degrees" })
		end
		if n.orbit ~= nil and type(n.orbit) ~= "boolean" then
			table.insert(out, { "orbit", "inspect3d orbit must be true or false" })
		end
		if n.turntable ~= nil and (type(n.turntable) ~= "number" or n.turntable < -360 or n.turntable > 360) then
			table.insert(out, { "turntable", "inspect3d turntable speed must be -360..360 deg/s" })
		end
	end
	return out
end

-- Text size & readability floor check
function Gates.checkTextSize(path: string, textSize: any, internal: boolean, minText: number?): { GateIssue }
	local out: { GateIssue } = {}
	if type(textSize) ~= "number" or textSize < 8 or textSize > 240 then
		table.insert(out, {
			path = path .. ".textSize",
			message = "textSize must be 8..240 (over 100 draws TextScaled in its box: the engine caps TextSize at 100)",
			severity = "error",
		})
	elseif textSize < 12 then
		table.insert(out, {
			path = path .. ".textSize",
			message = `textSize {textSize} is unreadable on a phone — 14 is the floor for hints`,
			severity = "error",
		})
	elseif textSize < 14 then
		table.insert(out, {
			path = path .. ".textSize",
			message = `textSize {textSize} is hard to read on a phone — use ≥ 14`,
			severity = "warn",
		})
	elseif not internal and minText and textSize < minText then
		table.insert(out, {
			path = path .. ".textSize",
			message = `textSize {textSize} is under the identity's floor of {minText} (measured from its references: it must read from across the room)`,
			severity = "warn",
		})
	end
	return out
end

-- Touch-target height floor check (>= 44px WCAG/mobile target, or identity button floor)
function Gates.checkTouchTarget(path: string, heightAxis: { number }?, minButton: number?): { GateIssue }
	local out: { GateIssue } = {}
	if heightAxis and heightAxis[1] == 0 and heightAxis[2] < 44 then
		table.insert(out, {
			path = path,
			message = `button is {heightAxis[2]}px tall — touch targets should be ≥ 44px`,
			severity = "warn",
		})
	elseif heightAxis and heightAxis[1] == 0 and minButton and heightAxis[2] < minButton then
		table.insert(out, {
			path = path,
			message = `button is {heightAxis[2]}px tall — the identity's floor is {minButton}px`,
			severity = "warn",
		})
	end
	return out
end

-- Icon size floor check against identity minimums.icon
function Gates.checkIconFloor(path: string, widthAxis: { number }?, minIcon: number?): { GateIssue }
	local out: { GateIssue } = {}
	if minIcon and widthAxis and widthAxis[1] == 0 and widthAxis[2] < minIcon then
		table.insert(out, {
			path = path .. ".size",
			message = `icon is {widthAxis[2]}px — the identity's floor is {minIcon}px`,
			severity = "warn",
		})
	end
	return out
end

-- Text WCAG contrast check (error < 3:1, warn < 4.5:1, or missing outline over world)
function Gates.checkTextContrast(
	path: string,
	fg: { number },
	bg: { number }?,
	hasOutline: boolean,
	internal: boolean
): { GateIssue }
	local out: { GateIssue } = {}
	if bg and not hasOutline then
		local ratio = Tokens.contrast(fg, bg)
		local shown = math.floor(ratio * 10) / 10
		if ratio < 3 then
			table.insert(out, {
				path = path,
				message = `text contrast {shown}:1 is unreadable (need ≥ 4.5) — change textColor or color`,
				severity = "error",
			})
		elseif ratio < 4.5 then
			table.insert(out, {
				path = path,
				message = `text contrast {shown}:1 is below 4.5 (hard to read on phones)`,
				severity = "warn",
			})
		end
	elseif not bg and not hasOutline and not internal then
		table.insert(out, {
			path = path,
			message = 'text over the game world with no background: add "textOutline": "shadow" so it reads on any scene',
			severity = "warn",
		})
	end
	return out
end

-- WCAG 1.4.11 non-text contrast check for bar fills against tracks
function Gates.checkBarContrast(path: string, fillColors: { { number } }, trackColor: { number }): { GateIssue }
	local out: { GateIssue } = {}
	local worst = math.huge
	for _, c in fillColors do
		worst = math.min(worst, Tokens.contrast(c, trackColor))
	end
	if worst < 3 then
		table.insert(out, {
			path = path .. ".fill",
			message = `bar fill against its track is {math.floor(worst * 10) / 10}:1 - under the 3:1 a meter needs (WCAG 1.4.11 non-text contrast): darken the track, brighten the fill, or give it a frame`,
			severity = "warn",
		})
	end
	return out
end

-- Typography hierarchy (>= 1.3x span when >= 3 texts) and scale proximity (>= 1.12x steps on hero/aaa)
function Gates.checkTypeHierarchy(specName: string, quality: string, textSizes: { number }): { GateIssue }
	local out: { GateIssue } = {}
	local sorted = table.clone(textSizes)
	table.sort(sorted)
	if #sorted >= 3 then
		if sorted[#sorted] < sorted[1] * 1.3 then
			table.insert(out, {
				path = specName,
				message = `no type hierarchy: every text is {sorted[1]}–{sorted[#sorted]}px — give the most important thing a "role": "title" or "number"`,
				severity = "warn",
			})
		end
	end
	if (quality == "hero" or quality == "aaa") and #sorted >= 2 then
		local uniq: { number } = {}
		for _, v in sorted do
			if uniq[#uniq] ~= v then
				table.insert(uniq, v)
			end
		end
		local close: { string } = {}
		for i = 2, #uniq do
			if uniq[i] / uniq[i - 1] < 1.12 then
				table.insert(close, `{uniq[i - 1]}/{uniq[i]}px`)
			end
		end
		if #close > 0 then
			table.insert(out, {
				path = specName,
				message = `type sizes too close to read as two levels: {table.concat(close, ", ")} — make each step >= 1.2x or use one size`,
				severity = "warn",
			})
		end
	end
	return out
end

-- Typed-hero evidence validation: identity.typed_hero_evidence must begin with "<ref.image>:"
function Gates.hasTypedHeroEvidence(identity: any): boolean
	if type(identity) ~= "table" then
		return false
	end
	if type(identity.typed_hero_evidence) ~= "string" or type(identity.references) ~= "table" then
		return false
	end
	for _, r in identity.references do
		if
			type(r) == "table"
			and type(r.image) == "string"
			and r.image ~= ""
			and string.find(identity.typed_hero_evidence, r.image .. ":", 1, true) == 1
		then
			return true
		end
	end
	return false
end

-- Typed-hero gate: on hero/aaa screens the hero piece must be rendered/lettered/digit-set art
-- unless the identity provides valid `typed_hero_evidence` from its references.
function Gates.checkTypedHero(
	quality: string,
	specName: string,
	specHero: any,
	specFocus: any,
	identity: any,
	textNodes: { { path: string, size: number, typed: boolean? } },
	imageNodes: { string },
	numberNodes: { string }
): { GateIssue }
	local out: { GateIssue } = {}
	local heroPiece = if type(specHero) == "string" then specHero else specFocus
	if (quality == "hero" or quality == "aaa") and type(heroPiece) == "string" and heroPiece ~= "" then
		local function named(p: string): boolean
			return p == heroPiece or p == `{specName}.{heroPiece}`
		end
		local isArt = false
		for _, ip in imageNodes do
			isArt = isArt or named(ip)
		end
		for _, np in numberNodes do
			isArt = isArt or named(np)
		end
		local typedOk = Gates.hasTypedHeroEvidence(identity)
		if not isArt and not typedOk then
			for _, t in textNodes do
				if t.typed and named(t.path) then
					table.insert(out, {
						path = "spec." .. (if type(specHero) == "string" then "hero" else "focus"),
						message = `the hero piece {heroPiece} is a typed font glyph — on a hero screen it is made as art: "lettering" (kit ui letter), a rendered piece (kit ui render <identity>/<piece>) or a digit-set number ("type": "number"); type only the small numbers that change`,
						severity = "error",
					})
					break
				end
			end
		end
	end
	return out
end

-- Word boundary detector for node names: starts at camel hump, after run of capitals,
-- after non-alphanumeric (_/-/space), or at letter<->digit transitions.
function Gates.wordStarts(name: string): { [number]: boolean }
	local starts: { [number]: boolean } = { [1] = true }
	for i = 2, #name do
		local a, b, c = string.sub(name, i - 1, i - 1), string.sub(name, i, i), string.sub(name, i + 1, i + 1)
		local upper = string.match(b, "%u") ~= nil
		if
			(upper and string.match(a, "[%l%d]"))
			or (upper and string.match(a, "%u") and string.match(c, "%l"))
			or (string.match(b, "%w") and not string.match(a, "%w"))
			or (string.match(b, "%d") and string.match(a, "%a"))
			or (string.match(b, "%a") and string.match(a, "%d"))
		then
			starts[i] = true
		end
	end
	return starts
end

-- Case-insensitive substring match confined within a single word of `name`
function Gates.banHit(name: string, word: string): boolean
	local lname, lword = string.lower(name), string.lower(word)
	if lword == "" then
		return false
	end
	local starts = Gates.wordStarts(name)
	local init = 1
	while true do
		local s, e = string.find(lname, lword, init, true)
		if not s or not e then
			return false
		end
		local crosses = false
		for k = s + 1, e do
			if starts[k] then
				crosses = true
				break
			end
		end
		if not crosses then
			return true
		end
		init = s + 1
	end
end

-- Arcade-ban gate: evaluates both component type matches and single-word node name matches
function Gates.checkBannedComponents(
	identity: any,
	specName: string?,
	specIdentity: any,
	seenComponents: { [string]: string },
	seenNodeNames: { { path: string, name: string } }
): { GateIssue }
	local out: { GateIssue } = {}
	if type(identity) ~= "table" or type(identity.banned_components) ~= "table" then
		return out
	end
	local banned: { [string]: boolean } = {}
	for _, t in identity.banned_components do
		if type(t) == "string" then
			banned[t] = true
		end
	end
	local grandfather: { [string]: boolean } = {}
	for _, n in
		(type(identity.banned_components_grandfather) == "table" and identity.banned_components_grandfather) or {}
	do
		if type(n) == "string" then
			grandfather[n] = true
		end
	end
	local severity = if grandfather[specName or ""] == true then "warn" else "error"
	-- (1) type-based check
	for compType, firstPath in seenComponents do
		if banned[compType] then
			table.insert(out, {
				path = firstPath,
				message = `banned_component "{compType}" at {firstPath}: the identity "{tostring(specIdentity)}" bans this component (realistic HUDs report only what the player cannot feel — the arcade checklist is the absence)`,
				severity = severity,
			})
		end
	end
	-- (2) name-based check
	for _, entry in seenNodeNames do
		for word in banned do
			if Gates.banHit(entry.name, word) then
				table.insert(out, {
					path = entry.path,
					message = `banned_component "{word}" at {entry.path}: node name "{entry.name}" contains a banned word — the identity "{tostring(
						specIdentity
					)}" bans this component (realistic HUDs report only what the player cannot feel — the arcade checklist is the absence)`,
					severity = severity,
				})
				break
			end
		end
	end
	return out
end

-- Identity composition rules gate: lean, overlap, accent share, hero_biggest
function Gates.checkComposition(
	specName: string,
	quality: string,
	specHero: any,
	specFocus: any,
	themeAccent: any,
	rules: any,
	topBlocks: {
		{
			path: string,
			x0: number,
			y0: number,
			x1: number,
			y1: number,
			rot: number,
			full: boolean,
		}
	},
	accentArea: number,
	imageAreas: { { path: string, area: number } }
): { GateIssue }
	local out: { GateIssue } = {}
	if type(rules) ~= "table" or quality == "prop" then
		return out
	end
	local blocks = {}
	for _, b in topBlocks do
		if not b.full then
			table.insert(blocks, b)
		end
	end
	local leanMin = tonumber(rules.lean_min)
	if leanMin and #blocks > 0 then
		local leaning = 0
		for _, b in blocks do
			if math.abs(b.rot) >= leanMin then
				leaning += 1
			end
		end
		local want = tonumber(rules.lean_share) or 0.6
		if leaning / #blocks < want then
			table.insert(out, {
				path = specName,
				message = `composition: {leaning} of {#blocks} top blocks lean {leanMin}° or more (the identity's rule: {math.floor(
					want * 100
				)}% do — "nothing level"); rotate the level ones`,
				severity = "warn",
			})
		end
	end
	if rules.overlap and #blocks > 1 then
		local alone = {}
		for i, b in blocks do
			local touches = false
			for j, o in blocks do
				if i ~= j and b.x0 < o.x1 and o.x0 < b.x1 and b.y0 < o.y1 and o.y0 < b.y1 then
					touches = true
				end
			end
			if not touches then
				table.insert(alone, b.path)
			end
		end
		if #alone > 0 then
			table.insert(out, {
				path = specName,
				message = `composition: {#alone} top block(s) touch nothing ({table.concat(alone, ", ")}) — the identity's rule: every block overlaps a neighbour ("nothing alone")`,
				severity = "warn",
			})
		end
	end
	if type(rules.accent_share) == "table" and themeAccent then
		local share = math.min(1, accentArea / (1920 * 1080))
		local lo, hi = tonumber(rules.accent_share[1]) or 0, tonumber(rules.accent_share[2]) or 1
		if share < lo or share > hi then
			table.insert(out, {
				path = specName,
				message = `composition: the accent paints about {math.floor(share * 100)}% of the screen (absolute-px nodes); the references measure {math.floor(
					lo * 100
				)}-{math.floor(hi * 100)}% — {if share > hi
					then "it is the background, not the accent: cut the field back"
					else "it is too shy: give the hero its field"}`,
				severity = "warn",
			})
		end
	end
	local heroPath = if type(specHero) == "string" then specHero else specFocus
	if rules.hero_biggest and type(heroPath) == "string" and #imageAreas > 1 then
		local heroArea: number?, biggest = nil, imageAreas[1]
		local function isHero(p: string): boolean
			return p == heroPath or string.sub(p, -(#heroPath + 1)) == "." .. heroPath
		end
		for _, ia in imageAreas do
			if isHero(ia.path) then
				heroArea = ia.area
			end
			if ia.area > biggest.area then
				biggest = ia
			end
		end
		if heroArea and biggest.area > heroArea * 1.15 and not isHero(biggest.path) then
			table.insert(out, {
				path = specName,
				message = `composition: the biggest picture (painted area) is {biggest.path}, not the hero {heroPath} — the identity's rule: the hero piece is the biggest (name "hero" in the spec if the focus is not the hero)`,
				severity = "warn",
			})
		elseif not heroArea and type(specHero) == "string" then
			table.insert(out, {
				path = specName,
				message = `composition: "hero": "{specHero}" is not a picture of this screen`,
				severity = "warn",
			})
		end
	end
	return out
end

-- AI-tell gates: indigo/purple default accent, uniform corner radii, simultaneous menu enters
function Gates.checkAiTellAccent(specName: string, themeAccent: any, identity: any): { GateIssue }
	local out: { GateIssue } = {}
	local accent = if type(themeAccent) == "string" then Tokens.hex(themeAccent) else nil
	if accent and Tokens.isAiTellAccent(accent) and not Tokens.hasAccentEvidence(identity) then
		table.insert(out, {
			path = specName,
			message = `accent {themeAccent} is the indigo / purple every generated UI reaches for — take the palette from the references (identity "tokens"), not from habit`,
			severity = "warn",
		})
	end
	return out
end

function Gates.checkUniformRadii(specName: string, radiiUsed: { number }): { GateIssue }
	local out: { GateIssue } = {}
	if #radiiUsed >= 4 then
		local same = true
		for _, r in radiiUsed do
			if r ~= radiiUsed[1] then
				same = false
				break
			end
		end
		if same and radiiUsed[1] >= 6 then
			table.insert(out, {
				path = specName,
				message = `every corner is {radiiUsed[1]}px: one radius on everything is the template look — vary it by role (cards vs chips vs buttons) or use the identity's plates`,
				severity = "warn",
			})
		end
	end
	return out
end

function Gates.checkSimultaneousEnters(specName: string, kind: string, enterDelays: { number }): { GateIssue }
	local out: { GateIssue } = {}
	if kind == "menu" and #enterDelays >= 3 then
		local same = true
		for _, d in enterDelays do
			if d ~= enterDelays[1] then
				same = false
				break
			end
		end
		if same then
			table.insert(out, {
				path = specName,
				message = `{#enterDelays} things enter at the same instant — a choreographed menu arrives in order: "motion": \{"stagger": 0.06\} on their container, or a "delay" each`,
				severity = "warn",
			})
		end
	end
	return out
end

return Gates
