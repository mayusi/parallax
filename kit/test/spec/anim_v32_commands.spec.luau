-- anim_v32_commands.spec.luau — Unit tests for kit/core/anim/v32_commands.luau & Motion v3.2 steps.
local frk = require("../frk")
local test, check = frk.test, frk.check

local Motion = require("../../core/anim/motion")
local Run = require("../../lib/run")
local V32 = require("../../core/anim/v32_commands")

return function()
	test.suite("Anim v3.2 CLI dispatcher (kit/core/anim/v32_commands.luau)", function()
		test.case("unknown subcommands return nil so anim.luau falls through to legacy commands", function()
			local res = V32.dispatch({}, { "compile", "Slash" }, {})
			check.equal(res, nil)
		end)

		test.case("usage errors return Run.CODES.USAGE when required positional arguments are missing", function()
			local origOut = Run.out
			local origReport = Run.report
			local reports = {}
			Run.out = function() end
			Run.report = function(name, _steps, code, summary, nextAction)
				table.insert(reports, { name = name, code = code, summary = summary, nextAction = nextAction })
				return code
			end

			local ok, err = pcall(function()
				check.equal(V32.dispatch({}, { "stylize" }, {}), Run.CODES.USAGE)
				check.equal(V32.dispatch({}, { "vision" }, {}), Run.CODES.USAGE)
				check.equal(V32.dispatch({}, { "mocap" }, {}), Run.CODES.USAGE)
				check.equal(V32.dispatch({}, { "sync-pair" }, {}), Run.CODES.USAGE)
				check.equal(V32.dispatch({}, { "secondary", "badsub", "a.clip.json" }, {}), Run.CODES.USAGE)
				check.equal(V32.dispatch({}, { "secondary", "mask" }, {}), Run.CODES.USAGE)
				check.equal(#reports, 6)
			end)

			Run.out = origOut
			Run.report = origReport
			if not ok then
				error(err)
			end
		end)

		test.case("all 10 Anim v3.2 subcommands dispatch cleanly and forward expected Python argv flags", function()
			local origChain = Run.chain
			local origContent = Run.content
			local origReport = Run.report
			local origOut = Run.out
			local captured: { { label: string, args: { string } } } = {}

			Run.out = function() end
			Run.content = function(label, _prog, args, _env)
				table.insert(captured, { label = label, args = args })
				return { name = label, cmd = table.concat(args, " "), exit = 0, ok = true, tail = "" }
			end
			Run.chain = function(_cmd, steps, _failCode, _summary)
				for _, fn in steps do
					fn()
				end
				return Run.CODES.PASS
			end
			Run.report = function(_name, _steps, code)
				return code
			end

			local ok, err = pcall(function()
				check.equal(
					V32.dispatch(
						{},
						{ "loco-pack" },
						{ rig = "R6", out = "build/test_loco", backend = "tier0", clips = "walk,run" }
					),
					Run.CODES.PASS
				)
				check.equal(V32.dispatch({}, { "motionbricks", "check" }, { rig = "R6" }), Run.CODES.PASS)
				check.equal(
					V32.dispatch(
						{},
						{ "direct", "heavy", "greatsword", "cleave" },
						{ out = "build/test_dir.clip.json", rig = "R6", ["vision-sheet"] = "build/v.png", cpu = true }
					),
					Run.CODES.PASS
				)
				check.equal(
					V32.dispatch({}, { "stylize", "build/in.clip.json" }, { preset = "anime", rig = "R6" }),
					Run.CODES.PASS
				)
				check.equal(
					V32.dispatch(
						{},
						{ "vision", "compare", "a.clip.json", "b.clip.json" },
						{ sheet = "build/cmp.png", json = "build/cmp.json" }
					),
					Run.CODES.PASS
				)
				check.equal(
					V32.dispatch({}, { "native", "spinning_kick" }, {
						out = "build/kick.clip.json",
						style = "aggressive",
						["blocking-out"] = "build/kick.blk.json",
						cpu = true,
					}),
					Run.CODES.PASS
				)
				check.equal(
					V32.dispatch({}, { "mocap", "ref.json" }, {
						out = "build/mocap.clip.json",
						["native-r6"] = true,
						["blocking-out"] = "build/m.blk.json",
						cpu = true,
					}),
					Run.CODES.PASS
				)
				check.equal(
					V32.dispatch({}, { "sync-pair", "pair.spec.json" }, { ["out-dir"] = "build/pairs", blender = true }),
					Run.CODES.PASS
				)
				check.equal(
					V32.dispatch(
						{},
						{ "secondary", "secondary", "a.clip.json" },
						{ kind = "cape", out = "build/cape.clip.json" }
					),
					Run.CODES.PASS
				)

				local probeCalled = false
				local host = {
					runtimeBundle = function(rigName: string, fps: number?)
						probeCalled = true
						check.equal(rigName, "R6")
						check.equal(fps, 60)
						return "build/animations/probe_r6.luau"
					end,
				}
				check.equal(V32.dispatch(host, { "probe-runtime" }, { rig = "R6", fps = "60" }), Run.CODES.PASS)
				check.truthy(probeCalled)

				check.equal(#captured, 9)
				local scripts = {}
				for _, c in captured do
					table.insert(scripts, c.args[1])
				end
				check.equal(scripts[1], "kit/anim/loco_pack.py")
				check.equal(scripts[2], "kit/anim/motionbricks_bridge.py")
				check.equal(scripts[3], "kit/anim/action_director.py")
				check.equal(scripts[4], "kit/anim/stylize_r6.py")
				check.equal(scripts[5], "kit/anim/anim_vision.py")
				check.equal(scripts[6], "kit/anim/r6_native_synth.py")
				check.equal(scripts[7], "kit/anim/video_mocap.py")
				check.equal(scripts[8], "kit/anim/sync_pair.py")
				check.equal(scripts[9], "kit/anim/secondary_layer.py")

				-- Verify key forwarded flags reached Python argv
				local joinedDirect = table.concat(captured[3].args, " ")
				check.truthy(string.find(joinedDirect, "--vision-sheet build/v.png", 1, true) ~= nil)
				check.truthy(string.find(joinedDirect, "--cpu", 1, true) ~= nil)
				local joinedNative = table.concat(captured[6].args, " ")
				check.truthy(string.find(joinedNative, "--blocking-out build/kick.blk.json", 1, true) ~= nil)
				check.truthy(string.find(joinedNative, "--cpu", 1, true) ~= nil)
				local joinedMocap = table.concat(captured[7].args, " ")
				check.truthy(string.find(joinedMocap, "--native-r6", 1, true) ~= nil)
				check.truthy(string.find(joinedMocap, "--blocking-out build/m.blk.json", 1, true) ~= nil)
			end)

			Run.chain = origChain
			Run.content = origContent
			Run.report = origReport
			Run.out = origOut
			if not ok then
				error(err)
			end
		end)

		test.case("Motion helper exports all Anim v3.2 step constructors", function()
			for _, fnName in
				{
					"locoPackStep",
					"motionBricksStep",
					"directStep",
					"stylizeStep",
					"visionStep",
					"nativeStep",
					"mocapStep",
					"syncPairStep",
					"secondaryStep",
				}
			do
				check.equal(type((Motion :: any)[fnName]), "function")
			end
		end)
	end)
end
