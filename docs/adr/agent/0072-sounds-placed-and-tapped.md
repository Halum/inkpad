# Sounds: how they are placed, shown, tapped and played

Status: agent decision, awaiting review. Spec: GitHub issue #207 (its "Review decisions"), ticket #208. Builds on 0027 (audio items), 0034 (public sheets and Copy), 0044 (the recorder panel) and 0070 (hints).

**A placement file whose loader keeps what cannot play yet.** `sounds.json` goes through the loader of the other placement files, at most 60 per page. Unlike audio, an item without its clip stays in the list, because Copy and whatever makes clips later must see it; only the replies leave it out, so the page never shows a button that cannot play. An item with neither words nor a clip is invalid. The reply does not carry the words: on some pages they are the answer.

**In the hints' layer, under one tap handler.** A page with hints or sounds has one layer between its background and its ink, which takes no pointer. The handler of 0070 now decides between both: a speaker's icon first, then the hint rules for a label or a box, then for a finger the nearest of all within reach. So a word can have a hint and a sound, and every rule about the Pencil, palms, scrolling, second fingers, the held mouse press and Text mode holds for both.

**The inner edge is fixed, not the middle.** The icon is never under 14 CSS px, which on a phone is about 46 page units. Placed by its middle it would cover the end of the word, so it starts 1 unit beside the words and grows outward.

**One player, started inside the tap.** All sounds share one `Audio` element with no preload, so a page with 60 sounds loads nothing when it opens. iOS starts audio only from a gesture, so the source is set and `play()` called synchronously in the `pointerup`; a UI test in the iPad shell taps a speaker and waits for the clip to run to its end. Each tap has its own token, and a refused `play()` of an earlier tap changes nothing. The player takes part in `playingAudio`, which is how bars, replays and sounds pause each other.

**The microphone is known to the page.** A recorder's state was private to its panel. Panels now register in one module-level set from the press on Record until the take is there, and no sound starts while the set is not empty. It is a set, not a flag, because a page can hold several recorders. Audio bars behave as before while recording.

Tests: `tests/integration/test_sounds.py`, `tests/e2e/test_sounds.py`, `tests/e2e/test_public.py`, and a UI test in `ios/InkPadUITests/InkPadUITests.swift`.
