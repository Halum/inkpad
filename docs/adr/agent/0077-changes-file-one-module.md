# The changes file: one module that refuses it or plans it

Status: agent decision, awaiting review. Spec: GitHub issue #224. Builds on 0020 and 0025 (changes files), 0061 (pictures), 0071 and 0074 (hints and sounds) and 0076 (placed items). Amends 0076: planning a run's changes no longer lives in the store.

Checking, measuring, planning and drawing a run's changes.json stood in two distant parts of `store.py`, and the prompt in `agent.py` typed the same limits again as text, so changing one without the other would make runs fail with a refusal the prompt had caused. `inkpad/changes.py` now holds the format whole.

**Two steps: check, then plan.** `check(raw, pages)` looks at the file and the page list only. `Changes.plan(folder)` reads the sheet folder, measures, draws every picture and gives a finished plan: page steps in order, and the sheet's whole new hints and sounds. The store checks the size cap between the two, so a broken file is still refused for what is wrong with it, and a full space before anything is drawn. All or nothing (0020) holds because everything that can refuse runs before the first write.

**The module reads, the store writes.** The lock, the size cap, the order of writes, the trash and the news to devices stay in the store, which holds the lock from reading the sheet until the plan is carried out.

**The plan makes an added page's id.** Its hints and sounds carry that id from the start. Before, a stand-in id was made in three places that had to agree, and was replaced while writing.

**The prompt's format text lives beside the checks.** Every limit in it is written from the constant that enforces it. The agent keeps the order of the prompt and the advice (when to add a hint or a sound, room to write). `tests/integration/test_prompt_limits.py` reads each number out of the real prompt and tries a file at it and one past it; a number it has no row for fails.

**update.json stays apart** (0031), now with its own limit on ops too.

## Considered options

- One call, with the size check passed in as a function: the interface would hold a function that runs in the middle, only to keep the order.
- Readers passed in for backgrounds, photos, hints and sounds: four parameters with one real implementation each, where a temporary folder serves a test as well.
- An object per op that applies itself to the store: the store's private writes would become an interface, and "drawn before applied" would no longer be visible in one place.

Tests: `tests/integration/test_changes.py` (refusals and plans, without a server, an agent process or a store) and `tests/integration/test_prompt_limits.py`.
