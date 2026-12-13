# AcroFlips — direction

Lane: anim. Piece: AcroFlips. Decide WHAT this is before building it; show the owner the frames, then build to the pick.

## Intent
The player must feel explosive upward spring, weightless mid-air suspension, and heavy grounded absorption: both the BackFlip and FrontFlip compress deep into an athletic coil, snap vertically before whipping through a tight tucked 360-degree somersault at apex, spot the floor early, and absorb landing velocity cleanly with zero foot skating.

## Brainstorm
- Tight gymnastic standing back tuck (~2.65 st apex, deep counter-crouch, explosive overhead arm set, tucked shins)
- Parkour punch-block frontflip (~2.60 st apex, chest lift at takeoff, forward chin-tuck whip, early open/spot)
- High-hangtime layout/flash backflip with delayed tuck (`apex_y ~ 2.95`, dramatic floating apex before snap)
- Quick low-ceiling combat evade backflip (~0.90s scale, compact tuck)
- Parkour Kong-dive frontflip covering longer forward distance (~3.0 studs `-Z`)
- Martial arts tricking flash kick / X-out backflip
- Loose bouncy parkour webster frontflip
- Superhero heavy stomp landing out of high somersault

## The one idea
Pair a high-pop tucked standing `BackFlip` and forward-advancing punch `FrontFlip` built in `proc_air` with exact Hermite `key_curve` 360-degree pitch unwrapping, R6 `lift`/`zleg` tuck slides, and zero-skid impact absorption.

## References
- USA Gymnastics / Standing Back Tuck & Front Tuck Kinematics (video) — take: deep counter-swing crouch into tall vertical arm set BEFORE tilting back/tucking knees; spot ground at ~270 deg — leave: curved lumbar spine
- Parkour Side & Front Flip Blocking Mechanics (photography) — take: punch-block converts forward momentum upward first (`set_up`), chin tucks during rotation, hips/legs absorb impact down — leave: step-out staggered sprint transition
- Parallax R6 Vocabulary & Jump/Land Craft (`kit/lessons/anim.md`, `proc_air.py`) (research) — take: fake R6 knee bend by tucking legs `+84..+96 deg` with `lift <= 0.44` st and `-0.18` st fore-slide so `hip_gap` stays under `0.50` st — leave: generic rigid fall flail
- Spider-Man / Miles Morales Air Trick Transitions (game) — take: crisp anticipation -> fast rotational core -> open spot flare -> heavy cushioned land — leave: stylized mid-air cloth/pose-to-pose smears
- Jackie Chan & Hong Kong Stunt Action Flip Rhythm (film) — take: arms whip opposite/overhead to telegraph takeoff energy before hugging into tight silhouette at apex — leave: wire-assisted floaty descent
- Richard Williams *The Animator's Survival Kit* Squash & Arcs (illustration) — take: smooth parabolic CoM height arc and asymmetrical landing arms/legs avoiding mirror stiffness — leave: stretchy squash deformations

## Pillars
- Vertical set before rotation: arms drive high overhead (`+140..162 deg`) while hips rise before pulling into a tight 360-degree tuck
- Readable R6 tuck silhouette: `+80..+96 deg` forward thigh pitch combined with bounded leg `lift` (`<= 0.45` st) keeps the tucked ball compact without detaching hip sockets (`hip_gap < 0.55` st)
- Clean contact transitions: zero floor drag during crouch or landing; touchdown opens wide before absorbing vertically into a soft crouch squash

## Bans
- Never spin like a stiff plank with un-tucked straight legs (no mechanical pendulum barrel roll)
- Never slide feet sideways/backward along the floor before takeoff or during impact squash (`foot_modes` unsaid slides must remain 0)
- Never allow `key_curve` quaternion sign-flipping or gimbal reversal across the 360-degree pitch loop

## Directions
### A — Standing Back Tuck (`BackFlip`)
Feeling: Crisp gymnastic explosive pop: deep back-swing crouch, tall upward reach, tight backwards 360 tuck clearing ~2.65 st apex, and controlled ~1.6 st backward settle. Risk: Tight arm/head whip speed demands careful spring damping on exit.
Axes: rhythm=snapping; read=compact; effort=explosive; mood=acrobatic
Frame: direction/AcroFlips_A.png

### B — Punch Front Tuck (`FrontFlip`)
Feeling: Forward athletic surge: deep forward block crouch lifting the chest vertically at takeoff before whipping -360 degrees over the shins and advancing ~2.32 st `-Z`. Risk: Early touchdown angle must stay hovering until vertical landing absorption to avoid foot skid.
Axes: rhythm=driving; read=wide; effort=powerful; mood=fierce
Frame: direction/AcroFlips_B.png

### C — High-Hangtime Aerial Flash
Feeling: Elevated ~0.92s compressed acrobatic tempo (`tuck_tight=1.06`) emphasizing longer inverted apex float and higher pop height. Risk: Shorter ground anticipation demands faster arm/torso spring response.
Axes: rhythm=suspended; read=dramatic; effort=light; mood=stylish
Frame: direction/AcroFlips_C.png

## Pick
pending
