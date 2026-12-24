# Viewing and deleting a photo

Status: agent decision, awaiting review. Spec: GitHub issue #164 (Delete endpoint, viewer, Pages and trash, review S7, N5), ticket #166. Builds on 0058 (photo upload).

**Delete.** `DELETE /api/sheets/<id>/cameras/<camera>/photos/<photo>` is an ordinary JSON route. It moves a photo that is listed for a camera still placed to `trash/<stamp>-<sheetId>-photo-<photoId>/` (the JPEG and `photo.json`, its record with the camera id) and answers `{ "ok": true }` like the other deletes. Anything else is 404: an unknown sheet, camera or photo, another camera's photo, a photo already deleted, and another member's sheet, a public one included. The order is `photo.json`, the JPEG, `photos.json`: a delete stopped part way leaves a record without its file, which 0058 does not list.

**Removing a page.** The shared page-removal code moves every `photo-<cameraId>-*.jpg` of the page's cameras into the page's trash folder, a file without a record too, so nothing stays behind unlisted. Their records move from `photos.json` to `page.json` as `photos`, a key left out when there are none, so `page.json` is unchanged for other pages. Photos of a camera dropped from `cameras.json` earlier stay in the sheet folder and go with it when the sheet is deleted.

**The camera message.** A delete can overlap an upload from another device, and each message carries the full list, so a list taken earlier but sent later would bring a deleted photo back on screen. The list is therefore read when it is sent, and reading and sending happen under one lock: the last message always carries the newest list. A camera gone by then sends nothing. A device whose socket was closed misses messages, and a full camera left on its screen would keep Add photo hidden, so on every socket open the page reads the sheet reply again and takes the photos from it; a message that arrives during that read makes it read once more. An upload's own reply adds its photo only if the panel never showed it, so a late reply cannot bring back a photo deleted meanwhile.

**The viewer.** A native modal `<dialog>` (focus trap and Escape from the browser) with `aria-modal`. The page gives focus back itself, since Safari does not focus a tapped button: to the thumbnail, or to Add photo when the photo is gone. A 404 to its delete counts as deleted (another device was first). A viewer closes when its photo is deleted elsewhere, its page is removed or the sheet is left.

Tests: `tests/integration/test_cameras.py` (trash layout, 404s, a full camera after a delete, the message and its order, page removal by the page delete and a changes file) and `tests/e2e/test_camera_panel.py` (open, close, focus, axe, delete on two devices, a refused and a cancelled delete, 5 photos, a device that was away, a late upload reply, leaving the sheet).

Amended by 0079: the reread after a socket open covers every kind of placed item, and an upload or delete of this device counts as news like a message.
