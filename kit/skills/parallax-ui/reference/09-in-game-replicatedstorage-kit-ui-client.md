<!-- reference for the parallax-ui route card; synced with Parallax UI v9 + v10 -->

## In game — `ReplicatedStorage.kit.Ui` (client)

### Core HUD, Motion, State & Screen Flow
```lua
local Ui = require(ReplicatedStorage.kit.Ui)

Ui.bar(Ui.find("RpgHud", "Hud.Vitals.Hp"), 0.42)                      -- Fill snaps, Ghost drains late
Ui.counter(Ui.find("RpgHud", "Hud.RpgBox.Souls"), 15210)              -- rolls with separators
Ui.number(Ui.find("Arcade5Health", "Hud.Combo"), "182")               -- swaps pre-allocated digit-set cells
Ui.text(Ui.find("RpgDeath", "Death.Died"), "YOU DIED")                -- tracked glyphs rebuilt
Ui.show(playerGui.RpgDeath, true)                                     -- enters play in order; false fades out
Ui.transition(playerGui.RpgTitle, playerGui.RpgHud)
Ui.go(fromGui, toGui, { transition = "shared", shared = { a, b } })   -- shared-element arc transition
Ui.spring(frame, "Position", UDim2.fromScale(0.5, 0.5), 4, 0.6)       -- frequency Hz, damping (<1 pops)
Ui.setState(Ui.find("SimShop", "Shop.Window.Grid.Pack1.Buy"), "locked") -- designed state; nil = idle
Ui.path(Ui.find("RaceHud", "Hud.Dial.Boost"), 0.6)                    -- vector Path2D drawn to 60%
Ui.burst(Ui.find("RushHud", "Hud.Callout"), "smash")                  -- one-shot pooled UI particles
Ui.floater(StarterGui.RiffDamage, hitPosition, "128")                 -- world-space damage number
Ui.attach(StarterGui.RiffNameplate, enemy.Head)                       -- world-space nameplate over a part
Ui.write(Ui.find("RiffNameplate", "Plate.Name"), player.DisplayName)  -- bitmap-font text in identity lettering
Ui.track(Ui.find("Hud", "Hud.Goal"), workspace.Goal)                  -- world marker, edge-pinned off screen
Ui.toast(Ui.find("Hud", "Hud.Toasts"), "Saved!", "good")              -- queued toast
Ui.setReduceFlashing(true)                                            -- WCAG 2.3.1: stills flashing fx & CanvasFx
Ui.flash · Ui.punch · Ui.ring · Ui.push · Ui.reveal · Ui.scale · Ui.model
Ui.backdrop · Ui.hurt · Ui.damageArc · Ui.streakLadder · Ui.compare · Ui.fly
Ui.modal · Ui.back · Ui.loading · Ui.coach · Ui.chat · Ui.core · Ui.wipe
Ui.set · Ui.get · Ui.list · Ui.styles · Ui.link · Ui.gamepad · Ui.haptic · Ui.funnel
```

### v10 Procedural `EditableImage` Shaders — `Ui.canvasFx` / `ReplicatedStorage.kit.UiCanvasFx`
Strictly procedural via `AssetService:CreateEditableImage()` + `Content.fromObject()` (zero external asset-ID pixel reads, avoiding Roblox creator-ownership traps). Automatically freezes to a calm static frame under `GuiService.ReducedMotionEnabled` or `Ui.setReduceFlashing(true)`. Every driver returns a callable handle (`handle()` or `handle.stop()` / `handle.destroy()`).

```lua
-- 1. Real-time sloshing fluid meniscus (inertia tilt, rising bubbles, caustics)
local fluid = Ui.canvasFx.fluid(hpTubeImage, { fill = 0.72, color = Color3.fromRGB(60, 210, 235) })
fluid.setFill(0.45)
fluid.impulse(1.8)       -- slosh kick on damage or movement
fluid.stop()

-- 2. Procedural branching glass / lens fractures with specular rim
local crack = Ui.canvasFx.crack(visorImage, 7, 0.35)
crack.setSeverity(0.85)  -- propagate deeper cracks on hull breach

-- 3. Live tactical radar sweep, sonar ping rings, or ECG heartbeat monitor
local scope = Ui.canvasFx.scope(radarImage, "radar")  -- "radar" | "sonar" | "ecg"
scope.setMode("ecg")
scope.setData({ bpm = 128 })

-- 4. Smooth procedural burn / ink-bleed dissolve threshold shader
local dis = Ui.canvasFx.dissolve(cardImage, { edgeColor = Color3.fromRGB(255, 165, 60) })
dis.setProgress(0.6)     -- 0 = intact, 1 = dissolved
```
Pure-Luau pixel kernels (`fluidLevel`, `writeFluid`/`renderFluid`, `crackSegments`, `writeCrack`/`renderCrack`, `scopeWave`, `writeScope`/`renderScope`, `dissolveAlpha`, `writeDissolve`/`renderDissolve`) live on `ReplicatedStorage.kit.UiCanvasFx` and are testable offline in Lune.

### v10 Living FX, Ambient Particles, Secondary Physics & Audio Foley
```lua
-- Runtime fx presets: classic (shimmer, ping, burn_in, split, flicker) +
-- v10 procedural (holo_sweep, press_ripple, chromatic_punch, scanline_drift)
-- (split, flicker, ping, chromatic_punch stay still when Ui.setReduceFlashing(true))
local stopFx = Ui.fx(node, "holo_sweep")
Ui.fx(node, "press_ripple")
Ui.fx(node, "chromatic_punch")
Ui.fx(node, "scanline_drift")

-- Continuous pooled atmospheric particles with depth parallax; auto-pauses when screen hides
-- Presets: "embers" | "dust" | "petals" | "plankton" | "snow"
local stopAmbient = Ui.ambient(screenGui, "dust", { count = 24, zIndex = 50 })

-- Spring-coupled secondary rotation/sway physics driven by parent motion or impulses
local tag = Ui.pendulum(hangingTag, { frequency = 3.2, damping = 0.24, gain = 0.55, maxAngle = 24 })
tag.impulse(18)          -- kick sway on hit or screen slide
tag.stop()

-- Identity UI foley via kit.Sfx (reads Kit_Audio_<event> from identity "audio")
-- pitchIndex applies subtle ascending semitone pitch-ramping across hovered list rows
Ui.playFoley(button, "hover", rowIndex)
Ui.playFoley(button, "confirm")
```

### v10 Interactive Archetype Binders (`ReplicatedStorage.kit.UiArchetypes`)
All 7 archetype binders are exposed on `Ui` and return a cleanup function `() -> ()`. Pure math helpers (`radialAngle`, `radialPositions`, `skilltreeBezier`, `cardTiltOffset`, `drumDigits`, `sliderNormalize`) live on `ReplicatedStorage.kit.UiArchetypes`.

```lua
-- 1. Radial / pie weapon wheel (mouse angle + gamepad thumbstick + center deadzone + hover wedge)
local unRadial = Ui.radial(wheelNode, items, function(idx, item)
	equipSlot(idx, item)
end)

-- 2. Pan/zoom node-graph skill tree (clamped pan/zoom + Path2D Bezier edge unlock energy)
local unTree = Ui.skilltree(treeNode, graph, function(nodeId, newState)
	unlockSkill(nodeId, newState)
end)

-- 3. Cursor-tracking multi-layer parallax foil card (Kit_Depth shift + roll + FoilSheen sweep)
local unCard = Ui.cardTilt(cardNode, { maxTilt = 12, parallax = 10 })

-- 4. Mechanical rolling digit odometer (0..9 vertical strips with ratchet carry physics)
local unDrum = Ui.drum(drumNode, 1482, 0.45)

-- 5. Native UIDragDetector draggable container with snap-group settle
local unDrag = Ui.drag(slotCard, { snapTargets = dropZones, onDrop = handleDrop })

-- 6. Native UIDragDetector track/thumb slider (optional step quantization)
local unSlider = Ui.slider(volSlider, 0, 100, function(value, ratio)
	setMasterVolume(ratio)
end)

-- 7. Interactive ViewportFrame 3D model inspector (drag orbit + zoom + idle turntable)
local unInspect = Ui.inspect3d(viewportNode, "celestial_sword", { fov = 35, orbit = true, turntable = 15 })
```

The `UiMotion` client binds every kit screen automatically: hover / press / loops per node, per-viewport scale,
enter choreography the moment a screen is enabled, and hover/press/confirm foley via `Ui.playFoley`.
