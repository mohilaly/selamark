# Make Reference

A job can keep a small encrypted reference of its film beside its key, so a trace still works after the original film is moved. A job made with the reference switched off (as every job before 0.14 was) can get one later from Make Reference on the Jobs page. A trace that reads the reference says so. The reference is opened in a private temp folder and removed as soon as it is no longer needed.

## Sub-features

- `ref-none`: a job rendered with "Save a small reference of the film with the key" switched off has none, and the Jobs page says so.
- `ref-make`: Make Reference reads the film once and saves the reference. The page says it was saved, and the key file names it.
- `ref-used`: once the film is moved away, a re-encoded copy still names the right person, and How found says the saved reference was read.
- `ref-evidence`: Show Evidence labels the right-hand picture SAVED REFERENCE.
- `ref-temp`: no `selamark-reference-*` folder is left in the temp folder after the trace, or after the evidence is hidden.

## How to get to it (user POV)

- Mark page → `More settings…` → the switch "Save a small reference of the film with the key" → `Done` → `Render 2 Copies`.
- Jobs page → select the job → `Make Reference`.
- Move the film somewhere else in the file manager, then drop a copy on the Trace page.

## Driving it with driver.py

Preconditions:

- The Mark journey has run. `Older Film.mp4` is made from the `mandelbrot` source (deterministic), a film other than the Mark journey's.

- **Older job.** Drop the film, select all names in the table and click the bin (tooltip `Remove the selected names`), then type `Name Eight` and `Name Nine`. Open `More settings…`, click the switch so it is off, click `Done`, then click `Render 2 Copies`. The key file has no reference.
- **Make Reference.** On `JOBS`, select the job: its Reference cell says none. Click `Make Reference`. The message says the reference is saved, the key file names an existing reference file, and the Reference cell says saved.
- **Control.** With the film still in place, drop `older leak.mp4` (copy 2, started 1 s in, scaled to 480 wide, x264 at 400k). The answer is `match` naming `Name Nine`. If this fails, the leak or the film is at fault, not the reference.
- **Moved original.** Rename the film into `scratch/moved away/`, then drop the same leak. The answer is `match` naming `Name Nine`, `used_reference` is true, and How found says "saved reference". No opened reference is left in `scratch/tmp`.
- **Evidence.** Click `Show Evidence`. The right title contains `SAVED REFERENCE`. Click `Hide Evidence`, and `scratch/tmp` holds no opened reference.
- **Proof.** Two screenshots, mid-journey and at the end, and `shown` records the Jobs row, the message, the card and the right title.

## Gotchas

- The temp check is meaningful only because the run has its own temp folder. Run it against a shared temp folder and other programs' files can make it fail or pass by chance.
- The More settings sheet holds the switch only while it is open. Look for it inside the sheet.
- Choose the film carefully. With ffmpeg's `life` source (a random cellular automaton, scaled up 2x by repeating pixels), the leak named nobody in 4 runs out of 5 on an Apple silicon Mac, even with the original in place: 3 runs said `too damaged` and 1 said `other film`. Each run drew a different random film, since `life` takes a new seed every time. That is a fact about such footage, not about the reference, and the control check above tells the two apart.
