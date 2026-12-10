# Links

The user pastes a direct link to a video file and presses Enter, or clicks Fetch. SELAMARK downloads the file into its own cache, with a progress bar, then traces it. The answer card says which link the file came from.

## Sub-features

- `link-fetch`: the link is downloaded into the app's cache.
- `link-trace`: the downloaded file is traced and names the right person.
- `link-source`: the card names the link.

## How to get to it (user POV)

- Trace page → the box "Or paste a link to a video file" → paste → Enter (or `Fetch`).

## Driving it with driver.py

Preconditions:

- A `ThreadingHTTPServer` on 127.0.0.1, on a free port, started by the journey and stopped at its end. It serves `link clip.mp4` (copy 1, re-encoded) as `video/mp4`.

- **Paste and Enter.** `self.type_text(t.link_field, url)`. The file joins the list with its link, and its trace ends.
- **Proof.** The answer is `match` naming `Name One`, the card's source line names the link, and `shown` records the URL and the card.

## Gotchas

- The app follows no redirect to this computer or the local network, but a direct link to 127.0.0.1 is fetched. Keep the test link direct.
- Links to video sites (YouTube and the like) and to HTML pages are refused before anything downloads. This journey does not exercise that refusal.
