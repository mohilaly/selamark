# Mark

The user drops a film, adds the people who get a copy, and renders one copy per person. Each copy carries the person's name on screen and a hidden mark with the Fine pattern. The copies go to the copies folder, the key goes to the keys folder, and the job appears in the library.

## Sub-features

- `mark-load`: a film dropped on the film area is loaded and named.
- `mark-names`: names typed in the name field, each followed by Enter, fill the list.
- `mark-pattern`: Advanced… shows the Fine pattern, which every job starts with.
- `mark-render`: the Render button counts the copies and makes them.
- `mark-outputs`: the copies are in the copies folder, the key is apart in the keys folder, and the library holds the job.

## How to get to it (user POV)

- Open the Mark page (the `MARK` page button), drop the film on "Drop the film here", or click the area to browse (Ctrl+O).
- Type each name in "Type a name and press Enter".
- Advanced… sits under Hidden mark. Render N Copies is in the bar at the bottom.

## Driving it with driver.py

Preconditions:

- A fresh run folder with no jobs. The film `Screener Clip.mp4` is made from `testsrc2` with a 440 Hz sine.

- **Load the film.** `self.drop(m.drop, [film])`. The film area shows the file's name.
- **Add names.** `self.type_text(m.add_input, name)` for `Name One`, `Name Two`, `Name Three`. The list holds the three names, in that order.
- **Check the pattern.** `self.click(m, "Advanced…")`, read the Pattern box, then `self.click(sheet, "Done")`. The box shows `Fine: 64 parts, every 0.5 s`.
- **Render.** `self.click(m, "Render 3 Copies")`, then wait for the run to end. The phase is DONE.
- **Proof.** There are 3 non-empty `.mp4` files under `scratch/copies` and a `*.manifest.json` under `scratch/keys`, and the library holds exactly this job. The screenshot `01-mark.png` shows every row done.

## Gotchas

- The button's words change with the count: with two names it reads `Render 2 Copies`. With a job waiting in the queue it reads `Render Queue (N)`.
- A long render asks first, in a sheet ("This is a long render"). The 12 s test film never triggers that sheet.
- The job name is suggested from the film's name plus today's date. The fixed key ignores the date, so it stays the same from day to day.
