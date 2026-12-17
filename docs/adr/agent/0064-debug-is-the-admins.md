# Debug is the admin's alone

Status: agent decision, awaiting review. Sajjad, 17 Dec 2026: "members don't need debug feature, hide it from them".

**Off until the server says admin.** The page starts with debug off and no Debug button. When `GET /api/me` answers `admin: true`, the page allows Debug and shows the view the device saved in `inkpad.debug`. For any other member that never happens, so whatever `inkpad.debug`, `inkpad.palmGuard` and `inkpad.scriptScroll` hold, there is no button, panel or bar, the palm guard is on, scrolling is native and no log is kept or posted. The stored keys are left alone.

**The toolbar waits for the answer.** A sheet asks `/api/me` beside its own data and draws its toolbar once both are in, with or without the button. So nothing flashes for a member and nothing shifts for the admin. Rejected: drawing the toolbar at once and adding the button later (it shifts the admin's toolbar), and keeping an empty place for it (a hole in every member's toolbar). The answer is fetched once per page load, so only the first screen can wait for it.

**Unknown means no Debug.** When `/api/me` fails, the sheet still opens, without Debug; the next list or sheet asks again.

**Accepted.** Input before the answer is not logged; no sheet is on screen by then. A load with debug on now logs `debug on` before the two switch lines, as turning it on does.

**The server is unchanged.** `POST /api/debug-log` still takes any member's log: hiding the feature is about the screen, each member's files are capped on their own (agent ADR 0033), and a page opened before this change can still save what it flagged.

Tests: `tests/e2e/test_debug_admin_only.py`.
