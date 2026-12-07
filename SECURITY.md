# Security

## Your keys

Every job selamark makes has a **key file** (`<job>.manifest.json`) in your keys folder. It holds the job's secret key and the names of the people who got a copy. selamark needs it to say whose copy leaked.

- **Keep it private.** Anyone with a key file can read the hidden marks of that job's copies, and sees who got one. Never send it with the copies, never put it in the copies folder (selamark refuses to), never commit it to a repository.
- **Back it up.** Without the key file a leaked copy cannot be traced, and it cannot be made again: a new render makes new copies with a new key. Copy your keys folder to a safe place (an encrypted drive, a password manager's file vault) after each job.
- **Where it is.** Unless you chose another folder in Preferences > Folders: `%APPDATA%\SELA\selamark\keys` on Windows, `~/Library/Application Support/SELA/selamark/keys` on macOS. Each job's `<job>.checks.jsonl` beside it logs every trace made against the job.

## What selamark sends over the network

Only for updates. At most once a day when it opens (Preferences > Updates turns this off) and when you choose Help > Check for Updates, it asks `https://api.github.com` for the latest release of this repository. When you choose **Update Now**, it downloads that release's `SHA256SUMS.txt`, its signature `SHA256SUMS.txt.sig` and the installer for your computer from the release's own addresses, `https://github.com/mohilaly/selamark/releases/download/<version>/...` (GitHub hands the files out from `release-assets.githubusercontent.com`). Nothing else is sent: no account, no files, no names, no usage data. The requests go only to those addresses over HTTPS, and a redirect anywhere else ends them.

**Release Page** and **Get It** open the release's page in your browser, and only a release's own page, `https://github.com/mohilaly/selamark/releases/tag/<version>` or `https://github.com/mohilaly/selamark/releases/latest`, never a file to download or any other address; a release that points anywhere else is not offered.

## Updates are signed

Each release's `SHA256SUMS.txt` is signed with SELAMARK's release key (Ed25519), and the signature is attached to the release as `SHA256SUMS.txt.sig`. The key's secret half is never on GitHub. Its public half is built into the app:

`5f45bb40615e61e4edc3ddec2fbdb9a6d07224e219966b4b92fb46761a920b4c`

**Update Now** installs a release only when `SHA256SUMS.txt.sig` is that key's signature of the release's `SHA256SUMS.txt`, and keeps the downloaded installer only when its SHA-256 is the one that list gives. Anything else is deleted, nothing is installed, and SELAMARK says why. So someone who took over this repository could publish a release, but not one an installed SELAMARK would install.

Then SELAMARK closes and the update is put in place. On Windows the installer runs with a progress window, waits for SELAMARK to close (if it is still open after a minute, or the installer cannot tell, it installs nothing), installs over it and opens it again. On a Mac, SELAMARK takes the new app out of the disk image and checks its signature and version; after it closes, a small helper puts the new app beside the old one, swaps the two (or puts the old one back if it cannot) and opens it. Your keys folder, jobs and settings are not in the app and stay as they are. Nothing is installed while a render or a trace runs, or while another SELAMARK is open.

A release without that signature is shown as not signed, and SELAMARK does not install it or advise installing it by hand.

Releases before 0.12.0 carry no signature, and versions before 0.12.0 cannot update themselves: install 0.12.0 by hand once.

The release key signs a release only as the release workflow built it, on GitHub's own runners, from no cache, at the commit the person signing names in full (`tools/sign_release.py release`): a file swapped on the draft afterwards, together with its line in `SHA256SUMS.txt`, is not signed.

What Update Now does not protect against:

- **Someone who can already change your files.** A program running as you can change SELAMARK itself, so it can change its update too. Update Now still downloads into a new folder only you can write to, writes the installer only as a new file, and on Windows keeps it locked from its last check until Setup has started from it; but that does not stop such a program.
- **A release held back.** SELAMARK installs only releases newer than itself that the release key signed, so nobody can make it install an older or unsigned version. But it learns of new releases from GitHub over HTTPS, and someone who controlled the repository (or GitHub) could keep a newer release from being offered.
- **Someone who controls GitHub's build machines.** The release key signs what the release workflow built; whoever could change GitHub's own runners could change that build.
- **A power cut during the swap on a Mac.** For the moment between its two renames the app is not at its place; the old one is then beside it, hidden as `.SELAMARK.app.old-<number>` in the same folder, and can be renamed back. A new version that does not start at all is not put back by itself either: the old one waits there in the same way.

## The installers

Download installers only from this repository's Releases page. When you can, let an installed SELAMARK (0.12.0 or later) update itself: it checks the release key's signature for you. To check a download by hand, check two things before you run it:

1. **The list is signed with the release key above.** With Python and a copy of this repository: `python tools/sign_release.py verify SHA256SUMS.txt SHA256SUMS.txt.sig`. It checks against the key in that copy's `selamark_app/update.py`; make sure that is the key printed above, as it was when you first installed SELAMARK. A release with no `SHA256SUMS.txt.sig`, or whose signature does not check, is not SELAMARK's: do not install it.
2. **The installer is the one the list names.** Windows (PowerShell): `Get-FileHash .\selamark-<version>-win64-setup.exe -Algorithm SHA256`; macOS (Terminal): `shasum -a 256 selamark-<version>-macos-arm64.dmg`. The result must be the line for that file in `SHA256SUMS.txt`, character for character.

The installers are not yet signed with a code-signing certificate (Windows) or an Apple Developer ID (macOS): Windows SmartScreen and macOS Gatekeeper ask you to confirm the first time you install by hand (see the README). The checksum alone proves only that a file is the one the list names; whoever can change the release can change the list too. The release key's signature of the list is what says it is SELAMARK's.

## Reporting a vulnerability

Please report it privately, not in a public issue: on this repository's **Security** tab, choose **Report a vulnerability** (GitHub's private vulnerability reporting). Say what you found, how to reproduce it, and which version.
