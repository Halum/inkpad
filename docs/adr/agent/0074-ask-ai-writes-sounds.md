# Ask AI writes sounds: measured boxes, set_sounds and kept recordings

Status: agent decision, awaiting review. Spec: GitHub issue #207 (its "Review decisions"), ticket #210. Builds on 0071 (Ask AI writes hints), 0072 (sounds) and 0073 (the voice).

**The rules of hints, where they fit.** A sound on a text layout item names its words (`on`) and the server measures their box as for a hint. The sounds after every op are planned before anything is drawn, a breach changes nothing, sounds.json is written once after the pages and only when a sound changed, and the old file goes to `trash/<stamp>-<sheetId>-sounds/`. Hints and sounds are planned apart, so a set_hints never touches sounds, nor the other way round. There is no `group`: the speaker stands on one spot, so a sentence over several items has its sound on the last one, with the whole sentence as `say`.

**An entry of set_sounds is new, or names a sound to keep.** An own recording may have no `say`, so a list of new sounds could never repeat it and every set_sounds would throw it away. An entry with an `id` keeps that sound of the page with its words, language and clip and may move its box or change its side. `say` and `lang` beside an id are refused, not ignored: the clip there says the old words. An entry without an id that equals a sound in box, say, lang and side keeps that one too, but never one another entry names, and of two equal ones the one with a recording. Code points that are no character are refused in `say`: a run chooses it now, the voice's request is XML, and a request the service cannot read could count as an outage and pause the voice for every member (0073). "Of the page" means as the earlier ops of the file left it, so a set_sounds after a set_background can no longer name the sounds that one dropped.

**The list first, then the clips.** The clips no sound uses any more move to the trash folder beside the old file only once the new sounds.json is on disk, so a failed write leaves the sheet the sounds and clips it had. A clip being made meanwhile is judged by 0073's one check under the same lock: a sound that is gone drops it, a moved one keeps it.

**At most 600 sounds per file, set_sounds entries counted.** Unlike a hint, each entry may cost a request to the speech service, measured or not. Hints and sounds are counted apart.

**Applied with speech off too.** A resumed Claude session remembers prompts from when speech was on, so such a file can come. Its sounds are saved, nothing is sent, and the clips are made once speech is on and the sheet is opened. With speech on, the sheet is queued right after the file is applied, and its devices get the `sounds` message at once for what went and again as clips are made.

**The prompt describes sounds only with speech on, but always counts them.** Without speech nothing would make the recordings. A sheet that has sounds still gets their number per page (at most 100 pages, clips missing or not, never the words) and the line that set_background drops them, since recordings of somebody's own would go with it. A refusal's reason names the op, the item or sound and the rule, never the words. A check's prompt does not mention sounds, and its changes file is ignored as before.

Tests: `tests/integration/test_agent_sounds.py` and the Ask AI part of `tests/e2e/test_speech.py`.
