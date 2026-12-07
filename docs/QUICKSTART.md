# selamark quick start

selamark makes one copy of a film per person. Each copy carries the person's name on screen and a hidden fingerprint. If a copy leaks, selamark tells you whose copy it was.

## Install

Download the installer from the [Releases page](https://github.com/mohilaly/selamark/releases/latest).

**Windows.** Run `selamark-<version>-win64-setup.exe`. It installs for you only (no admin needed) and adds selamark to the Start menu. The installer is not code-signed yet: if Windows SmartScreen says "Windows protected your PC", click More info, then Run anyway.

**Mac (Apple silicon).** Open `selamark-<version>-macos-arm64.dmg` and drag SELAMARK to Applications. The app is not yet signed with an Apple Developer ID. The first time, macOS says it cannot check the app: click Done, open System Settings, Privacy & Security, and click Open Anyway, then confirm. Once is enough.

ffmpeg is built in. Nothing else to install.

## Make copies (Mark page)

The page is numbered in the order of work, and the bar at the bottom always says the next thing to do.

1. **Film** (top left): drop the film there, or press Ctrl+O (Cmd+O on Mac).
2. **Who gets a copy** (under the film): type a name and press Enter (or Add), Paste List (Ctrl+V), or Import File for a CSV or text file. The bin takes out the names selected. Click a name to see that person's copy in the preview; point at it for its file's name. A name still in the box when you press Render is added for you.
3. **Copy settings** (on the right, all in sight with nothing to scroll). They are ready as they are: change only what you want.
   - **Name on the picture.** The switch in its header turns the visible name on or off. Header and Footer are the lines above and under the name, the same on every copy. **Position**: click one of the nine spots or drag the name in the preview; **Exact position** shows it as two numbers. **Size**, **Opacity**, and **Show** (All the time, or Now and then: **On for**, **off for**, and how long it fades; type times as `5`, `1:30` or `2 min`; play the preview to see it come and go). The preview shows a sample name until you add people. The **⋯** button in the header has **Save as Default** (new jobs start with this look) and **Reset**.
   - **Save.** The job's name, the folder the copies go to, and the **Quality** (a slider, better to the right; the line under it says what to expect and about how big one copy will be), and **At once**: how many copies are made at the same time (more is faster, until the computer has no more to give). **More settings…**, in the section's header, has the folder of the secret key (private: never send it with the copies) and the encoder.
   - **Hidden mark.** Lighter, Standard or Stronger: how much the hidden fingerprint changes the picture. Leave it on **Standard**: it is the only setting that has been tested, and the page says so. **Advanced…** has the numbers behind the choice (strength, segment) and the Pre-filter.
4. Press **Render 3 Copies** (the button counts them, and can be pressed once there is a film and a name; Ctrl+R). The bar shows the size and time estimate first. Finished copies appear in the copies folder when all of them are done. Cancel removes everything the render made.
   To set up several jobs first, press **Add to Queue** (Ctrl+Shift+R) instead: the job waits, and the page is free for the next one (another source, or another job name and other recipients). **Render Queue** then makes them one after another. A job that fails stays in the queue and the others are still made; Cancel stops the queue and keeps what is left. The Queue button at the right of the bar lists the waiting jobs, to change one, take one out or clear them. The queue is kept when SELAMARK is closed.
5. If a render is stopped hard after its copies were put in place (Cancel pressed at the very end, or the engine stopping unexpectedly), the page says what is on disk instead of "No copies were kept": all copies and the key, finished and checked, and the job is on the Jobs page; or some copies and the key, naming the people whose copy was not made (render them as a new job, and keep the key file: it traces the copies that were made); or copies with no key file, which cannot be traced (delete them before sending any, and render the job again under a new name).

The keys folder holds the secret key for the job. Keep it private, never next to the copies, and back it up: without it a leak cannot be traced.

## Trace a leak (Trace page)

1. Drop the leaked file on the Trace page, or click to open it. That is all: selamark searches every job on this computer by itself, also a job whose key file is on a drive that is not plugged in (it is listed as not checked).
2. While it searches you see three steps:
   - **Exact copy:** the file's fingerprint against every copy ever made here. A copy nobody changed is found in seconds: the file is read once in every search (a 2 GB file took 2 seconds on a Windows PC), so a file replaced by another of the same size is never taken for the old one.
   - **Same film:** the file's picture against each job's original film, so only jobs of the same film are read (about 12 seconds for a 3-minute 1080p file). It says "another film" only when the file's motion lines up with none of the job's film. When the motion lines up but no picture confirms it (a dark scene, a fade, a crop), or the picture repeats itself or hardly moves, the job is read anyway.
   - **Hidden mark:** the mark is read for each of those jobs, the one the file name points to first, until one names someone. A mark that is there but names nobody does not stop the search. This is the slow step: about 2 minutes for 3 minutes of 1080p video on a Windows PC, and 9 minutes for a whole 87-minute 2K feature on an Apple silicon Mac. Cancel stops it at any time.
3. The answer card says who, which copy (job, date made, file), how sure in words, how it was found, and which jobs were searched and what was found in each:
   - **Exact copy:** the file is byte for byte the copy given to that person.
   - **Identical copies:** the very same file was given to more than one person, so nobody is named.
   - **Match:** the hidden mark names the person, after the file was re-compressed, resized or cut. How sure reads "Someone who never had this copy would score this high at most 1 in 700 million times": how often the mark could point at someone by chance, counted over every person of the job and every job the file could be (read or not: a match ends the search), rounded down so it is never stronger than the engine's bound. If two people are named, the figure holds for each of them and both files are listed.
   - **Source file:** the file is byte for byte the original film itself, not a copy. Every job made from it says "source file".
   - **No mark found** ("Our film, no mark of ours found"): the picture is one of your films, but none of your jobs' hidden marks was found in it. Nobody is named and nobody is cleared: it may be the original or another source of the film, or a copy whose mark did not survive (a phone recording of a screen can end here). Phone recordings of a screen are tested on simulated recordings only: 1- and 3-minute clips of an 87-minute feature ended here, "No mark found", nobody named, while a simulated recording of a short 3:44 excerpt was named (a match). So a phone recording may not be traced.
   - **No mark found** with "too little could be read": the file's motion lined up with a job's film but no picture confirmed it, and too little could be read. It may be another film, or your film filmed off a screen. Nobody is named, nobody cleared.
   - **Not our film:** its motion lines up with none of your jobs' films. Only motion is compared here, over the whole of a file up to 5 minutes or 10 stretches of 30 s of a longer one; a part of your film outside those stretches would not be seen, nor a stretch of it shorter than about 6 s inside a file of something else (found wherever it sits from that length on, measured on test films), and the card says so.
   - **Too damaged to tell:** the picture is one of your films, but too little of the mark survived to name anyone, and nobody is cleared. A very short clip or heavy compression can end here.
   - **Nobody named:** your hidden mark is there but fits no single copy (copies mixed together).
   - **Needs the original:** a job's original film has moved, is not the file its copies were made from, or can't be read. Press Relink Original and the search runs again.
   - **Search incomplete:** nothing was found in the jobs it could check, but some could not be checked (for example a key file on an unplugged drive). Nobody is cleared; make them reachable and trace again.
4. Show Evidence opens the pictures behind the answer, and the card shrinks to one line (who and how sure) so they fit the window:
   - **The two files side by side** at the same moment: the suspect on the left, the original on the right. Drag the bar under them, or step with the Left and Right keys; [ and ] jump between frames that carried the mark well.
   - **Reveal Hidden Mark** (R, off at first) shows the mark in both pictures, amplified 100 times so it can be seen. Left: what the suspect holds beyond the original (it includes compression noise). Right: the mark that was painted into the shown person's copy at that moment, made from the job's key. Where the two look alike, the suspect is that copy. The answer rests on the statistics, not on these pictures.
   - **The hidden code** opens with the mark: the bits the shown person's copy was given (as copies are usually made, 4 for each second of film: one for each quarter of the picture), under them the bits read from the suspect, and whether each is the same. Orange is 1, blue is 0. Two people's codes share many bits, so the line under it also says how much of what was read fits the others. An exact copy shows the code it carries; nothing needed reading. Click a column to see that second.
   - **Evidence along the film:** where the suspect sits in the film, and how each block of it (a second for a short clip, a minute for a feature) agrees with the person shown: green agrees, red goes against, grey says nothing clear. Click it to see that moment.
   - **Every recipient against the bar:** one bar per person: how often someone who never had that copy would score this high (the same figure as on the card). Only someone past the dashed bar, the error chance, is named. Details shows the detector's own numbers beside the same figure ("By chance, at most").
5. Export PDF Report keeps a record with the answer, the file's own SHA-256, every job searched and the same pictures (an exact copy rests on its fingerprint alone, so its report shows no hidden mark, only the code that copy carries). The report of a match also has the mark painted into the named copy beside the one found, and the code given and read. If the report can't be written there, it says so. Every check is also logged beside that job's key.

Advanced (under the file) holds the error chance (1 in a million unless you change it), frames read, and "Use originals that differ" for an original re-saved since its copies were made; when it is used, the card and the report say which job's original differs. You never need them for an ordinary trace.

## Jobs page

Every job made on this computer: when, the source, the people, where the copies and keys are, and the checks made against it. Trace a File tries that job first; every other job is still searched. Remove from Library never deletes files, and while the job's key file stays in the keys folder, Trace still searches it.

## Updates

selamark checks for a new version when it opens, at most once a day, and offers it in a sheet with its version and date, then the release's notes from GitHub. Update Now downloads it with a progress bar (Stop leaves nothing behind), checks it is signed with SELAMARK's release key, and says when it is ready; Restart and Install closes selamark, installs the new version and opens it, and selamark then says it is updated. Finish or stop a render or trace first, and close any other selamark window. Release Page opens the release on GitHub instead. A release that is not signed with the release key is named as not signed and is neither installed nor offered: do not install it by hand. Where selamark cannot update itself, the sheet says why and offers Download: selamark checks the release the same way and saves the installer in your Downloads folder (Show opens the folder); close selamark, then on Windows run it, and on a Mac open it and drag selamark onto Applications, choosing Replace. Versions before 0.12.0 need one install by hand from the release's page (`SECURITY.md` shows how to check it first). Help > Check for Updates checks at any time and says what it found. Preferences > Updates turns the daily check off. The check asks GitHub for the latest release and sends nothing else; your jobs, keys and settings stay as they are.

## Preferences

Ctrl+, (Cmd+, on a Mac): default copies and keys folders, encoder, quality and how many copies are made at once, the default visible lines (the card's look is saved from the Mark page with Save as Default), the main colour and the accent colour, UI scale, and updates. Colours and scale take effect the next time SELAMARK opens.
