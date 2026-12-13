# BoxingSet — direction

Lane: anim. Piece: BoxingSet. Decide WHAT this is before building it; show the owner the frames, then build to the pick.

## Intent
Every beat of the boxing set must feel grounded, coiled, and dangerous: the idle keeps shoulders rolling and gloves high behind the lead shoulder, the stalk walk and rush-in run glide without foot skating while keeping high peek-a-boo guard tension, and the 10-second paired combo links real fist-to-target impacts into physical MuJoCo snap-back recoil and a heavy canvas knockdown.

## Brainstorm
- Orthodox peek-a-boo guard idle with shoulder roll, rhythmic bounce, and quick lead-hand range-finder feint
- Angled boxing stalk walk keeping left shoulder forward and hands active at chin height (`4.2` st/s, zero skate)
- Aggressive forward-leaned peek-a-boo sprint rush-in (`7.0` st/s) with tight pumping high arms
- Paired 10-second 11-punch spar (`Jab -> Double Jab -> Cross -> Slip-Counter Left Hook -> Body Rip -> Uppercut -> 4-Punch Flurry -> KO Overhand`)
- Southpaw counter-fighter variant mirroring lead side and liver-hook priority
- Heavy Philly-shell counter-boxer variant with low lead arm and shoulder roll deflections

## The one idea
Build an orthodox R6 boxing locomotion trio (`BoxingIdle`, `BoxingWalk`, `BoxingRun`) and a 10-second two-rig `BoxingSpar10s` exchange uniting `DR.aim` targeted punches, MuJoCo `proc_physics.react` head/torso whip, impact FX, and ringside camera shake.

## References
- Mike Tyson Peek-a-Boo & Cus D'Amato Style Film Study (video) — take: deep knee bend, continuous rhythmic torso weave, chin tucked behind high tight gloves — leave: squared chest with static arms
- Freddie Roach Orthodox Footwork & Weight Transfer Coaching (research) — take: 30-degree angled stance, rear heel light, pushing off back foot into straight crosses and shifting forward onto lead leg on hooks — leave: flat-footed square bouncing
- *Fight Night Champion* / *Hajime no Ippo* Hit Feedback Breakdowns (game) — take: crisp impact frame snap, head/neck rotational whip (`~55 deg` cone), brief camera shake, and body crumple on body/KO blows — leave: slow-motion time freeze over 20+ frames
- Parallax `proc_r6` + `proc_physics.react` Calibration (`kit/lessons/anim.md`, `react_measure.py`) (tool) — take: layered MuJoCo reaction delta (`root_give ~ 0.35`, `neck_deg = 55`) onto defender choreography with zero-skate R6 sole placement — leave: unconstrained neck spinning past 90 degrees
- George Bellows *Dempsey and Firpo* Ring Action Study (painting) — take: extreme diagonal torso commitment on overhand finisher vs collapsed off-balance opponent — leave: static upright stance at impact
- Boxing Photography Side-Profile Contact Stills (photography) — take: extended punching shoulder rotating past chin for full reach while opposite glove locks firmly against jaw — leave: slapping arm punches with rigid torso

## Pillars
- Stay coiled and protected: never square the chest passively; maintain ~`25-30 deg` orthodox angle with rear hand defending chin
- Zero foot skate across cycles and advancing footwork: analytical sole lock keeps `max_step_drift < 0.09 st` and `hip_gap <= 0.45 st` on locomotion
- Visceral paired feedback: `DR.aim` puts gloves directly onto opponent Head/Torso at peak velocity (`delta_frames 0..3`), firing MuJoCo head/body recoil, impact FX, and ringside shake simultaneously

## Bans
- Never throw arm-only punches with a frozen torso or dropped opposite guard hand
- Never let feet slide across the canvas when planting or absorbing punches
- Never fake reaction forces or detach legs beyond safe R6 hip-socket limits (`hip_gap < 0.45` st on loco)

## Directions
### A — Orthodox Peek-a-Boo Idle (`BoxingIdle`)
Feeling: Restless combat tension: rolling shoulders, light knee bounce, active chin guard, and crisp lead feint. Risk: Excess bounce could blur silhouette clarity if unanchored.
Axes: rhythm=bouncy; read=compact; effort=light; mood=focused
Frame: direction/BoxingSet_A.png

### B — Stalking Boxing Walk (`BoxingWalk`)
Feeling: Measured hunter pressure (`4.2 st/s`): angled orthodox carriage gliding smoothly on zero-skate soles with active guard rhythm. Risk: Maintaining strict `<= 0.45 st` hip attachment limits stride reach.
Axes: rhythm=measured; read=clean; effort=controlled; mood=predatory
Frame: direction/BoxingSet_B.png

### C — Aggressive Boxing Rush Run (`BoxingRun`)
Feeling: Surging close-the-gap intensity (`7.0 st/s`): forward-driven lean (`22 deg`), high tight pumping fists ready to explode on entry. Risk: Higher cadence tightens stride vs upright sprints.
Axes: rhythm=driving; read=sharp; effort=explosive; mood=fierce
Frame: direction/BoxingSet_C.png

## Pick
pending
