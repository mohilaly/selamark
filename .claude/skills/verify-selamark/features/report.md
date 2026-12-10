# Export PDF Report

Export PDF Report writes a record of the answer: who was named, how sure the search was, every job searched, and the evidence pictures. With no save dialog, it writes to the last folder a report was saved in (Documents/SELAMARK Reports the first time).

## Sub-features

- `report-written`: a new `.pdf` appears in the reports folder.
- `report-content`: the file is a real PDF with its pictures, and its words name the person.

## How to get to it (user POV)

- On the Trace page, after an answer, press `Export PDF Report` in the bottom bar.

## Driving it with driver.py

Preconditions:

- The answer shown is the match naming `Name Two`. The settings name `evidence/reports` as the last folder a report was saved to, so the PDF lands in the evidence.

- **Export.** `self.click(t, "Export PDF Report")`. A new `*.pdf` appears in `evidence/reports/`.
- **Proof.** The file starts with `%PDF-`, is over 5,000 bytes, and holds at least 4 images. pypdf finds `Name Two` in its text. `shown.first_words` records the opening words.

## Gotchas

- Without `uv run --with pypdf`, the word check fails and says so. That failure does not mean the report is wrong.
- The PDF names the scratch paths of the run and the test names only. It stays in the gitignored evidence folder.
