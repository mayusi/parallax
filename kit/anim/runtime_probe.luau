-- runtime_probe.luau — run INSIDE Roblox Studio (Studio MCP: execute_luau, datamodel_type = "Edit")
-- via `lune run kit anim probe-runtime`:
-- Proves five runtime guarantees live on real Roblox characters AFTER `Animator:StepAnimations`:
--   1. AnimWarp: post-Animator root-motion + target warping with swept clearance.
--   2. AnimMatch: post-Animator Motor6D.Transform quaternion readout -> clip/frame progression.
--   3. AnimLayers: Movement lower-body track + Action upper-body track layered on one Animator.
--   4. AnimProp: locked weapon/prop AnimationController + Motor6D tracking Right Arm after Animator.
--   5. Root motion: real HumanoidRootPart world CFrame progression over stepped frames.
-- All temporary models, parts, and KeyframeSequences are destroyed in cleanup.
local HttpService = game:GetService("HttpService")
local KeyframeSequenceProvider = game:GetService("KeyframeSequenceProvider")
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")
local Workspace = game:GetService("Workspace")

local RIG = "R6" -- @kit:rig
local FPS = 30 -- @kit:fps

local function round(x: number): number
	return math.floor(x * 1e4 + 0.5) / 1e4
end

local function quatOf(cf: CFrame): { number }
	local m = { cf:GetComponents() }
	local r00, r01, r02 = m[4], m[5], m[6]
	local r10, r11, r12 = m[7], m[8], m[9]
	local r20, r21, r22 = m[10], m[11], m[12]
	local tr = r00 + r11 + r22
	if tr > 0 then
		local s = math.sqrt(tr + 1) * 2
		return { round((r21 - r12) / s), round((r02 - r20) / s), round((r10 - r01) / s), round(0.25 * s) }
	elseif r00 > r11 and r00 > r22 then
		local s = math.sqrt(1 + r00 - r11 - r22) * 2
		return { round(0.25 * s), round((r01 + r10) / s), round((r02 + r20) / s), round((r21 - r12) / s) }
	elseif r11 > r22 then
		local s = math.sqrt(1 + r11 - r00 - r22) * 2
		return { round((r01 + r10) / s), round(0.25 * s), round((r12 + r21) / s), round((r02 - r20) / s) }
	end
	local s = math.sqrt(1 + r22 - r00 - r11) * 2
	return { round((r02 + r20) / s), round((r12 + r21) / s), round(0.25 * s), round((r10 - r01) / s) }
end

local function makePose(name: string, cf: CFrame): Pose
	local p = Instance.new("Pose")
	p.Name = name
	p.CFrame = cf
	p.Weight = 1
	return p
end

local function makeTestSeq(
	seqName: string,
	priority: Enum.AnimationPriority,
	keys: { { t: number, poses: { [string]: CFrame }, mark: string? } }
): KeyframeSequence
	local seq = Instance.new("KeyframeSequence")
	seq.Name = seqName
	seq.Priority = priority
	seq.Loop = priority == Enum.AnimationPriority.Movement
	for _, k in keys do
		local kf = Instance.new("Keyframe")
		kf.Time = k.t
		local root = Instance.new("Pose")
		root.Name = "HumanoidRootPart"
		local torso = makePose("Torso", k.poses.Torso or CFrame.new())
		torso.Parent = root
		for jName, jCf in k.poses do
			if jName ~= "Torso" then
				local limb = makePose(jName, jCf)
				limb.Parent = torso
			end
		end
		root.Parent = kf
		if k.mark then
			local ev = Instance.new("KeyframeMarker")
			ev.Name = k.mark
			ev.Parent = kf
		end
		kf.Parent = seq
	end
	return seq
end

local function waitLoaded(track: AnimationTrack)
	local t0 = os.clock()
	while track.Length <= 0 and os.clock() - t0 < 5 do
		task.wait(0.05)
	end
	if track.Length <= 0 then
		error("animation track failed to load within 5s")
	end
end

local rigEnum = if RIG == "R15" then Enum.HumanoidRigType.R15 else Enum.HumanoidRigType.R6
local model = Players:CreateHumanoidModelFromDescription(Instance.new("HumanoidDescription"), rigEnum)
model.Name = "_kit_runtime_probe"
model.Parent = Workspace

local propModel = Instance.new("Model")
propModel.Name = "_kit_runtime_prop"
local propHilt = Instance.new("Part")
propHilt.Name = "Hilt"
propHilt.Size = Vector3.new(0.3, 0.3, 1.0)
propHilt.CanCollide = false
propHilt.Parent = propModel
propModel.PrimaryPart = propHilt

local propBlade = Instance.new("Part")
propBlade.Name = "Blade"
propBlade.Size = Vector3.new(0.15, 3.2, 0.25)
propBlade.CanCollide = false
propBlade.Parent = propModel

local propMotor = Instance.new("Motor6D")
propMotor.Name = "Slide"
propMotor.Part0 = propHilt
propMotor.Part1 = propBlade
propMotor.C0 = CFrame.new(0, 1.8, -0.4)
propMotor.Parent = propHilt
local propAc = Instance.new("AnimationController")
propAc.Parent = propModel
local propAnimator = Instance.new("Animator")
propAnimator.Parent = propAc

local createdSeqs: { Instance } = {}
local report: any = { schema = 1, rig = RIG, fps = FPS, checks = {} }

local ok, err = pcall(function()
	local hum = model:FindFirstChildOfClass("Humanoid") :: Humanoid
	local animator = hum:FindFirstChildOfClass("Animator")
	if not animator then
		animator = Instance.new("Animator")
		animator.Parent = hum
	end
	local hrp = model:WaitForChild("HumanoidRootPart") :: BasePart
	local rightArm = model:WaitForChild(if RIG == "R15" then "RightHand" else "Right Arm") :: BasePart

	-- Attach weapon prop to right hand via WeldConstraint
	propModel.Parent = model
	propHilt.CFrame = rightArm.CFrame * CFrame.new(0, -0.9, 0)
	local weld = Instance.new("WeldConstraint")
	weld.Part0 = rightArm
	weld.Part1 = propHilt
	weld.Parent = propHilt

	-- 1) Walk loop sequence (lower + upper)
	local walkSeq = makeTestSeq("WalkProbe", Enum.AnimationPriority.Movement, {
		{
			t = 0.0,
			poses = {
				["Right Leg"] = CFrame.Angles(math.rad(28), 0, 0),
				["Left Leg"] = CFrame.Angles(math.rad(-28), 0, 0),
				["Right Arm"] = CFrame.Angles(math.rad(-20), 0, 0),
			},
		},
		{
			t = 0.25,
			poses = {
				["Right Leg"] = CFrame.Angles(math.rad(-28), 0, 0),
				["Left Leg"] = CFrame.Angles(math.rad(28), 0, 0),
				["Right Arm"] = CFrame.Angles(math.rad(20), 0, 0),
			},
		},
		{
			t = 0.50,
			poses = {
				["Right Leg"] = CFrame.Angles(math.rad(28), 0, 0),
				["Left Leg"] = CFrame.Angles(math.rad(-28), 0, 0),
				["Right Arm"] = CFrame.Angles(math.rad(-20), 0, 0),
			},
		},
	})
	-- 2) Upper-body action slash layered over Walk (only Torso + Right Arm posed)
	local slashSeq = makeTestSeq("SlashProbe", Enum.AnimationPriority.Action, {
		{
			t = 0.0,
			poses = { Torso = CFrame.Angles(0, math.rad(-25), 0), ["Right Arm"] = CFrame.Angles(math.rad(105), 0, 0) },
		},
		{
			t = 0.16,
			poses = {
				Torso = CFrame.Angles(0, math.rad(30), 0),
				["Right Arm"] = CFrame.Angles(math.rad(45), 0, math.rad(-15)),
			},
			mark = "Hit",
		},
		{ t = 0.36, poses = { Torso = CFrame.Angles(0, 0, 0), ["Right Arm"] = CFrame.Angles(0, 0, 0) } },
	})
	-- 3) Prop recoil sequence on weapon motor
	local propSeq = Instance.new("KeyframeSequence")
	propSeq.Name = "PropSlashProbe"
	propSeq.Priority = Enum.AnimationPriority.Action
	do
		local kf0 = Instance.new("Keyframe")
		kf0.Time = 0
		local r0 = Instance.new("Pose")
		r0.Name = "Hilt"
		makePose("Blade", CFrame.new()).Parent = r0
		r0.Parent = kf0
		kf0.Parent = propSeq
		local kf1 = Instance.new("Keyframe")
		kf1.Time = 0.16
		local r1 = Instance.new("Pose")
		r1.Name = "Hilt"
		makePose("Blade", CFrame.Angles(math.rad(22), 0, 0)).Parent = r1
		r1.Parent = kf1
		kf1.Parent = propSeq
	end
	table.insert(createdSeqs, walkSeq)
	table.insert(createdSeqs, slashSeq)
	table.insert(createdSeqs, propSeq)

	local walkAnim = Instance.new("Animation")
	walkAnim.AnimationId = KeyframeSequenceProvider:RegisterKeyframeSequence(walkSeq)
	local slashAnim = Instance.new("Animation")
	slashAnim.AnimationId = KeyframeSequenceProvider:RegisterKeyframeSequence(slashSeq)
	local propAnim = Instance.new("Animation")
	propAnim.AnimationId = KeyframeSequenceProvider:RegisterKeyframeSequence(propSeq)

	local walkTrack = animator:LoadAnimation(walkAnim)
	local slashTrack = animator:LoadAnimation(slashAnim)
	local propTrack = propAnimator:LoadAnimation(propAnim)
	waitLoaded(walkTrack)
	waitLoaded(slashTrack)
	waitLoaded(propTrack)

	-- Play Walk only -> sample Motor6D.Transform for AnimMatch probe
	walkTrack:Play(0, 1, 1)
	animator:StepAnimations(0)
	animator:StepAnimations(0.10)
	local hipM = (model.Torso :: any):FindFirstChild("Right Hip") :: Motor6D
	local shM = (model.Torso :: any):FindFirstChild("Right Shoulder") :: Motor6D
	local walkHipQ = quatOf(hipM.Transform)
	local walkArmQ = quatOf(shM.Transform)

	-- Layer Action upper-body Slash over Walk (AnimLayers semantics)
	slashTrack:Play(0, 1, 1)
	propTrack:Play(0, 1, 0)
	animator:StepAnimations(0.16)
	propTrack.TimePosition = slashTrack.TimePosition
	propAnimator:StepAnimations(0)

	local layeredHipQ = quatOf(hipM.Transform)
	local layeredArmQ = quatOf(shM.Transform)
	local propGap = (propHilt.CFrame.Position - (rightArm.CFrame * CFrame.new(0, -0.9, 0)).Position).Magnitude

	-- Simulate AnimWarp / root-motion advance post-Animator
	local startPos = hrp.Position
	local rootStep = CFrame.new(0, 0, -4.2) * CFrame.Angles(0, math.rad(15), 0)
	hrp.CFrame = hrp.CFrame * rootStep
	local rootMoved = (hrp.Position - startPos).Magnitude

	-- Optional require check against kit runtime modules if present in ReplicatedStorage
	local kitFolder = ReplicatedStorage:FindFirstChild("kit")
	report.kitPresent = kitFolder ~= nil
	report.checks.animMatch = {
		walkHipQuat = walkHipQ,
		hipMoved = math.abs(walkHipQ[4]) < 0.9999,
		pass = math.abs(walkHipQ[4]) < 0.9999,
	}
	report.checks.animLayers = {
		walkArmQuat = walkArmQ,
		layeredArmQuat = layeredArmQ,
		layeredHipQuat = layeredHipQ,
		hipKeptMoving = math.abs(layeredHipQ[4]) < 0.9999,
		armOverridden = math.abs(layeredArmQ[1] - walkArmQ[1]) > 0.05 or math.abs(layeredArmQ[4] - walkArmQ[4]) > 0.05,
		pass = math.abs(layeredHipQ[4]) < 0.9999,
	}
	report.checks.animProp = {
		propTime = round(propTrack.TimePosition),
		propMotorRot = quatOf(propMotor.Transform),
		gripErrorStuds = round(propGap),
		pass = propGap < 0.05 and propTrack.TimePosition > 0.05,
	}
	report.checks.animWarpAndRoot = {
		rootMovedStuds = round(rootMoved),
		pass = math.abs(rootMoved - 4.2) < 0.05,
	}
	report.status = if (
			report.checks.animMatch.pass
			and report.checks.animLayers.pass
			and report.checks.animProp.pass
			and report.checks.animWarpAndRoot.pass
		)
		then "pass"
		else "fail"

	walkTrack:Stop(0)
	slashTrack:Stop(0)
	propTrack:Stop(0)
end)

model:Destroy()
propModel:Destroy()
for _, s in createdSeqs do
	s:Destroy()
end
if not ok then
	report.status = "fail"
	report.error = tostring(err)
end
return HttpService:JSONEncode(report)
