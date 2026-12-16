# Pictures in pages: the image layout item

Status: agent decision, awaiting review. Spec: GitHub issue #164 (its "Review round 1 decisions", B2, S8 and N2), ticket #168, which replaces the spec's add_photo_page op (Sajjad, 2026-12-16: the agent should be able to make a page from any picture, not only photos). Builds on 0020 (changes files), 0025 (draw_on keeps a background), 0034 (public sheets and Copy) and 0058 (the photo upload's safe decode).

**One item, every op.** `{ "kind": "image", "source", "x", "y", "w", "h", "crop"?, "fit"? }` is a layout item like text, line and rect, so add_page, set_background and draw_on all take it and it draws in layout order. A source is a listed photo of a camera on a live page, or another page.

**A page source is the page as shown.** A page's stored background can be any size (an imported PDF page, a photo JPEG). The source is that background fitted to the page, 1240 x 1754 and white when there is none, so a page source's crop is in the page units the agent already uses for everything else; a photo's crop is in its own pixels, which photos.json lists. Both are read once, before any op applies, so a file cannot read its own half-made result.

**Prompt.** Make and update describe the image item with a page source always; the photo source comes only when the sheet has cameras, so a sheet without cameras keeps a prompt with no camera words (0059), and the advice to use draw_on over a photo page comes when it has cameras or a photo page.

**Limits.** At most 10 image items per file, because each source is decoded under the store lock; a photo goes through the upload's decode (pixel count checked before a pixel is decoded).

**The photo mark.** A page whose background holds a photo is `photo: true` in sheet.json and written as JPEG (N2). The mark follows the picture: a draw_on or recolor keeps it, a page source that is a photo page passes it on, and a set_background without a photo clears it, since the photo is then gone from the background. A page drawn from a page that is not a photo page gets no mark.

**Public and Copy (B2).** A photo page is the writer's own work, like ink. The store reads a public sheet for other members without its photo pages, in one place (`_public_sheet`), so the reply, the files it serves, the items placed on those pages and Copy all leave them out alike. A public sheet with only photo pages would show an empty sheet, so it is not listed and answers 404 like one that is not public.

Tests: `tests/integration/test_image_items.py`, through the fake agent's changes files, the HTTP API and the files on disk.
