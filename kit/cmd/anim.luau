-- anim.luau — `lune run kit anim ...`: the animation discipline's commands, and the compile step `kit verify` runs
-- as a gate (Content.animCompile points here).
--   kit anim [<Name> ...]        every assets/animations/<Name>.json spec (or .blend, baked first) -> the neutral clip
--                                (build/animations/<Name>.clip.json) -> KeyframeSequences (R6 + R15), the time strip
--                                (+ gif), the motion metrics + gates, the built place checked
--   kit anim rig --probe         print the Luau that reads rigs inside Studio (run it through the Studio MCP)
--   kit anim rig --from <dump>   turn the probe's JSON into kit/anim/rigs/<rig>.json (R6, R15, a custom rig)
--   kit anim rig <rig> --blend   the Blender rig from that engine data -> build/animations/rigs/<rig>.blend
--   kit anim blend <Name>        the spec's keys (or a gait's clip, frame by frame) on the rig in Blender ->
--                                assets/animations/<Name>.blend: from then on the .blend is the source; --preview
--                                writes build/animations/<Name>.blend to look at instead (the source stays)
--   kit anim bake <Name>         assets/animations/<Name>.blend -> the clip (markers = events); `kit anim` does it too
--   kit anim import <file> --clip <Anim> --as <Name> [--loop] [--fps N]   a REAL animation (glTF/GLB/FBX/BVH: a vetted
--                                library or mocap file) retargeted onto the R15 rig (kit/anim/retarget.py) ->
--                                assets/animations/<Name>.import.json + the clip; kit anim then compiles / gates it
--   kit anim keys <Name> --from <Ref>  a finished reference's BODY as editable technique keys (.move.json) for
--                                strike.py: the animator's turning frames, the weapon arc yours to write (kit/anim/keys_from.py)
--   kit anim rearm <Name> --from <Clip>  a weapon put into a finished R6 clip: both arms on the hilt, the blade with
--                                its own momentum, Hits re-timed to the tip (kit/anim/rearm.py)
--   kit anim feel <Name> --from <Clip>  the FEEL pass on a finished body: anticipation hold, two-frame strike snap,
--                                hitstop hold, overshoot + settle, slow recovery, head lag (kit/anim/feel.py)
--   kit anim fit <Name> --to <Ref>  an R6 gait's parameters set from a reference clip's measured curves (kit/anim/fit_r6.py)
--   kit anim measure <Name> [--vs <Other>]  what the clip DOES in numbers (kit/anim/measure.py): per-joint curves over
--                                the cycle, ranges, phase relations; --vs = the distance between two clips
--   kit anim look <Name>         Blender renders the clip as a person judges it (kit/anim/look.py: shaded body,
--                                three-quarter + side, every frame) -> build/animations/<Name>.look.gif + .look.png;
--                                --rig R6; --every N (sheet step); --studio bundles the Studio LOOK probe instead
--                                (kit/anim/look_probe.luau: a live loop on a fresh humanoid in the viewport, --at
--                                x,y,z); kit anim look --stop bundles the remover
--   kit anim sheet <Name>        the move LARGE, beside its reference (kit/anim/pose_sheet.py, the studio route's A0):
--                                every key pose on the owner's rig from the player's camera, the side and above (768 px
--                                high), the blade's path through the keys and the weight over the feet drawn on them,
--                                the dossier's reference frame of each pose's phase beside it; 12-a-second strips with
--                                the hands', feet's and blade tip's paths -> build/animations/<Name>.sheet/. A build
--                                that names its moves makes it by itself and ENDS with `LOOK: <folder> ...`
--   kit anim block <Move> --sheet  BLOCKING the owner answers from a picture (kit/anim/blocking.py, the studio route's
--                                A2): the move's key poses HELD at its own timing as the pose sheet + blocking.gif
--                                (pose, hold, pose in real time) -> build/animations/<Move>.blocking/; nothing is built.
--                                --note <pose> "<his words>" keeps his words with the pose he saw (answered when that
--                                pose's own key changed); --approve "<his words>" --by owner --id <the id on the sheet
--                                he saw> = his yes to THAT blocking (stale when a pose changes); --state = where it
--                                stands (--need approved fails otherwise). A blocking older than its move takes none
--                                --check = the FINISHED clip against the poses he approved (A4, blocking.py kept): a
--                                pose a later pass moved is named with its limb; every build and kit verify run it
--                                on a move that has his yes
--   kit anim play <Name>         bundle the Studio probe (kit/anim/play_probe.luau): the engine plays the clip and
--                                reports every joint per frame; kit anim record <Name> <file> compares it to the clip
--   kit anim new <Name> --gait <kind>  procedural locomotion (walk jog run back strafe_left strafe_right idle jump
--                                fall land): assets/animations/<Name>.gait.json, generated by kit anim (kit/anim/gait.py)
--                                --rig R6: an R6-NATIVE gait (walk run sprint idle; kit/anim/gait_r6.py: pendulum legs,
--                                pumping arms, the Roblox R6 style) - what the owner judges on the owner's rig
--   kit anim new <Name> --pose   an R6 animation AUTHORED ON THE OWNER'S RIG: assets/animations/<Name>.pose.json holds
--                                key poses of the rig's controllers (body, head, arms by hand position + blade
--                                direction, IK feet on the floor, the left hand on the hilt); kit anim poses
--                                assets/rigs/R6_IK.blend with its IK legs on, bakes the parts into the clip
--                                (kit/anim/pose_r6.py, checked to 0.01 studs) and saves build/animations/<Name>.r6.blend
--   kit anim edit <Name>         that posed file -> assets/animations/<Name>.blend: edit it in Blender; from then on
--                                the .blend is the source (kit anim bakes it)
--   kit anim profile <Name> [--vs <Ref>]  the craft numbers (kit/anim/anim_profile.py): swing amplitudes, opposition / drag
--                                phases, bob, twinning, snap, the ground speed the feet do not skate at; --vs: every
--                                gap to an approved reference as a sentence
--   kit anim pose-from <Ref> --as <Name>  a finished R6 clip as editable key poses on the owner's rig (kit/anim/pose_from.py)
--   kit anim new <Name> --cycle <walk|run|sprint> [--params '{"scale": 1.1}']  a locomotion cycle rebuilt from the
--                                MEASURED key poses of an approved clip (kit/anim/cycle_r6.py; presets learned with
--                                `python kit/anim/cycle_r6.py learn <clip> --kind <k>`): legs as swing + slide (the R6
--                                knee), hands where the reference puts them, knobs for scale / timing / asymmetry / drag
--   kit anim new <Name> --strike <jab|cross|hook|uppercut>  an AUTHORED R6 strike from the judged craft rules
--                                (kit/anim/strike_r6.py; the set's guard, coil, hip lead, Hit = fastest + full reach)
--   kit anim moveset <Set>      assets/animations/movesets/<Set>.json checked as ONE thing (kit/anim/moveset.py):
--                                chain seams, guard, tempo, snaps, a contact sheet, chain previews; moves -> rig keys
--   kit anim book               the STYLE BOOK (kit/anim/book.py): every R6 clip measured with one ruler (key
--                                density, snaps, body drive, speed, snap, holds, startup / active / recovery) beside
--                                the owner's verdicts, and what separates loved from rejected, per kind
--   kit anim verdict <Name> <loved|good|ok|bad|horrible> "why"  the owner's word as data (assets/animations/verdicts.json)
--   kit anim derive <Name>      a NEW animation from loved ones' CURVES: assets/animations/<Name>.derive.json (a
--                                recipe: despike, retime, amplify, posture, shift, layer, mirror, style, blend;
--                                kit/anim/derive.py) -> editable reduced keys on the owner's rig (<Name>.pose.json)
--   kit anim snaps <Name>       single frames that jump much further than their neighbours (kit/anim/snaps.py);
--                                `kit anim pose-from <Ref> --as <Name> --despike` re-spaces them on the way to the rig
--   kit anim sil <Name> [--vs <Ref>] [--frames 8]  flat silhouettes (side + front) and hand / foot ARCS, the reference
--                                underneath at the same cycle shares (kit/anim/silhouette.py, no Blender, seconds)
--   kit anim judge <Name>        a packet for a FRESH reviewer (strip, motion grid, brief, metrics, rubric);
--                                --record <verdict.json> validates and keeps the verdict (score /100, located gaps)
local fs = require("@lune/fs")
local process = require("@lune/process")
local serde = require("@lune/serde")
local task = require("@lune/task")

local Anim = require("../lib/anim")
local AnimUsage = require("../lib/anim_usage")
local Blocking = require("../core/anim/blocking")
local Config = require("../lib/config")
local JsonModel = require("../lib/jsonmodel")
local Motion = require("../core/anim/motion")
local Paths = require("../core/anim/paths")
local Pipeline = require("../core/anim/pipeline")
local Probe = require("../engines/roblox/anim/probe")
local Run = require("../lib/run")
local Studio = require("../engines/roblox/anim/studio")
local V32 = require("../core/anim/v32_commands")
local Vault = require("../lib/vault")

local C = Run.CODES
local AnimCmd = {}

local function usage(message: string, example: string): number
	return Run.report("anim", {}, C.USAGE, message, example)
end

local readJson = Paths.readJson
local sha256 = Paths.sha256
local OWNER_RIG = Paths.OWNER_RIG
local upstreamChanged = Paths.upstreamChanged
local sha256Of = Paths.sha256Of
local clipPathOf = Paths.clipPathOf
local motionStep = Motion.motionStep
local sheetClip = Paths.sheetClip
local isRobloxModel = Probe.isRobloxModel
local quarantinedSource = Motion.quarantinedSource
local mergeMeta = Pipeline.mergeMeta
local rigCommand = Studio.rigCommand

local GAIT_KIND_LIST = { "walk", "jog", "run", "back", "strafe_left", "strafe_right", "idle", "jump", "fall", "land" }
local GAIT_KINDS: { [string]: boolean } = {}
for _, kind in GAIT_KIND_LIST do
	GAIT_KINDS[kind] = true
end
local R6_GAIT_KINDS = { walk = true, run = true, sprint = true, idle = true }

export type Source = Pipeline.Source

AnimCmd.BUILD_LOOKS = Blocking.BUILD_LOOKS
AnimCmd.STAGES = Blocking.STAGES
AnimCmd.sheetDir = Blocking.sheetDir
AnimCmd.sheetSteps = Blocking.sheetSteps
AnimCmd.keptStep = Blocking.keptStep
AnimCmd.beforeBlocking = Blocking.beforeBlocking
AnimCmd.lockPairs = Blocking.lockPairs
AnimCmd.stageApprove = Blocking.stageApprove
AnimCmd.blockingLock = Blocking.blockingLock
AnimCmd.designLock = Blocking.designLock
AnimCmd.sheet = Blocking.sheet
function AnimCmd.sheetState(name: string, dir: string?): (string, string?)
	Blocking.sheetDir = AnimCmd.sheetDir
	return Blocking.sheetState(name, dir)
end
function AnimCmd.buildLooks(names: { string }, named: boolean, skip: boolean?, rig: string?): { string }
	Blocking.BUILD_LOOKS = AnimCmd.BUILD_LOOKS
	Blocking.sheetDir = AnimCmd.sheetDir
	Blocking.sheet = AnimCmd.sheet
	return Blocking.buildLooks(names, named, skip, rig)
end

AnimCmd.sources = Pipeline.sources
AnimCmd.rigBlendStep = Pipeline.rigBlendStep
AnimCmd.bakeStep = Pipeline.bakeStep
AnimCmd.gaitTool = Pipeline.gaitTool
AnimCmd.gaitStep = Pipeline.gaitStep
AnimCmd.importTool = Pipeline.importTool
AnimCmd.importStep = Pipeline.importStep
AnimCmd.rearmStep = Pipeline.rearmStep
AnimCmd.dossierStep = Pipeline.dossierStep
AnimCmd.warpStep = Pipeline.warpStep
AnimCmd.poseStep = Pipeline.poseStep
AnimCmd.feelStep = Pipeline.feelStep
AnimCmd.moveStep = Pipeline.moveStep
AnimCmd.ASKS = Pipeline.ASKS
AnimCmd.blendAsks = Pipeline.blendAsks
AnimCmd.cutscenesStale = Pipeline.cutscenesStale
AnimCmd.quarantined = Pipeline.quarantined
AnimCmd.dossierGate = Pipeline.dossierGate
AnimCmd.propsStale = Pipeline.propsStale
AnimCmd.matchTables = Pipeline.matchTables
AnimCmd.finish = Pipeline.finish
AnimCmd.LEGS = Pipeline.LEGS
AnimCmd.UPPER_TORSO_DEG = Pipeline.UPPER_TORSO_DEG
AnimCmd.UPPER_TORSO_STUDS = Pipeline.UPPER_TORSO_STUDS
AnimCmd.upperClip = Pipeline.upperClip
AnimCmd.motionDb = Pipeline.motionDb
AnimCmd.jsonModule = Pipeline.jsonModule
AnimCmd.setAside = Pipeline.setAside
AnimCmd.writtenAt = Pipeline.writtenAt
AnimCmd.playedNext = Studio.playedNext

function AnimCmd.compile(write: boolean, only: { string }?): (Run.Step, { string })
	local outDir = Config.path("animOut")
	local names, problems, errors, drift = {}, {}, 0, {}
	local metas: { [string]: any } = {}
	local upperOf: { [string]: string } = {} -- <Name>Upper -> the move it is the upper-body version of
	local r6Clips: { [string]: any } = {} -- every clip of this build as its R6 version (the motion sets read them)
	local undocumented, coverage = AnimCmd.dossierGate(only)
	if not only then -- (someone else's uncommitted sources, set aside by AnimCmd.sources: said, never silent - B2)
		local aside = {}
		for name in Pipeline.aside do
			table.insert(aside, name)
		end
		table.sort(aside)
		for _, name in aside do
			table.insert(problems, `[warn] {name}: {Pipeline.aside[name]}`)
		end
	end
	-- a QUARANTINED source (the active profile's exclude_dossiers: Sample Game's work kept at the kit's root) with no
	-- dossier is said, not an error: under `--profile core` GT stays out of the kit's gates (owner, 2026-11-20).
	-- It is still never built (undocumented skips it below); without a profile it stays an error
	local exclDossier = Config.excludedDossiers()
	local quarantinedByName: { [string]: boolean } = {}
	if next(exclDossier) ~= nil then
		for _, src in AnimCmd.sources(only) do
			if undocumented[src.name] and quarantinedSource(src, exclDossier) then
				quarantinedByName[src.name] = true
			end
		end
	end
	for name, why in undocumented do
		if quarantinedByName[name] then
			table.insert(
				problems,
				`[warn] {name}: no complete move dossier ({why}) — quarantined by the active profile (profiles.core.exclude_dossiers), not built`
			)
			continue
		end
		errors += 1
		table.insert(
			problems,
			`[error] {name}: no complete move dossier ({why}) — research the move first: lune run kit anim dossier new <move>`
		)
	end
	-- a move the loved catalogue has nothing like is said on its build (V3 anim stage A.2), not refused: its numbers
	-- come from its own dossier alone, which the dossier lock holds to measured evidence
	for name, said in coverage do
		if string.find(said, "UNSUPPORTED", 1, true) then
			table.insert(problems, `[warn] {name}: {said}`)
		end
	end
	-- QUARANTINED clips (the active profile's exclude_dossiers: under `--profile core`, Sample Game's move sets kept at
	-- the kit's root) keep their COMMITTED outputs - their model.json files and their Meta entry are neither rewritten
	-- nor checked here (owner 2026-11-20, a board card: "do not commit GT churn"); their clip in build/ is still baked and
	-- their motion gates still said (as warnings). Without a profile nothing is frozen.
	local frozen: { [string]: boolean } = {}
	local excl = Config.excludedDossiers()
	for _, src in AnimCmd.sources(only) do
		if undocumented[src.name] then
			continue -- never built without its research (owner 2026-10-14)
		end
		if next(excl) ~= nil and quarantinedSource(src, excl) then
			frozen[src.name] = true
			continue
		end
		local clip, issues = nil, {}
		local spec = nil
		if src.spec then
			local ok, decoded = readJson(src.spec)
			if not ok then
				errors += 1
				table.insert(problems, `[error] {src.spec}: invalid JSON`)
				continue
			end
			spec = decoded
		end
		-- (an edited .blend of a pose source keeps its OWN metadata: the pose file is not its spec)
		if
			(
				src.gait
				or src.move
				or src.import
				or src.rearm
				or src.feel
				or src.warp
				or src.dossier
				or (src.pose and not src.blend)
			) and not spec
		then
			local okG, g = readJson(
				(
						src.gait
						or src.move
						or src.import
						or src.rearm
						or src.feel
						or src.warp
						or src.dossier
						or src.pose :: string?
					) :: string
			)
			if okG and type(g) == "table" then
				spec = g
			end
		end
		if
			src.blend
			or src.gait
			or src.move
			or src.import
			or src.rearm
			or src.feel
			or src.warp
			or src.dossier
			or src.pose
		then
			-- the motion is the bake / the gait / the move / the import / the re-arm / the feel pass (kit anim runs it
			-- first); the file beside is metadata
			local clipPath = clipPathOf(src.name)
			local from = (
				src.blend
				or src.gait
				or src.move
				or src.import
				or src.rearm
				or src.feel
				or src.warp
				or src.dossier
				or src.pose
			) :: string
			if not fs.isFile(clipPath) then
				if write then
					errors += 1
					table.insert(
						problems,
						`[error] {src.name}: {from} is not generated yet — run: lune run kit anim {src.name}`
					)
				else
					table.insert(drift, clipPath)
				end
				continue
			end
			local ok, decoded = readJson(clipPath)
			if not ok or type(decoded) ~= "table" or type(decoded.joints) ~= "table" then
				errors += 1
				table.insert(
					problems,
					`[error] {src.name}: {clipPath} is not a clip — run: lune run kit anim {src.name}`
				)
				continue
			end
			-- the clip must come from THIS source file, by THIS generator, on THIS rig: their sha256s ride in the
			-- clip (a stale bake is stale; so is a clip made before the generator or the rig data changed)
			local source = if type(decoded.source) == "table" then decoded.source else {}
			local tool = if src.gait
				then AnimCmd.gaitTool(src.gait :: string)
				elseif src.move then "kit/anim/strike.py"
				elseif src.import then AnimCmd.importTool(src.import :: string)
				elseif src.rearm then "kit/anim/rearm.py"
				elseif src.feel then "kit/anim/feel.py"
				elseif src.warp then "kit/anim/warp.py"
				elseif src.dossier then "kit/anim/proc_candidates.py"
				elseif src.pose and not src.blend then "kit/anim/pose_r6.py"
				else "kit/anim/bake.py"
			local rigFile = `kit/anim/rigs/{string.lower(tostring(decoded.rig or "R15"))}.json`
			local stale = if source.sha256 ~= sha256(from)
				then `its source {from} changed`
				elseif
					source.tool_sha256 ~= sha256Of({ tool, "kit/anim/clip.py" })
				then `{tool} or kit/anim/clip.py changed`
				elseif source.rig_sha256 ~= sha256(rigFile) then `{rigFile} changed`
				elseif type(source.from) == "string" and type(source.from_sha256) == "string" and upstreamChanged(
					source
				) then `the clip it is built from ({source.from}) changed`
				elseif
					type(source.owner_rig_sha256) == "string"
					and fs.isFile(OWNER_RIG)
					and source.owner_rig_sha256 ~= sha256(OWNER_RIG)
				then `the owner's rig {OWNER_RIG} changed`
				else nil
			if stale then
				if write then
					errors += 1
					table.insert(
						problems,
						`[error] {src.name}: {clipPath} is stale ({stale}) — run: lune run kit anim`
					)
				else
					table.insert(drift, `{clipPath} ({stale})`)
				end
				continue
			end
			clip = mergeMeta(decoded, spec)
			if src.blend and src.pose and not spec then -- (the owner's edit of a posed move: its asks still hold)
				local okP, pose = readJson(src.pose :: string)
				if okP then
					clip = AnimCmd.blendAsks(clip, pose)
				end
			end
			clip.name = src.name
			if write then
				fs.writeFile(clipPath, serde.encode("json", clip, true))
			end
		elseif spec then
			if type(spec.name) == "string" and spec.name ~= src.name then
				table.insert(problems, `[warn] {src.name}: the spec says "name": "{spec.name}" — the file name wins`)
			end
			clip, issues = Anim.clipFromSpec(spec, { source = { kind = "spec", file = src.spec } })
			for _, issue in issues do
				if issue.severity == "error" then
					errors += 1
				end
				table.insert(problems, `[{issue.severity}] {src.name}.{issue.path}: {issue.message}`)
			end
			if clip then
				clip.name = src.name
				if write then
					Config.ensureDir(Config.build("animations"))
					fs.writeFile(clipPathOf(src.name), serde.encode("json", clip, true))
				end
			end
		end
		if not clip then
			continue
		end
		-- one clip -> both humanoid rigs (the R6 version is the fold of the R15 clip; a custom-rig clip -> that rig)
		local clips: { [string]: any } = { [clip.rig] = clip }
		if clip.rig == "R15" then
			local folded, foldIssues = Anim.foldToR6(clip)
			for _, issue in foldIssues do
				table.insert(problems, `[{issue.severity}] {src.name}.{issue.path} (R6): {issue.message}`)
			end
			clips.R6 = folded
			if write then
				fs.writeFile(clipPathOf(src.name, "R6"), serde.encode("json", folded, true))
			end
		end
		-- THE FINISH (AnimCmd.finish): whatever route made the clip, a source that says "finish" has it applied HERE,
		-- on the R6 clip (the curve tools read R6: a keyed or imported clip is finished as its fold), before the
		-- models and every gate read it; a finish that is refused FAILS the build
		if (clip :: any).finish == nil and (clip :: any).finished ~= nil then
			errors += 1
			table.insert(
				problems,
				`[error] {src.name}: its clip was finished for a "finish" its source no longer asks for (a finish cannot be taken back out) — run: lune run kit anim {src.name}`
			)
			continue
		end
		if (clip :: any).finish ~= nil then
			local r6c = clips.R6
			local done: any, why: string? = nil, "a finish is applied to the R6 clip, and this source has none"
			if r6c then
				done, why = AnimCmd.finish(src.name, r6c)
			end
			if done then
				clips.R6 = done
				if clip.rig == "R6" then
					clip = done
				end
				if write then
					fs.writeFile(
						clipPathOf(src.name, if clip.rig == "R6" then nil else "R6"),
						serde.encode("json", done, true)
					)
				end
			else
				errors += 1
				table.insert(problems, `[error] {src.name}: its finish ("finish") was refused - {why}`)
				continue
			end
		end
		-- a one-shot's ROOT track (it travels: a dash, a lunge) rides in the metadata so Anim moves the character
		-- (a KeyframeSequence only drives the Motor6Ds - 47 clips played their travel in place)
		local rootTrack = nil
		-- (a finished clip: its handles re-timed the root with the body - the game is given THAT root)
		local cr = (if clips.R6 and (clips.R6 :: any).finished ~= nil then clips.R6 :: any else clip :: any).root
		if clip.loop ~= true and type(cr) == "table" and #cr > 1 then
			local travel = 0 -- the FARTHEST it gets (a lunge that comes back still travels)
			for _, f in cr do
				travel = math.max(travel, math.sqrt((f[5] or 0) ^ 2 + (f[7] or 0) ^ 2))
			end
			if travel > 0.05 then
				-- compact: one "x z yaw" string per frame (the 7-number rows made Meta 252 KB instead of ~40)
				rootTrack = {}
				for _, f in cr do
					local yaw = 2 * math.atan2(f[2] or 0, f[4] or 1)
					table.insert(rootTrack, string.format("%.3f %.3f %.4f", f[5] or 0, f[7] or 0, yaw))
				end
			end
		end
		metas[src.name] = {
			speed = if type(clip.locomotion) == "table" then clip.locomotion.speed else nil,
			duration = clip.duration,
			loop = clip.loop == true,
			priority = clip.priority,
			events = clip.events,
			feel = clip.feel,
			beats = clip.beats,
			root = rootTrack,
			fps = if rootTrack then clip.fps else nil,
			-- AAA gaps v2 (src/kit/Anim): the motion-warp window (the travel scaled + turned toward a target) and
			-- the camera kick along the blade at the Hit
			warp = if rootTrack then (clip :: any).warp else nil,
			camera_kick = (clip :: any).camera_kick,
			-- an authored camera track (D9): a finisher's own shot, keys in the character's starting root space
			camera = (clip :: any).camera,
		}
		-- MATCH TABLES (kit/anim/match_tables.py `for`; the owner's method lists: pose matching, distance matching):
		-- a clip that says "match" gets the tables it names in the game's data (src/kit/Anim.play enters it by them);
		-- one it cannot give FAILS the build - the game is never handed a clip that says it can and cannot
		r6Clips[src.name] = clips.R6 or clip -- (for the motion sets, below)
		if (clip :: any).match ~= nil then
			local r6 = clips.R6 or clip
			r6.match = (clip :: any).match
			local tables, why = AnimCmd.matchTables(src.name, r6)
			if tables then
				metas[src.name].match = tables
			else
				errors += 1
				table.insert(problems, `[error] {src.name}: it asks to be matched ("match") and cannot be - {why}`)
			end
		end
		local targets = if clip.rig == "R15" then { "R6", "R15" } else { clip.rig }
		for _, target in targets do
			local model, data, more = Anim.modelFromClip(clips[target], target)
			for _, issue in more do
				if issue.severity == "error" then
					errors += 1
				end
				table.insert(problems, `[{issue.severity}] {clip.name}.{issue.path} ({target}): {issue.message}`)
			end
			if not (model and data) then
				break
			end
			-- ADDITIVE (AAA gaps v2 D3): a clip marked `additive` (true or { frame = k }) also carries its change from
			-- that base frame, so src/kit/Anim.additive can lay it over any pose
			local add = (clip :: any).additive
			if target == "R6" and add then
				local baseFrame = if type(add) == "table" then tonumber(add.frame) or 0 else 0
				metas[src.name].additive = Anim.additiveTrack(data, baseFrame)
			end
			local outName = if target == "R6" then clip.name else `{clip.name}_{target}`
			local path = `{outDir}/{outName}.model.json`
			if write then
				Config.ensureDir(outDir)
				fs.writeFile(path, serde.encode("json", model, true))
			elseif not fs.isFile(path) or not JsonModel.same(fs.readFile(path), model) then
				table.insert(drift, path)
			end
			table.insert(names, outName)
		end
		-- THE UPPER-BODY VERSION (AnimCmd.upperClip): a move that says "upper" is also built with its legs left out,
		-- and its metadata says where (Meta.<Name>.upper) so the game can pick it while the character moves; a move
		-- that asks and cannot have one FAILS the build
		if (clip :: any).upper ~= nil and (clip :: any).upper ~= false then
			local r6 = clips.R6 or clip
			r6.upper = (clip :: any).upper
			local up, why = AnimCmd.upperClip(r6)
			local upName = src.name .. "Upper"
			if up and (metas[upName] ~= nil or upperOf[upName] ~= nil) then
				up, why = nil, `another clip is named {upName}`
			end
			local model, more = nil, {}
			if up then
				model, _, more = Anim.modelFromClip(up, "R6")
				for _, issue in more do
					if issue.severity == "error" then
						model, why = nil, issue.message
					end
				end
			end
			if up and model then
				local meta = table.clone(metas[src.name])
				meta.root, meta.fps, meta.warp, meta.match, meta.additive, meta.upper = nil, nil, nil, nil, nil, nil
				-- (an authored camera is keyed where the move STARTS: over a walk the body would leave its own shot)
				meta.camera, meta.camera_kick = nil, nil
				meta.mask = "upper"
				metas[upName] = meta
				metas[src.name].upper = upName
				upperOf[upName] = src.name
				local path = `{outDir}/{upName}.model.json`
				if write then
					Config.ensureDir(outDir)
					fs.writeFile(path, serde.encode("json", model, true))
				elseif not fs.isFile(path) or not JsonModel.same(fs.readFile(path), model) then
					table.insert(drift, path)
				end
				-- (NOT one of the build's `names`: those go on to strips, motion gates and looks, each of which reads a
				-- clip file - the version has none, it is the move's own gated motion minus its legs)
			else
				errors += 1
				table.insert(
					problems,
					`[error] {src.name}: it asks for an upper-body version ("upper") and cannot have one - {why}`
				)
			end
		end
	end
	-- a clip of the build's own name that another move's upper-body version also takes
	for upName, owner in upperOf do
		for _, src in AnimCmd.sources(nil) do -- (EVERY source: a build of one move must not overwrite another clip)
			if src.name == upName then
				errors += 1
				table.insert(
					problems,
					`[error] {upName}: {owner}'s upper-body version takes this name - rename the clip`
				)
			end
		end
	end
	-- the clips' metadata for the runtime (ground speeds, durations, events, feel): one generated module
	local metaPath = `{outDir}/Meta.luau`
	-- a run over SOME clips (kit anim <Name> ...) keeps the others' entries: the module lists every compiled clip; a
	-- quarantined clip (above) keeps its committed entry, and so does its upper-body version (<Name>Upper)
	if (only or next(frozen) ~= nil) and fs.isFile(metaPath) then
		local old = fs.readFile(metaPath)
		local eqs = string.match(old, "JSONDecode%(%[(=+)%[") or "=="
		local body = string.match(old, "JSONDecode%(%[" .. eqs .. "%[(.*)%]" .. eqs .. "%]%)")
		local okOld, prev = pcall(serde.decode, "json", body or "")
		if okOld and type(prev) == "table" then
			for name, meta in prev do
				local keep = only ~= nil
					or frozen[name]
					or (
						type(meta) == "table"
						and meta.mask == "upper"
						and string.sub(name, -5) == "Upper"
						and frozen[string.sub(name, 1, -6)]
					)
				if keep and metas[name] == nil and fs.isFile(`{outDir}/{name}.model.json`) then
					metas[name] = meta
				end
			end
		end
	end
	local metaJson = serde.encode("json", metas, true)
	-- a long-string level whose closer the JSON never holds (an event value with "]==]" in it would end it early)
	local eq = "=="
	while string.find(metaJson, "]" .. eq .. "]", 1, true) do
		eq ..= "="
	end
	local metaText = "-- generated by `lune run kit anim`: every clip's metadata for the runtime (Anim.locomotion, Feel). Never edit.\n"
		.. `return game:GetService("HttpService"):JSONDecode([{eq}[`
		.. metaJson
		.. `]{eq}])\n`
	if write then
		Config.ensureDir(outDir)
		fs.writeFile(metaPath, metaText)
	elseif fs.isFile(metaPath) then
		if fs.readFile(metaPath) ~= metaText then
			table.insert(drift, metaPath)
		end
	elseif next(metas) ~= nil then
		-- (no clip and no database is not stale: the runtime reads Meta only when it is there - Anim.meta; a fresh
		-- project, and the kit's own repo, have neither)
		table.insert(drift, metaPath)
	end
	if not write and errors == 0 and #drift == 0 then
		-- the motion gates are part of the verify gate: a clip that fails them is not done
		for _, src in AnimCmd.sources(only) do
			for _, rigName in { "R15", "R6" } do
				local cp = clipPathOf(src.name, if rigName == "R6" then "R6" else nil)
				if fs.isFile(cp) then
					local step = motionStep(src.name, cp, `motion {src.name}{if rigName == "R6" then " (R6)" else ""}`)
					if not step.ok and AnimCmd.quarantined(src.name) then
						table.insert(
							problems,
							`[warn] {src.name}: quarantined by --profile {Config.profile()} - {step.result and step.result.summary or step.tail}`
						)
					elseif not step.ok then
						errors += 1
						table.insert(problems, `[error] {src.name}: {step.result and step.result.summary or step.tail}`)
					end
				end
			end
			-- ... and a clip whose blocking the owner approved must still pass through the poses he approved
			local kept = AnimCmd.keptStep(src.name)
			if kept and not kept.ok then
				errors += 1
				table.insert(problems, `[error] {src.name}: {kept.result and kept.result.summary or kept.tail}`)
			end
		end
		-- procedural quality gates on shipped procedural clips (N5 + B11 + loud not_checked)
		local pgArgs = { "kit/anim/proc_gates.py", "verify-built" }
		if only and #only > 0 then
			table.insert(pgArgs, "--only")
			table.insert(pgArgs, table.concat(only, ","))
		end
		local pgStep = Run.spawn("proc gates", Run.tool("python"), pgArgs, true)
		local pgRes = pgStep.result
		if type(pgRes) == "table" then
			for _, w in if type(pgRes.warnings) == "table" then pgRes.warnings else {} do
				table.insert(problems, `[warn] proc_gates: {tostring(w)}`)
			end
			for _, f in if type(pgRes.failures) == "table" then pgRes.failures else {} do
				local cName = tostring(f.clip or "?")
				if AnimCmd.quarantined(cName) then
					table.insert(problems, `[warn] {cName}: quarantined proc_gates failure`)
				else
					errors += 1
					table.insert(
						problems,
						`[error] {cName}: procedural gates failed ({table.concat(f.gates or {}, ", ")})`
					)
				end
			end
		end
	end
	-- MOTION SETS (assets/animations/motion/<Set>.motion.json; the owner's method lists: motion matching): each set's
	-- database goes into the game (KitAnimations.Motion, read by src/kit/Anim.motion); a set that names a clip this
	-- build did not make, or whose clips cannot share a database, FAILS the build. A run over SOME clips does not ask.
	if not only then
		local setDir = Config.path("anims") .. "/motion"
		local dbs: { [string]: any } = {}
		local any = false
		if fs.isDir(setDir) then
			local files = fs.readDir(setDir)
			table.sort(files)
			for _, f in files do
				local setName = string.match(f, "^(.+)%.motion%.json$")
				if setName then
					local db, why = AnimCmd.motionDb(`{setDir}/{f}`, r6Clips)
					if db then
						dbs[setName] = db
						any = true
					else
						errors += 1
						table.insert(problems, `[error] motion set {setName}: {why}`)
					end
				end
			end
		end
		local motionPath = `{outDir}/Motion.luau`
		if any then
			local text = AnimCmd.jsonModule(
				"generated by `lune run kit anim`: every motion set's database for the runtime (Anim.motion). Never edit.",
				dbs
			)
			if write then
				Config.ensureDir(outDir)
				fs.writeFile(motionPath, text)
			elseif not fs.isFile(motionPath) or fs.readFile(motionPath) ~= text then
				table.insert(drift, motionPath)
			end
		elseif fs.isFile(motionPath) then
			if write then
				fs.removeFile(motionPath) -- (no set is left: the game is not handed a stale database)
			else
				table.insert(drift, motionPath)
			end
		end
	end
	-- PROPS (kit anim prop <asset> --model): clips built on joints the model no longer has turn a part the wrong way
	-- or not at all - an error at every build and in the verify gate (a run over SOME clips does not ask)
	if not only then
		for _, why in AnimCmd.propsStale() do
			errors += 1
			table.insert(problems, `[error] prop {why}`)
		end
	end
	-- GAME CUTSCENES (Cutscenes.luau, kit anim cutscene --timeline): one built from a clip or a script that changed
	-- since is stale - an error in the verify gate, a warning when building (a build does not re-plan cutscenes); checked
	-- AFTER the motion gates, so a stale cutscene never hides a clip's gate failure (review 2026-10-24)
	local cutPath = `{outDir}/Cutscenes.luau`
	if fs.isFile(cutPath) then
		for _, why in AnimCmd.cutscenesStale(fs.readFile(cutPath), metas) do
			if write then
				table.insert(problems, `[warn] {why}`)
			else
				errors += 1
				table.insert(problems, `[error] {why}`)
			end
		end
	end
	local next_action = nil
	if errors > 0 then
		for _, p in problems do
			if string.find(p, "^%[error%]") then
				next_action = p
				break
			end
		end
	elseif #drift > 0 then
		next_action = `{drift[1]} is out of date with its source — run: lune run kit anim`
	end
	return Run.step(
		if write then "anim compile" else "anim up to date",
		errors == 0 and #drift == 0,
		table.concat(problems, "\n"),
		{
			summary = `{#names} animation(s)`
				.. (if #drift > 0 then `, {#drift} stale` else "")
				.. (if #problems > 0 then `, {#problems} issue(s)` else ""),
			next_action = next_action,
		}
	),
		names
end

AnimCmd.inspect = Studio.inspect
AnimCmd.fixtureStep = Studio.fixtureStep
AnimCmd.roundTripStep = Studio.roundTripStep
AnimCmd.lookBundle = Probe.lookBundle
AnimCmd.playBundle = Probe.playBundle
AnimCmd.runtimeBundle = Probe.runtimeBundle
AnimCmd.record = Studio.record

local KNOWN_SUBS: { [string]: boolean } = {}
for _, s in
	{
		"ab",
		"appeal",
		"auto",
		"bake",
		"blend",
		"block",
		"book",
		"budget",
		"calibrate",
		"candidates",
		"compare",
		"compose",
		"coupled-pair",
		"critic",
		"cutscene",
		"derive",
		"design",
		"diff",
		"direct",
		"direction",
		"dossier",
		"edit",
		"evidence",
		"export",
		"feel",
		"fidelity",
		"film",
		"find",
		"fit",
		"gallery",
		"import",
		"judge",
		"keys",
		"doctor",
		"library",
		"loco-pack",
		"look",
		"loved-adapt",
		"make",
		"mannequin",
		"match",
		"measure",
		"mocap",
		"motionbricks",
		"moveset",
		"native",
		"new",
		"note",
		"phase-judge",
		"picks",
		"plan",
		"play",
		"polish",
		"pose-bank",
		"pose-from",
		"probe-features",
		"probe-runtime",
		"profile",
		"prop",
		"rearm",
		"record",
		"ref-board",
		"repair",
		"review-page",
		"rig",
		"roto",
		"route-card",
		"scoreboard",
		"secondary",
		"sheet",
		"sil",
		"smpl-retarget",
		"snaps",
		"studio-export",
		"style",
		"stylize",
		"sync-pair",
		"taste",
		"thumbs",
		"timing",
		"traj-opt",
		"usage",
		"verdict",
		"vision",
	}
do
	KNOWN_SUBS[s] = true
end

function AnimCmd.register(Cli: any, Steps: any)
	Cli.command(
		"3d",
		"anim",
		'anim [<Name> ...] [--no-look] | anim sheet <Name> [--dossier <move>] [--no-strips] [--clip <candidate.clip.json>] | anim timing <Name> [--clip <clip.json>] [--move <move.json> | --no-move] | anim prop <Prop> | anim match pose|distance|motion <clip.json>... --out <table> | anim design <Set> [--new --attacks <n> | --from <moves> | --approve "<the owner words>" --by owner --id <id> | --state] | anim block <Move> --sheet [--move <move.json> | --proc <dossier> [--blade <gesture>] | --clip <clip.json>] | --note <pose> "<the owner words>" | --approve "<the owner words>" --by owner --id <blocking id> | --state [--need approved] | --check [--clip <clip.json>] | anim rig --probe | --from <dump> | <rig> --blend | anim blend <Name> [--preview] | anim bake <Name> | anim look <Name> [--rig R6] [--stop] | anim measure <Name> [--vs <Other>] | anim fit <Name> --to <Reference> | anim rearm <Name> --from <Clip> | anim feel <Name> --from <Clip> | anim new <Name> --pose | anim edit <Name> | anim profile <Name> [--vs <Ref>] | anim pose-from <Ref> --as <Name> | anim new <Name> --cycle <kind> | anim derive <Name> | anim snaps <Name> | anim book | anim verdict <Name> <word> | anim moveset <Set> | anim new <Name> --strike <kind> | anim sil <Name> [--vs <Ref>] | anim keys <Name> --from <Reference> | anim play <Name> | anim record <Name> <file> | anim judge <Name> [--record <file>] | anim auto <Name> --dossier <move> | anim usage [--days 30] [--json]',
		"compile assets/animations/*.json or *.blend → clip + KeyframeSequences (R6 + R15) + time strip + motion gates, then LOOK: a build that names its moves renders each one's sheet and its last lines name them (--no-look skips); sheet: a built move's key poses large on the owner's rig beside the dossier's reference frames + its 12-a-second strips; rig: engine rig data / the Blender rig; blend: a spec's keys or a gait's clip as an animator's .blend (--preview: into build/); bake: a .blend into the clip",
		function(args)
			local pos, flags = Cli.parse(args)
			local function dispatch(): number
				if pos[1] == "doctor" then
					local argv = { "kit/anim/doctor.py" }
					if flags["json"] then
						table.insert(argv, "--json")
					end
					return Run.chain("anim doctor", {
						function()
							return Run.content("anim doctor", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, "anim doctor: local engines, models, and VETLOG readiness")
				end
				if pos[1] == "scoreboard" then
					local argv = { "kit/anim/route_scoreboard.py" }
					if flags["json"] then
						table.insert(argv, "--json")
					end
					return Run.chain("anim scoreboard", {
						function()
							return Run.content("anim scoreboard", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, "anim scoreboard: per-engine owner ratings and revisit list")
				end
				if pos[1] == "studio-export" then
					local mode = pos[2]
					if mode ~= "graph" and mode ~= "harness" and mode ~= "plugin" then
						return usage(
							"anim studio-export: <graph|harness|plugin> [input.json] [--out <path>] [--name <Name>] [--weapon <name>] [--rig R6] [--fps 60]",
							"lune run kit anim studio-export plugin --out build/animations/SendToParallax.plugin.luau"
						)
					end
					if (mode == "graph" or mode == "harness") and not pos[3] then
						return usage(
							`anim studio-export {mode}: requires an input JSON path`,
							`lune run kit anim studio-export {mode} build/animations/MyClip.clip.json --out build/animations/studio_out`
						)
					end
					local argv = { "kit/anim/studio_export.py", mode }
					if pos[3] then
						table.insert(argv, pos[3])
					end
					for _, key in { "out", "name", "weapon", "rig", "fps" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim studio-export", {
						function()
							return Run.content("anim studio-export", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim studio-export {mode}: exported Roblox Studio assets`)
				end
				if pos[1] == "mannequin" then
					local argv = { "kit/anim/r6_mannequin_web.py" }
					local outHtml = if type(flags.out) == "string"
						then flags.out
						else Config.build("animations") .. "/r6_mannequin.html"
					table.insert(argv, "--out")
					table.insert(argv, outHtml)
					for _, key in { "from-clip", "from-poses", "name", "fps", "port" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.serve then
						table.insert(argv, "--serve")
					end
					return Run.chain("anim mannequin", {
						function()
							return Run.content("anim mannequin", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim mannequin: interactive R6 posable mannequin -> {outHtml}`)
				end
				if pos[1] == "pose-bank" then
					local verb = pos[2]
					if
						verb ~= "index"
						and verb ~= "query"
						and verb ~= "skeleton"
						and verb ~= "build"
						and verb ~= "stats"
					then
						return usage(
							'anim pose-bank: <index|query|skeleton|build|stats> [arg] [--out <path>] [--dirs <d1,d2>] [--top-k 5] [--bank <bank.json>]',
							'lune run kit anim pose-bank query "low guard, blade right" --top-k 5'
						)
					end
					local argv = { "kit/anim/pose_bank.py", verb }
					for i = 3, #pos do
						table.insert(argv, pos[i])
					end
					for _, key in { "out", "dirs", "top-k", "bank", "max-clips" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim pose-bank", {
						function()
							return Run.content("anim pose-bank", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim pose-bank {verb}: searchable R6 pose bank & timing skeletons`)
				end
				if pos[1] == "coupled-pair" then
					if not pos[2] or not pos[3] then
						return usage(
							"anim coupled-pair: <attacker.clip.json> <victim.clip.json> [--contacts <file> | --contact <spec>] [--out-dir <dir>] [--spacing 3.2] [--victim-yaw 180]",
							"lune run kit anim coupled-pair build/animations/Attacker.clip.json build/animations/Victim.clip.json --contact blade_impact:0.20:0.35:RightHand:Torso"
						)
					end
					local argv = { "kit/anim/coupled_pair.py", pos[2], pos[3] }
					for _, key in { "contacts", "contact", "out-dir", "spacing", "victim-yaw" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim coupled-pair", {
						function()
							return Run.content("anim coupled-pair", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, "anim coupled-pair: solved coupled two-character contact constraints")
				end
				if pos[1] == "phase-judge" then
					local verb = pos[2]
					if
						(
							verb ~= "phases"
							and verb ~= "timing"
							and verb ~= "readability"
							and verb ~= "dossier"
							and verb ~= "all"
						) or not pos[3]
					then
						return usage(
							"anim phase-judge: <phases|timing|readability|dossier|all> <clip_or_dossier.json> [--window <lo,hi>] [--tolerance 0.06] [--cam-dist 18.0] [--landmarks <path>]",
							"lune run kit anim phase-judge all build/animations/Slash.clip.json --cam-dist 18.0"
						)
					end
					local argv = { "kit/anim/phase_judge.py", verb, pos[3] }
					for _, key in { "window", "tolerance", "cam-dist", "landmarks" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim phase-judge", {
						function()
							return Run.content("anim phase-judge", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim phase-judge {verb}: evaluated phase biomechanics, timing, and readability`)
				end
				if pos[1] == "review-page" then
					local verb = pos[2]
					if (verb ~= "build" and verb ~= "failure" and verb ~= "serve") or not pos[3] then
						return usage(
							"anim review-page: <build|failure|serve> <Name> [--clip <clip.json>] [--gif <gif>] [--strip <png>] [--prior-strip <png>] [--ref <img_or_gif>] [--out <html_path>] [--reason <text>] [--picture <png>] [--next-action <cmd>] [--html <path>] [--port 8765]",
							"lune run kit anim review-page build KatanaSlash --clip build/animations/KatanaSlash.clip.json"
						)
					end
					local argv = { "kit/anim/move_review_page.py", verb, pos[3] }
					for _, key in
						{
							"clip",
							"gif",
							"strip",
							"prior-strip",
							"ref",
							"out",
							"reason",
							"picture",
							"next-action",
							"html",
							"port",
						}
					do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim review-page", {
						function()
							return Run.content("anim review-page", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim review-page {verb}: generated single-move HTML review page`)
				end
				if pos[1] == "budget" then
					if not pos[2] then
						return usage(
							"anim budget: <clip.json> [--max-keys 900] [--max-bytes 2500000]",
							"lune run kit anim budget build/animations/Slash.clip.json"
						)
					end
					local argv = { "kit/anim/budget_gate.py", pos[2] }
					for _, key in { "max-keys", "max-bytes" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim budget", {
						function()
							return Run.content("anim budget", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim budget: audited clip performance budget for {pos[2]}`)
				end
				if pos[1] == "smpl-retarget" then
					if not pos[2] then
						return Run.fail(
							"anim smpl-retarget",
							"usage: lune run kit anim smpl-retarget <in.npz|pt|json> --out <clip.json> [--rig R6|R15] [--fps 30]",
							C.CONTENT
						)
					end
					local argv = { "kit/anim/smpl_retarget.py", pos[2] }
					for _, key in { "out", "rig", "fps", "name", "backend" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					return Run.chain("anim smpl-retarget", {
						function()
							return Run.content("anim smpl-retarget", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, "anim smpl-retarget: SMPL motion retargeted to Roblox rig")
				end
				if pos[1] == "traj-opt" then
					if not pos[2] or not pos[3] then
						return Run.fail(
							"anim traj-opt",
							"usage: lune run kit anim traj-opt <optimize|from-smpl> <in_path> --out <clip.json> [--category combat|locomotion|acrobatic|idle_emote]",
							C.CONTENT
						)
					end
					local argv = { "kit/anim/r6_traj_opt.py", pos[2], pos[3] }
					for _, key in { "out", "category", "name", "stage1-steps", "stage2-steps" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags["loop"] then
						table.insert(argv, "--loop")
					end
					return Run.chain("anim traj-opt", {
						function()
							return Run.content("anim traj-opt", Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, "anim traj-opt: differentiable R6-FK trajectory optimization complete")
				end
				if pos[1] == "usage" then
					local argv = { "kit/anim/usage_ledger.py" }
					for _, key in { "days", "stage", "ledger", "routes" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags["unused-only"] then
						table.insert(argv, "--unused-only")
					end
					if flags.json then
						table.insert(argv, "--json")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.USAGE
				end
				if pos[1] == "route-card" then
					local verb = pos[2] or "check"
					local argv = { "kit/anim/route_card.py", verb }
					if type(flags.out) == "string" then
						table.insert(argv, "--out")
						table.insert(argv, flags.out)
					end
					if flags.json then
						table.insert(argv, "--json")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "ref-board" then
					if not pos[2] then
						return usage(
							"anim ref-board: <dossier> [--out <dir>] [--images <dir>] [--json]",
							"lune run kit anim ref-board katana_kesa"
						)
					end
					local argv = { "kit/anim/ref_board.py", pos[2] }
					for _, key in { "out", "images" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.json then
						table.insert(argv, "--json")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "evidence" then
					if not pos[2] then
						return usage(
							"anim evidence: <Name> [--dossier <move>] [--clip <clip.json>] [--out <dir>] [--json]",
							"lune run kit anim evidence BoxingIdle"
						)
					end
					local argv = { "kit/anim/evidence_page.py", pos[2] }
					for _, key in { "dossier", "clip", "out" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.json then
						table.insert(argv, "--json")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "fidelity" then
					local argv = { "kit/anim/fidelity.py" }
					if flags.all or not pos[2] then
						table.insert(argv, "--all")
					else
						table.insert(argv, pos[2])
					end
					for _, key in { "clip", "model" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.json then
						table.insert(argv, "--json")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "probe-features" then
					local argv = { "kit/anim/roblox_probes.py" }
					for _, key in { "out", "clips-dir" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.json then
						table.insert(argv, "--json")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "loved-adapt" then
					local sub = pos[2]
					if sub ~= "index" and sub ~= "retrieve" and sub ~= "adapt" then
						return usage(
							'anim loved-adapt: index [--category <cat>] | retrieve "<prompt>" [--category <cat>] [--top-k 5] | adapt "<prompt>" --name <Name> [--style proper] [--mirror] [--tempo 1.0] [--category <cat>] [--clip-id <id>] --out <clip.json>',
							'lune run kit anim loved-adapt retrieve "punch combo" --category combat --top-k 5'
						)
					end
					if (sub == "retrieve" or sub == "adapt") and not pos[3] then
						return usage(
							`anim loved-adapt {sub}: requires "<prompt>"`,
							`lune run kit anim loved-adapt {sub} "punch combo"`
						)
					end
					local argv = { "kit/anim/loved_r6_adapt.py", sub }
					if pos[3] then
						table.insert(argv, pos[3])
					end
					for _, key in { "category", "top-k", "name", "style", "tempo", "clip-id", "out", "root" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.mirror then
						table.insert(argv, "--mirror")
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "make" then
					if not pos[2] or not pos[3] then
						return usage(
							'anim make: <Name> "<brief>" [--dossier <move>] [--category combat|idle|locomotion] [--from-blend <ref.blend>] [--from-video <mp4_or_pt>] [--engine auto|hymotion|direct|pose_author|footsteps_first|loved_adapt|motionbricks] [--legs ik|fk] [--no-expressive] [--candidates N] [--clean] [--anime] [--resume] [--parallel-candidates] [--skip-tool <tool> --why "<reason>"] [--dry-run]',
							'lune run kit anim make KatanaSlash "clean overhead katana cut" --dry-run'
						)
					end
					local argv = { "kit/anim/make_orchestrator.py", pos[2], pos[3] }
					for _, key in
						{
							"dossier",
							"category",
							"set",
							"clip",
							"why",
							"out",
							"routes",
							"from-blend",
							"from-video",
							"engine",
							"legs",
							"candidates",
							"style",
							"polish-rounds",
							"prompt",
							"intent",
							"footwork",
							"vlm-mode",
							"change",
							"moveset",
							"pair-spec",
							"steps",
							"stride",
							"max-workers",
							"hitstop-frames",
							"sfx-times",
							"weapon-meta",
							"key-poses",
							"footsteps-mode",
						}
					do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if type(flags.list) == "table" and type(flags.list["skip-tool"]) == "table" then
						for _, st in flags.list["skip-tool"] do
							table.insert(argv, "--skip-tool")
							table.insert(argv, tostring(st))
						end
					elseif flags["skip-tool"] ~= nil then
						table.insert(argv, "--skip-tool")
						table.insert(argv, tostring(flags["skip-tool"]))
					end
					for _, bkey in
						{
							"dry-run",
							"json",
							"feel",
							"gallery",
							"strict-contracts",
							"no-sheet",
							"reuse-clip",
							"auto",
							"allow-unsafe-skip",
							"clean",
							"no-auto-clean",
							"anime",
							"resume",
							"no-cache",
							"parallel-candidates",
							"expressive",
							"no-expressive",
						}
					do
						if flags[bkey] then
							table.insert(argv, `--{bkey}`)
						end
					end
					local ok, res = pcall(process.exec, Run.tool("python"), argv, { stdio = "inherit" })
					return if ok and res.ok then C.PASS else C.CONTENT
				end
				if pos[1] == "repair" then
					if not pos[2] then
						return usage(
							"anim repair: <Name> [--fast-turn] [--insert-frames] [--force] [--out <file>]",
							"lune run kit anim repair KatanaSlash --fast-turn"
						)
					end
					local cp = `{Config.build("animations")}/{pos[2]}_R6.clip.json`
					if not fs.isFile(cp) then
						cp = `{Config.build("animations")}/{pos[2]}.clip.json`
					end
					local argv = { "kit/anim/turn_repair.py", cp }
					if flags["insert-frames"] then
						table.insert(argv, "--insert-frames")
					end
					if flags.force then
						table.insert(argv, "--force")
					end
					if type(flags.out) == "string" then
						table.insert(argv, "--out")
						table.insert(argv, flags.out)
					end
					return Run.chain("anim", {
						function()
							return Run.content(`anim repair {pos[2]}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim repair {pos[2]}`)
				end
				if pos[1] == "rig" then
					return rigCommand(pos, flags)
				end
				if pos[1] == "dossier" then
					-- the MOVE DOSSIER: the research behind one animation, required before it is built (kit/anim/proc_dossier.py)
					local verb, move = pos[2], pos[3]
					if not (verb == "new" or verb == "check" or verb == "measure" or verb == "footage") or not move then
						return usage(
							"anim dossier: new <move> [--category idle|combat|locomotion|reaction|emote] | check <move> | measure <move> <Clip> | footage <move> <video.mp4|landmarks.json> [--start S --end S]",
							"lune run kit anim dossier new front_kick --category combat"
						)
					end
					if verb == "footage" then
						-- REAL FOOTAGE of the move -> its numbers (MediaPipe Pose, VETLOG 2026-10-16): the video's 33 world
						-- landmarks per frame, then every clean kick in it measured (footage_measure.py) - numbers, never poses
						local src = pos[4]
						if not src or not fs.isFile(src) then
							return usage(
								"anim dossier footage: needs a video (or a .landmarks.json) of the move - private, measure-only",
								`lune run kit anim dossier footage {move} _artifacts/footage/{move}/<clip>.mp4`
							)
						end
						local lm = src
						local steps = {}
						local isLandmarks = string.match(string.lower(src), "%.json$") ~= nil
						if isLandmarks and (flags.start ~= nil or flags["end"] ~= nil) then
							return usage(
								"anim dossier footage: --start/--end cut the VIDEO; a landmarks file is measured whole",
								`lune run kit anim dossier footage {move} <clip>.mp4 --start 12 --end 15`
							)
						end
						if not isLandmarks then
							local dir = `_artifacts/footage/{move}`
							fs.writeDir(dir)
							lm = `{dir}/{(string.match(src, "([^/\\]+)%.%w+$") or "clip")}.landmarks.json`
							local ex = { "-I", "kit/anim/footage_landmarks.py", src, lm }
							for _, key in { "start", "end" } do
								if flags[key] ~= nil then
									table.insert(ex, `--{key}`)
									table.insert(ex, tostring(flags[key]))
								end
							end
							table.insert(steps, function()
								return Run.content(`anim footage landmarks {move}`, Run.tool("python"), ex)
							end)
						end
						-- a WEAPON move (--kind swing | spin, kit/anim/footage_weapon.py): the sword hand's strokes or the
						-- body's spin rate; a kick (the default): footage_measure.py
						local kind = flags.kind
						local measureArgs = { "-I", "kit/anim/footage_measure.py", lm }
						if kind == "swing" or kind == "spin" then
							measureArgs = { "-I", "kit/anim/footage_weapon.py", lm, "--kind", kind }
						elseif kind ~= nil then
							return usage(
								"anim dossier footage: --kind is swing or spin (a weapon move); leave it out for a kick",
								`lune run kit anim dossier footage {move} <clip>.mp4 --kind swing`
							)
						end
						table.insert(steps, function()
							return Run.content(`anim footage measure {move}`, Run.tool("python"), measureArgs)
						end)
						return Run.chain("anim", steps, function()
							return C.CONTENT
						end, `anim dossier footage {move}`)
					end
					local argv = { "kit/anim/proc_dossier.py", verb, move }
					if verb == "new" and type(flags.category) == "string" then
						table.insert(argv, "--category")
						table.insert(argv, flags.category)
					elseif verb == "measure" then
						local clipName = pos[4]
						local cp = clipName and (if fs.isFile(clipName) then clipName else clipPathOf(clipName, "R6"))
						if not cp or not fs.isFile(cp) then
							return usage(
								"anim dossier measure: needs a built clip",
								`lune run kit anim dossier measure {move} <Clip>`
							)
						end
						table.insert(argv, cp)
					end
					return Run.chain("anim", {
						function()
							return Run.content(`anim dossier {verb} {move}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim dossier {verb} {move}`)
				end
				if pos[1] == "compare" then
					-- the REFERENCE BESIDE THE RESULT (AAA plan #6, kit/anim/compare.py): the dossier's footage frames at its
					-- phase moments beside our look frames; isolated python (it reads downloaded footage)
					local name = pos[2]
					if not name then
						return usage(
							"anim compare: <Name> [--dossier <move>]",
							"lune run kit anim compare Katana4Kiriage"
						)
					end
					local argv = { "-I", "kit/anim/compare.py", name }
					if type(flags.dossier) == "string" then
						table.insert(argv, "--dossier")
						table.insert(argv, flags.dossier)
					end
					return Run.chain("anim", {
						function()
							return Run.content(
								`anim compare {name}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim compare {name}`)
				end
				if pos[1] == "block" then
					-- the BLOCKING PASS on the owner's rig (AAA plan #1, kit/anim/block.py): a strike move's key poses only,
					-- held, as <Move>Block on R6_IK; --base saves the as-exported bake; --read turns his edits into the
					-- move's key_edits (assets/animations/blocks/<Move>.edits.json)
					local name = pos[2]
					if not name then
						return usage(
							'anim block: <Move> [--edit] [--base | --read]   |   <Move> --sheet [--clip <clip.json> | --move <move.json> | --proc <dossier> [--blade <gesture>]] [--dossier <move>]   |   <Move> --note <pose> "<the owner\'s words>"   |   <Move> --approve "<the owner\'s words>" --by owner --id <the blocking\'s id on the sheet he saw>   |   <Move> --state [--need approved]   |   <Move> --check [--clip <clip.json>]',
							"lune run kit anim block Katana4Kiriage --sheet"
						)
					end
					-- BLOCKING THE OWNER APPROVES FROM A PICTURE (the studio route's A2, kit/anim/blocking.py): --sheet = the
					-- move's key poses HELD at its own timing, on the owner's rig as the pose sheet (every pose large, how
					-- long it is held, his notes on it) + blocking.gif (pose, hold, pose in real time); --note / --approve
					-- keep HIS words with the poses he saw (a note is answered when its pose's own key changed; his yes
					-- names the blocking he saw and goes stale when any pose changes); --state says where it stands.
					-- Nothing here builds the move: no clock starts
					if flags.check then
						-- the FINISHED clip against the poses he approved (A4): the built clip, or one named (--clip)
						local clipPath: string = if type(flags.clip) == "string" then flags.clip else sheetClip(name)
						if not fs.isFile(clipPath) then
							return usage(
								`anim block --check: no built clip of {name} ({clipPath})`,
								`lune run kit anim {name}   |   lune run kit anim block {name} --check --clip <clip.json>`
							)
						end
						return Run.chain("anim", {
							function()
								return Run.content(`kept {name}`, Run.tool("python"), {
									"kit/anim/blocking.py",
									"kept",
									name,
									"--clip",
									clipPath,
									"--anims",
									Config.path("anims"),
								}, { KIT_BUILD = Config.path("build") })
							end,
						}, function()
							return C.CONTENT
						end, `anim block {name} --check`)
					end
					if flags.sheet or flags.note ~= nil or flags.approve ~= nil or flags.state then
						local dir = Config.build("animations") .. `/{name}.blocking`
						local anims = Config.path("anims")
						local env = { KIT_BUILD = Config.path("build") }
						if flags.note ~= nil or flags.approve ~= nil or flags.state then
							local argv: { string }
							if flags.note ~= nil then
								argv = { "kit/anim/blocking.py", "note", name, tostring(flags.note), pos[3] or "" }
							elseif flags.approve ~= nil then
								argv = {
									"kit/anim/blocking.py",
									"approve",
									name,
									if type(flags.approve) == "string" then flags.approve else "",
								}
							else
								argv = { "kit/anim/blocking.py", "state", name }
							end
							for _, a in { "--out", dir, "--anims", anims } do
								table.insert(argv, a)
							end
							if type(flags.by) == "string" then
								table.insert(argv, "--by")
								table.insert(argv, flags.by)
							end
							-- --id: the blocking he said yes to (the id on the sheet he saw); --need: the state a caller requires
							for _, key in { "id", "need" } do
								if type(flags[key]) == "string" then
									table.insert(argv, `--{key}`)
									table.insert(argv, flags[key])
								end
							end
							return Run.chain("anim", {
								function()
									return Run.content(`anim block {name}`, Run.tool("python"), argv, env)
								end,
							}, function()
								return C.CONTENT
							end, `anim block {name}`)
						end
						if not fs.isFile(OWNER_RIG) then
							return usage(
								`anim block --sheet: this project has no {OWNER_RIG} (the rig a blocking is shown on)`,
								"lune run kit anim block <Move>"
							)
						end
						-- where the poses come from: a clip named, a procedural weapon dossier's gesture (--proc), the
						-- move's own keys (assets/animations/<Move>.move.json, generated here: nothing is built), else
						-- the built clip's own key moments
						local source: { string }
						local posedFrom: string? = nil
						local movePath = `{anims}/{name}.move.json`
						if type(flags.clip) == "string" then
							if not fs.isFile(flags.clip) then
								return usage(
									`anim block --sheet: no clip at {flags.clip}`,
									`lune run kit anim block {name} --sheet`
								)
							end
							source = { "--clip", flags.clip }
						elseif type(flags.proc) == "string" then
							source = { "--dossier", flags.proc }
							if type(flags.blade) == "string" then -- (the gesture `kit anim candidates --blade` makes it from)
								table.insert(source, "--gesture")
								table.insert(source, flags.blade)
							end
						elseif type(flags.move) == "string" then -- (a move file elsewhere: a fixture, a draft)
							if not fs.isFile(flags.move) then
								return usage(
									`anim block --sheet: no move file at {flags.move}`,
									`lune run kit anim block {name} --sheet`
								)
							end
							source = { "--from-move", flags.move }
						elseif fs.isFile(movePath) then
							source = { "--from-move", movePath }
						elseif fs.isFile(`{anims}/{name}.pose.json`) then
							-- a HAND-POSED file: the owner's rig poses its keys (its own solver, in Blender) into the
							-- blocking's folder - never the build's clip, no clock - and the blocking holds those keys
							posedFrom = `{anims}/{name}.pose.json`
							source = { "--clip", `{dir}/posed.clip.json`, "--pose", posedFrom }
						elseif fs.isFile(sheetClip(name)) then
							source = { "--clip", sheetClip(name) }
						else
							return usage(
								`anim block --sheet: {name} has no move file ({movePath}) and no built clip`,
								`lune run kit anim block {name} --sheet --clip <clip.json>   |   --proc <dossier>`
							)
						end
						local steps: { () -> Run.Step } = {}
						if posedFrom then
							local posePath: string = posedFrom
							table.insert(steps, function()
								Config.ensureDir(dir)
								return Run.content(`blocking pose {name}`, Run.tool("blender"), {
									"-b",
									OWNER_RIG,
									"--disable-autoexec",
									"--python-exit-code",
									"2",
									"-P",
									"kit/anim/pose_r6.py",
									"--",
									posePath,
									"--out",
									`{dir}/posed.clip.json`,
								}, env)
							end)
						end
						table.insert(steps, function()
							local argv = { "kit/anim/blocking.py", "make", name, "--out", dir, "--anims", anims }
							for _, a in source do
								table.insert(argv, a)
							end
							return Run.content(`blocking {name}`, Run.tool("python"), argv, env)
						end)
						for _, make in
							AnimCmd.sheetSteps(name, {
								dossier = if type(flags.dossier) == "string"
									then flags.dossier
									elseif type(flags.proc) == "string" then flags.proc
									else nil,
								clip = `{dir}/blocking.clip.json`,
								dir = dir,
								move = `{dir}/blocking.move.json`,
								blocking = `{dir}/blocking.json`,
							})
						do
							table.insert(steps, make)
						end
						table.insert(steps, function()
							return Run.content(
								`blocking gif {name}`,
								Run.tool("python"),
								{ "kit/anim/blocking.py", "gif", dir },
								env
							)
						end)
						local code = Run.chain(
							"anim",
							steps,
							function()
								return C.CONTENT
							end,
							`anim block {name}: {dir}/pose_sheet.png (its key poses held, large) + blocking.gif (the poses at their real timing) - the owner's words on a pose: lune run kit anim block {name} --note <pose> "<his words>"; his yes names this sheet's id (--approve "<his words>" --by owner --id <id>)`
						)
						if code == C.PASS then
							local _, line = AnimCmd.sheetState(name, dir)
							Run.out(line or `LOOK: {dir}/`)
						end
						return code
					end
					local verb = if flags.read then "read" elseif flags.base then "base" else "export"
					return Run.chain("anim", {
						function()
							return Run.content(
								`anim block {name}`,
								Run.tool("python"),
								if flags.edit
									then { "kit/anim/block.py", verb, name, "--edit" }
									else { "kit/anim/block.py", verb, name },
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim block {name}`)
				end
				if pos[1] == "plan" then
					-- where ONE action stands in the route + at most five commands per stage (kit/anim/anim_plan.py)
					local name = pos[2]
					if not name then
						return usage(
							"anim plan: <Name> [--dossier <move>]",
							"lune run kit anim plan Roundhouse --dossier roundhouse_kick"
						)
					end
					local argv = { "kit/anim/anim_plan.py", name }
					if type(flags.dossier) == "string" then
						table.insert(argv, "--dossier")
						table.insert(argv, flags.dossier)
					end
					return Run.chain("anim", {
						function()
							return Run.content(`anim plan {name}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim plan {name}`)
				end
				if pos[1] == "picks" then
					-- the PICK SHEET of a candidate round: real-time gifs on the owner's rig (three-quarter + game camera,
					-- the fidelity line), the dossier's cues beside them, hotkeys to pick 1-2 (kit/anim/proc_picks.py)
					local name = pos[2]
					if not name then
						return usage("anim picks: <Name> [--round K]", "lune run kit anim picks Roundhouse --round 0")
					end
					local argv = { "kit/anim/proc_picks.py", name }
					if flags.round ~= nil then
						table.insert(argv, "--round")
						table.insert(argv, tostring(flags.round))
					end
					-- --no-loved: no loved clip beside the cards (ruling 3: loved clips calibrate, they are never a design
					-- source - the governor's re-plan 2026-11-05)
					if flags["no-loved"] ~= nil then
						table.insert(argv, "--no-loved")
					end
					-- then each candidate's kit warnings go ON the sheet, under its card (2026-11-08: on 11-04 every shown
					-- candidate carried "below the loved range" warnings on the limbs the owner then rejected, and nobody saw them)
					local warnArgv = { "kit/anim/pick_warnings.py", name }
					if flags.round ~= nil then
						table.insert(warnArgv, "--round")
						table.insert(warnArgv, tostring(flags.round))
					end
					local picked: Run.Step? = nil
					local pickCode = Run.chain("anim", {
						function()
							local step = Run.content(`anim picks {name}`, Run.tool("python"), argv)
							picked = step
							return step
						end,
						function()
							return Run.content(
								`anim picks {name}: the kit's warnings on the sheet`,
								Run.tool("python"),
								warnArgv
							)
						end,
						function() -- each candidate against the owner's own loved and rejected pieces, by look (a report)
							return require("../lib/alike").roundStep(
								name,
								if flags.round ~= nil then tostring(flags.round) else nil
							)
						end,
						function() -- the lane's taste model orders the round (off until it agrees with the owner enough)
							return require("../lib/alike").tasteStep(
								"anim",
								name,
								if flags.round ~= nil then tostring(flags.round) else nil
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim picks {name}`)
					local pickLook = picked and picked.result and picked.result.look
					if pickCode == C.PASS and type(pickLook) == "string" then
						Run.out(pickLook)
					end
					return pickCode
				end
				if pos[1] == "direction" then
					-- CREATIVE DIRECTION before an original animation (the owner, 2026-10-24: the craft is fine, the
					-- direction is the gap): kit/direction.py --lane anim -> assets/animations/direction/<Piece>.md; frames
					-- are key-pose sheets on the owner's rig; draft -> ready (show him the frames) -> picked
					local name = pos[2]
					if not name then
						return usage(
							"anim direction: <Piece> [--new | --frames]",
							"lune run kit anim direction KatanaIaigiri --new"
						)
					end
					-- --frames: render the options' concept key poses (direction/poses/<Piece><Letter>.pose.json) on the
					-- owner's rig into the doc's Frame pictures (kit/anim/direction_frames.py)
					local argv = if flags.frames == true
						then { "kit/anim/direction_frames.py", name }
						else {
							"kit/direction.py",
							if flags.new == true then "new" else "check",
							`assets/animations/direction/{name}.md`,
							"--lane",
							"anim",
							"--name",
							name,
						}
					return Run.chain("anim", {
						function()
							return Run.content(`anim direction {name}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim direction {name}`)
				end
				if pos[1] == "calibrate" then
					if
						flags.rebuild == true
						or type(flags["sync-from"]) == "string"
						or type(flags.backup) == "string"
					then
						local argv = { "kit/anim/rebuild_data.py" }
						if type(flags["sync-from"]) == "string" then
							table.insert(argv, "--sync-from")
							table.insert(argv, flags["sync-from"])
						end
						if type(flags.backup) == "string" then
							table.insert(argv, "--backup")
							table.insert(argv, flags.backup)
						end
						if flags["dry-run"] == true then
							table.insert(argv, "--dry-run")
						end
						if flags.json == true then
							table.insert(argv, "--json")
						end
						return Run.chain("anim", {
							function()
								return Run.content("anim calibrate rebuild", Run.tool("python"), argv)
							end,
						}, function()
							return C.CONTENT
						end, "anim calibrate --rebuild")
					end
					-- a dossier's ranges taught by the OWNER's loved clips (his own score >= 7 only): each check widened
					-- just enough to hold the clip's measured value, citing his verdict (kit/anim/calibrate.py)
					if not pos[2] or type(flags.from) ~= "string" then
						return usage(
							"anim calibrate: <dossier> --from <Clip>[,<Clip>] [--apply]",
							"lune run kit anim calibrate katana_hit_heavy --from KatanaHitReactionBackHeavy"
						)
					end
					local argv = { "kit/anim/calibrate.py", pos[2], "--from", flags.from }
					if flags.apply == true then
						table.insert(argv, "--apply")
					end
					return Run.chain("anim", {
						function()
							return Run.content(`anim calibrate {pos[2]}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim calibrate {pos[2]}`)
				end
				if pos[1] == "ab" then
					-- BLIND A/B (AAA gaps v2 F3): two versions on the owner's rig as X / Y in a random order, names
					-- revealed only after the pick (kit/anim/ab_picks.py)
					if not pos[2] or not pos[3] then
						return usage(
							"anim ab: <A> <B> [--seed n]",
							"lune run kit anim ab Katana4Kiriage Katana4KiriageV2"
						)
					end
					local argv = { "kit/anim/ab_picks.py", pos[2], pos[3] }
					if flags.seed ~= nil then
						table.insert(argv, "--seed")
						table.insert(argv, tostring(flags.seed))
					end
					return Run.chain("anim", {
						function()
							return Run.content(`anim ab {pos[2]} {pos[3]}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim ab {pos[2]} {pos[3]}`)
				end
				if pos[1] == "gallery" then
					-- GALLERY TUNING (kit/anim/anim_gallery.py, research proposal 10): what the owner's picks and rejections on
					-- a move's rounds taught the taste model that chooses the next `anim candidates` sheet (no name: every move)
					-- or `--html <path>` / `board` for the single-page pipeline review board
					local argv = { "kit/anim/anim_gallery.py" }
					if pos[2] then
						table.insert(argv, pos[2])
					end
					for _, key in { "html", "out", "verify-dir", "build-dir" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							if type(flags[key]) == "string" then
								table.insert(argv, flags[key])
							elseif key == "html" then
								table.insert(argv, `{Config.build("animations")}/review_board.html`)
							end
						end
					end
					return Run.chain("anim", {
						function()
							local step = Run.content("anim gallery", Run.tool("python"), argv)
							-- each move's line (what it learned from, its best guesses) above the summary
							for _, line in string.split(step.tail or "", "\n") do
								if line ~= "" and string.sub(line, 1, 1) ~= "{" then
									print(line)
								end
							end
							return step
						end,
					}, function()
						return C.CONTENT
					end, "anim gallery")
				end
				if pos[1] == "candidates" then
					-- OUR candidates for one action: the dossier's keys varied by the effort sliders, every one gated; the
					-- next round breeds only from the owner's picks (kit/anim/proc_candidates.py); the SHEET is chosen from a
					-- bigger gate-clean pool by gallery tuning - spaced apart by motion, steered by the owner's picks and
					-- rejections (kit/anim/anim_gallery.py)
					local name = pos[2]
					if not name then
						return usage(
							"anim candidates: <Name> [--dossier <move>] [--n 8] [--round K --parents <id>,<id>] [--fresh --change '<what>'] [--intent calm|proper|aggressive] [--blade <gesture>] [--footwork planted|turning] [--taste] [--overwrite]",
							"lune run kit anim candidates Roundhouse --dossier roundhouse_kick --n 8"
						)
					end
					-- POSES FIRST (AnimCmd.blockingLock): candidates ARE motion - a new sword move's are not made before
					-- the owner's yes to its key poses (a kick or a reaction has no blocking before its motion yet: free)
					if not AnimCmd.beforeBlocking()[name] then
						local dossierName = if type(flags.dossier) == "string" then flags.dossier else ""
						local gesture = if type(flags.blade) == "string" then flags.blade else ""
						local pair = `{name}=blade={dossierName}={gesture}`
						local stop = AnimCmd.designLock({ pair }) or AnimCmd.blockingLock({ pair })
						if stop then
							return Run.report("anim", {}, C.CONTENT, stop.summary, stop.next_action)
						end
					end
					local argv = { "kit/anim/proc_candidates.py", name }
					-- --by <who>: who picked the --parents (default the owner; an agent breeding under a blanket approval
					-- says so, and gallery tuning never learns the owner's taste from it)
					-- --intent: what the move MEANS (the owner, 2026-11-10: "there's aggressive, there's calm, there is
					-- proper") - read from the loved R6 strikes' tempo (kit/anim/intent.py), a candidate reading as another
					-- intent refused
					-- --blade <gesture>: the dossier's move made on the procedural weapon route (proc_blade) from a craft
					-- gesture in assets/animations/gestures (a two-handed one keeps both fists on the hilt) - candidates only
					for _, key in { "dossier", "n", "round", "parents", "change", "by", "intent", "blade", "footwork" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					for _, key in { "fresh", "overwrite", "taste" } do
						if flags[key] then
							table.insert(argv, `--{key}`)
						end
					end
					local made: Run.Step? = nil
					local code = Run.chain("anim", {
						function()
							local step = Run.content(`anim candidates {name}`, Run.tool("python"), argv)
							made = step
							return step
						end,
					}, function()
						return C.CONTENT
					end, `anim candidates {name}`)
					-- (the round's clips are not pictures yet: its last line names the commands that make them)
					local look = made and made.result and made.result.look
					if code == C.PASS and type(look) == "string" then
						Run.out(look)
					end
					return code
				end
				if pos[1] == "edit" then
					-- the posed rig (a pose source's build) becomes the source: the owner edits it in Blender
					local name = pos[2]
					if not name then
						return usage("anim edit: needs a name", "lune run kit anim edit GreatswordLight1")
					end
					local from = Config.build("animations") .. `/{name}.r6.blend`
					local to = `{Config.path("anims")}/{name}.blend`
					if not fs.isFile(from) then
						return usage(`anim edit: no {from} (a pose source builds it)`, `lune run kit anim {name}`)
					end
					if fs.isFile(to) and not flags.force then
						return usage(
							`anim edit: {to} exists - it is already the source (open it in Blender)`,
							`lune run kit anim edit {name} --force (replaces your edits with the pose source's build)`
						)
					end
					fs.writeFile(to, fs.readFile(from))
					return Run.report(
						"anim",
						{},
						C.PASS,
						`anim edit: {to} - open it in Blender (the owner's rig, IK legs, the motion on its controllers); kit anim {name} bakes it from now on. The left hand on the hilt is KEYED per frame (Arm.L): change Arm.R and re-pose Arm.L too`,
						`edit, save, then: lune run kit anim {name} && lune run kit anim look {name} --rig R6`
					)
				end
				if pos[1] == "moveset" then
					-- Linked moveset builder subcommands (kit/anim/moveset_builder.py): verify | reel | variants
					local mverb = pos[2]
					if mverb == "verify" or mverb == "reel" or mverb == "variants" then
						if not pos[3] then
							return usage(
								`anim moveset {mverb}: requires at least one clip JSON path`,
								`lune run kit anim moveset {mverb} build/animations/M1.clip.json`
							)
						end
						local argv = { "kit/anim/moveset_builder.py", mverb }
						for i = 3, #pos do
							table.insert(argv, pos[i])
						end
						for _, key in
							{
								"guard",
								"out",
								"name",
								"max-seam-deg",
								"max-stance-deg",
								"out-html",
								"out-json",
								"count",
								"out-dir",
								"max-drift-deg",
								"max-pos-drift",
								"seed",
							}
						do
							if flags[key] ~= nil then
								table.insert(argv, `--{key}`)
								table.insert(argv, tostring(flags[key]))
							end
						end
						return Run.chain("anim moveset", {
							function()
								return Run.content(`moveset {mverb}`, Run.tool("python"), argv)
							end,
						}, function()
							return C.CONTENT
						end, `anim moveset {mverb}: linked moveset verification / reel / style variants`)
					end
					-- a MOVESET checked as one thing (kit/anim/moveset.py): every move derived from loved curves, chain seams,
					-- guard, tempo, snaps, a contact sheet and chain previews; or `--check-clips <c1,c2,...>` on built clips
					if flags["check-clips"] ~= nil then
						local argv = { "kit/anim/moveset.py", "--check-clips" }
						if type(flags["check-clips"]) == "string" then
							table.insert(argv, flags["check-clips"])
						end
						for i = 2, #pos do
							table.insert(argv, pos[i])
						end
						for _, key in { "name", "guard", "max-seam", "max-seam-pos", "sheet" } do
							if flags[key] ~= nil then
								table.insert(argv, `--{key}`)
								table.insert(argv, tostring(flags[key]))
							end
						end
						return Run.chain(
							"anim",
							{
								function()
									return Run.content(
										"moveset check-clips",
										Run.tool("python"),
										argv,
										{ KIT_BUILD = Config.path("build") }
									)
								end,
							},
							function()
								return C.CONTENT
							end,
							"anim moveset --check-clips"
						)
					end
					local set = pos[2]
					local file = if set then `{Config.path("anims")}/movesets/{set}.json` else nil
					if not file or not fs.isFile(file) then
						return usage(
							"anim moveset: needs a set in assets/animations/movesets/<Set>.json or --check-clips <c1,c2>",
							"lune run kit anim moveset Brawler"
						)
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`moveset {set}`,
									Run.tool("python"),
									{ "kit/anim/moveset.py", file },
									{ KIT_BUILD = Config.path("build") }
								)
							end,
						},
						function()
							return C.CONTENT
						end,
						`anim moveset: build/animations/{set}.moveset.png (contact sheet) - then lune run kit anim <Move> for each move`
					)
				end
				if
					pos[1] == "library"
					or pos[1] == "find"
					or pos[1] == "compose"
					or pos[1] == "critic"
					or pos[1] == "cutscene"
				then
					-- "animate ANYTHING on R6" (owner-approved 2026-10-12): a model DIRECTS in words, real human-made R6
					-- motion PERFORMS - the model never sets a joint. library = describe + cut + learn the critic;
					-- find = words -> clips (or pieces with --take); compose = a script of worded steps -> one clip from
					-- real pieces; critic = P(human-made); cutscene = actors + beats -> one rendered scene
					local steps: { string } = {}
					if pos[1] == "library" then
						steps = {
							"kit/anim/motion_lib.py|build",
							"kit/anim/motion_vocab.py|build",
							"kit/anim/motion_critic.py|train",
						}
					elseif pos[1] == "find" then
						if not pos[2] then
							return usage(
								"anim find: needs words",
								'lune run kit anim find "heavy two handed overhead slam"'
							)
						end
						steps = if flags.take ~= nil
							then { `kit/anim/motion_vocab.py|find|{pos[2]}|--take|{tostring(flags.take)}` }
							else { `kit/anim/motion_lib.py|find|{pos[2]}` }
					elseif pos[1] == "compose" or pos[1] == "cutscene" then
						if not pos[2] or not fs.isFile(pos[2]) then
							return usage(
								`anim {pos[1]}: needs a script file`,
								if pos[1] == "compose"
									then "write {name, steps: [{say, take}]} (kit/anim/motion_vocab.py), then lune run kit anim compose <file> --render"
									else "write {name, actors, beats} (kit/anim/cutscene.py), then lune run kit anim cutscene <file>"
							)
						end
						local tool = if pos[1] == "compose"
							then "kit/anim/motion_vocab.py|compose"
							else "kit/anim/cutscene.py|make"
						local s = `{tool}|{pos[2]}`
						if flags.render ~= nil and pos[1] == "compose" then
							s ..= "|--render"
						end
						-- --timeline: the cutscene for the GAME, its timeline -> KitAnimations.Cutscenes (src/kit/Cutscene plays it);
						-- --plan: the plan alone, no render
						if pos[1] == "cutscene" and flags.timeline ~= nil then
							s ..= `|--game|{Config.path("animOut")}`
						elseif pos[1] == "cutscene" and flags.plan ~= nil then
							s ..= "|--plan"
						end
						if flags.seed ~= nil then
							s ..= `|--seed|{tostring(flags.seed)}`
						end
						steps = { s }
					else
						if not pos[2] then
							return usage(
								"anim critic: needs clip files",
								"lune run kit anim critic build/animations/GsM1.clip.json"
							)
						end
						local s = "kit/anim/motion_critic.py|score"
						for i = 2, #pos do
							s ..= `|{pos[i]}`
						end
						steps = { s }
					end
					local fns = {}
					for _, s in steps do
						local argv = string.split(s, "|")
						table.insert(fns, function()
							return Run.content(
								`{pos[1]} {argv[1]}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end)
					end
					return Run.chain("anim", fns, function()
						return C.CONTENT
					end, `anim {pos[1]}: done`)
				end
				if pos[1] == "export" then
					-- a clip OUT of Roblox (2026-10-24): kit/anim/export_clip.py -> build/export/<Name>.glb (glTF 2.0: the six
					-- R6 parts + a sword clip's blade as animated nodes, the root travel in), --fbx adds <Name>.fbx through
					-- Blender - for Blender, Unity, Unreal, Godot, three.js, a video editor
					local name = pos[2]
					if not name then
						return usage("anim export: needs a clip name", "lune run kit anim export KatanaKaeshi [--fbx]")
					end
					-- (--cutscene: a planned cutscene's every actor on one clock - kit/anim/cutscene.py's scene.json)
					local r6u = `{Config.build("animations")}/{name}_R6.clip.json`
					local r6 = `{Config.build("animations")}/{name}.r6.clip.json`
					local any = `{Config.build("animations")}/{name}.clip.json`
					local src = if flags.cutscene ~= nil
						then `_artifacts/r6lib/cutscenes/{name}/scene.json`
						elseif fs.isFile(r6u) then r6u
						elseif fs.isFile(r6) then r6
						else any
					if not fs.isFile(src) then
						return usage(
							`anim export: no built {if flags.cutscene ~= nil then "cutscene" else "clip"} {name}`,
							if flags.cutscene ~= nil
								then `lune run kit anim cutscene assets/animations/cutscenes/{name}.json --plan  (then export it)`
								else `lune run kit anim {name}  (then export it)`
						)
					end
					local outDir = Config.build("export")
					Config.ensureDir(outDir)
					local argv = { "kit/anim/export_clip.py", src, `{outDir}/{name}.glb` }
					if flags.cutscene ~= nil then
						table.insert(argv, "--cutscene")
					end
					if flags.gltf ~= nil then
						table.insert(argv, "--gltf")
					end
					if flags["studio-bundle"] ~= nil then
						table.insert(argv, "--studio-bundle")
						table.insert(
							argv,
							if type(flags["studio-bundle"]) == "string" then flags["studio-bundle"] else outDir
						)
					end
					if flags.rbxmx ~= nil then
						table.insert(argv, "--rbxmx")
						table.insert(
							argv,
							if type(flags.rbxmx) == "string" then flags.rbxmx else `{outDir}/{name}.rbxmx`
						)
					end
					if flags.markers ~= nil then
						table.insert(argv, "--markers")
						table.insert(
							argv,
							if type(flags.markers) == "string" then flags.markers else `{outDir}/{name}.markers.json`
						)
					end
					for _, key in { "category", "name" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags.fbx ~= nil then
						table.insert(argv, "--fbx")
						table.insert(argv, `{outDir}/{name}.fbx`)
					end
					local steps: { () -> Run.Step } = {}
					if flags.cutscene == nil and fs.isFile(`.verify/make/{name}.json`) then
						table.insert(steps, function()
							return Run.content(
								`guard {name}`,
								Run.tool("python"),
								{ "kit/anim/pipeline_guard.py", name, "--clip", src }
							)
						end)
					end
					table.insert(steps, function()
						return Run.content(`export {name}`, Run.tool("python"), argv)
					end)
					return Run.chain(
						"anim",
						steps,
						function()
							return C.CONTENT
						end,
						`anim export: {outDir}/{name}.glb{if flags.fbx ~= nil then " + .fbx" else ""} - open it in Blender or any glTF viewer`
					)
				end
				if pos[1] == "roto" then
					-- POSE BY POINTING (AAA gaps v2 A3): click the joints on any picture -> an R6 pose fitted to them
					-- (kit/anim/roto.py; the page runs until Save) -> assets/animations/poses/<Pose>.roto.json
					local picture = pos[2]
					if not picture or type(flags.as) ~= "string" then
						return usage(
							"anim roto: <picture> --as <Pose> [--clicks <clicks.json>]",
							"lune run kit anim roto refs/underhip_frame.png --as UnderhipTop"
						)
					end
					local argv = if type(flags.clicks) == "string"
						then { "kit/anim/roto.py", "fit", picture, "--as", flags.as, "--clicks", flags.clicks }
						else { "kit/anim/roto.py", "serve", picture, "--as", flags.as }
					return Run.chain("anim", {
						function()
							return Run.content(
								`roto {flags.as}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim roto {flags.as}: done`)
				end
				if pos[1] == "film" then
					-- FILM YOURSELF (AAA gaps v2 A2): a phone video of the move -> MediaPipe -> the key frames -> R6 key poses
					-- (kit/anim/film_keys.py through the pose-by-pointing fitter)
					if not pos[2] or type(flags.as) ~= "string" then
						return usage(
							"anim film: <video.mp4> --as <Move> [--start s] [--end s] [--keys n]",
							"lune run kit anim film my_kick.mp4 --as KickFilm --start 1.2 --end 2.4"
						)
					end
					local argv = { "kit/anim/film_keys.py", pos[2], "--as", flags.as }
					for _, f in { "start", "end", "keys" } do
						if type(flags[f]) == "string" then
							table.insert(argv, "--" .. f)
							table.insert(argv, flags[f])
						end
					end
					return Run.chain("anim", {
						function()
							return Run.content(
								`film {flags.as}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim film {flags.as}: done`)
				end
				if pos[1] == "polish" then
					-- LAYERED POLISH, root outward (AAA gaps v2 A4): which layer to smooth next (kit/anim/polish.py)
					if not pos[2] then
						return usage("anim polish: <Name>", "lune run kit anim polish Katana1Kesa")
					end
					return Run.chain("anim", {
						function()
							return Run.content(
								`polish {pos[2]}`,
								Run.tool("python"),
								{ "kit/anim/polish.py", pos[2] },
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim polish {pos[2]}: done`)
				end
				if pos[1] == "design" then
					-- THE ATTACK SET'S DESIGN PAGE (the studio route's A1, kit/anim/set_design.py): a string of attacks
					-- designed before any of them is posed - each one's cut on the wheel, its height, what the body does,
					-- its frame budget, its intent, the pose it ends in, what follows - with two attacks that are too alike
					-- named COUSINS (by design, and by measure once their keys exist), the owner's yes to the design as it
					-- is, and the lock: a new move of the set is not made before that yes
					local set = pos[2]
					if not set then
						return usage(
							'anim design: <Set> [--new --attacks <n> [--weapon <word>] | --from <a.move.json>,<b.move.json>,... | --approve "<the owner\'s words>" --by owner --id <the id on the page he saw> | --state [--need approved]]',
							"lune run kit anim design KatanaString --new --attacks 5"
						)
					end
					local designs = Config.path("anims") .. "/designs"
					local out = Config.build("animations") .. `/{set}.design.png`
					local argv: { string }
					if flags.new then
						if not tonumber(flags.attacks) then
							return usage(
								"anim design --new: how many attacks? --attacks <n> (two or more)",
								`lune run kit anim design {set} --new --attacks 5`
							)
						end
						argv = { "new", set, "--attacks", tostring(flags.attacks) }
						if type(flags.weapon) == "string" then
							table.insert(argv, "--weapon")
							table.insert(argv, flags.weapon)
						end
					elseif type(flags.from) == "string" then
						argv = { "from-moves", set }
						for _, p in string.split(flags.from, ",") do
							if p ~= "" then
								table.insert(argv, p)
							end
						end
						if type(flags.weapon) == "string" then
							table.insert(argv, "--weapon")
							table.insert(argv, flags.weapon)
						end
					elseif flags.approve ~= nil then
						argv = { "approve", set, if type(flags.approve) == "string" then flags.approve else "" }
						for _, key in { "by", "id" } do
							if type(flags[key]) == "string" then
								table.insert(argv, `--{key}`)
								table.insert(argv, flags[key])
							end
						end
						table.insert(argv, "--page") -- (his yes is to the page that was drawn: `kit anim design <Set>`)
						table.insert(argv, out)
					elseif flags.state then
						argv = { "state", set }
						if type(flags.need) == "string" then
							table.insert(argv, "--need")
							table.insert(argv, flags.need)
						end
					else
						argv = { "page", set, "--out", out }
					end
					table.insert(argv, 1, "kit/anim/set_design.py")
					table.insert(argv, "--designs")
					table.insert(argv, designs)
					local isPage = argv[2] == "page"
					local made: Run.Step? = nil
					local code = Run.chain("anim", {
						function()
							local step = Run.content(
								`design {set}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
							made = step
							return step
						end,
					}, function()
						return C.CONTENT
					end, `anim design {set}: {designs}/{set}.design.json`)
					-- the page is drawn whether the design passes or not: its problems are ON it
					if isPage and made and made.result and type(made.result.page) == "string" then
						Run.out(
							`LOOK: {made.result.page} - the design page of {set}: every attack's cut on the wheel (red = designed, blue = its keys), its frame budget, the string's rhythm, the problems and notes on top`
						)
					end
					return code
				end
				if pos[1] == "match" then
					-- THE TABLES THE GAME MATCHES AGAINST (kit/anim/match_tables.py; the owner's method lists: pose
					-- matching, distance matching, motion matching), baked from built clips for src/kit/AnimMatch.luau:
					--   kit anim match pose <clip.json> --out <table.json>
					--   kit anim match distance <clip.json> [--to <Event>] --out <table.json>
					--   kit anim match motion <clip.json> <clip.json>... --out <db.json>
					local kind = pos[2]
					if
						(kind ~= "pose" and kind ~= "distance" and kind ~= "motion")
						or not pos[3]
						or type(flags.out) ~= "string"
					then
						return usage(
							"anim match: pose|distance|motion <clip.json | the name of a built clip>... [--to <Event>] --out <table.json>",
							"python kit/anim/match_tables.py   (its first lines say what each table is)"
						)
					end
					local argv = { "kit/anim/match_tables.py", kind }
					for i = 3, #pos do
						-- a file, or the NAME of a built clip (its R6 version when the build made one)
						local given = pos[i]
						local found = if fs.isFile(given)
							then given
							elseif fs.isFile(clipPathOf(given, "R6")) then clipPathOf(given, "R6")
							elseif fs.isFile(clipPathOf(given)) then clipPathOf(given)
							else nil
						if not found then
							return usage(
								`anim match: {given} is neither a file nor a built clip ({clipPathOf(given)} or {clipPathOf(
									given,
									"R6"
								)})`,
								"give the clip's file, or build the clip first and give its name"
							)
						end
						table.insert(argv, found)
					end
					if type(flags.to) == "string" then
						table.insert(argv, "--to")
						table.insert(argv, flags.to)
					end
					table.insert(argv, "--out")
					table.insert(argv, flags.out)
					return Run.chain("animmatch", {
						function()
							return Run.content(`match {kind}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim match {kind}: {flags.out}`)
				end
				if pos[1] == "auto" then
					local name = pos[2]
					if not name or not flags.dossier then
						return usage(
							"anim auto: <Name> --dossier <move> [--blade <gesture>] [--intent calm|proper|aggressive] [--budget 120] [--seed 1] [--no-render]",
							"lune run kit anim auto KatanaKesa --dossier katana_kesa --blade katana_kesa_cut --intent proper"
						)
					end
					local argv = { "kit/anim/autoloop.py", name }
					for _, key in { "dossier", "blade", "intent", "budget", "seed" } do
						if flags[key] ~= nil then
							table.insert(argv, `--{key}`)
							table.insert(argv, tostring(flags[key]))
						end
					end
					if flags["no-render"] then
						table.insert(argv, "--no-render")
					end
					return Run.chain("anim", {
						function()
							return Run.content(
								`auto {name}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim auto {name}`)
				end
				if pos[1] == "taste" then
					-- REJECTED by the owner 2026-11-28, 1/10 (B6): making or serving a session refuses; --learn and --show still work
					if flags.serve or (not flags.learn and not flags.show) then
						return Run.report(
							"anim",
							{},
							C.CONTENT,
							"anim taste: REFUSED - the owner rejected the taste session 1/10 (2026-11-28): \"I'm not gonna do "
								.. "this for every animation we make ... We have to be able to perfect animations without doing all "
								.. "this BS\" (kit/knowledge/vault/anim/verdicts/taste-session--2026-11-28.md, the graveyard's "
								.. "taste_session row). He is not the optimizer: no pairs to tap. --learn and --show still read "
								.. "the taps already saved",
							"never put a tapping page in front of him: build the move from its sources and show him the finished "
								.. 'one - lune run kit anim <Name>, then lune run kit verdict anim <Name> <0-10> "<his words>"'
						)
					end
					local name = pos[2]
					if not name and flags.learn then
						return usage(
							"anim taste: <Name> --learn [--session K] | --show (his learned profile; making or serving a session is refused: the owner's 1/10)",
							"lune run kit anim taste KatanaKesa --learn"
						)
					end
					local argv: { string } = if flags.learn
						then { "kit/anim/taste_session.py", "learn", name :: string }
						else { "kit/anim/taste_session.py", "profile" }
					if flags.session ~= nil and flags.learn then
						table.insert(argv, "--session")
						table.insert(argv, tostring(flags.session))
					end
					local label = if flags.learn then `taste {name}` else "taste profile"
					return Run.chain("anim", {
						function()
							return Run.content(label, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim {label}`)
				end
				if pos[1] == "prop" then
					-- A PROP'S CLIPS, THE WHOLE WAY (kit/anim/prop_rig.py go; the owner's method lists: object animation):
					-- <anims>/props/<Prop>.prop.json (boxes on hinges and slides) -> its rig; every keyframe spec in
					-- <anims>/props/<Prop>/ -> a clip held to the prop's joints -> the KeyframeSequence model the game
					-- plays, in <animOut>/props/<Prop>/ (models only; the rig, clips and manifest go to
					-- build/animations/props/<Prop>). A clip that breaks a joint leaves no model.
					-- --dir <props folder> / --out <folder>: another place (a fixture, a draft)
					-- --model: the prop is a MODEL THE 3D LANE BUILT with moving parts (a.joint): its rig is read from
					-- build/models/<Prop>.manifest.json, the joints src/kit/Models.luau spawns (--model <manifest>: another)
					local prop = pos[2]
					if not prop then
						return usage(
							"anim prop: <Prop> [--model [<manifest>] [--tool] [--check]] [--dir <props folder>] [--out <folder>]",
							"lune run kit anim prop Chest"
						)
					end
					local dir = if type(flags.dir) == "string" then flags.dir else Config.path("anims") .. "/props"
					local out = if type(flags.out) == "string"
						then flags.out
						else Config.path("animOut") .. `/props/{prop}`
					local propFile = `{dir}/{prop}.prop.json`
					if flags.model then
						propFile = if type(flags.model) == "string"
							then flags.model
							else Config.build("models") .. `/{prop}.manifest.json`
						if not fs.isFile(propFile) then
							return usage(
								`anim prop: no {propFile} (the built model's manifest: build it first)`,
								`lune run kit asset {prop}`
							)
						end
					elseif not fs.isFile(propFile) then
						return usage(
							`anim prop: no {propFile} (the prop's parts, pivots, hinges and slides)`,
							"python kit/anim/prop_rig.py   (its first lines show the file; a built model: --model)"
						)
					end
					if flags.model and flags.check then
						-- the clips the last build left, against the joints the model has NOW
						return Run.chain("animprop", {
							function()
								return Run.content(
									`prop {prop} (its clips against the model's joints)`,
									Run.tool("python"),
									{
										"kit/anim/prop_rig.py",
										"stale",
										propFile,
										"--props",
										Config.build("animations") .. `/props/{prop}/{string.lower(prop)}.props.json`,
									}
								)
							end,
						}, function()
							return C.CONTENT
						end, `anim prop {prop}: its clips were built on the joints the model has now`)
					end
					local argv = { "kit/anim/prop_rig.py", "go", propFile }
					local specs = {}
					if fs.isDir(`{dir}/{prop}`) then
						for _, f in fs.readDir(`{dir}/{prop}`) do
							if string.sub(f, -5) == ".json" then
								table.insert(specs, `{dir}/{prop}/{f}`)
							end
						end
					end
					table.sort(specs)
					if #specs == 0 then
						return usage(
							`anim prop: no keyframe spec in {dir}/{prop}/ (one .json a clip, "rig": "{prop}")`,
							`lune run kit anim prop {prop}`
						)
					end
					for _, sp in specs do
						table.insert(argv, sp)
					end
					table.insert(argv, "--out")
					table.insert(argv, out)
					table.insert(argv, "--name") -- (the file must BE this prop: its specs name it)
					table.insert(argv, prop)
					if flags.tool then
						table.insert(argv, "--tool") -- (spawned by Models.tool: its root is named Handle)
					end
					table.insert(argv, "--keep") -- (the rig, the clips and the manifest: beside the build, never in the game's tree)
					table.insert(argv, Config.build("animations") .. `/props/{prop}`)
					return Run.chain("animprop", {
						function()
							return Run.content(
								`prop {prop}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim prop {prop}: {out}/ (its rig, a model and a clip for each spec)`)
				end
				if pos[1] == "timing" then
					-- THE TIMING CHART of a built move or of any clip (kit/anim/timing_chart.py): the striker's spacing frame
					-- by frame with the keys and the Hit marked, and its reading in words. Every sheet carries the same chart
					-- (timing.png); this is the chart alone, in a second, with no render
					local name = pos[2]
					if not name then
						return usage(
							"anim timing: <Name> [--clip <clip.json>] [--move <move.json> | --no-move]",
							"lune run kit anim timing GreatswordSideCut"
						)
					end
					local clipFlag: string? = if type(flags.clip) == "string" then flags.clip else nil
					local clip = clipFlag or sheetClip(name)
					if not fs.isFile(clip) then
						return usage(
							if clipFlag
								then `anim timing: no clip at {clipFlag}`
								else `anim timing: no built clip of {name}`,
							`lune run kit anim {name}`
						)
					end
					-- the move file of the NAME belongs to the built clip of that name: a clip named by --clip is charted
					-- alone unless its move is named too (--move); --no-move charts any clip alone
					local movePath: string? = nil
					if flags.move ~= nil then
						if type(flags.move) ~= "string" or not fs.isFile(flags.move) then
							return usage(
								`anim timing: no move file at {tostring(flags.move)}`,
								`lune run kit anim timing {name} --move <move.json>`
							)
						end
						movePath = flags.move
					elseif not clipFlag and not flags["no-move"] then
						movePath = `{Config.path("anims")}/{name}.move.json`
					end
					local out = if clipFlag
						then (string.gsub(string.gsub(clipFlag, "\\", "/"), "%.clip%.json$", "")) .. ".timing.png"
						else Config.build("animations") .. `/{name}.timing.png`
					local argv = { "kit/anim/timing_chart.py", clip, "--out", out }
					if movePath and fs.isFile(movePath) then
						table.insert(argv, "--move")
						table.insert(argv, movePath)
					end
					return Run.chain("anim", {
						function()
							return Run.content(`timing {name}`, Run.tool("python"), argv)
						end,
					}, function()
						return C.CONTENT
					end, `anim timing {name}: {out}`)
				end
				if pos[1] == "sheet" then
					-- THE SHEET of a built move (the studio route's A0, kit/anim/pose_sheet.py): its key poses large on the
					-- owner's rig beside the dossier's reference frames, and its 12-a-second strips with the paths drawn
					local name = pos[2]
					if not name then
						return usage(
							"anim sheet: <Name> [--dossier <move>] [--no-strips] [--clip <a candidate's .clip.json>]",
							"lune run kit anim sheet GreatswordSideCut"
						)
					end
					-- --clip: a clip that is not a built animation - one candidate of a round (build/candidates/<Name>/
					-- round_K/<id>.clip.json); its sheet goes beside it, <id>.sheet/
					local clipFlag: string? = if type(flags.clip) == "string" then flags.clip else nil
					if clipFlag and not fs.isFile(clipFlag) then
						return usage(
							`anim sheet: no clip at {clipFlag}`,
							`lune run kit anim sheet {name} --clip build/candidates/{name}/round_0/<id>.clip.json`
						)
					end
					if not fs.isFile(OWNER_RIG) then
						return usage(
							`anim sheet: this project has no {OWNER_RIG} (the rig a sheet is rendered on)`,
							"lune run kit anim look <Name>"
						)
					end
					if not clipFlag and not fs.isFile(clipPathOf(name, "R6")) and not fs.isFile(clipPathOf(name)) then
						return usage(`anim sheet: no built clip of {name}`, `lune run kit anim {name}`)
					end
					local dir = if clipFlag
						then (string.gsub(string.gsub(clipFlag, "\\", "/"), "%.clip%.json$", "")) .. ".sheet"
						else AnimCmd.sheetDir(name)
					local code = Run.chain(
						"anim",
						AnimCmd.sheetSteps(name, {
							dossier = if type(flags.dossier) == "string" then flags.dossier else nil,
							strips = if flags["no-strips"] then false else nil,
							clip = clipFlag,
							dir = if clipFlag then dir else nil,
						}),
						function()
							return C.CONTENT
						end,
						`anim sheet {name}: {dir}/pose_sheet.png (every key pose beside its reference), keys/ (the same panes at full size), the strips - the LOOK line below says what is in it`
					)
					if code == C.PASS then
						local _, line = AnimCmd.sheetState(name, dir)
						Run.out(line or `LOOK: {dir}/`)
					end
					return code
				end
				if pos[1] == "diff" or pos[1] == "thumbs" then
					-- VERSION DIFF dailies (A5: kit/anim/diff.py <A> <B>) and SILHOUETTE THUMBNAILS (A1: kit/anim/thumbs.py)
					local sub = pos[1]
					if not pos[2] or (sub == "diff" and not pos[3]) then
						return usage(
							if sub == "diff" then "anim diff: <A> <B>" else "anim thumbs: <Name>",
							if sub == "diff"
								then "lune run kit anim diff KatanaChain KatanaChainStepped"
								else "lune run kit anim thumbs Katana1Kesa"
						)
					end
					local argv = if sub == "diff"
						then { "kit/anim/diff.py", pos[2], pos[3] }
						else { "kit/anim/thumbs.py", pos[2] }
					return Run.chain("anim", {
						function()
							return Run.content(
								`{sub} {pos[2]}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim {sub}: done`)
				end
				if pos[1] == "appeal" then
					-- POSE APPEAL in numbers (AAA gaps v2 B3 / B4 / B5): line of action, twinning, the silhouette from the
					-- player's camera per key pose, balance on still frames, and (--cheat) camera cheats as key_edits
					local name = pos[2]
					if not name then
						return usage(
							"anim appeal: <Name> [--cheat] [--max <deg>]",
							"lune run kit anim appeal Katana1Kesa --cheat"
						)
					end
					local argv = { "kit/anim/pose_appeal.py", name }
					if flags.cheat then
						table.insert(argv, "--cheat")
					end
					if type(flags.max) == "string" then
						table.insert(argv, "--max")
						table.insert(argv, flags.max)
					end
					return Run.chain("anim", {
						function()
							return Run.content(
								`appeal {name}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim appeal {name}: done`)
				end
				if pos[1] == "style" then
					-- the game's ANIMATION STYLE GUIDE on a set (AAA gaps v2 A6 / C1 / C2): the opener on the guard pose, every
					-- cut linked to the last, startups inside their feel tier's budget (games/<Game>/anim_style.json)
					local set = pos[2]
					if not set then
						return usage("anim style: <Set> [--game <Game>]", "lune run kit anim style KatanaSet")
					end
					local argv = { "kit/anim/style_check.py", set }
					if type(flags.game) == "string" then
						table.insert(argv, "--game")
						table.insert(argv, flags.game)
					end
					return Run.chain("anim", {
						function()
							return Run.content(
								`style {set}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim style {set}: done`)
				end
				if pos[1] == "note" then
					-- DAILIES with frame-accurate notes (AAA plan #8): the owner's words about ONE frame of a clip -> a
					-- verdict with the frame (default "bad": a note is a correction) -> the dossier gate quotes the frame
					local name, frame, words = pos[2], tonumber(pos[3]), pos[4]
					if not name or not frame or frame % 1 ~= 0 or frame < 0 or not words then
						return usage(
							'anim note: <Name> <frame> "<what the owner said>" [--word bad|ok|good|horrible|loved]',
							'lune run kit anim note Katana4Kiriage 18 "the blade dips here"'
						)
					end
					local word = if type(flags.word) == "string" then flags.word else "bad"
					return Run.chain("anim", {
						function()
							return Run.content(
								`note {name}`,
								Run.tool("python"),
								{ "kit/anim/book.py", "--verdict", name, word, words, "--frame", tostring(frame) },
								{ KIT_BUILD = Config.path("build") }
							)
						end,
						function()
							local scoreOfWord = { loved = 9, good = 7, ok = 5, bad = 2, horrible = 1 }
							local path, err = Vault.record({
								kind = "anim",
								name = name,
								score = scoreOfWord[string.lower(word)],
								words = `{word} at frame {frame}: {words}`,
								tags = { "anim-verdict", "frame-note" },
							})
							return Run.step(
								"vault",
								path ~= nil,
								err or "",
								{ summary = if path then `recorded: {path}` else `not recorded: {err}` }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim note: {name} frame {frame} ({word})`)
				end
				if pos[1] == "book" or pos[1] == "verdict" then
					-- the style book (kit/anim/book.py): every R6 clip measured with one ruler beside the owner's verdicts,
					-- and what separates loved from rejected per kind; verdict: record the owner's word on a clip
					local argv: { string }
					if pos[1] == "verdict" then
						if not pos[2] or not pos[3] then
							return usage(
								'anim verdict: needs <Name> <loved|good|ok|bad|horrible> ["why"]',
								'lune run kit anim verdict RigSprint loved "the legs no longer snap"'
							)
						end
						argv = { "kit/anim/book.py", "--verdict", pos[2], pos[3], pos[4] or "" }
					else
						argv = { "kit/anim/book.py", "--out", Config.build("animations") .. "/book" }
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`{pos[1]}`,
									Run.tool("python"),
									argv,
									{ KIT_BUILD = Config.path("build") }
								)
							end,
							function()
								-- the ONE verdict record (kit/knowledge/vault): the owner's word on a clip lands beside
								-- every other department's verdicts (loved 9 / good 7 / ok 5 / bad 2 / horrible 1)
								if pos[1] ~= "verdict" then
									return Run.step("vault", true, "", { summary = "book: nothing to record" })
								end
								local scoreOfWord = { loved = 9, good = 7, ok = 5, bad = 2, horrible = 1 }
								local path, err = Vault.record({
									kind = "anim",
									name = pos[2],
									score = scoreOfWord[string.lower(pos[3])],
									words = if pos[4] and pos[4] ~= "" then `{pos[3]}: {pos[4]}` else pos[3],
									tags = { "anim-verdict" },
								})
								return Run.step(
									"vault",
									path ~= nil,
									err or "",
									{ summary = if path then `recorded: {path}` else `not recorded: {err}` }
								)
							end,
						},
						function()
							return C.CONTENT
						end,
						if pos[1] == "book"
							then "anim book: build/animations/book.md (every clip, the verdicts, what separates loved from rejected)"
							else `anim verdict: {pos[2]} {pos[3]} (the book + the vault)`
					)
				end
				if pos[1] == "derive" then
					-- a NEW animation derived from loved ones by editing their curves (kit/anim/derive.py: despike, retime,
					-- amplify, posture, shift, layer, mirror, style transfer, blend), then put on the owner's rig as
					-- editable reduced keys (kit/anim/pose_from.py --reduce): assets/animations/<Name>.pose.json
					local name = pos[2]
					if not name or not string.match(name, "^%a[%w_]*$") then
						return usage("anim derive: needs a name", "lune run kit anim derive GSRun")
					end
					local recipe = `{Config.path("anims")}/{name}.derive.json`
					if not fs.isFile(recipe) then
						return usage(
							`anim derive: no {recipe}`,
							"write the recipe: {name, from, ops: [...]} (kit/anim/derive.py)"
						)
					end
					local src = Config.build("animations") .. `/{name}.src.clip.json`
					local tol = if flags.reduce ~= nil then tostring(flags.reduce) else "2"
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`derive {name}`,
									Run.tool("python"),
									{ "kit/anim/derive.py", recipe, "--out", src },
									{ KIT_BUILD = Config.path("build") }
								)
							end,
							function()
								return Run.content(`derive {name} -> rig keys`, Run.tool("python"), {
									"kit/anim/pose_from.py",
									src,
									"--as",
									name,
									"--reduce",
									tol,
									"--out",
									`{Config.path("anims")}/{name}.pose.json`,
								}, { KIT_BUILD = Config.path("build") })
							end,
						},
						function()
							return C.CONTENT
						end,
						`anim derive: assets/animations/{name}.pose.json (from its .derive.json) - now: lune run kit anim {name}`
					)
				end
				if pos[1] == "new" and type(flags.strike) == "string" then
					-- an AUTHORED strike from the judged craft rules (kit/anim/strike_r6.py): one guard, coil, hip-lead
					-- breakdown, the Hit on the fastest frame at full reach, overshoot, the torso home before the arm
					local name = pos[2]
					if not name or not string.match(name, "^%a[%w_]*$") then
						return usage("anim new: needs a name", "lune run kit anim new MyJab --strike jab")
					end
					local path = `{Config.path("anims")}/{name}.pose.json`
					if fs.isFile(path) and not flags.force then
						return usage(
							`anim new: {path} exists`,
							`lune run kit anim new {name} --strike {flags.strike} --force`
						)
					end
					return Run.chain("anim", {
						function()
							-- how much loved data backs this kind (a kick: none - its dossier carries the numbers)
							return Run.content(
								`calibration coverage {flags.strike}`,
								Run.tool("python"),
								{ "kit/anim/proc_calib.py", "coverage", "combat", "--kind", flags.strike }
							)
						end,
						function()
							return Run.content(
								`strike {name}`,
								Run.tool("python"),
								{ "kit/anim/strike_r6.py", flags.strike, "--as", name, "--out", path },
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim new: {path} - now: lune run kit anim {name} && lune run kit anim judge {name} --rig R6`)
				end
				if pos[1] == "new" and type(flags.cycle) == "string" then
					-- a locomotion cycle from the measured key poses of an approved clip (kit/anim/cycle_r6.py)
					local name = pos[2]
					if not name or not string.match(name, "^%a[%w_]*$") then
						return usage(
							"anim new: needs a name (letters, digits, _)",
							"lune run kit anim new RigRun3 --cycle run"
						)
					end
					local path = `{Config.path("anims")}/{name}.pose.json`
					if fs.isFile(path) and not flags.force then
						return usage(
							`anim new: {path} exists`,
							`lune run kit anim new {name} --cycle {flags.cycle} --force`
						)
					end
					Config.ensureDir(Config.path("anims"))
					local argv = { "kit/anim/cycle_r6.py", flags.cycle, "--as", name, "--out", path }
					if type(flags.params) == "string" then
						table.insert(argv, "--params")
						table.insert(argv, flags.params)
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`cycle {name}`,
									Run.tool("python"),
									argv,
									{ KIT_BUILD = Config.path("build") }
								)
							end,
						},
						function()
							return C.CONTENT
						end,
						`anim new: {path} - now: lune run kit anim {name} && lune run kit anim sil {name} --vs <the reference>`
					)
				end
				if pos[1] == "new" and flags.pose then
					local name = pos[2]
					if not name or not string.match(name, "^%a[%w_]*$") then
						return usage(
							"anim new: needs a name (letters, digits, _)",
							"lune run kit anim new GreatswordLight1 --pose"
						)
					end
					local path = `{Config.path("anims")}/{name}.pose.json`
					if fs.isFile(path) and not flags.force then
						return usage(`anim new: {path} exists`, `lune run kit anim new {name} --pose --force`)
					end
					Config.ensureDir(Config.path("anims"))
					fs.writeFile(path, (string.gsub(fs.readFile("kit/templates/anim.pose.json"), "__NAME__", name)))
					return Run.report(
						"anim",
						{},
						C.PASS,
						`anim new: {path} (key poses on the owner's R6 rig: body, head, hands + blade, IK feet)`,
						`edit the keys (stage axes: x right, y up from the floor, z forward), then: lune run kit anim {name} && lune run kit anim look {name} --rig R6`
					)
				end
				if pos[1] == "new" and type(flags["proc-gait"]) == "string" then
					local name = pos[2]
					if not name then
						return usage(
							"anim new --proc-gait: needs a name",
							"lune run kit anim new ProcWalk --proc-gait walk"
						)
					end
					local outPath = `{Config.build("animations")}/{name}.clip.json`
					return Run.chain("anim", {
						function()
							return Run.content(
								`anim new proc-gait {name}`,
								Run.tool("python"),
								{ "kit/anim/proc_gait.py", "build", flags["proc-gait"], outPath, name }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim new {name} --proc-gait -> {outPath}`)
				end
				if pos[1] == "new" and type(flags["proc-air"]) == "string" then
					local name = pos[2]
					if not name then
						return usage(
							"anim new --proc-air: needs a name",
							"lune run kit anim new Flip1 --proc-air backflip"
						)
					end
					local outPath = `{Config.build("animations")}/{name}.clip.json`
					return Run.chain("anim", {
						function()
							return Run.content(
								`anim new proc-air {name}`,
								Run.tool("python"),
								{ "kit/anim/proc_air.py", "build", flags["proc-air"], outPath, name }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim new {name} --proc-air -> {outPath}`)
				end
				if pos[1] == "new" and flags.gait then
					local name = pos[2]
					if not name then
						return usage("anim new: needs a name", "lune run kit anim new Walk --gait walk")
					end
					local kind = tostring(flags.gait)
					local r6 = flags.rig == "R6"
					if r6 and not R6_GAIT_KINDS[kind] then
						return usage(
							`anim new: unknown R6 gait kind "{kind}"`,
							"one of: walk run sprint idle (--rig R6)"
						)
					end
					if not r6 and not GAIT_KINDS[kind] then
						return usage(
							`anim new: unknown gait kind "{kind}"`,
							`one of: {table.concat(GAIT_KIND_LIST, " ")}`
						)
					end
					if not string.match(name, "^%a[%w_]*$") then
						return usage(
							`anim new: "{name}" is not a name (letters, digits, _)`,
							"lune run kit anim new Walk --gait walk"
						)
					end
					local path = `{Config.path("anims")}/{name}.gait.json`
					if fs.isFile(path) and not flags.force then
						return usage(
							`anim new: {path} exists`,
							`lune run kit anim new {name} --gait {flags.gait} --force`
						)
					end
					Config.ensureDir(Config.path("anims"))
					local spec: { [string]: any } = { name = name, kind = flags.gait, fps = 30 }
					if r6 then
						spec.rig = "R6"
					end
					fs.writeFile(path, serde.encode("json", spec, true))
					return Run.report(
						"anim",
						{},
						C.PASS,
						`anim new: {path} ({flags.gait}{if r6 then ", R6-native" else ""})`,
						if r6
							then `edit its parameters (speed, cycle, duty, amplitude, band, lean, arm, arm_back, arm_in, arm_out, knee, twist, sway, bob, rise, overshoot, head, look; idle: period, breathe, arm_out; kit/anim/gait_r6.py KINDS), then: lune run kit anim {name} and kit anim look {name} --rig R6`
							else `edit its parameters (human gaits: hip, knee, stance, cycle, style, lean, sway, arm, elbow, head; strafes: hip, knee, stance, cycle, roll, twist, lean, arm, elbow, head; idle: breathe, roll, twist, lean, arm, elbow, head; kit/anim/gait.py KINDS), then: lune run kit anim {name}`
					)
				end
				if pos[1] == "judge" then
					local name = pos[2]
					if not name then
						return usage("anim judge: needs an animation name", "lune run kit anim judge Slash")
					end
					if not flags.packet and not flags.record then
						-- THE VERIFIER (mission 04-anim 5.11): the clip against its move dossier, ONE difference + ONE edit,
						-- never a score (kit/anim/dossier_verify.py); the old fresh-reviewer packet: --packet
						local argv = { "kit/anim/dossier_verify.py", name }
						if type(flags.dossier) == "string" then
							table.insert(argv, "--dossier")
							table.insert(argv, flags.dossier)
						end
						return Run.chain("anim", {
							function()
								return Run.content(`anim judge {name}`, Run.tool("python"), argv)
							end,
						}, function()
							return C.CONTENT
						end, `anim judge {name}: no difference outside its dossier`)
					end
					local py = { "kit/anim/judge.py", if flags.record then "record" else "packet", name }
					if flags.record then
						if type(flags.record) ~= "string" or not fs.isFile(flags.record) then
							return usage(
								"anim judge --record: needs the reviewer's verdict file",
								`lune run kit anim judge {name} --record build/judge/anim/{name}/verdict.json`
							)
						end
						table.insert(py, flags.record)
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`judge {name}`,
									Run.tool("python"),
									py,
									{ KIT_BUILD = Config.path("build") }
								)
							end,
						},
						function()
							return C.CONTENT
						end,
						if flags.record
							then `anim judge: {name} recorded`
							else `anim judge: packet for a fresh reviewer`
					)
				end
				if pos[1] == "import" then
					local file, clipName, name = pos[2], flags.clip, flags["as"]
					if not file or type(clipName) ~= "string" or type(name) ~= "string" then
						return usage(
							"anim import: needs <motion file> --clip <animation name> --as <Name>",
							"lune run kit anim import _downloads/quaternius_ual2/UAL2_Standard.glb --clip Sword_Regular_A --as SwordA"
						)
					end
					if not fs.isFile(file) then
						return usage(
							`anim import: no file {file}`,
							"a vetted motion file (VETLOG.md): glTF / GLB / FBX / BVH, or a Roblox .rbxm holding KeyframeSequences"
						)
					end
					if not string.match(name, "^%a[%w_]*$") then
						return usage(`anim import: "{name}" is not a name (letters, digits, _)`, "--as SwordA")
					end
					Config.ensureDir(Config.path("anims"))
					local path = `{Config.path("anims")}/{name}.import.json`
					local spec = {
						name = name,
						file = file,
						clip = clipName,
						fps = tonumber(flags.fps) or 30,
						loop = flags.loop == true,
						priority = if type(flags.priority) == "string"
							then flags.priority
							elseif flags.loop == true then "Movement"
							else "Action",
						-- a library's keyed whips (a knee snapping straight at touchdown) read as snaps to the kit's
						-- 15-degree rule; 40 still catches real glitches (90+). Tighten per clip if the motion is calm.
						gate = { pop_deg = 40 },
					}
					if isRobloxModel(file) then
						-- a finished Roblox animation, kept as it is: its feet skate as every R6 foot does, its loop may
						-- not quite close - the gates report, the owner's eye judges
						spec.gate =
							{ foot_slide = 1.0, foot_skate = 1.0, pop_deg = 60, penetration = 0.5, loop_seam_deg = 5 }
						spec.note =
							"a finished Roblox R6 animation imported as it is (no fold, no retarget): a REFERENCE judged by eye; the gates only report (speed: set `speed` for the runtime)"
						spec.loop = nil
						spec.priority = nil
					end
					fs.writeFile(path, serde.encode("json", spec, true))
					return Run.chain("anim", { AnimCmd.importStep(name, path) }, function()
						return C.CONTENT
					end, `anim import: {path} (edit: hit, trim, map, arms, events) — now: lune run kit anim {name}`)
				end
				if pos[1] == "keys" then
					-- a finished reference clip's BODY as editable technique keys (kit/anim/keys_from.py -> <Name>.move.json)
					local name = pos[2]
					if not name or type(flags.from) ~= "string" then
						return usage(
							"anim keys: needs <Name> --from <Reference> [--length 5.2] [--grip 0.8] [--grip-pitch 20] [--every 2] [--hands 2|1]",
							"lune run kit anim keys ClaymoreWhirlKeys --from RefFinisher"
						)
					end
					if not string.match(name, "^%a[%w_]*$") then
						return usage(`anim keys: "{name}" is not a name (letters, digits, _)`, "ClaymoreWhirlKeys")
					end
					local refNative = clipPathOf(flags.from)
					local okR, refClip = readJson(refNative)
					local refPath = if okR
							and type(refClip) == "table"
							and refClip.rig == "R6"
						then refNative
						else clipPathOf(flags.from, "R6")
					if not fs.isFile(refPath) then
						return usage(`anim keys: no R6 clip for {flags.from}`, `lune run kit anim {flags.from}`)
					end
					Config.ensureDir(Config.path("anims"))
					local out = `{Config.path("anims")}/{name}.move.json`
					local argv = { "kit/anim/keys_from.py", refPath, "--as", name, "--out", out }
					for _, f in { "length", "grip", "grip-pitch", "every", "hands" } do
						if flags[f] ~= nil then
							table.insert(argv, "--" .. f)
							table.insert(argv, tostring(flags[f]))
						end
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`keys {name}`,
									Run.tool("python"),
									argv,
									{ KIT_BUILD = Config.path("build") }
								)
							end,
						},
						function()
							return C.CONTENT
						end,
						`anim keys: {out} (the body of {flags.from} as technique keys) - now: lune run kit anim {name} && kit anim look {name} --rig R6; edit grip / dir for the weapon arc`
					)
				end
				if pos[1] == "rearm" then
					local name = pos[2]
					if not name or type(flags.from) ~= "string" then
						return usage(
							"anim rearm: needs <Name> --from <Clip> [--length 4.8] [--grip 0.75] [--grip-pitch 0] [--lag 0.04] [--hands 2]",
							"lune run kit anim rearm GreatswordLight1 --from SwordA --length 4.8"
						)
					end
					if not string.match(name, "^%a[%w_]*$") then
						return usage(`anim rearm: "{name}" is not a name (letters, digits, _)`, "GreatswordLight1")
					end
					Config.ensureDir(Config.path("anims"))
					local path = `{Config.path("anims")}/{name}.rearm.json`
					local spec = {
						name = name,
						from = flags.from,
						sword = {
							length = tonumber(flags.length) or 4.8,
							grip = tonumber(flags.grip) or 0.75,
							grip_pitch = tonumber(flags["grip-pitch"]) or 0,
						},
						hands = tonumber(flags.hands) or 2,
						lag = tonumber(flags.lag) or 0.04,
						note = "a weapon put into a finished R6 clip (kit/anim/rearm.py): the body is the source's, both arms solved onto the hilt, the blade trailing by lag with its own momentum; Hits re-timed to the blade tip",
					}
					fs.writeFile(path, serde.encode("json", spec, true))
					return Run.chain("anim", { AnimCmd.rearmStep(name, path) }, function()
						return C.CONTENT
					end, `anim rearm: {path} - now: lune run kit anim {name} && kit anim look {name} --rig R6`)
				end
				if pos[1] == "feel" then
					-- the FEEL pass: a finished body retimed around its Hits (kit/anim/feel.py -> <Name>.feel.json)
					local name = pos[2]
					if not name or type(flags.from) ~= "string" then
						return usage(
							"anim feel: needs <Name> --from <Clip> [--anticipation 1.5] [--snap 0.55] [--hitstop 3] [--overshoot 0.18] [--settle 4] [--recovery 1.15]",
							"lune run kit anim feel ClaymoreHit1Feel --from ClaymoreHit1"
						)
					end
					if not string.match(name, "^%a[%w_]*$") then
						return usage(`anim feel: "{name}" is not a name (letters, digits, _)`, "ClaymoreHit1Feel")
					end
					Config.ensureDir(Config.path("anims"))
					local path = `{Config.path("anims")}/{name}.feel.json`
					local spec = {
						name = name,
						from = flags.from,
						hits = "auto",
						anticipation = tonumber(flags.anticipation) or 1.5,
						snap = tonumber(flags.snap) or 0.55,
						hitstop = tonumber(flags.hitstop) or 3,
						overshoot = tonumber(flags.overshoot) or 0.18,
						settle = tonumber(flags.settle) or 4,
						recovery = tonumber(flags.recovery) or 1.15,
						lag = { Head = 1 },
						note = "the feel pass (kit/anim/feel.py): anticipation hold before the strike, the strike snapped to two frames, the hit pose held (hitstop), overshoot + settle after it, a slow recovery, the head trailing a frame",
					}
					fs.writeFile(path, serde.encode("json", spec, true))
					return Run.chain(
						"anim",
						{ AnimCmd.feelStep(name, path) },
						function()
							return C.CONTENT
						end,
						`anim feel: {path} - now: lune run kit anim {name} && kit anim look {name} --rig R6 (compare with {flags.from})`
					)
				end
				if pos[1] == "fit" then
					-- an R6 gait's parameters set from a REFERENCE clip's measured curves (kit/anim/fit_r6.py)
					local name = pos[2]
					if not name or type(flags.to) ~= "string" then
						return usage(
							"anim fit: needs <Name> --to <Reference>",
							"lune run kit anim fit RunR6 --to CommunitySprint"
						)
					end
					local gaitPath = `{Config.path("anims")}/{name}.gait.json`
					if not fs.isFile(gaitPath) then
						return usage(
							`anim fit: no {gaitPath} (an R6 gait: kit anim new {name} --gait run --rig R6)`,
							`lune run kit anim new {name} --gait run --rig R6`
						)
					end
					local refNative = clipPathOf(flags.to)
					local okR, refClip = readJson(refNative)
					local refPath = if okR
							and type(refClip) == "table"
							and refClip.rig == "R6"
						then refNative
						else clipPathOf(flags.to, "R6")
					if not fs.isFile(refPath) then
						return usage(`anim fit: no R6 clip for {flags.to}`, `lune run kit anim {flags.to}`)
					end
					local argv = { "kit/anim/fit_r6.py", gaitPath, "--to", refPath, "--write" }
					if tonumber(flags.rounds) then
						table.insert(argv, "--rounds")
						table.insert(argv, tostring(flags.rounds))
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`fit {name}`,
									Run.tool("python"),
									argv,
									{ KIT_BUILD = Config.path("build") }
								)
							end,
							AnimCmd.gaitStep(name, gaitPath),
						},
						function()
							return C.CONTENT
						end,
						`anim fit: {gaitPath} fitted to {flags.to} — now: lune run kit anim {name} && kit anim look {name} --rig R6`
					)
				end
				if pos[1] == "profile" or pos[1] == "pose-from" or pos[1] == "sil" or pos[1] == "snaps" then
					-- profile: the CRAFT numbers of an R6 clip (kit/anim/anim_profile.py: swing amplitudes, opposition / drag
					-- phases, bob, twinning, snap, the ground speed the feet do not skate at) and, with --vs, every gap to an
					-- approved reference as a sentence. pose-from: a finished R6 clip as editable key poses on the owner's
					-- rig (kit/anim/pose_from.py -> assets/animations/<Name>.pose.json)
					local function r6Of(n: string): string?
						local native = clipPathOf(n)
						local okN, decoded = readJson(native)
						if okN and type(decoded) == "table" and decoded.rig == "R6" then
							return native
						end
						local folded = clipPathOf(n, "R6")
						return if fs.isFile(folded) then folded else nil
					end
					local name = pos[2]
					if not name then
						return usage(
							`anim {pos[1]}: needs an animation name`,
							if pos[1] == "profile"
								then "lune run kit anim profile RigRun --vs CommunitySprint"
								else "lune run kit anim pose-from CommunitySprint --as RigSprint"
						)
					end
					local clipPath = r6Of(name)
					if not clipPath then
						return usage(`anim {pos[1]}: no R6 clip for {name}`, `lune run kit anim {name}`)
					end
					local argv: { string }
					if pos[1] == "snaps" then
						-- single frames that jump much further than their neighbours (kit/anim/snaps.py); report only:
						-- fix a reference on its way to the rig with `kit anim pose-from <Ref> --as <Name> --despike`
						argv = { "kit/anim/snaps.py", clipPath }
					elseif pos[1] == "sil" then
						argv = { "kit/anim/silhouette.py", clipPath }
						if type(flags.vs) == "string" then
							local other = r6Of(flags.vs)
							if not other then
								return usage(`anim sil: no R6 clip for {flags.vs}`, `lune run kit anim {flags.vs}`)
							end
							table.insert(argv, "--vs")
							table.insert(argv, other)
						end
						if flags.frames ~= nil then
							table.insert(argv, "--frames")
							table.insert(argv, tostring(flags.frames))
						end
						table.insert(argv, "--out")
						table.insert(argv, Config.build("animations") .. `/{name}.sil.png`)
					elseif pos[1] == "profile" then
						argv = { "kit/anim/anim_profile.py", clipPath }
						if type(flags.vs) == "string" then
							local other = r6Of(flags.vs)
							if not other then
								return usage(`anim profile: no R6 clip for {flags.vs}`, `lune run kit anim {flags.vs}`)
							end
							table.insert(argv, "--vs")
							table.insert(argv, other)
						end
						if flags.walkspeed ~= nil then
							table.insert(argv, "--walkspeed")
							table.insert(argv, tostring(flags.walkspeed))
						end
						table.insert(argv, "--out")
						table.insert(argv, Config.build("animations") .. `/{name}.profile.json`)
					else
						if type(flags.as) ~= "string" or not string.match(flags.as, "^%a[%w_]*$") then
							return usage(
								"anim pose-from: needs --as <Name> (letters, digits, _)",
								"lune run kit anim pose-from CommunitySprint --as RigSprint"
							)
						end
						Config.ensureDir(Config.path("anims"))
						argv = {
							"kit/anim/pose_from.py",
							clipPath,
							"--as",
							flags.as,
							"--out",
							`{Config.path("anims")}/{flags.as}.pose.json`,
						}
						if flags.every ~= nil then
							table.insert(argv, "--every")
							table.insert(argv, tostring(flags.every))
						end
						if flags.despike then
							table.insert(argv, "--despike")
						end
					end
					return Run.chain(
						"anim",
						{
							function()
								return Run.content(
									`{pos[1]} {name}`,
									Run.tool("python"),
									argv,
									{ KIT_BUILD = Config.path("build") }
								)
							end,
						},
						function()
							return C.CONTENT
						end,
						if pos[1] == "snaps"
							then `anim snaps: {name}`
							elseif
								pos[1] == "sil"
							then `anim sil: build/animations/{name}.sil.png - LOOK at it: legs under the body, arms pumping across, a clear lean, smooth arcs`
							elseif pos[1] == "profile" then `anim profile: build/animations/{name}.profile.json`
							else `anim pose-from: assets/animations/{flags.as}.pose.json - now: lune run kit anim {flags.as}`
					)
				end
				if pos[1] == "measure" then
					-- what a clip DOES in numbers (kit/anim/measure.py): per-joint curves over the cycle, ranges, phase
					-- relations; --vs <Other> = the distance between two clips (a reference and the kit's own)
					local name = pos[2]
					if not name then
						return usage(
							"anim measure: needs an animation name",
							"lune run kit anim measure CommunityWalk --vs WalkR6"
						)
					end
					local function r6ClipOf(n: string): string?
						local native = clipPathOf(n)
						local okN, decoded = readJson(native)
						if okN and type(decoded) == "table" and decoded.rig == "R6" then
							return native
						end
						local folded = clipPathOf(n, "R6")
						return if fs.isFile(folded) then folded else nil
					end
					local clipPath = r6ClipOf(name)
					if not clipPath then
						return usage(`anim measure: no R6 clip for {name}`, `lune run kit anim {name}`)
					end
					local argv = { "kit/anim/measure.py", clipPath }
					if type(flags.vs) == "string" then
						local other = r6ClipOf(flags.vs)
						if not other then
							return usage(`anim measure: no R6 clip for {flags.vs}`, `lune run kit anim {flags.vs}`)
						end
						table.insert(argv, "--vs")
						table.insert(argv, other)
					end
					table.insert(argv, "--out")
					table.insert(argv, Config.build("animations") .. `/{name}.measure.json`)
					return Run.chain("anim", {
						function()
							return Run.content(
								`measure {name}`,
								Run.tool("python"),
								argv,
								{ KIT_BUILD = Config.path("build") }
							)
						end,
					}, function()
						return C.CONTENT
					end, `anim measure: build/animations/{name}.measure.json`)
				end
				if pos[1] == "look" then
					local name = pos[2]
					if flags.stop then
						local out = Config.build("animations") .. "/look_stop.luau"
						Config.ensureDir(Config.build("animations"))
						fs.writeFile(
							out,
							table.concat({
								'local m = game:GetService("Workspace"):FindFirstChild("_kit_anim_look")',
								"if m then",
								'\tlocal s = m:FindFirstChild("Stop")',
								"\tif s then",
								"\t\ts.Value = true",
								"\tend",
								"\ttask.wait()",
								"\tm:Destroy()",
								"end",
								'return "look: removed"',
								"",
							}, "\n")
						)
						print(
							`bundled {out}: execute_luau datamodel_type="Edit" code=<its contents> removes the look avatar`
						)
						return Run.report(
							"anim",
							{},
							C.PASS,
							`anim look --stop: {out}`,
							"run it through the Studio MCP"
						)
					end
					if not name then
						return usage("anim look: needs an animation name", "lune run kit anim look Walk")
					end
					local rigName = if flags.rig == "R6" then "R6" else "R15"
					do -- a clip born on R6 (a weapon move) is looked at on R6
						local okN, native = readJson(clipPathOf(name))
						if okN and type(native) == "table" and native.rig == "R6" then
							rigName = "R6"
						end
					end
					if flags.studio then
						local spot = nil
						if type(flags.at) == "string" then
							spot = {}
							for v in string.gmatch(flags.at, "[-%d%.]+") do
								table.insert(spot, tonumber(v) or 0)
							end
							if #spot ~= 3 then
								return usage(
									"anim look: --at wants x,y,z",
									"lune run kit anim look Walk --studio --at -60,0,60"
								)
							end
						end
						local out, why = AnimCmd.lookBundle(name, rigName, spot)
						if not out then
							return usage(`anim look: {why}`, `lune run kit anim {name}`)
						end
						print(
							`bundled {out} (a live loop of {name} on an {rigName} humanoid, far from the place's content)`
						)
						print("Run it with the Roblox Studio MCP tools (Studio open, Edit mode):")
						print(`  execute_luau datamodel_type="Edit" code=<the full contents of {out}>`)
						print(
							"  then select Workspace._kit_anim_look in the Explorer and press F to look (it loops until stopped)"
						)
						print("  remove it: lune run kit anim look --stop (then run that bundle the same way)")
						return Run.report(
							"anim",
							{},
							C.PASS,
							`anim look --studio: {out}`,
							`execute_luau (Edit) with the contents of {out}; look at Workspace._kit_anim_look; kit anim look --stop to remove`
						)
					end
					-- the default: Blender renders the clip (shaded body, three-quarter + side, every frame) -> gif + sheet
					local clipPath = clipPathOf(name, if rigName == "R6" then "R6" else nil)
					if rigName == "R6" and not fs.isFile(clipPath) then
						clipPath = clipPathOf(name) -- born on R6: the clip itself
					end
					if not fs.isFile(clipPath) then
						return usage(`anim look: no {clipPath}`, `lune run kit anim {name}`)
					end
					local blendPath = Config.build("animations")
						.. `/{name}{if rigName == "R6" then ".r6" else ""}.blend`
					-- R6 is looked at on the OWNER'S rig (assets/rigs/R6_IK.blend: the real character, its CONTROLLERS keyed
					-- by kit/anim/look_r6.py, which saves the posed rig as blendPath with the clip as an action); R15 on the
					-- kit rig's shaded body (a preview .blend)
					local ownerRig = OWNER_RIG
					local onOwnerRig = rigName == "R6" and fs.isFile(ownerRig)
					-- a clip posed ON the owner's rig (a pose source, or an edited .blend of one): its own file is rendered,
					-- IK legs, sword and all, not a re-keyed copy
					local posedBlend: string? = nil
					if onOwnerRig then
						local okC, c = readJson(clipPath)
						if
							okC
							and type(c) == "table"
							and type(c.source) == "table"
							and (c.source.kind == "pose" or c.source.posed == true)
							and type(c.source.blend) == "string"
							and fs.isFile(c.source.blend)
						then
							posedBlend = c.source.blend
						end
					end
					local steps = {}
					if not onOwnerRig then
						table.insert(
							steps,
							AnimCmd.bakeStep(name, {
								clip = clipPath,
								rig = rigName,
								save = blendPath,
								out = Config.build("animations") .. `/{name}.blendcheck.clip.json`,
							})
						)
					end
					table.insert(steps, function()
						local every = tostring(tonumber(flags.every) or 2)
						local views = tostring(tonumber(flags.views) or 2)
						local argv = if onOwnerRig
							then {
								"-b",
								posedBlend or ownerRig,
								"--disable-autoexec",
								"--python-exit-code",
								"2",
								"-P",
								"kit/anim/look_r6.py",
							}
							else {
								"-b",
								blendPath,
								"--factory-startup",
								"--python-exit-code",
								"2",
								"-P",
								"kit/anim/look.py",
							}
						for _, v in
							{
								"--",
								if rigName == "R6" then `{name}.r6` else name,
								"--out",
								Config.build("animations"),
								"--every",
								every,
								"--views",
								views,
								"--clip",
								clipPath,
							}
						do
							table.insert(argv, v)
						end
						if posedBlend then
							table.insert(argv, "--posed")
						end
						if flags.arcs and rigName == "R6" then
							table.insert(argv, "--arcs") -- the hands' + blade tip's trails, a tick per frame (AAA plan #3)
						end
						if flags.fp and rigName == "R6" then
							table.insert(argv, "--fp") -- first person: the eye's view, only the arms + weapon (Sample Game)
						end
						return Run.content(
							`look {name}`,
							Run.tool("blender"),
							argv,
							{ KIT_BUILD = Config.path("build") }
						)
					end)
					table.insert(steps, function()
						-- a posed look already rendered every Nth frame: its sheet shows each of them
						local every = if posedBlend then "1" else tostring(tonumber(flags.every) or 2)
						local dir = Config.build("animations") .. `/{name}{if rigName == "R6" then ".r6" else ""}.look`
						return Run.content(
							`look sheet {name}`,
							Run.tool("python"),
							{ "kit/anim/look_sheet.py", dir, "--every", every }
						)
					end)
					local lookCode = Run.chain(
						"anim",
						steps,
						function()
							return C.CONTENT
						end,
						`anim look: build/animations/{name}{if rigName == "R6" then ".r6" else ""}.look.gif (moving) + .look.png (sheet) — LOOK at them`
					)
					if lookCode == C.PASS then
						local stem = `{name}{if rigName == "R6" then ".r6" else ""}`
						Run.out(
							`LOOK: {Config.build("animations")}/ - {stem}.look.gif (the move in real time) + {stem}.look.png (one frame in every {tostring(
								tonumber(flags.every) or 2
							)}, small); its key poses large, beside their reference: lune run kit anim sheet {name}`
						)
					end
					return lookCode
				end
				local v32Code = V32.dispatch(AnimCmd, pos, flags)
				if v32Code ~= nil then
					return v32Code
				end
				if pos[1] == "play" then
					local name = pos[2]
					if not name then
						return usage("anim play: needs an animation name", "lune run kit anim play Slash")
					end
					if fs.isFile(`.verify/make/{name}.json`) then
						local gStep =
							Run.spawn(`guard {name}`, Run.tool("python"), { "kit/anim/pipeline_guard.py", name }, true)
						if not gStep.ok then
							return Run.report(
								"anim",
								{},
								C.CONTENT,
								`anim play: blocked by pipeline_guard ({gStep.tail})`,
								`lune run kit anim make {name} "<brief>"`
							)
						end
					end
					local rigName = if flags.rig == "R6" then "R6" else "R15"
					local out, why = AnimCmd.playBundle(name, rigName)
					if not out then
						return usage(`anim play: {why}`, `lune run kit anim {name}`)
					end
					print(
						`bundled {out} (plays {name} on an {rigName} humanoid, stepped frame by frame in Edit mode)\n`
					)
					if flags.run then
						-- the kit runs the probe itself through StudioMCP (kit/lib/mcp.luau), in the Studio NAMED by --studio
						-- (never a shared one by accident), saves what it returns and records it - the probe never passes
						-- through an agent's context (it is 100-300 KB of Luau)
						local studioId = flags.studio
						if type(studioId) ~= "string" then
							return usage(
								"anim play --run: needs --studio <id> (lune run kit playtest list shows them; never a shared one)",
								`lune run kit anim play {name} --rig R6 --run --studio <id>`
							)
						end
						local Mcp = require("../lib/mcp")
						local studio, cerr = Mcp.connect()
						if not studio then
							return Run.report("anim", {}, C.PLAYTEST, `anim play: {cerr}`, "is Roblox Studio running?")
						end
						local okE, result = studio:call(
							"execute_luau",
							{ code = fs.readFile(out), datamodel_type = "Edit", studio_id = studioId },
							300
						)
						studio:close()
						if not okE or type(result) ~= "string" then
							return Run.report(
								"anim",
								{},
								C.PLAYTEST,
								`anim play: Studio did not run the probe ({result})`,
								"check the Studio id"
							)
						end
						local saved = `{Config.build("animations")}/{name}.play.json`
						fs.writeFile(saved, (string.gsub(result, "^%s+", "")))
						return AnimCmd.record(name, saved)
					end
					print("Run it with the Roblox Studio MCP tools (Studio open, Edit mode):")
					print(`  1. execute_luau     datamodel_type="Edit"  code=<the full contents of {out}>`)
					print(`  2. save the JSON string it returns to {Config.build("animations")}/{name}.play.json`)
					print(`  3. lune run kit anim record {name} {Config.build("animations")}/{name}.play.json`)
					return Run.report(
						"anim",
						{},
						C.PASS,
						`anim play: {out}`,
						`run steps 1-3 above, then: lune run kit anim record {name} {Config.build("animations")}/{name}.play.json`
					)
				end
				if pos[1] == "record" then
					local name, file = pos[2], pos[3]
					if not name or not file or not fs.isFile(file) then
						return usage(
							"anim record: needs the animation name and the saved probe result",
							"lune run kit anim record Slash build/animations/Slash.play.json"
						)
					end
					return AnimCmd.record(name, file)
				end
				if pos[1] == "blend" then
					local name = pos[2]
					if not name then
						return usage("anim blend: needs an animation name", "lune run kit anim blend Slash")
					end
					-- --preview: the .blend goes to build/ to LOOK at (the source stays what it is)
					local blendPath = if flags.preview
						then Config.build("animations") .. `/{name}.blend`
						else `{Config.path("anims")}/{name}.blend`
					if fs.isFile(blendPath) and not flags.force and not flags.preview then
						return usage(
							`anim blend: {blendPath} exists (an animator may have edited it) — add --force to replace it`,
							`lune run kit anim blend {name} --force`
						)
					end
					local specPath = `{Config.path("anims")}/{name}.json`
					local gaitPath = `{Config.path("anims")}/{name}.gait.json`
					local steps = {}
					if fs.isFile(specPath) then
						table.insert(steps, AnimCmd.bakeStep(name, { spec = specPath, save = blendPath }))
					elseif fs.isFile(gaitPath) then
						-- a generated gait: its clip, keyed frame by frame on the rig (the clip itself is left alone)
						table.insert(steps, AnimCmd.gaitStep(name, gaitPath))
						table.insert(
							steps,
							AnimCmd.bakeStep(name, {
								clip = clipPathOf(name),
								save = blendPath,
								out = Config.build("animations") .. `/{name}.blendcheck.clip.json`,
							})
						)
					else
						return usage(`anim blend: no {specPath} and no {gaitPath}`, `lune run kit new anim {name}`)
					end
					return Run.chain(
						"anim",
						steps,
						function()
							return C.CONTENT
						end,
						if flags.preview
							then `anim blend: {blendPath} — open it in Blender to look (a preview; the source is unchanged)`
							else `anim blend: {blendPath} — open it in Blender; from now on it is the source (the .json / .gait.json is metadata)`
					)
				end
				if pos[1] == "bake" then
					local name = pos[2]
					-- a bake writes the clip: a build of its dossier (its clock and route: kit/lib/prebuild.luau)
					local held = if name then require("../lib/prebuild").held("anim", name) else nil
					if held then
						return held
					end
					if not name then
						return usage("anim bake: needs an animation name", "lune run kit anim bake Slash")
					end
					if not fs.isFile(`{Config.path("anims")}/{name}.blend`) then
						return usage(
							`anim bake: no {Config.path("anims")}/{name}.blend`,
							`lune run kit anim blend {name}`
						)
					end
					local baked = Run.chain("anim", { AnimCmd.bakeStep(name) }, function()
						return C.CONTENT
					end, `anim bake: build/animations/{name}.clip.json`)
					if baked == C.PASS then
						-- a bake writes the clip only; the build that follows writes its R6 fold and renders its sheet (a
						-- sheet from the fold as it stands would show the motion from BEFORE this bake)
						Run.out(
							`LOOK: {AnimCmd.sheetDir(name)}/ - {name} is baked; its sheet (the key poses large, beside their reference) is rendered by the build that follows: lune run kit anim {name}`
						)
					end
					return baked
				end
				local only = if #pos > 0 then pos else nil
				-- --no-look: build without rendering the named moves' sheets (the LOOK lines then say they are stale)
				local noLook = flags["no-look"] ~= nil
				if only then -- (each named clip's dossier: its clock and its route - kit/lib/prebuild.luau)
					for _, n in only do
						local held = require("../lib/prebuild").held("anim", n)
						if held then
							return held
						end
					end
				else -- (every clip: the dossiers past their budget or made a new way)
					local held = require("../lib/prebuild").heldAll("anim", Config.path("anims") .. "/dossiers")
					if held then
						return held
					end
				end
				local plan = {}
				local sources = AnimCmd.sources(only)
				if only then -- a named re-arm / feel / warp whose source was never built: build that source too (its own step)
					local extra = {}
					for _, src in sources do
						local dep = src.rearm or src.feel or src.warp
						local okD, spec = false, nil
						if dep then
							okD, spec = readJson(dep) -- (an if-expression keeps ONE value: spec was always nil)
						end
						local from = okD and type(spec) == "table" and spec.from
						if
							type(from) == "string"
							and not fs.isFile(clipPathOf(from, "R6"))
							and not fs.isFile(clipPathOf(from))
							and not table.find(only, from)
							and not table.find(extra, from)
						then
							table.insert(extra, from)
						end
					end
					if #extra > 0 then
						only = table.clone(only)
						for _, n in extra do
							table.insert(only, n)
						end
						sources = AnimCmd.sources(only)
					end
				end
				-- POSES FIRST (AnimCmd.blockingLock): a strike move or a sword pick made after the rule is not built
				-- unless the owner's yes stands for its key poses; every move made before it builds as it always did
				do
					local newMoves = AnimCmd.lockPairs(sources)
					local stop = AnimCmd.designLock(newMoves) or AnimCmd.blockingLock(newMoves) -- (the set, then the move)
					if stop then
						return Run.report("anim", {}, C.CONTENT, stop.summary, stop.next_action)
					end
				end
				-- a re-arm / feel / warp reads its SOURCE clip's R6 fold, which the compile writes: on an empty build
				-- (a fresh checkout, kit prove) the first re-arm failed. When a source's R6 clip is missing, compile the
				-- base clips first (the final compile below rewrites everything, so a warm build is unchanged)
				local bases, needBases = {}, false
				for _, src in sources do
					local dep = src.rearm or src.feel or src.warp
					if dep then
						local okD, spec = readJson(dep)
						local from = okD and type(spec) == "table" and spec.from
						if
							type(from) == "string"
							and not fs.isFile(clipPathOf(from, "R6"))
							and not fs.isFile(clipPathOf(from))
						then
							needBases = true
							if not table.find(bases, from) then
								table.insert(bases, from) -- `kit anim <ReArmed>` alone: its source too
							end
						end
					else
						table.insert(bases, src.name)
					end
				end
				local basesQueued = false
				-- THE BASE SOURCES AT ONCE (PARALLAX_FINAL_CLOSURE_SPEC A5, 2026-11-22): each base step (blend / gait / move /
				-- import / dossier / pose) writes its own clip and reads no other clip, so a run of them goes as one batch,
				-- PARALLAX_ANIM_JOBS at a time (default 12; 1 = one at a time), the Blender ones (.blend bakes, pose rigs) at
				-- most PARALLAX_ANIM_BLENDER_JOBS (4). A batch starts when the chain reaches it (Run.parallel lazy), so the
				-- base compile and the derived steps (re-arm / feel / warp: they read compiled folds, and each other) stay
				-- exactly where they were, one at a time
				local jobs = tonumber(process.env.PARALLAX_ANIM_JOBS or "") or 12
				local blenderJobs = tonumber(process.env.PARALLAX_ANIM_BLENDER_JOBS or "") or 4
				local batch: { () -> Run.Step } = {}
				local kinds: { string } = {}
				local function flushBatch()
					if #batch == 0 then
						return
					end
					local k = kinds
					for _, step in
						Run.parallel(batch, math.max(1, jobs), function(i)
							return k[i]
						end, { blender = math.max(1, blenderJobs) }, true)
					do
						table.insert(plan, step)
					end
					batch, kinds = {}, {}
				end
				for _, src in sources do
					if needBases and not basesQueued and (src.rearm or src.feel or src.warp) then
						basesQueued = true
						flushBatch()
						table.insert(plan, function()
							local step = AnimCmd.compile(true, bases)
							return step
						end)
					end
					if src.blend then
						table.insert(batch, AnimCmd.bakeStep(src.name))
						table.insert(kinds, "blender")
					elseif src.gait then
						table.insert(batch, AnimCmd.gaitStep(src.name, src.gait))
						table.insert(kinds, "plain")
					elseif src.move then
						table.insert(batch, AnimCmd.moveStep(src.name, src.move))
						table.insert(kinds, "plain")
					elseif src.import then
						table.insert(batch, AnimCmd.importStep(src.name, src.import))
						table.insert(kinds, "plain")
					elseif src.rearm then
						flushBatch()
						table.insert(plan, AnimCmd.rearmStep(src.name, src.rearm))
					elseif src.feel then
						flushBatch()
						table.insert(plan, AnimCmd.feelStep(src.name, src.feel))
					elseif src.warp then
						flushBatch()
						table.insert(plan, AnimCmd.warpStep(src.name, src.warp))
					elseif src.dossier then
						table.insert(batch, AnimCmd.dossierStep(src.name, src.dossier))
						table.insert(kinds, "plain")
					elseif src.pose then
						table.insert(batch, AnimCmd.poseStep(src.name, src.pose))
						table.insert(kinds, "blender")
					end
				end
				flushBatch()
				local names = {}
				table.insert(plan, function()
					local step, built = AnimCmd.compile(true, only)
					names = built
					return step
				end)
				table.insert(plan, function()
					-- one strip + one set of metrics per clip (the R15 model and the R6 model share it). The clips at once,
					-- PARALLAX_ANIM_JOBS at a time (each writes only its own strip / metrics; A5): the first failure IN NAME
					-- ORDER is the one reported, as when they ran one after another
					local summaries = {}
					local function perClip(n: string): Run.Step
						local clipPath = clipPathOf(n)
						local strip =
							Run.content(`strip {n}`, Run.tool("python"), { "kit/anim/strip.py", clipPath, "--gif" })
						if not strip.ok then
							return strip
						end
						local motion = motionStep(n, clipPath)
						if not motion.ok and AnimCmd.quarantined(n) then
							print(`  [warn] {n}: quarantined by --profile {Config.profile()} - its motion gate failed`)
						elseif not motion.ok then
							return motion
						end
						if fs.isFile(clipPathOf(n, "R6")) then
							-- the R6 version gets its own strip (a straight-legged fold reads differently) and gates
							local strip6 = Run.content(
								`strip {n} (R6)`,
								Run.tool("python"),
								{ "kit/anim/strip.py", clipPathOf(n, "R6"), "--gif" }
							)
							if not strip6.ok then
								return strip6
							end
							local r6 = motionStep(n, clipPathOf(n, "R6"), `motion {n} (R6)`)
							if not r6.ok and AnimCmd.quarantined(n) then
								print(
									`  [warn] {n} (R6): quarantined by --profile {Config.profile()} - its motion gate failed`
								)
							elseif not r6.ok then
								return r6
							end
						end
						-- a move whose blocking the owner approved: the built clip must keep those poses
						local kept = AnimCmd.keptStep(n)
						if kept and not kept.ok then
							return kept
						end
						return {
							name = `clip {n}`,
							cmd = "(in-process)",
							exit = 0,
							ok = true,
							tail = "",
							result = { summary = tostring(motion.result and motion.result.summary) },
						} :: any
					end
					local makes: { () -> Run.Step } = {}
					for _, n in names do
						if string.sub(n, -4) ~= "_R15" then
							table.insert(makes, function()
								return perClip(n)
							end)
						end
					end
					for _, wait in Run.parallel(makes, math.max(1, jobs)) do
						local step = wait()
						if not step.ok then
							return step
						end
						table.insert(summaries, tostring(step.result and step.result.summary))
					end
					return Run.step("strips + motion gates", true, "", {
						summary = if #summaries > 0 then table.concat(summaries, " | ") else "nothing to draw",
					})
				end)
				table.insert(plan, Steps.build)
				table.insert(plan, function()
					return AnimCmd.inspect(names, Config.build("place.rbxlx"))
				end)
				-- LOOK (the studio route's A0): a build that names its moves renders each one's sheet - the key poses large on
				-- the owner's rig beside their reference frames, the 12-a-second strips - and the build's LAST lines name
				-- them. A sheet that fails never fails the build (its line says why)
				local lookLines: { string } = {}
				table.insert(plan, function()
					local okL, lines = pcall(AnimCmd.buildLooks, names, only ~= nil, noLook)
					lookLines = if okL
						then lines
						else { `LOOK: not made ({tostring(lines)}): lune run kit anim sheet <Name>` }
					local first = string.match(lookLines[1] or "", "^LOOK: (%S+%.sheet)/")
					return Run.step("look", true, "", {
						summary = `{#lookLines} LOOK line(s), the build's last`,
						next_action = if first
							then `look at {first}/pose_sheet.png, then its keys/key_*.png at full size (the LOOK line(s) below)`
							else nil,
					})
				end)
				local code = Run.chain(
					"anim",
					plan,
					function(step)
						return if step.name == "rojo build" then C.BUILD else C.CONTENT
					end,
					`anim: {#sources} animation(s) built — its strip {Config.build("animations")}/<Name>.png + <Name>.metrics.json; the LOOK line(s) below name each move's sheet`
				)
				if code == C.PASS then
					for _, line in lookLines do
						Run.out(line)
					end
				end
				return code
			end
			local code = dispatch()
			AnimUsage.record(pos, flags, code, KNOWN_SUBS)
			return code
		end
	)
end

return AnimCmd
