-- vfxinteract.spec.luau — verifies raycast-terminated beams, surface-normal alignment, and terrain-hugging paths.
local frk = require("../frk")
local fs = require("@lune/fs")
local test, check = frk.test, frk.check

local VfxInteract = require("../../../src/kit/VfxInteract")

return function()
	test.suite("VfxInteract", function()
		test.case("traceBeam terminates at hit wall and emits splashPoint", function()
			local hitRes = VfxInteract.traceBeam({ 0, 5, 0 }, { 0, 0, -1 }, 50, function()
				return {
					Position = { X = 0, Y = 5, Z = -18 },
					Normal = { X = 0, Y = 0, Z = 1 },
					Material = "Concrete",
				}
			end)
			check.is_true(hitRes.hit)
			check.equal(hitRes.distance, 18)
			check.equal(hitRes.material, "Concrete")
			check.is_true(hitRes.splashPoint ~= nil and hitRes.splashPoint.Z > -18)

			local missRes = VfxInteract.traceBeam({ 0, 5, 0 }, { 1, 0, 0 }, 40, function()
				return nil
			end)
			check.is_true(not missRes.hit)
			check.equal(missRes.distance, 40)
			check.equal(missRes.endPoint.X, 40)
			check.equal(missRes.splashPoint, nil)
		end)

		test.case("alignToSurface builds orthonormal basis on flat, sloped, and vertical surfaces", function()
			for _, n in { { 0, 1, 0 }, { 0.6, 0.8, 0 }, { 1, 0, 0 }, { 0, -1, 0 } } do
				local aligned = VfxInteract.alignToSurface({ 10, 2, -4 }, n, 0.5, 0.04)
				check.is_true(aligned.orthoError < 1e-5)
			end
		end)

		test.case("groundConformPath snaps shockwave/lightning points onto sloped terrain", function()
			local pts = { { 0, 0, 0 }, { 4, 0, 0 }, { 8, 0, 0 } }
			local conformed = VfxInteract.groundConformPath(pts, function(orig)
				return {
					Position = { X = orig.X, Y = orig.X * 0.5, Z = orig.Z },
					Normal = { X = -0.4472, Y = 0.8944, Z = 0 },
				}
			end, 0.1)
			check.equal(#conformed, 3)
			check.is_true(conformed[1].grounded and conformed[3].grounded)
			check.is_true(conformed[3].position.Y > conformed[1].position.Y)
		end)

		test.case("VfxStage wires traceBeam, alignToSurface, and groundConformPath into builders", function()
			local stage = fs.readFile("src/kit/VfxStage.luau")
			check.is_true(string.find(stage, 'require("./VfxInteract")', 1, true) ~= nil)
			check.is_true(string.find(stage, "VfxInteract.traceBeam(", 1, true) ~= nil)
			check.is_true(string.find(stage, "VfxInteract.alignToSurface(", 1, true) ~= nil)
			check.is_true(string.find(stage, "VfxInteract.groundConformPath(", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.raycast == true", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.alignNormal == true", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.groundConform == true", 1, true) ~= nil)
			check.is_true(string.find(stage, "hitRes.splashPoint", 1, true) ~= nil)
		end)

		test.case("VfxStage wires POV parity controls (edgeFade, povTilt on mesh; groundLift on sprite)", function()
			local stage = fs.readFile("src/kit/VfxStage.luau")
			check.is_true(string.find(stage, "local function smoothstep(", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.edgeFade", 1, true) ~= nil)
			check.is_true(string.find(stage, "smoothstep(0.02, el.edgeFade, ndotv)", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.povTilt", 1, true) ~= nil)
			check.is_true(string.find(stage, "tiltBias * (1 - ndotv)", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.groundLift", 1, true) ~= nil)
			check.is_true(string.find(stage, "el.groundLift * scale", 1, true) ~= nil)
		end)
	end)
end
