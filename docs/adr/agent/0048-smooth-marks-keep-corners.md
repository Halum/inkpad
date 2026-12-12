# Smooth marks keep their corners

Status: agent decision, awaiting review. Spec: GitHub issue #130 (decision B4), ticket #133.

A mark's stroke is drawn with the ink's outline from agent ADR 0047 (`centreline`, `outline`, `disc` in `web/app.js`) at a fixed half-width of width / 2, filled once in #ff1744; labels are drawn as before. The spec's rule picks the points that are smoothed: the turn at a point is under 60 degrees and both neighbours are within 40 page units. A point that fails it, and both ends, gets no Bézier handle on either side, so the pieces meet there in a straight-sided corner rounded only by the discs, as the old round line join did. Repeated points are drawn once, and a mark of one point is a disc.

The reach from the chord is min(3, half-width + 1), as for ink (S7), so the curve never leaves ink off the stored polyline. With the smooth ink switch off (debug on) marks draw as the old polyline, so the comparison is old against new as a whole.

**Tests.** `tests/e2e/test_smooth_marks.py`: a 16-point circle has no gaps or spikes (B3 a and b) and its edge reaches 1.5 page units outside the radius halfway between stored points, where the polygon's chords stay inside; a 3-point tick has ink at its vertex; a U with 45 degree turns stays on its chord when its arms are over 40 apart and bows out when they are under; the switch off draws the bow away.
