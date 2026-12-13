# Smooth ink reverted (spec #130)

Spec #130 (PRs #135, #136, #137, #138) drew the page canvas at the screen's real resolution, drew each stroke as one smooth shape with pressure-following width, smoothed Claude's mark strokes, and drew the server's page PNG the same way. It was released and compared on the devices on 2026-12-13 with the debug panel's Smooth ink switch. Sajjad could not see a difference on the iPad or the Fold6 and asked for all of it to be reverted, so the code is back to how it was before spec #130 and agent ADRs 0046 to 0049 are gone with it. Numbers 0046 to 0049 stay unused so they never point at two decisions.

What the comparison showed, for whoever looks at handwriting quality next:

- The iPad stylus (a Baseus, agent ADR 0007) sends no pressure: every saved iPad point has pressure 0.12, so pressure-based width changes nothing there.
- On the Fold6 the S Pen does send pressure, but Sajjad writes lightly (0 to 0.23 in that day's debug log), so width x (0.3 + 1.4 p) changes width by about one page unit and the line still reads as a constant-width pen.
- The canvas at full resolution was only modestly sharper than the old fixed 1240 x 1754 canvas on these screens; at normal size the difference was too subtle to notice.

Visible variation in line width (pressure scaled to the writer's real range, or width from writing speed for a stylus without pressure) is the lever that was not tried.
