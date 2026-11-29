# Pen size is per device, stored per stroke

Status: agent decision, awaiting review

Sajjad chose three pen sizes: thin (3 units, the old fixed width and the default), medium (6) and thick (10), inside the server's 1..20 width limit. Each stroke stores its own width, so changing the size never changes existing ink. The chosen size is device-wide, kept in the browser's localStorage under `inkpad.penSize`, not per sheet: he writes on one iPad and expects the pen to stay as he left it. Pressure still varies the line within the chosen size.
