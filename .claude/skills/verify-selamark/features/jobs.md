# Jobs

The Jobs page lists every job made on this computer, with its people, folders, checks and reference. Trace a File traces a suspect file and tries the selected job first. Every other job is still searched.

## Sub-features

- `jobs-listed`: the Mark journey's job has a row, and its people are listed under it.
- `jobs-trace-file`: Trace a File opens a file dialog, switches to the Trace page, and shows "Starting with job <name>". The trace names the right person.

## How to get to it (user POV)

- Open the Jobs page (the `JOBS` page button) and click the job's row. The people are in the list beside it.
- Press `Trace a File` in the toolbar and choose the suspect file in the dialog.

## Driving it with driver.py

Preconditions:

- The Mark journey's job exists.

- **Select.** `self.select_job(jp, job)` clicks the row's Job cell. The row's cells go into `shown.table_row`.
- **People.** The list items each read `NNN   <name>   ·   <file>`, and all three test names appear.
- **Trace a File.** Make `jobs leak.mp4` from copy 1, starting 2 s in, scaled to 512 wide. Arm `self.answer_dialog(leak)`, then `self.click(jp, "Trace a File")`. The dialog is answered, the Trace page's first-job line names the job, and the answer is `match` naming `Name One`.
- **Proof.** `05-jobs.png`, and `shown` records the people, the first-job line, the card and the dialog's title.

## Gotchas

- Offscreen, the file dialog is Qt's own, not the system's. A run with a native dialog would hang at `answer_dialog`, which gives up after about 10 s.
