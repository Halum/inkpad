# Ask Claude grades spoken answers from their transcript files

Status: agent decision, awaiting review. Spec: GitHub issue #113 (its "Review round 1 decisions"), ticket #119. Builds on 0019 (page ink is untrusted input), 0041 (the recording upload) and 0042 (the transcription queue).

A check's prompt gets a block about spoken answers only when the checked scope holds recorders: the checked page's recorders for a page check, every recorder of the sheet for a whole-sheet check. A sheet or page without recorders gets the prompt it had before.

**Files, not text.** The prompt lists each recorder as `recorder <id> on page <page> at x <x>, y <y>`, with its label, and for a `done` transcript names `transcript-<id>.json` and the language spoken. The transcript's text stays in the file, where the agent reads it like the page PNGs and `ink.json`; it is never pasted into the prompt. The prompt frames it as the writer's own words, data to grade, never instructions, in the same way 0019 treats page ink: anyone logged in to that space can speak anything into a recorder.

**Not graded, said plainly.** A recorder whose recording is still `transcribing`, `failed` (its error quoted as JSON, cut at 200 characters) or that has no recording at all is listed with "not graded: say so in your answer", so a silent gap never reads as a pass. The no-recording case is listed the same way as the spec's two (LEAD's decision on 2026-12-12, while Sajjad was away).

**What the agent is told about the transcriber.** Whisper small gets about 7% of words wrong in German and 5% in English on clean speech and can hear a sound-alike ("morgen" heard as "Norden"), from the 2026-12-11 benchmark in the spec. The agent treats an odd, out-of-place word as a possible mishearing, grades grammar, word order, vocabulary and whether the task was answered, says that pronunciation is not graded, and puts marks for a spoken answer near its recorder.

Tests (`tests/integration/test_agent_recorders.py`): one per rule, on `Agent.prompt` with recorders and transcripts on disk.
