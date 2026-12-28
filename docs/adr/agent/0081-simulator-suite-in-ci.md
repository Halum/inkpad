# The iPad simulator suite runs in CI, beside verify

Status: agent decision, awaiting review. Ticket: GitHub issue #220. Builds on 0030 (the shell and its UI tests) and 0075 (each commit is tested once).

The workflow `simulator` runs `ios/sim-test.sh` on GitHub's `xcode-27` runner, which is free for a public repository and the only standard image with the iPadOS 27 SDK the shell needs. It signs nothing, builds for no device and reads no secret.

**A pull request starts it only for `ios/`; the page's files start it on `develop`.** The suite took 26 and 31 minutes in one job, `verify` about 5, and a merge waits for every run on the pull request's head. `web/app.js` and `web/app.css` are single files, so a path filter cannot tell touch, Pencil or audio code from the rest. Of 20 recently merged branches (#194 to #238), 3 changed `ios/` and 13 changed one of those two files (the 3 among them): with `web/` in the filter, 13 of 20 merges would have waited half an hour instead of 3. On `develop` nobody waits for the run, and a break in the page shows before the release, when the suite used to be run by hand.

**One job.** Three jobs with a third of the tests each took 11 to 15 minutes, because each one builds the app and boots a simulator first. But GitHub is short of macOS machines: in the trials 2 of 9 jobs got none within 15 minutes and were dropped, which turns the run red (actions/runner-images#15291), and at most 5 macOS jobs run at once. Three jobs would meet that three times as often.

**A failed test is tried once more, in CI only.** The booted simulator keeps the runner at a load of several hundred (actions/runner-images#15553), and in the trials it now and then lost a swipe or timed out launching or ending the app. A test that fails twice in a row is red, and the log shows both tries. A miss that comes back is looked into, not retried away. Two were faults of the tests: a control below the screen was tapped while the page still scrolled, so `tap()` now scrolls first and waits until the page rests; and the sound test looked for a playing 12 s clip up to 20 s after the tap, so it now stops a long clip and times the short one. The workflow also waits until the simulator has booted, because an app launch during the boot timed out.

**A run that tests nothing is red.** xcodebuild calls a run without tests, or with skipped ones, a success, so `sim-test.sh` reads the counts from the result bundle and fails on either.

**The login helper waits for what it needs.** It gave the login page 5 seconds, and on the runner the page took longer, so the test never logged in. It now waits for the login page or the app's page, whichever comes.

**The iPad model is created in the workflow.** The image has no iPad Pro 11-inch (3rd generation), the model `sim-test.sh` uses, but it has the device type, so CI and a local run test the same screen. Xcode and the runtime are named by version, so a new image cannot change them without a red run.

## Considered options

- `web/**` on pull requests, as the issue asks: see the numbers above.
- A run after `verify` (`workflow_run`): it does not show on the pull request, so nobody would see it.
