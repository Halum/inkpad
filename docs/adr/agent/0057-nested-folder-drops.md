# Folder drops nest: the drop's path is the folder path

Status: agent decision, awaiting review.

Amends 0052 for nested folders (0053). Spec #151, ticket #157.

**A subdirectory of a drop is a subfolder.** `inbox/A1/Übungen/x.pdf` imports into A1 > Übungen. Each level is matched by name within its effective parent (0053) as 0051 compares names and made when missing, empty subdirectories included; files and sidecars at each level import into that level's folder. A drop is settled when it and every entry at any depth are 2 s or older, links never entered.

**The whole tree is checked before any folder is made.** Under the store lock, after the claim into `.processing/`, every level is placed in memory first: each name 1 to 120 characters after trimming, no level where two folders already have the name (an old pair from before 0051), at most 10 levels. Any failure fails the whole drop with one reason line, naming the level by its path inside the drop when it is below the top (the 11th level for the depth limit), and no folder is written; otherwise the new folders are written in one `folders.json` write. Two directories of one level whose names match fill one folder.

**Reserved names count only at the inbox root.** Inside a drop a dot directory (compared after trim, as at the root) is not a level: it fails as an entry, "not a sheet file", like any dot entry, `.processing` included. `failed` and `update-...` are ordinary folder names there.

**Names compare after Unicode composition.** macOS file tools can write Ü decomposed (U plus a combining diaeresis), so a drop's `Übungen` might not match the `Übungen` folder typed on the iPad and would make a second folder that looks the same. Names now match after NFC normalisation, trim and casefold, everywhere 0051's rule applies (create, rename, move, drops); stored names are unchanged.

**Failures keep their relative path.** An entry that fails, at a run or at a restart, moves to `failed/<drop name>/<its path inside the drop>` and its `reason.txt` line names it by that path (`Übungen/x.pdf: <reason>`). The levels below `failed/<drop name>/` are made by the run itself and never followed through a link. A restart walks what a claimed drop still holds at any depth, without recursion and without entering links, and removes each emptied level, so nothing imports twice.
