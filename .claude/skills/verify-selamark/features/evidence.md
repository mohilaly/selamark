# Show Evidence

After a match, Show Evidence opens the pictures behind the answer. The suspect is on the left and the original on the right, at the same moment. Reveal Hidden Mark shows the mark, amplified, in both pictures, and opens the hidden code.

## Sub-features

- `evidence-pair`: both frames are shown at the same moment of the film.
- `evidence-reveal`: Reveal Hidden Mark shows the mark in the suspect and in the named copy.
- `evidence-code`: the hidden-code box opens with the mark and says how many bits match.

## How to get to it (user POV)

- On the Trace page, after an answer, press `Show Evidence` on the answer card. Then press `Reveal Hidden Mark` (or the R key) above the pictures.

## Driving it with driver.py

Preconditions:

- `leak.mp4` from the Trace journey names `Name Two`. The driver drops it again first.

- **Open.** `self.click(t.card, "Show Evidence")`. The left and right images both load within 60 s, and `pair.moment` has a suspect frame and an original frame.
- **Reveal.** `self.click(pair, "Reveal Hidden Mark", prefix=True)`. Heat maps appear in both pictures, and the code box is visible with its words.
- **Proof.** `03-evidence.png` shows both pictures with the mark. `shown` records the card's one-line brief, the right picture's title, the moment and the code's words.

## Gotchas

- The card shrinks to a single line while the evidence is open. Read `card.brief`, not `card.head`.
- The report journey that follows exports with the evidence still open, and then presses `Hide Evidence`.
