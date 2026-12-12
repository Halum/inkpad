# The recorder panel in the page app

Status: agent decision, awaiting review. Spec: GitHub issue #113 (its "Review round 1 decisions"), ticket #117. Builds on 0027 (the audio bar), 0041 (the upload) and 0042 (the transcript and the socket's recorder message).

**One panel, the audio bar's rules.** The panel is an `.audio-bar` with a `recorder` class, so it inherits every rule the page already has for that bar: a stroke that starts on it draws nothing, a Pencil press on it is not writing, the palm guard and the stylus touch blocker skip it, and leaving the page or the sheet lets go of its media. The controls change with the panel's state (idle, recording, paused, stopped, sending) instead of showing disabled buttons, so the row fits in 340 CSS px with 44 px buttons.

**Footprint.** The panel keeps a fixed CSS size (340 x 82 px labelled, 60 unlabelled) and the transcript box below it is at most 120 px high, so a sheet maker can plan for it: 560 x 340 page units at the iPad's narrowest page (about 760 CSS px wide). Agreed with ticket #119, which writes the figure into skills/inkpad/SKILL.md.

**What the writer sees from the server.** The sheet reply gives each recorder's state; the socket's `recorder` message updates it live. That message carries no file name, and a new recording may have a new extension, so a message whose `recorded` differs from the one the panel knows reads the sheet again for the file. Replay URLs carry `?v=<recorded>` so a replaced recording with the same extension is not served from the browser's cache.

**An unsent take never leaves silently.** A take that has not reached the server (recording, stopped, or a failed upload) stays in memory; a failed upload shows its reason and Retry. Leaving the sheet by hash navigation asks first, and Cancel puts the sheet's address back with `history.replaceState` (no second navigation). The browser's `beforeunload` question covers a reload or close where the browser shows one.

**Read-only public sheets show no panel.** Their viewer cannot upload (404) and never sees a recording (0034), so a panel would only offer a button that fails.

**Testing with a fake microphone.** The e2e tests replace `MediaDevices.prototype.getUserMedia` in an init script with an `AudioContext` oscillator wired to a `MediaStreamDestination`, never to the speakers, in both WebKit and Chromium. One stub works for both engines and keeps the suite silent; Chromium's `--use-fake-device-for-media-stream` flags would need a second browser launch and do nothing for WebKit. Playwright's real `MediaRecorder` in both engines records the stub, so the upload, the server's byte check and the transcript run for real (the transcriber is the fake command). The 10-minute stop is tested with Playwright's clock.

Tests: `tests/e2e/test_recorder_panel.py`.
