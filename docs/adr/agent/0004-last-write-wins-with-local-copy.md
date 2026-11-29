# Last write wins, with a local copy of unsaved ink

Status: superseded by 0009 (per-stroke ops over the socket)

Sajjad uses one iPad, so the server keeps no versions and the last save wins. Unsaved ink is copied to the browser's localStorage at each stroke end and cleared only after the server confirms both the ink and the PNG save, so a Wi-Fi blip or Safari killing the tab loses nothing. A sheet reopened while a save is still retrying reuses that page's pending state, so an older retry cannot overwrite newer ink.
