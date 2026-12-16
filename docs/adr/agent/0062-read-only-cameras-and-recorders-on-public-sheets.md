# Read-only cameras and recorders on public sheets

Spec #164, ticket #169. Public pages have read-only controls (Sajjad, grilling of spec #164), and LEAD, with Sajjad's go, extended that to recorders, which agent ADR 0044 had left off the read-only view.

**The reply.** A non-admin member reading a public sheet gets `cameras` as placements only (id, page, x, y, label), like `recorders` (id, page, x, y, label, lang). Photos, recordings and transcripts are the writer's own work and never reach another member, in the reply or from `/files/`.

**The read-only view.** Each recorder and camera shows a panel at its place in the live panels' style: the label, then the controls as an idle panel shows them (recorder: Record, `0:00` and the EN | DE toggle on its `lang`; camera: Add photo), every button disabled, no thumbnails, transcript box, file input or viewer. The panels are built by their own small functions, not by the live recorder and camera panels with their buttons disabled: those re-render from player and socket events and would bring back working buttons, and the reply has no photo list or state for them to read.

**Copy.** Copy writes `cameras.json` with page ids mapped, like `recorders.json`, and never a photo or `photos.json`, so the copy's cameras work in the member's space and start empty.

Tests: `tests/integration/test_public.py`, `tests/e2e/test_public.py`, `tests/e2e/test_recorder_panel.py`.
