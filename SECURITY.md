# Security

## Your keys

Every job selamark makes has a **key file** (`<job>.manifest.json`) in your keys folder. It holds the job's secret key and the names of the people who got a copy. selamark needs it to say whose copy leaked.

- **Keep it private.** Anyone with a key file can read the hidden marks of that job's copies, and sees who got one. Never send it with the copies, never put it in the copies folder (selamark refuses to), never commit it to a repository.
- **Back it up.** Without the key file a leaked copy cannot be traced, and it cannot be made again: a new render makes new copies with a new key. Copy your keys folder to a safe place (an encrypted drive, a password manager's file vault) after each job.
- **Where it is.** Unless you chose another folder in Preferences > Folders: `%APPDATA%\SELA\selamark\keys` on Windows, `~/Library/Application Support/SELA/selamark/keys` on macOS. Each job's `<job>.checks.jsonl` beside it logs every trace made against the job.

## What selamark sends over the network

Only the update check: at most once a day when it opens (Preferences > Updates turns this off) and when you choose Help > Check for Updates, it asks `https://api.github.com` for the latest release of this repository. Nothing else is sent: no account, no files, no names, no usage data. The request goes only to `api.github.com` over HTTPS, and a redirect anywhere else ends it.

selamark downloads nothing and opens no installer by itself. When a newer release is offered, **Get It** opens the release's page in your browser, and only a release's own page, `https://github.com/mohilaly/selamark/releases/tag/<version>` or `https://github.com/mohilaly/selamark/releases/latest`, never a file to download or any other address; a release that points anywhere else is not offered.

## The installers

Download installers only from this repository's Releases page. Each release lists the SHA-256 of its installers in `SHA256SUMS.txt`. Check a download before you run it:

- Windows (PowerShell): `Get-FileHash .\selamark-<version>-win64-setup.exe -Algorithm SHA256`
- macOS (Terminal): `shasum -a 256 selamark-<version>-macos-arm64.dmg`

The result must be the line for that file in `SHA256SUMS.txt`, character for character. If it is not, delete the file and download it again.

The installers are not yet signed with a code-signing certificate (Windows) or an Apple Developer ID (macOS): Windows SmartScreen and macOS Gatekeeper ask you to confirm the first time (see the README). The checksum file is published beside the installers on the same release, so it proves the file is the one the release lists (not damaged or swapped on the way), not who built it; that is why selamark leaves the download and the check to you rather than installing anything itself.

## Reporting a vulnerability

Please report it privately, not in a public issue: on this repository's **Security** tab, choose **Report a vulnerability** (GitHub's private vulnerability reporting). Say what you found, how to reproduce it, and which version.
