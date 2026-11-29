# SwordSlashSet — direction

Lane: anim. Piece: SwordSlashSet. Decide WHAT this is before building it; show the owner the frames, then build to the pick.

## Intent
The player must feel connected weight, kinetic snap, and clean swordsmanship across every swing: the hips and stepping foot launch first while the two-handed grip lags cleanly behind, carving three unmistakable blade planes (down-left Kesa, rising Gyaku, and horizontal Yokogiri) into a breathing zanshin hold and grounded athletic recovery.

## Brainstorm
- Slash 1 (Kesa-Giri): Classic high jodan coil dropping smoothly into a lethal diagonal down-left cut
- Slash 2 (Gyaku-Kesa): Low coiled rising upward cut opening the chest into an ascending follow-through
- Slash 3 (Yokogiri): Deep rotational horizontal cleave sweeping wide across the midline on a level plane
- Reverse grip backhand Iaido draw into snap flick
- Heavy vertical overhead splitting chop with wide crouch recovery
- Quick double-twitch feint cut into thrust
- Jumping descending helm-breaker slash
- Flowing figure-8 infinity continuous flow recovery

## The one idea
A three-cut procedural `proc_blade` R6 katana set uniting hip-led spring drag, stepping lunge + pivoted rear footwork, locked two-handed hilt spacing, and distinct diagonal, rising, and horizontal blade arcs.

## References
- Katori Shinto-ryu kenjutsu kata demonstrations (video) — take: hip-first weight transfer into planted front lunge foot at impact, composed zanshin hold — leave: stationary dojo shuffling steps
- Kurogane / Ghost of Tsushima light-heavy katana combo silhouettes (game) — take: strong three-beat contrast between descending Kesa, ascending Gyaku, and wide horizontal sweep — leave: cape cloth motion
- Devil May Cry / Vergil Yamato draw & cut key poses (game) — take: decisive anticipation coil -> 2-frame arm drag -> clean extended cut line — leave: teleporting snap cuts
- Sword of the Stranger final bridge duel (animation) — take: head tracking target early before shoulders turn and loose breathing recovery — leave: stylized sword deformation
- Miyamoto Musashi Book of Five Rings stance engravings (illustration) — take: grounded rear-foot pivot supporting wide upper-body extension — leave: stiff kimono silhouette hiding knees
- High-speed kendo suburi motion capture graphs (paper) — take: peak tip velocity occurring immediately prior to impact alignment (`~0.12-0.18s` active stroke) — leave: vertical-only men-uchi plane

## Pillars
- Torso leads head (`3f`) and two-handed arms (`2f`) via `proc_blade` spring dynamics with `designed_blade` plane lock
- Grounded martial-arts footwork: lead Left Leg lifts and lunges cleanly at impact while rear Right Leg pivots without skating
- Zero loose hands (`0.00 st` `in_hand`) and crystal-clear contrast across all 3 slash silhouettes

## Bans
- Never detach either fist from the katana hilt or pierce the katana through the torso/legs
- Never animate arm-only swings with frozen feet or slide planted soles across the floor
- Never flatten all three swings onto the same diagonal angle or end in robotic rigid stops

## Directions
### A — Slash 1: Kesa-Giri (Diagonal Down-Left Cut)
Feeling: Crisp, decisive high-to-low diagonal slash with clean jodan coil, athletic forward step, and grounded low zanshin hold. Risk: Low follow-through angle must clear floor margin cleanly.
Axes: rhythm=snapping; read=diagonal; effort=grounded; mood=decisive
Frame: direction/SwordSlashSet_A.png

### B — Slash 2: Gyaku-Kesa (Rising Diagonal Cut)
Feeling: Predatory low-coiled upswing driving smoothly from left hip up-right into an open chest skyward extension. Risk: Rising finish must settle fluidly back to chudan without snapping shoulders.
Axes: rhythm=surging; read=ascending; effort=explosive; mood=fierce
Frame: direction/SwordSlashSet_B.png

### C — Slash 3: Yokogiri (Wide Horizontal Cleave)
Feeling: Sweeping rotational full-torso cleave pulling far right and whipping flat across the target line with maximum yaw torque. Risk: Wide horizontal sweep demands strong rear-foot pivot stability.
Axes: rhythm=sweeping; read=wide; effort=heavy; mood=overpowering
Frame: direction/SwordSlashSet_C.png

## Pick
pending
