# Watched folder

The user chooses a folder once with Watch a Folder…. While SELAMARK is open, each new video that lands in that folder is traced by itself, once it has stopped growing, and joins the list of traced files. Each file is traced only once.

## Sub-features

- `watch-choose`: Watch a Folder… opens a folder dialog, and the page then says "Watching <folder>".
- `watch-trace`: a file that lands in the folder is traced by itself and names the right person.
- `watch-once`: the same file is not traced again.
- `watch-stop`: the close button beside the folder stops the watching.

## How to get to it (user POV)

- Trace page → `Watch a Folder…` under the drop area → choose the folder. The close button beside "Watching …" stops it.

## Driving it with driver.py

Preconditions:

- `leak.mp4` from the Trace journey (it names `Name Two`).

- **Choose.** Arm `self.answer_dialog(folder)`, then `self.click(t, "Watch a Folder…")`. The page says `Watching watched`.
- **Land a file.** Copy the leak to `landing.part` beside the folder, then rename it into the folder as `landed.mp4`, the way a finished download lands. Within 300 s one watched entry for it has been traced, naming `Name Two`.
- **Once.** Wait 8 s more. The list still has exactly one entry for `landed.mp4`, and nothing is being traced.
- **Stop.** `self.click(t, tip="Stop watching this folder")`. The page is no longer watching.
- **Proof.** Two screenshots, and `shown` records the list's lines and the card.

## Gotchas

- A file is traced only after its size has stopped changing for a few seconds. Copying it in slowly makes the wait longer, not the test wrong.
- The system notice for a watched file that names someone appears only where a tray exists. Offscreen there is none, so this journey does not check it.
