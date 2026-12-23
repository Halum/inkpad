# Ask AI writes hints: measured boxes, set_hints and the hints message

Status: agent decision, awaiting review. Spec: GitHub issue #200 (its "Review decisions"), ticket #202. Builds on 0020 and 0025 (changes files), 0060 (reread on socket open) and 0070 (hints).

**The server measures.** A hint on a text layout item names the words (`on`) and the server finds their box with the runs and fonts that draw the line. The left edge is counted back from the end of the run, so kerning with the letter before is included, and a part that starts or ends inside a joined Bengali letter is taken to the whole letter. Boxes are whole units, rounded outward. A box at the page's edge that would be under 8 units after clipping is moved inward, because hints.json refuses it otherwise.

**Planned first, written last.** The sheet's hints after every op are worked out before anything is drawn or applied, so a breach (also the 60 per page after a draw_on) changes nothing. Later ops see the hints of earlier ones in the same file. Only a set_hints compares with what is there: a hint with equal boxes and text keeps its id, each old hint for one new one at most. hints.json is written once, after the pages, and only when a hint changed.

**The old file goes to the trash.** A replaced hints.json moves to `trash/<stamp>-<sheetId>-hints/` as it is, since deleting never goes to the void. The new file holds only valid hints of pages the sheet still has.

**One message with the whole list.** After the write, with the store lock free, every device of the member on the sheet gets `{ type: "hints", hints }`. The device keeps the list, so hints for a page it has not been told about yet show when the page comes. A page redraws its hints only when they differ, opens again those that were open under the same id, and keeps the keyboard focus. The reread after a socket open now runs on every sheet, for cameras and hints together, and one counter of messages of both kinds tells it to read again when one came meanwhile.

**The prompt says how many, never what.** Make and update describe hints and list the number per page, at most 100 pages, with hints.json to open with Read: the prompt is one argument of at most 128 KiB. A refusal's reason names the op and rule, never the hint. A check's prompt does not mention hints, and its changes file is ignored as before.

Tests: `tests/integration/test_agent_hints.py` (the fake agent's changes files; the boxes against the pixels drawn) and the live part of `tests/e2e/test_hints.py`.
