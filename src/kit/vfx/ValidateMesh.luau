-- ValidateMesh.luau — mesh, decal, crater, debris, and swarm layer checks for VfxValidate3.
local Schema = require("./ValidateSchema")
local VfxBounce = require("../VfxBounce")

local ValidateMesh = {}

function ValidateMesh.check(
	ctx: any,
	kind: string,
	p: string,
	el: any,
	meshKeys: { [string]: boolean },
	debrisKeys: { [string]: boolean }
)
	local err, warn, knownKeys = ctx.err, ctx.warn, ctx.knownKeys
	local isNum, isVec = ctx.isNum, ctx.isVec
	local seq, num, numOrVec, range, point, texture, colorSeq =
		ctx.seq, ctx.num, ctx.numOrVec, ctx.range, ctx.point, ctx.texture, ctx.colorSeq

	if kind == "mesh" then
		local allMeshKeys = table.clone(meshKeys)
		for k in Schema.V45_MESH_KEYS do
			allMeshKeys[k] = true
		end
		knownKeys(p, el, allMeshKeys)
		if el.forced ~= nil then
			if type(el.forced) ~= "table" then
				err(p .. ".forced", 'forced is a block: "forced": { "ref": 40, "keep": 1, "min": 0.25, "max": 4 }')
			else
				local f = el.forced
				for key in f do
					if key ~= "ref" and key ~= "keep" and key ~= "min" and key ~= "max" then
						err(`{p}.forced.{tostring(key)}`, "forced reads ref, keep, min and max")
					end
				end
				if f.ref == nil then
					err(p .. ".forced.ref", "ref is the distance (studs) at which the layer is the size it was made at")
				else
					num(1, 5000)(p .. ".forced.ref", f.ref)
				end
				if f.keep ~= nil then
					num(-1, 1)(p .. ".forced.keep", f.keep)
					if isNum(f.keep) and math.abs(f.keep) < 0.05 then
						err(p .. ".forced.keep", "a keep nearer 0 than 0.05 does nothing: drop forced")
					end
				end
				if f.min ~= nil then
					num(0.01, 1)(p .. ".forced.min", f.min)
				end
				if f.max ~= nil then
					num(1, 100)(p .. ".forced.max", f.max)
				end
				if f.min == 1 and f.max == 1 then
					err(p .. ".forced", "min 1 and max 1 hold the multiplier at 1: forced does nothing")
				end
			end
		end
		if el.shape == "seq" then
			local sp = el.params or {}
			if type(sp.seq) ~= "string" or sp.seq == "" then
				err(
					p .. ".params.seq",
					"a seq mesh names its baked sequence: params.seq (kit/vfx/meshseq.py -> assets/effects/seq/<name>.json)"
				)
			end
			if sp.fps ~= nil then
				num(1, 120)(p .. ".params.fps", sp.fps)
			end
		end
		if el.shell ~= nil and (type(el.shell) ~= "string" or el.shell == "") then
			err(p .. ".shell", "shell must be a non-empty static shell name")
		end
		if not Schema.MESH_SHAPES[el.shape or "ring"] then
			err(
				p .. ".shape",
				"shape: ring | disc | tube | crown | cone | sphere | torus | dome | spiral | arc | flame | tongue | bolt | spikes | cards | corona (runtime meshes) or Ball | Block | Cylinder"
			)
		end
		if not Schema.MESH_MATERIALS[el.material or "Neon"] then
			err(p .. ".material", "material: Neon | ForceField (glowing texture pattern) | Glass | SmoothPlastic")
		end
		local mtex = texture(p .. ".texture", el.texture)
		if el.flipbook ~= nil then
			local fb = el.flipbook
			if type(fb) ~= "table" or (fb.layout ~= nil and not Schema.GRIDS[fb.layout]) then
				err(p .. ".flipbook", 'flipbook is { "layout": "2x2" | "4x4" | "8x8", "fps": 16, "mode": "Loop" }')
			else
				num(1, 30)(p .. ".flipbook.fps", fb.fps or 24)
				if fb.mode ~= nil and fb.mode ~= "Loop" and fb.mode ~= "OneShot" then
					err(p .. ".flipbook.mode", "mode on a mesh: Loop | OneShot")
				end
				if fb.over ~= nil then
					local o = fb.over
					if
						type(o) ~= "table"
						or #o ~= 2
						or not isNum(o[1])
						or not isNum(o[2])
						or o[1] < 0
						or o[2] > 1
						or o[1] >= o[2]
					then
						err(p .. ".flipbook.over", "over is [start, end] of the layer's life: 0 <= start < end <= 1")
					elseif fb.mode ~= "OneShot" then
						err(
							p .. ".flipbook.over",
							'over needs "mode": "OneShot" (a looping sheet has no first and last cell)'
						)
					elseif el.surface == nil then
						err(
							p .. ".flipbook.over",
							'a sheet that breaks up needs "surface": 1 on its mesh: the game shows the alpha of a mesh texture only through a SurfaceAppearance'
						)
					end
				end
				local cells = Schema.GRIDS[fb.layout or "4x4"]
				if mtex and mtex.grid ~= nil and mtex.grid ~= cells then
					err(
						p .. ".flipbook.layout",
						`texture "{el.texture}" is a {tostring(mtex.grid)} grid, not {fb.layout or "4x4"}`
					)
				end
				if el.uvScroll ~= nil then
					err(p .. ".uvScroll", "a flipbook mesh steps its UVs cell by cell — drop uvScroll")
				end
			end
		end
		point(p .. ".point", el.point)
		point(p .. ".aim", el.aim)
		seq(p .. ".scale", el.scale or 1, numOrVec(0, 4096))
		if el.move ~= nil then
			seq(p .. ".move", el.move, numOrVec(-4096, 4096))
		end
		seq(p .. ".transparency", el.transparency, num(0, 1))
		colorSeq(p .. ".color", el.color)
		if el.uvScroll ~= nil and not (type(el.uvScroll) == "table" and #el.uvScroll == 2) then
			err(p .. ".uvScroll", "uvScroll is [u, v] texture repeats per second")
		end
		if el.surface ~= nil then
			if not (el.surface == true or (isNum(el.surface) and el.surface >= 0 and el.surface <= 50)) then
				err(
					p .. ".surface",
					"surface is true or the emissive strength 0-50 (the glow of the texture's lit texels)"
				)
			elseif not el.texture then
				err(
					p .. ".surface",
					"surface needs a texture (it becomes the SurfaceAppearance's colour, alpha and glow)"
				)
			end
		end
		if
			el.wobble ~= nil
			and not (
				type(el.wobble) == "table"
				and #el.wobble == 3
				and isNum(el.wobble[1])
				and isNum(el.wobble[2])
				and isNum(el.wobble[3])
			)
		then
			err(p .. ".wobble", "wobble is [amp studs, freq lobes round the axis, speed radians per second]")
		end
		if el.step ~= nil then
			num(1, 60)(p .. ".step", el.step)
		end
		if el.erode ~= nil then
			local e = el.erode
			local ok = type(e) == "table"
				and #e >= 2
				and isNum(e[1])
				and isNum(e[2])
				and e[1] >= 0
				and e[2] <= 1
				and e[1] < e[2]
				and (e[3] == nil or (isNum(e[3]) and e[3] > 0 and e[3] <= 1))
			if not ok then
				err(p .. ".erode", "erode is [start, end, soft?]: 0 <= start < end <= 1, soft in (0, 1]")
			elseif el.shape == "Ball" or el.shape == "Block" or el.shape == "Cylinder" then
				err(p .. ".erode", "erode needs a runtime mesh shape (a primitive part has no vertices to dissolve)")
			end
		end
		if el.shape == "crown" and type(el.params) == "table" and el.params.scallops ~= nil then
			local n = el.params.scallops
			if not isNum(n) or n < 0 or n % 1 ~= 0 then
				err(p .. ".params.scallops", "scallops is a whole number >= 0 (a fraction cracks the crown's seam)")
			end
		end
		if el.reflectance ~= nil then
			num(0, 1)(p .. ".reflectance", el.reflectance)
		end
		if el.roughness ~= nil then
			num(0, 1)(p .. ".roughness", el.roughness)
		end
		seq(p .. ".spin", el.spin, function(q: string, x: any)
			if not isVec(x) then
				err(q, "spin is [x, y, z] degrees per second (or keys [[u, [x, y, z]], ...] of that speed)")
			end
		end)
		if el.pivot == "base" and el.shape == "seq" then
			warn(
				p .. ".pivot",
				'pivot "base" on a mesh sequence is NOT the same place in the game and in the player: "origin" is (the file\'s own origin on the point)'
			)
		end
		if el.pivot == "origin" then
			if el.shape ~= "seq" then
				err(
					p .. ".pivot",
					'pivot "origin" is for a mesh sequence ("shape": "seq"): its file\'s own origin on the point'
				)
			end
		elseif el.pivot ~= nil and el.pivot ~= "base" and el.pivot ~= "center" then
			err(
				p .. ".pivot",
				"pivot: base (starts at its point, runs along +Y) | center | origin (a mesh sequence's own origin on its point)"
			)
		end
		if el.params ~= nil then
			if type(el.params) ~= "table" then
				err(p .. ".params", "params is an object of numbers (the shape's size settings)")
			else
				for k, v in el.params do
					local seqKey = (el.shape == "seq" or el.shape == "links")
						and (
							(k == "seq" and type(v) == "string")
							or (k == "loop" and type(v) == "boolean")
							or (el.shape == "links" and k == "twist90" and type(v) == "boolean")
						)
					if not isNum(v) and not seqKey then
						err(`{p}.params.{k}`, "shape params are numbers")
					end
				end
				for _, fk in { "fadeIn", "fadeOut", "fadeSides" } do
					if el.params[fk] ~= nil then
						warn(
							`{p}.params.{fk}`,
							`"{fk}" writes per-vertex alpha which Roblox ignores on runtime meshes (parity warning: use a textured SurfaceAppearance or dissolve sheet instead)`
						)
					end
				end
			end
		end
		if el.groundConform ~= nil and type(el.groundConform) ~= "boolean" then
			err(p .. ".groundConform", "groundConform is true or false (conform mesh path to ground geometry)")
		end
		if el.edgeFade ~= nil then
			num(0, 1)(p .. ".edgeFade", el.edgeFade)
		end
		if el.povTilt ~= nil then
			num(0, 1)(p .. ".povTilt", el.povTilt)
		end
		if el.tipFade ~= nil then
			num(0, 1)(p .. ".tipFade", el.tipFade)
		end
		if el.rootFade ~= nil then
			num(0, 1)(p .. ".rootFade", el.rootFade)
		end
		if el.fresnelFade ~= nil then
			num(0, 1)(p .. ".fresnelFade", el.fresnelFade)
		end
		if el.erodeEdge ~= nil then
			if type(el.erodeEdge) ~= "table" then
				err(p .. ".erodeEdge", "erodeEdge is { progress, width?, color?, intensity?, scale? }")
			else
				local ee = el.erodeEdge
				if ee.progress == nil then
					err(p .. ".erodeEdge.progress", "erodeEdge requires progress (0..1 or keyframe curve)")
				else
					seq(p .. ".erodeEdge.progress", ee.progress, num(0, 1))
				end
				if ee.width ~= nil then
					num(0.005, 0.5)(p .. ".erodeEdge.width", ee.width)
				end
				if ee.color ~= nil then
					ctx.color(p .. ".erodeEdge.color", ee.color)
				end
				if ee.intensity ~= nil then
					num(0, 20)(p .. ".erodeEdge.intensity", ee.intensity)
				end
				if ee.scale ~= nil then
					num(0.1, 64)(p .. ".erodeEdge.scale", ee.scale)
				end
			end
		end
		if el.iridescence ~= nil then
			if isNum(el.iridescence) then
				num(0, 1)(p .. ".iridescence", el.iridescence)
			elseif type(el.iridescence) == "table" then
				if el.iridescence.strength ~= nil then
					num(0, 1)(p .. ".iridescence.strength", el.iridescence.strength)
				end
				if el.iridescence.shift ~= nil then
					num(0, 10)(p .. ".iridescence.shift", el.iridescence.shift)
				end
			else
				err(p .. ".iridescence", "iridescence is 0..1 or { strength?, shift? }")
			end
		end
		if el.rimLight ~= nil then
			if type(el.rimLight) ~= "table" then
				err(p .. ".rimLight", "rimLight is { color?, power?, intensity? }")
			else
				local rl = el.rimLight
				if rl.color ~= nil then
					ctx.color(p .. ".rimLight.color", rl.color)
				end
				if rl.power ~= nil then
					num(0.1, 16)(p .. ".rimLight.power", rl.power)
				end
				if rl.intensity ~= nil then
					num(0, 10)(p .. ".rimLight.intensity", rl.intensity)
				end
			end
		end
		if el.normalTexture ~= nil then
			texture(p .. ".normalTexture", el.normalTexture)
		end
		if el.roughnessTexture ~= nil then
			texture(p .. ".roughnessTexture", el.roughnessTexture)
		end
		if el.uvDistort ~= nil then
			if type(el.uvDistort) ~= "table" then
				err(p .. ".uvDistort", "uvDistort is { map?, scroll?, strength?, scale? }")
			else
				local ud = el.uvDistort
				if ud.map ~= nil then
					texture(p .. ".uvDistort.map", ud.map)
				end
				if ud.scroll ~= nil then
					ctx.pair(p .. ".uvDistort.scroll", ud.scroll, -100, 100)
				end
				if ud.strength ~= nil then
					num(0, 4)(p .. ".uvDistort.strength", ud.strength)
				end
				if ud.scale ~= nil then
					num(0.05, 64)(p .. ".uvDistort.scale", ud.scale)
				end
			end
		end
		if el.colorRamp ~= nil then
			if type(el.colorRamp) ~= "table" or #el.colorRamp < 2 or #el.colorRamp > 8 then
				err(p .. ".colorRamp", "colorRamp is [[t, col], ...] with 2..8 stops")
			else
				for i, st in el.colorRamp do
					if type(st) ~= "table" or not isNum(st[1]) or st[1] < 0 or st[1] > 1 then
						err(`{p}.colorRamp[{i}]`, "each colorRamp stop is [t (0..1), color]")
					else
						ctx.color(`{p}.colorRamp[{i}][2]`, st[2])
					end
				end
			end
		end
		if el.alphaCutout ~= nil then
			if type(el.alphaCutout) ~= "table" then
				err(
					p .. ".alphaCutout",
					"alphaCutout is { progress?, edgeWidth?, edgeColor?, edgeIntensity?, scroll?, scale? }"
				)
			else
				local ac = el.alphaCutout
				if ac.progress ~= nil then
					seq(p .. ".alphaCutout.progress", ac.progress, num(0, 1))
				end
				if ac.edgeWidth ~= nil then
					num(0.005, 0.5)(p .. ".alphaCutout.edgeWidth", ac.edgeWidth)
				end
				if ac.edgeColor ~= nil then
					ctx.color(p .. ".alphaCutout.edgeColor", ac.edgeColor)
				end
				if ac.edgeIntensity ~= nil then
					num(0, 20)(p .. ".alphaCutout.edgeIntensity", ac.edgeIntensity)
				end
				if ac.scroll ~= nil then
					ctx.pair(p .. ".alphaCutout.scroll", ac.scroll, -100, 100)
				end
				if ac.scale ~= nil then
					num(0.05, 64)(p .. ".alphaCutout.scale", ac.scale)
				end
			end
		end
		if el.depthFade ~= nil then
			num(0, 100)(p .. ".depthFade", el.depthFade)
		end
		if el.refract ~= nil and type(el.refract) ~= "boolean" then
			if type(el.refract) ~= "table" then
				err(p .. ".refract", "refract is true/false or { strength?, scale?, scroll?, fresnel? }")
			else
				local rf = el.refract
				if rf.strength ~= nil then
					num(0, 4)(p .. ".refract.strength", rf.strength)
				end
				if rf.scale ~= nil then
					num(0.05, 64)(p .. ".refract.scale", rf.scale)
				end
				if rf.scroll ~= nil then
					ctx.pair(p .. ".refract.scroll", rf.scroll, -100, 100)
				end
				if rf.fresnel ~= nil then
					num(0, 10)(p .. ".refract.fresnel", rf.fresnel)
				end
			end
		end
		if el.spring ~= nil then
			if type(el.spring) ~= "table" then
				err(p .. ".spring", 'spring is { freq?, damp?, response?, target?: "scale"|"move"|"rotate"|"all" }')
			else
				local sp = el.spring
				if sp.freq ~= nil then
					num(0.1, 60)(p .. ".spring.freq", sp.freq)
				end
				if sp.damp ~= nil then
					num(0, 10)(p .. ".spring.damp", sp.damp)
				end
				if sp.response ~= nil then
					num(-10, 10)(p .. ".spring.response", sp.response)
				end
				if
					sp.target ~= nil
					and sp.target ~= "scale"
					and sp.target ~= "move"
					and sp.target ~= "rotate"
					and sp.target ~= "all"
				then
					err(p .. ".spring.target", 'spring.target must be "scale" | "move" | "rotate" | "all"')
				end
			end
		end
		if el.breathe ~= nil then
			if type(el.breathe) ~= "table" then
				err(p .. ".breathe", "breathe is { amp?, freq?, axis? }")
			else
				local br = el.breathe
				if br.amp ~= nil then
					num(0, 2)(p .. ".breathe.amp", br.amp)
				end
				if br.freq ~= nil then
					num(0.05, 30)(p .. ".breathe.freq", br.freq)
				end
				if br.axis ~= nil and not isVec(br.axis) then
					err(p .. ".breathe.axis", "breathe.axis is [x, y, z]")
				end
			end
		end
		if el.distortion ~= nil then
			ctx.checkDistortion(p, el.distortion)
		end
		if el.sweep ~= nil then
			if el.shape ~= "arc" then
				err(p .. ".sweep", "sweep draws an ARC along itself: shape must be arc")
			elseif el.wobble ~= nil then
				err(p .. ".sweep", "sweep and wobble both move the arc's vertices: use one")
			elseif type(el.sweep) ~= "table" or (el.sweep.head == nil and el.sweep.tail == nil) then
				err(
					p .. ".sweep",
					"sweep is { head: 0-1 curve, tail: 0-1 curve }: the part of the arc shown over the life"
				)
			else
				seq(p .. ".sweep.head", el.sweep.head, num(0, 1))
				seq(p .. ".sweep.tail", el.sweep.tail, num(0, 1))
			end
		end
	elseif kind == "decal" then
		texture(p .. ".texture", el.texture, true)
		point(p .. ".point", el.point)
		seq(p .. ".size", el.size or 10, numOrVec(0, 4096))
		if el.wrap ~= nil and el.wrap ~= true and el.wrap ~= false then
			if type(el.wrap) ~= "number" or el.wrap ~= math.floor(el.wrap) or el.wrap < 2 or el.wrap > 16 then
				err(p .. ".wrap", "wrap: true, or the cells a side of the draped mark (a whole number, 2 to 16)")
			end
		end
		if el.reach ~= nil and (type(el.reach) ~= "number" or el.reach <= 0 or el.reach > 64) then
			err(p .. ".reach", "reach: how far above and below the mark the ground is looked for (studs, up to 64)")
		end
		seq(p .. ".glow", el.glow, num(0, 50))
		seq(p .. ".transparency", el.transparency, num(0, 1))
		colorSeq(p .. ".color", el.color)
		if el.alignNormal ~= nil and type(el.alignNormal) ~= "boolean" then
			err(p .. ".alignNormal", "alignNormal is true or false (align mark to hit surface normal)")
		end
		if el.spin ~= nil then
			seq(p .. ".spin", el.spin, function(q: string, x: any)
				if not isNum(x) and not isVec(x) then
					err(q, "spin is deg/s, [x, y, z] deg/s, or a keyframed speed curve")
				end
			end)
		end
	elseif kind == "crater" then
		point(p .. ".point", el.point)
		num(0.5, 80)(p .. ".radius", el.radius or 6)
		if el.depth ~= nil then
			num(0, 80)(p .. ".depth", el.depth)
		end
		texture(p .. ".texture", el.texture)
		if el.rocks ~= nil then
			num(0, 32)(p .. ".rocks", el.rocks)
		end
		if el.seed ~= nil then
			num(0, 1000000)(p .. ".seed", el.seed)
		end
		if el.alignNormal ~= nil and type(el.alignNormal) ~= "boolean" then
			err(p .. ".alignNormal", "alignNormal is true or false (align crater ring to hit surface normal)")
		end
	elseif kind == "debris" then
		knownKeys(p, el, debrisKeys)
		point(p .. ".point", el.point)
		point(p .. ".aim", el.aim)
		num(1, 40)(p .. ".count", el.count or 6)
		range(p .. ".speed", el.speed, 0, 1000)
		range(p .. ".size", el.size, 0.05, 50)
		num(0, 1000)(p .. ".gravity", el.gravity or 120)
		num(0, 180)(p .. ".spread", el.spread or 60)
		colorSeq(p .. ".color", el.color)
		if el.pieces ~= nil then
			if type(el.pieces) ~= "string" or not string.match(el.pieces, "^[a-z][a-z0-9_]*$") then
				err(
					p .. ".pieces",
					'pieces names a fracture plan: "pieces": "<name>" (lune run kit vfx fracture <name> --size w,d)'
				)
			end
			if el.shape ~= nil then
				err(p .. ".shape", "a layer of pieces has their shapes from its fracture plan - drop shape")
			end
			if el.rest ~= nil and type(el.rest) ~= "boolean" then
				err(p .. ".rest", "rest is true (the pieces come to rest and lie there) or false")
			elseif el.rest == true and (el.aim ~= nil or el.rotate ~= nil) then
				err(
					p .. ".rest",
					"rest is for a slab that lies level: drop aim / rotate, or drop rest (a turned slab's pieces cannot lie flat yet)"
				)
			elseif el.rest == true and isNum(el.gravity) and el.gravity < 1 then
				err(p .. ".rest", "with rest, gravity is 1 or more: without it no piece ever lands")
			elseif el.rest == true and isNum(el.life) and el.life < 1 then
				warn(
					p .. ".rest",
					"pieces rarely come to rest in under a second: lune run kit vfx settle <plan> --life <this life> says when the last one does"
				)
			end
			if el.speed ~= nil and not isNum(el.speed) then
				err(p .. ".speed", "with pieces, speed is ONE number: the speed of the piece nearest the blow")
			elseif isNum(el.speed) and el.speed <= 0 then
				err(
					p .. ".speed",
					"with pieces, speed above 0: at 0 no piece leaves the slab (drop it for the plan's own)"
				)
			end
			for _, key in { "count", "size", "spread", "cuts", "jag", "spike", "flat", "seed" } do
				if el[key] ~= nil then
					warn(p .. "." .. key, `{key} is not read when the layer flies a fracture plan's pieces - drop it`)
				end
			end
		end
		if el.rest ~= nil and el.pieces == nil then
			err(
				p .. ".rest",
				'rest is for a layer that flies a fracture plan ("pieces": "<name>"): thrown rocks keep the old flight'
			)
		end
		if el.shape ~= nil and el.shape ~= "rock" and el.shape ~= "block" then
			err(p .. ".shape", "shape: rock (faceted stones, built at runtime) | block (the default)")
		end
		if el.style ~= nil and (type(el.style) ~= "string" or not Schema.DEBRIS_STYLES[el.style]) then
			err(p .. ".style", 'style: "rock" | "yutapon" | "shard"')
		end
		if el.outline ~= nil then
			ctx.color(p .. ".outline", el.outline)
		end
		if el.floor ~= nil and el.floor ~= "hit" and el.floor ~= "world" then
			err(
				p .. ".floor",
				"floor: hit (a floor at the effect's height, the default) | world (real physics on the place)"
			)
		end
		if el.cuts ~= nil then
			num(3, 24)(p .. ".cuts", el.cuts)
		end
		if el.jag ~= nil then
			num(0, 0.9)(p .. ".jag", el.jag)
		end
		if el.spike ~= nil then
			num(0, 1)(p .. ".spike", el.spike)
		end
		if el.flat ~= nil then
			num(0.1, 6)(p .. ".flat", el.flat)
		end
		if el.material ~= nil and not Schema.MATERIALS[el.material] then
			err(
				p .. ".material",
				`"{tostring(el.material)}" is not a Roblox material (Slate, Basalt, Rock, Ground, ...)`
			)
		end
	elseif kind == "swarm" then
		point(p .. ".point", el.point)
		num(1, 150)(p .. ".count", el.count or 40)
		range(p .. ".lifetime", el.lifetime, 0.05, 20)
		range(p .. ".speed", el.speed, 0, 500)
		num(0, 200)(p .. ".radius", el.radius or 1)
		num(0, 20)(p .. ".spawn", el.spawn or 0)
		seq(p .. ".size", el.size or 0.3, num(0, 50))
		seq(p .. ".transparency", el.transparency, num(0, 1))
		colorSeq(p .. ".color", el.color)
		num(0, 1000)(p .. ".gravity", el.gravity or 0)
		seq(p .. ".drag", el.drag or 0, num(0, 50))
		if el.material ~= nil and not Schema.MATERIALS[el.material] then
			err(p .. ".material", `"{tostring(el.material)}" is not a Roblox material`)
		end
		if el.shape ~= nil and el.shape ~= "Ball" and el.shape ~= "Block" and el.shape ~= "Rock" then
			err(p .. ".shape", "shape: Ball | Block | Rock (mesh particles: faceted stones that tumble)")
		end
		if el.orientVelocity ~= nil and type(el.orientVelocity) ~= "boolean" then
			err(p .. ".orientVelocity", "orientVelocity is true or false")
		end
		if el.stretch ~= nil then
			num(0, 100)(p .. ".stretch", el.stretch)
		end
		if el.shell ~= nil then
			if type(el.shell) ~= "string" or el.shell == "" then
				err(p .. ".shell", "shell must be a non-empty canonical shell name")
			end
			if el.texture ~= nil then
				texture(p .. ".texture", el.texture)
			end
			if el.surface ~= nil then
				num(0, 100)(p .. ".surface", el.surface)
			end
			if el.reflectance ~= nil then
				num(0, 1)(p .. ".reflectance", el.reflectance)
			end
			if el.roughness ~= nil then
				num(0, 1)(p .. ".roughness", el.roughness)
			end
		end
		if el.shape == "Rock" or el.shell ~= nil then
			if el.shape == "Rock" and isNum(el.count) and el.count > 40 then
				err(
					p .. ".count",
					"a swarm of Rock is 40 at most (each stone is its own mesh, built in a quarter of a second)"
				)
			end
			if el.shape == "Rock" and el.trail ~= nil then
				err(
					p .. ".trail",
					"a swarm of Rock has no trail (the stone is swapped in for its block after the trail is made): drop trail, or Ball / Block"
				)
			end
			if el.rock ~= nil then
				if el.shape ~= "Rock" then
					err(p .. ".rock", 'rock is read with "shape": "Rock" only')
				elseif type(el.rock) ~= "table" then
					err(p .. ".rock", 'rock is a block: "rock": { "cuts": 9, "jag": 0.5, "spike": 0, "flat": 1 }')
				else
					for key in el.rock do
						if key ~= "cuts" and key ~= "jag" and key ~= "spike" and key ~= "flat" then
							err(
								`{p}.rock.{tostring(key)}`,
								"rock reads cuts, jag, spike and flat (the debris layer's stone keys)"
							)
						end
					end
					local ranges: { [string]: { number } } =
						{ cuts = { 3, 24 }, jag = { 0, 0.9 }, spike = { 0, 1 }, flat = { 0.1, 6 } }
					for key, span in ranges do
						if el.rock[key] ~= nil then
							num(span[1], span[2])(`{p}.rock.{key}`, el.rock[key])
						end
					end
				end
			end
			if el.tumble ~= nil then
				if
					type(el.tumble) ~= "table"
					or not isNum(el.tumble[1])
					or not isNum(el.tumble[2])
					or el.tumble[1] > el.tumble[2]
				then
					err(p .. ".tumble", "tumble is [slowest, fastest] in radians a second, e.g. [2, 6]")
				elseif el.tumble[1] < 0 or el.tumble[2] > 40 then
					err(p .. ".tumble", "tumble is 0 to 40 radians a second")
				end
			end
		elseif el.rock ~= nil or el.tumble ~= nil then
			err(
				p .. (if el.rock ~= nil then ".rock" else ".tumble"),
				'rock and tumble are read with "shape": "Rock" only (or a canonical shell)'
			)
		end
		for _, k in { "curl", "attract", "floor", "trail" } do
			if el[k] ~= nil and type(el[k]) ~= "table" then
				err(
					p .. "." .. k,
					`{k} is a table (curl \{strength, scale, speed\}, attract \{point, strength, swirl\}, floor \{y, bounce\}, trail \{lifetime\})`
				)
			end
		end
		if type(el.floor) == "table" and el.floor.onBounce ~= nil then
			local okB, badB = VfxBounce.checked(el.floor.onBounce)
			if not okB then
				for _, m in badB do
					err(p .. ".floor.onBounce", m)
				end
			end
		end
		if el.field ~= nil then
			if type(el.field) ~= "table" then
				err(
					p .. ".field",
					'field is a block: "field": { "name": "<a field of kit vfx field>", "follow": 6, "gain": 1 } or { "elements": [...] }'
				)
			else
				local f = el.field
				for key in f do
					if key ~= "name" and key ~= "follow" and key ~= "gain" and key ~= "elements" then
						err(`{p}.field.{tostring(key)}`, "a field block reads name, follow and gain (or elements)")
					end
				end
				if f.elements ~= nil then
					if type(f.elements) ~= "table" or #f.elements == 0 then
						err(p .. ".field.elements", "field.elements must be a non-empty list of force elements")
					end
				elseif type(f.name) ~= "string" or not string.match(f.name, "^[a-z][a-z0-9_]*$") then
					err(
						p .. ".field.name",
						"name is a field of lune run kit vfx field <name> (lowercase letters, digits, _)"
					)
				end
				if f.follow ~= nil then
					num(0.1, 60)(p .. ".field.follow", f.follow)
				end
				seq(p .. ".field.gain", f.gain, num(-5, 5))
			end
		end
		if el.cloud ~= nil then
			if type(el.cloud) ~= "table" then
				err(
					p .. ".cloud",
					'cloud is a block: "cloud": { "name": "<a cloud of kit vfx points>", "size": 6, "pull": 8 }'
				)
			else
				local c = el.cloud
				for key in c do
					if key ~= "name" and key ~= "size" and key ~= "pull" then
						err(`{p}.cloud.{tostring(key)}`, "a cloud block reads name, size and pull")
					end
				end
				if type(c.name) ~= "string" or not string.match(c.name, "^[a-z][a-z0-9_]*$") then
					err(
						p .. ".cloud.name",
						"name is a cloud of lune run kit vfx points <name> (lowercase letters, digits, _)"
					)
				end
				if c.size ~= nil then
					num(0.1, 500)(p .. ".cloud.size", c.size)
				end
				seq(p .. ".cloud.pull", c.pull, num(0, 60))
			end
		end
		if type(el.attract) == "table" then
			point(p .. ".attract.point", el.attract.point)
			seq(p .. ".attract.strength", el.attract.strength, num(-2000, 2000))
			seq(p .. ".attract.swirl", el.attract.swirl, num(-2000, 2000))
		end
	end
end

return ValidateMesh
