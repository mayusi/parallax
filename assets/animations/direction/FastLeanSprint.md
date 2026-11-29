# FastLeanSprint — direction

Lane: anim. Piece: FastLeanSprint. Decide WHAT this is before building it; show the owner the frames, then build to the pick.

## Intent
The player must immediately feel explosive forward momentum the instant a sprint starts: the R6 block body dives aggressively into a low, streamlined forward pitch while legs pedal in wide sliding arcs underneath and arms pump cleanly across the torso centerline, reading as hungry speed rather than stiff robotic marching.

## Brainstorm
- Predator dive lean (~31–35 deg) with tight torso twist and steady level head tracking the horizon
- Whippet track-sprinter rapid cadence (26 frames) skimming just above the ground
- Heavy powerhouse dash (34 frames) with pronounced shoulder drive and wide scissor split

## The one idea
A fast, aggressively leaned-down R6 sprint built on measured CommunitySprint kinematics—driving the chest into a deep forward angle while feet slide beneath the center of mass and hands cross high toward the chest centerline.

## References
- CommunitySprint R6 loop (`kit/anim/cycle_presets.json`) (game) — take: real R6 fake-knee leg slides (`-0.38..1.08` studs), asymmetric step cadence, cross-body hand arcs (`x=0.22..0.86`, `y=2.75..3.46`), and tight torso counter-twist — leave: mild `13.5..15.5` deg upright lean
- Novacheck 1998 Biomechanics of Running (paper) — take: shortened stance duty fraction (`~38–42%`), airborne flight phase between push-off and strike, and trunk forward tilt proportional to horizontal acceleration — leave: segmented human knee flexion (unrepresentable 1:1 on rigid R6 blocks)
- Usain Bolt drive-phase 100m start (photography) — take: steep forward trunk angle (~34–40 deg) with level horizontal eye line and strong backward arm drive — leave: multi-step upright transition
- Devilman Crybaby sprint silhouette studies (animation) — take: extreme forward torso commitment and high negative-space scissor separation between leading knee drive and trailing leg — leave: noodle limb distortion
- Titanfall 2 tactical sprint view/chase staging (game) — take: clean chase-camera arm & leg separation with head held level over shoulder line — leave: hip-sway roll exaggeration
- Eadweard Muybridge running sequence plates (photography) — take: opposition timing between opposite arm/leg and overlapping vertical pelvis dip on weight absorption — leave: stiff upright torso alignment

## Pillars
- Deep leaned-down torso pitch (`30–35 deg` total lean) balanced by a level, steady forward-looking head
- Pro R6 fake-knee leg slides (`cycle_r6.py`) carrying limbs smoothly beneath the leaned torso instead of rigid-rod splits
- Cross-body chest-height hand drive (`arm_cross`) and 2-frame follow-through drag offsets without pop spikes or foot skating

## Bans
- Never swing arms stiffly out sideways (airplane arms) or leave arms fore-aft beside a vertical torso
- Never freeze the feet in a tiny prance or allow one-frame joint acceleration snaps (`snaps.py`)
- Never pitch the head down into the chest/floor as the torso leans forward

## Directions
### A — Predator Low Dive Sprint
Feeling: Urgent, streamlined combat sprint with a deep leaned-down chest (`+18 deg` added lean, ~`32 deg` total), crisp `28`-frame cadence, strong knee tuck, and chest-crossing arms. Risk: Leaning slightly deeper lowers headroom above swinging thighs, requiring tight passing-leg lift.
Axes: rhythm=snapping; read=sleek; effort=surging; mood=predatory
Frame: direction/FastLeanSprint_A.png

### B — Powerhouse Heavy Dash
Feeling: Grounded, forceful stride with longer `34`-frame hangtime, deeper downward sink, and wide `1.15x` limb amplitude emphasizing raw leg drive over urgency. Risk: Slower beat frequency can feel heavier rather than ultra-fast.
Axes: rhythm=heavy; read=wide; effort=grounded; mood=intimidating
Frame: direction/FastLeanSprint_B.png

### C — Whippet Track Blitz
Feeling: Rapid, relentless track-burst cadence (`26` frames at 60fps) hugging the floor with hyper-steep `+22 deg` added lean and fast piston arms. Risk: Ultra-short cycle tightens visual pose hold time between contact beats.
Axes: rhythm=staccato; read=compact; effort=frantic; mood=urgent
Frame: direction/FastLeanSprint_C.png

## Pick
pending
