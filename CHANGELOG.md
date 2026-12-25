# Changelog

Each version's section is also the text of its GitHub Release (`tools/release_notes.py`), and what the app shows under What's New (`selamark_app/changelog.py`).

## 0.15.0 (25 December 2026)

Your jobs can live online, encrypted, in storage of your own: sign in on any computer, see every job you made and trace a leak against all of them, without keeping the copies.

**Jobs online**
- **Online… on the Jobs page.** Give SELAMARK a private Cloudflare R2 bucket of your own and a passphrase. Each job then goes online by itself after its render: its key, its names, the small encrypted reference of its film and the checks made against it. The copies and the original film are never sent.
- **On another computer,** paste the sign-in code and type the passphrase: every job is in the list, whichever computer made it. A trace searches them all and downloads a film's reference only when the leak may be of that film.
- **Locked before it leaves.** Everything is encrypted on your computer with a key only your passphrase or your recovery key opens. Whoever runs the storage sees how many files there are and how large, not a name, a title or a key. Lose both the passphrase and the recovery key and nobody can open it.
- It is off until you sign in. Signing out removes the jobs that came from online from that computer and changes nothing online.

**Copies you no longer need to keep**
- **Remove Copies** on the Jobs page moves a job's copies to the Recycle Bin or Trash once you have sent them. SELAMARK first proves that the job can be traced without them (its saved reference opens, and is online if you are signed in), and takes only files that are, byte for byte, the copies it made. A trace never needed the copies: it needs the job's key and its film, or the film's saved reference.

**On the Jobs page**
- A new Online column. A check made on another computer is listed with this one's, by date. In a narrow window the least used tools show their icon alone, where every name was cut short.

## 0.14.1 (9 December 2026)

A security fix and a round of hardening. Nothing changes how copies are made: a copy made with the same key and settings is the same file, byte for byte.

**A key file can no longer touch your files**
- **A key file someone sends you could change files on this computer.** A job's key file keeps the picture filters its film is read through, and a trace ran them as they were written. A key file made to harm could have emptied a file you can write, or read one, the next time any video was traced. SELAMARK now runs only picture filters that read and write no file (what it writes itself, and filters such as delogo, crop, scale, eq, hqdn3d and zscale), with none of their file options. A key file with any other is refused as it opens: that job says its key file is damaged, and every other job is traced as before. Every key file 0.8.0 to 0.14.0 wrote with its own filters still opens.
- **The Pre-filter takes the same filters.** One that is not among them is named under the field as you type, and the render does not start. A job made before with a Pre-filter that reads files (drawtext, subtitles, ass, movie) can no longer be traced: its card names the filter.

**One problem stays one job's problem**
- **A damaged key file no longer stops every trace.** A key file that names nobody, or whose hidden-mark settings can't be read, is refused as it opens, as other damage was; and a fault nobody foresaw while one job is read is that job's problem, with the others still read.
- **A cache that can't be written no longer stops a trace.** The trace keeps what it has read in a cache to save time. When that could not be written (a full drive), an exact copy was not named, and a job's original film was blamed ("relink it"). It now goes on without the cache.
- **Show Evidence and Export PDF Report, with a key file removed or damaged since the trace,** say that the pictures can't be shown, and why; the report is still written, without its pictures. The evidence had stayed blank.

**The window keeps running**
- **The saved reference opens beside the window.** Show Evidence and Export PDF Report of a trace that read the saved reference decrypted it first, with the window frozen for seconds on a long film. It now says "Opening the saved reference…" and the window keeps running; hiding the evidence or leaving the page lets it go.

**When something goes wrong, it is written down**
- **An engine run that fails keeps its log, with where the fault came from** (the logs folder in SELAMARK's data folder). It was removed, with only the message left.
- **A fault in the window itself is written to a log there too,** and a message says so and where. In the installed app it vanished.

**Mark page**
- **It says what copies will not keep of a film:** an HDR master (PQ or HLG) is made into 8-bit copies that keep its HDR tags, so smooth gradients can show steps the master does not have; and of a film with several sound tracks, the copies keep only the first. Both were so before; now the page says it when the film is chosen.

**Also**
- **Windows: an update removes the earlier version's program files before installing,** so none it no longer carries is left behind. Your jobs, keys and settings are elsewhere and stay as they are.
- **Command line: `detect` reads the saved reference when the file at the original's place is not the job's film or can't be read,** as the app does (`--force` still reads a file that differs).

## 0.14.0 (8 December 2026)

A clip of a few seconds now names its copy: a new job is marked with a fine pattern that puts 128 bits of a copy's code in each second of film where there were 4. A trace no longer needs the original film at hand: a job keeps a small encrypted reference of it beside its key. The Trace page watches a folder and takes a link, and the sound can carry a second hidden mark, off unless you switch it on. A copy sent out before keeps the pattern it was made with, and this version reads it better than the last one did.

**The hidden mark: a clip of a few seconds names its copy**
- **A new job is marked with the fine pattern.** The picture is cut into 64 parts where it was cut into 4, and the pattern changes twice a second where it changed once, so each second of film carries 128 bits of a copy's code where it carried 4. On the bench's 3:44 excerpt, a clip of 5 seconds and a clip of 2 seconds, re-encoded, each named the right copy; with the classic pattern, neither names anyone (with 0.13's pattern every 0.5 s, the 5-second clip did and the 2-second clip did not). On a real 87-minute 2K feature marked this way, re-encoded clips of 2, 5, 10, 20 and 60 seconds and of 3 minutes each named the right copy, and so did simulated phone recordings of 20 seconds and more (the README has every figure).
- **The picture changes as little as before.** The three strengths are the same grey levels. On the bench excerpt, VMAF with the fine pattern and with the classic one (lowest frame in brackets): Lighter 96.8 (92.7) and 96.7 (93.1), Standard 95.9 (91.3) and 95.7 (91.4), Stronger 94.2 (87.4) and 93.8 (87.4). Measured, not judged by eye: no blind viewing test has been done.
- **Each of the three strengths passed all 23 cases of the bench with the fine pattern**: the 19 cases of 0.13 and four new ones (clips of 10, 5 and 2 seconds, and 20 seconds of the simulated phone recording).
- **Advanced: Pattern is Fine or Classic.** Classic is what a job had before unless 0.13's pattern every 0.5 s was chosen: 4 parts, once a second. It is still offered, and the page says FAILED A TEST beside it, with the reason: clips of 5 and 2 seconds were too short to name anyone (it passed the other 21 cases). The pattern 0.13 added (4 parts every 0.5 s) is no longer offered; a queued job that holds it keeps it.
- **A copy keeps the pattern it was made with.** A job made before traces as it did, and better (below); a clip of a few seconds of a classic copy still names nobody.
- **Show Evidence, the hidden code of a fine pattern.** 64 bits a step are too many to draw a row each, so the strip shows for each step how many of the bits read are as the copy was given, and for the moment in view the picture's 64 parts three times: as given, as read, and whether each is the same.
- The command line's `embed` gains `--tiles N` (parts across, and as many down). It makes the classic pattern unless told `--tiles 8 --seg-seconds 0.5`.

**A trace reads more from the same file** (copies made before gain from this too)
- **A short clip is put at its right place in the film.** A clip of a few seconds can fit the film's motion at several moments. The trace now compares the picture at each, and places the clip where one clearly fits; on the bench, a 5-second clip had been read at the wrong speed.
- **A short clip has every frame read** that does not lie in the fade between two segments (6 frames a segment were read whatever the length).
- **A filmed screen reads better.** A screen filmed with a phone is brighter in its middle than at its edges, and the trace's fit of the original to the file now follows that. The bench's simulated phone recording, classic pattern as Standard: all 900 bits read where 520 were, and a score of 21.8 where it was 11.8 (the README's two bench tables). The one real phone recording traced so far (of a classic-pattern copy; none of a fine-pattern copy yet): 120 of its 508 bits read where 112 were, and someone who never had the copy would score as high at most 1 in 10^17 times, where it was 1 in 39 trillion.
- **A file that holds the mark but is too damaged to name anyone says so**; it used to say the mark was not found.
- On a real 87-minute feature marked by an earlier version (classic pattern): a re-encoded clip of 10 seconds, which gave nothing to read, is now a match, and so is a simulated phone recording of 60 seconds, which was "mark not found".
- **All the parts of a frame are measured together**: 64 parts in 21 ms on the bench PC, where measuring them one by one took 672 ms. A trace's worker processes no longer each start a thread for every core.

**Trace page: a watched folder and links**
- **Watch a folder.** Choose a folder once with **Watch a Folder…** under the drop area. While SELAMARK is open, each new video that lands in it is traced by itself once it has stopped growing, and joins the list like a dropped file. What was in the folder before is traced only when you press **Trace What Is There**. Each video is traced once, also across a restart, and the folder is still watched when SELAMARK opens again. When a watched file names someone, the list says who and the system shows a notice with the file's name.
- **Trace a link.** Paste a direct link to a video file (http or https) and press **Fetch**: SELAMARK downloads it into its own cache, with a progress bar and Cancel, traces it, and the answer says which link it came from. A page, and any link to a video site such as YouTube, is refused before anything is downloaded: download the video yourself where the site allows it, then drop the file. Files over 20 GB, or over what the disk's free space leaves room for, are not fetched. A redirect to this computer or the local network is not followed; the request carries nothing about you or the job; the site does see this computer's address.

**Trace after the original film is moved**
- **Each job saves a small reference of its film**, beside its key, after the copies are made: the film as the trace reads it (640 pixels wide, H.264), with its first sound track copied as it is, encrypted with a key drawn from the job's own key (AES-256-GCM), so it is as safe as the key file, and no use without it. On a 2-minute 2K film scene it was 7.1 MB (477 kbit/s, most of it the film's own sound), about 0.43 GB for 2 hours of that film; on a 2-minute 1080p test pattern 9.3 MB. Saving it added 5 to 6 seconds to a render of four copies of 2 minutes of film (about 7 % of the time). It is a switch in the Mark page's More settings ("Save a small reference of the film with the key"), on as it comes. If it cannot be saved (a full drive, say), the copies and the key are still made and the page says why.
- **A trace reads the reference when the original film is not found**, or when the file in its place is not the film the copies were made from or cannot be read, and the answer and the PDF report say so in one sentence; Show Evidence labels the right-hand picture SAVED REFERENCE (LOW RESOLUTION). On a 2-minute 2K film scene, seven cases (a re-encode, a WhatsApp-like re-encode, 20 s and 10 s clips, a simulated phone recording, two copies mixed, an unmarked control) gave the same verdicts against the reference as against the original and named the same people; the right person's score was 96.6 to 100.2 % of the original's (`bench/reference_bench.py`). "Needs the original" and Relink Original come only when neither the original nor the reference is there. A reference that was changed, cut short or is another job's is never read: the card says it can't be used, and asks for the original as before. The reference is decrypted into a private temporary folder for one trace and removed after it (Show Evidence and Export PDF Report open it again for their pictures, until the evidence is hidden or the report is written); SELAMARK removes any a crash left there when it starts.
- **Jobs page:** each job says whether it has a reference (saved or none). **Make Reference** saves one for a job made before, while its original film is at hand: it reads the film once, with progress and Cancel, and replaces the job's key file whole, never writing over it in place. A film that was changed or replaced since the job was made, or while it is read, gets no reference.
- A job made before has no reference until you make one, and is traced against its original as before. The command line's `embed` gains `--no-reference`.
- **Trace this version's jobs with this version.** A key file written by 0.14 names the job's reference, and 0.13 or older calls such a file damaged; a fine-pattern job with no reference opens there and is read worse. Update SELAMARK on every computer that shares a keys folder.
- New in the app: the `cryptography` package (with OpenSSL inside it), listed with its licence in THIRD-PARTY-NOTICES.md.

**Mark page: the sound can carry a second hidden mark**
- **Also mark the sound**, in More settings, off as a job comes. A job made with it puts a second hidden mark, different in every copy, in the film's first sound track, and that track is re-encoded once as AAC (256 kbit/s, 512 for 5.1; left, right and centre marked; mono, stereo and 5.1 each made and read back in a test on 10 s of synthetic sound, the bench below on stereo only) instead of copied. The marked sound starts and ends where the film's did. With the switch off, or a film with no sound, every copy is made as before, byte for byte.
- **A trace reads it** where the picture placed the file in the film, and adds its bits to the same score and the same bound as the picture's, only when the sound's own test finds the mark there; a file with no sound, other sound, or sound where the mark is not found adds nothing. The answer and the PDF report say when the sound took part ("Read from the picture and the sound: N of the sound's M bits"), Details shows its figures, and the Jobs page says of each job whether its sound was marked. A file that is only sound is not traced, and a trace that reads the saved reference in place of the original reads the picture alone.
- **What was tested:** digital copies of public-domain music, speech, effects and a quiet passage, in stereo (`bench/audio_bench_results.md`). The bench marks and reads the sound itself; the AAC encode a copy's sound goes through first is covered by tests on synthetic sound, where a re-encoded copy was named more surely with its sound than without it. A recording of a speaker in a room only in simulation: it passed for music and, narrowly, speech, and failed for effects and a quiet passage (nobody named). No real speaker, room or phone, and no messaging app, has been tried. Nobody has yet listened to a marked and an unmarked sound side by side, blind: that is why the switch starts off.

## 0.13.0 (8 December 2026)

Every hidden-mark choice on the page has been tested, Show Evidence shows the mark and the code themselves, and several files can be traced at once. Nothing changes how a copy is made: a copy made with the same key and settings is the same file, byte for byte.

**Hidden mark: only what was tested**
- **Lighter and Stronger are tested.** They said NOT TESTED. Each of the three strengths was put through the 19 cases of the attack bench (re-encodes, shrinking, crops, 50 s and 20 s clips, frame-rate and speed changes, a simulated phone recording, names blacked out, subtitles, a logo, two and three copies mixed together, and an unmarked film as the control), and every trace named the right people and nobody else. The page says TESTED for each, and the line under the choice says what its tests showed. The figures are in the README, under Bench results.
- **Advanced offers two patterns, both tested.** It took any strength from 0.6 to 2.4 and any segment from 0.5 to 4 s, which nobody had tried. It now has **Pattern**: every 1 s (as before) or every 0.5 s, which puts twice as much of a copy's code in each minute and scored higher in every case that names someone, at each strength (a 20 s clip as Stronger: 9.5 against 7.0). Patterns of 2 s and 4 s, benched as Stronger, scored lower in every case that names someone (with 4 s a 20 s clip could not be named), so they are not offered. A job queued earlier with other numbers is still made as it was queued, and the page says what is known of it.
- **Also tested, 19 of 19 each:** Lighter at the lowest Quality with each encoder (x264 and NVIDIA NVENC with both patterns, Apple VideoToolbox with the 1 s pattern); Standard with NVENC at the lowest Quality and with VideoToolbox at the Quality a job starts with; Lighter and Standard with the largest name on the picture, a header and a footer (VideoToolbox and the largest name with the 1 s pattern). Not benched: a Quality above the one a job starts with; every combination of these. TESTED on the page stands for the strength and the pattern, and its tip says so.
- **A real phone recording was traced for the first time:** 35 seconds of a 2-minute scene, played on a screen and filmed with a phone, gave a match naming the job's one recipient. It is one recording of one short scene, with Standard; the bench's phone recording is still simulated, and the page and the answer card say which is which. A phone recording may still come back "mark not found".

**Show Evidence shows the mark and the code**
- **Reveal Hidden Mark shows the mark in both pictures.** Left, as before: what the suspect holds beyond the original, amplified 100 times. Right, new: the mark that was painted into the shown person's copy at that moment, made from the job's key. The pictures show what was compared; at any one moment other copies can carry the same mark, so the answer still rests on the statistics over the whole file.
- **The hidden code** opens with it: the bits that copy was given, the bits read from the suspect, and whether each is the same, step by step along the film (a step is the pattern's length: 1 s or 0.5 s). The line under it says how many agree, and how much of what was read fits the other copies (two people's codes share many bits). An exact copy shows the code it carries. Click a column to see that moment.
- **The PDF report** of a match has the mark painted into the named copy beside the one found, and the code given and read, when the person shown in Show Evidence is the one named. A caption no longer lands on the page after its picture.

**Several files at once**
- **Drop several videos on the Trace page**, or choose several in the browse window. They are traced one after another, and a list says of each file what was found and who it names. Click a file to see its own answer, evidence and PDF report, also while the others are still being traced. Trace searches for all of them again; Cancel stops, and the files not reached say Not traced.

## 0.12.2 (8 December 2026)

Two fixes from a first day of real use. Nothing changes how copies are made or traced.

- **Export PDF Report works from its button.** The button on the Trace page did nothing: it wrote no report and said nothing. (File > Export Trace Report did work.) It now writes the report, opens it, and says where it is.
- **At once is on the Mark page.** How many copies are made at the same time decides how long a job takes, and it was behind More settings. It is now a slider under Quality, in Save. More settings… moved into the Save section's header and holds the folder of the secret key and the encoder.

## 0.12.1 (7 December 2026)

A small fix to how a choice looks. Nothing changes how copies are made or traced.

- **The choice that is on is outlined whole.** In a row of choices (Show: All the time or Now and then; Hidden mark: Lighter, Standard or Stronger), the one that is on had no line on its left unless it was the first, so Standard, Stronger and Now and then looked cut open. Each is now outlined on every side, with one line between it and the choice beside it.

## 0.12.0 (7 December 2026)

SELAMARK updates itself. When a newer version is out, **Update Now** downloads it, checks that it is SELAMARK's own, closes, installs it and opens again. The app is also smaller, and a film shows its first frame sooner. Nothing changes how copies are made or traced: a copy made with the same key is the same file, byte for byte.

**Update Now**
- The sheet that offers a newer version has **Update Now**. It downloads the installer for your computer with a progress bar (**Stop** leaves nothing behind), then says it is ready; **Restart and Install** closes SELAMARK, installs the new version and opens it, and SELAMARK then says it is updated. On Windows the installer shows its progress; on a Mac the new app takes the old one's place in Applications. Your jobs, keys and settings stay as they are.
- Only an update signed with SELAMARK's release key is installed. Each release's list of files (`SHA256SUMS.txt`) is signed with a key that is never on GitHub, and SELAMARK carries its public half: it asks for the installer only once the signature holds, and keeps it only if it is the file the list gives. Anything else is deleted and nothing is installed. `SECURITY.md` has the key and says how to check a download by hand.
- Nothing is downloaded or installed while a render or a trace runs, or while another SELAMARK is open: the sheet says what to finish or close first.
- Where SELAMARK cannot update itself (a Mac copy opened from Downloads rather than Applications, a folder it cannot write to), the sheet says why and offers **Download**: it checks the release the same way and saves the installer in your Downloads folder, for you to install. **Release Page** opens the release's page on GitHub.
- A release that is not signed with the release key is named as not signed, without its notes, and SELAMARK offers neither its page nor its files. A download that fails the check is deleted, and SELAMARK says not to install that release by hand. A release's notes come after SELAMARK's own words, marked as from GitHub.
- An older SELAMARK opened while an update installs says so and closes, and one update installs at a time. Quitting during a download waits, with the window still drawn, until the download has stopped and its files are gone.
- If an update could not be put in place, the next start says so and why, and the old version is still there.
- Versions before 0.12.0 cannot update themselves: install 0.12.0 by hand once.

**Smaller and quicker**
- The installed Windows app is 49 MB smaller and its installer 16 MB smaller: files it never loaded are left out (OpenCV's own FFmpeg plugin, Pillow's AVIF and WebP codecs, Qt's TLS and network-information plugins and the OpenSSL copy they brought). The update check uses Python's own OpenSSL, which stays.
- A film is probed once when it opens, and every paused frame reuses that; the first frame shows about 26% sooner. A film changed on disk is probed again.

## 0.11.0 (7 December 2026)

The Mark page is laid out for someone opening SELAMARK for the first time: it reads in the order of work, everything on the right is in sight with nothing to scroll, and the hidden mark is a choice in plain words. Nothing changes how the hidden mark is made or read, and a job that changes none of the controls makes the same copies as before.

**The page reads in the order of work**
- **1 Film** and, under it, **2 Who gets a copy** are one column on the left; the preview has the whole height between; **3 Copy settings** is on the right; the bar at the bottom makes the copies. Names were typed under the preview and everything else about the job on the right.
- Names are typed in one place. The Name list above Header and Footer is gone: it looked like the place to type a name and only picked one. Click a name in the list to see that person's copy (a line over the list says so); the preview's title says whose copy it shows ("Copy for Name Two"), or that the name on the picture is a sample.
- A name typed and not yet added is added when Render or Add to Queue is pressed: the last name of a list was left out when Enter was not pressed after it. A name the list will not take holds the job and says why; Render Queue waits, and says so, for a name in the box that none of its jobs would take.
- The main button counts the copies: **Render 3 Copies** (it was "Render All"). Until a job is ready the bar says the one next thing to do and where: "Start here: open the film (1, top left)", then "Next: add who gets a copy (2, on the left)". Render and Add to Queue cannot be pressed until there is a film and someone to make a copy for (a name typed and not yet added counts), and the bin until a name is selected.
- What the page has to say about the job (what is missing, what was made, what went wrong) is across the whole width, just above the bar.
- The list of people shows each name and its status; pointing anywhere at a row gives its copy's file name, and a finished copy's picture sits beside the name.
- The header of **3 Copy settings** says that the settings are ready as they are: nothing there has to be filled in before the first copies are made.

**Everything on the right is in sight**
- With its three sections open the right panel needed 965 pixels of height where a 1440 by 900 window has 738. It now needs 624, and 723 with every row it can have, so nothing is scrolled.
- **Name on the picture** (it was "Visible watermark"): a switch in the section's header turns it on or off, and Save as Default and Reset are in the **⋯** menu beside it. Header and Footer say that they are the same on every copy. The exact position (X and Y) shows when **Exact position** is clicked, and **Hide exact position** puts it away; "On for" and "off for" are one line.
- **Save** (it was "Output"): the job's name, where the copies go, and the Quality. The Quality shows the name of its level; the encoder's number is in its tooltip. **More settings…** holds what a first job never needs to touch: the folder of the secret key, with its warning in full, the encoder, and how many copies are made at once. The line beside it says only what is not as it comes. What is wrong with a folder or a filter in there is said in there, beside the field.
- **Hidden mark** (it was "Forensic mark", closed until clicked) is open like the others.

**The hidden mark says what you are choosing**
- It was "Strength 1.2 grey levels", "Segment 1.0 s" and a filter typed by hand. It is now one choice of three, **Lighter**, **Standard** and **Stronger**, with a line under it saying what the choice does to the picture, and a **TESTED** or **NOT TESTED** mark beside it. Only Standard has been tested, and the page says so for the other two: a copy made with them that leaks may come back "mark not found". Nothing says or shows that a stronger mark survives more.
- **Advanced…** has the numbers behind the choice (strength, segment) and the Pre-filter, each with a line saying what it is. A number of one's own shows as none of the three, and what Advanced holds that is not as it comes is said beside the button.

**Also**
- The saved sizes of the page's panels start again once: the panels are not the ones the sizes were stored for.
- The first panel is called Film, and the messages that point at it say so: "Open the film first", "Add who gets a copy first".

## 0.10.0 (7 December 2026)

The Mark page is laid out again around what was hard to find or to read in 0.9.0, and a job can wait in a queue while you set up the next. Nothing changes how the hidden mark is made or read, and a job that changes none of the new controls makes the same copies as before.

**The Inspector runs the whole height of the window**
- It stopped where the recipients began and had to be scrolled. It is now a column of its own beside the viewer and the recipients, so on a window of ordinary height the output and the visible watermark are in sight together.

**The visible watermark's controls, the way an editing program has them**
- **Name** is the first of the card's lines, above Header and Footer: pick whose card the viewer shows there (it was "Card for" in the viewer's header). Before anyone is added it reads "Recipient Name (sample)" and says that each copy shows its own recipient's name in that line, so the name on the picture that nobody typed is explained where you look.
- **Position** is a small picture with nine spots to click, with the exact spot as X and Y beside it. A place that is none of the nine shows as a ring where it is. Dragging the name in the viewer still works.
- **Size**, **Opacity** and **Fade** are sliders with their number beside them: drag, or type.
- **Show** is two buttons, All the time and Now and then. A card that comes and goes is set as **On for** and **Off for** (it was "For" and "Every", so ten minutes on and a second off had to be written "600 s, every 601 s"). Times are written the way they are said: type `5`, `1:30` or `2 min`. A card can now stay on, or off, for up to an hour at a time (the most was ten minutes). The three time controls are shown only for a card that comes and goes.

**Quality in words, and "At once" for "Parallel"**
- **Quality** is a slider that is better to the right, with the name of its level (Master, High, Standard, Small, Smallest) and the encoder's own number beside it. A line under it says what to expect and, once a source is open, about how big one copy will be. High, at 17, is still what a new job starts with.
- **Parallel** is now **At once**: "8 copies", how many are made at the same time from one read of the source.
- Preferences > Output has the same two controls.

**The recipients' bar**
- Add, Paste List, Import File and Remove are buttons with their own pictures, in a bar of their own over the list, beside a wider box for typing a name. They were small grey words in the panel's header.
- Fixed: the **Import** button in that bar did nothing (File > Import Recipients worked). It asks for a file now.

**New: a queue**
- **Add to Queue** (beside Render All, or Ctrl+Shift+R) keeps the job set up on the page and leaves the page free for the next one: open another source, or change the job name and the recipients, and add that too.
- With jobs waiting, the main button is **Render Queue**: it makes them one after another, showing each on the page as it is made, the way a single render is shown. The bar says which job of how many.
- A job leaves the queue when its copies are made. One that fails stays in the queue and the rest are still made; the page says which, and why. **Cancel** stops the queue and keeps what is left of it.
- The **Queue** button at the right of the bar lists the jobs: put one back on the page to change it, take one out, or clear them all.
- The queue is kept when SELAMARK is closed and is there when it opens again.

**New: your own colours (Preferences > Appearance)**
- Choose a **main colour** for the panels and an **accent** for the main button, what is selected and progress: seven of each with one click, or a colour of your own, with a preview of what they make together. They take effect the next time SELAMARK opens.
- SELAMARK stays a dark app: a light main colour is darkened, and an accent too dark to read is lightened, so every text still reads at 4.5 to 1 (checked for every pair on offer and for the worst colours one could pick).

**For developers**
- New widgets in `selamark_app/widgets.py`: `SliderBox`, `QualityBox`, `Segmented`, `AnchorGrid`, `DurationBox`. `theme.palette(main, accent)` makes a palette; `theme.set_colours` puts it in use and is called before the pages are imported.
- The queue is `queue.json` in the app's data folder (`Store.queue`, `Store.save_queue`); like the job library it holds recipients' names.
- Panel sizes are stored under new names (`mark/top2`, `mark/split2`, `mark/main2`): sizes kept by 0.9.0 are for a different arrangement and are not used.

## 0.9.0 (6 December 2026)

The visible watermark gets its own controls, and the app says its name in capitals with its version. Nothing changes how the hidden mark is made or read.

**New: the visible watermark's look (Mark page, Inspector > Visible watermark)**
- **Position.** Put the name left, centre or right, at the top, the middle or the bottom; type how far across and down it sits; or drag the name in the viewer. "Also on the opposite side" keeps a second name mirrored across the picture, as every copy had until now.
- **Size**, from 50% to 200%: it scales the name, the header and the footer together.
- **Opacity**, from 10% to 100% (41% is what every copy had until now).
- **Show: all the time, or now and then.** A card that comes and goes shows for the seconds you choose at the start of every stretch you choose (5 s of every 30 s, say) and fades in and out over the time you set; 0 makes it cut. Play the viewer to see it come and go. The hidden mark is on every frame either way.
- **Save as Default** makes this card (its lines, look and timing) what new jobs start with; **Reset** brings back the look SELAMARK comes with. Preferences > Watermark says which default is saved.
- **The card can be seen before anyone is added:** with no recipients yet, the viewer shows it with a sample name.
- A job that touches none of these makes exactly the card 0.8.0 made (the same pixels, checked for 56 cards of four names at seven picture sizes).
- From the command line: `--card-position X Y`, `--card-one-side`, `--card-size`, `--card-opacity`, `--card-show SECONDS EVERY`, `--card-fade`.

**New: SELAMARK, in capitals, with its version**
- The window's title bar and the bottom-left corner say **SELAMARK 0.9.0**, so the version in use is always in sight.
- The name is in capitals wherever the app, the installer, the Start menu and the Mac's Applications folder show it. On a Mac the app is now `SELAMARK.app`: drag it onto Applications and let it replace the old one.
- Your settings, jobs and key files stay where they are: only the name shown changed.

**Not in this version, and why**
- A card that moves around, a diagonal or tiled card, and a card in colour are left out. The hidden mark is kept out from under the visible card, so a card that covers much of the picture would leave too little room for the mark that names a leaker.

**Fixes from a review of 0.8.0**

- **A trace says why a job could not be checked.** A job whose key file names a picture filter this ffmpeg lacks now names the filter; before, the answer was "Needs the original film" and asked you to relink it. A damaged key file is named as damaged, and a file ffmpeg cannot read to its end is named as that file. Relink Original is offered only when an original is what is missing.
- **The Trace bar turns green only when a person is named.** A finished search that names nobody stays plain.
- **Playback runs a Pre-filter where a render does** (before the crop of an odd-sized picture), so what plays is what a paused frame and the copies show.
- **The update check cannot be redirected to this computer.** A redirect from GitHub to a local address ends the check, like any other redirect off `api.github.com`.
- **The Windows installer installs for you only.** It no longer asks "for all users?". If you chose "all users" with 0.8.0, uninstall that copy first (Settings > Apps): the new installer will not replace it.

**For developers**
- The release workflow runs the engine tests, the slow ones too, on Windows and an Apple silicon Mac before a release is drafted.
- The self-test also checks that a changed setting is there after reopening, and that the app opens again cleanly after a quit in the middle of a render.
- `docs/APP-PLAN.md` lists every engine name the app may use, and a fast test holds the app to it. New named errors: `UnreadableVideo`, `DamagedKeyFile`.
- `tools/make_field_kit.py` draws a fresh secret key for each kit (it used a fixed test key).
- The bench's lower pass bar for three copies averaged is stated in the README.

## 0.8.0 (4 December 2026)

The first release for people outside the studio: installers built and checked by GitHub Actions, and updates from inside the app.

**New**
- **Updates.** Help > Check for Updates asks GitHub for the latest release and offers it when it is newer; selamark also checks by itself when it opens, at most once a day (Preferences > Updates turns this off). Get It opens the release's page on GitHub in your browser; selamark downloads nothing itself. Check the installer you download against the release's `SHA256SUMS.txt` (see `SECURITY.md`). Nothing is sent but the request for the latest release.
- **Faster traces of long files.** The hidden mark of a long file is read on several processes at once: a whole 87-minute 2K feature, re-encoded, was traced to the right person in 9 minutes instead of 45 (Apple silicon Mac).
- **Two jobs of one film** share the work of lining a file up with the film, so a trace that reads both is quicker.
- **After a hard stop** (Cancel at the very end, or the engine crashing), the Mark page says which copies and key file are on disk instead of "No copies were kept".
- **On a drive without hard links** (FAT, exFAT, some network shares), a finished copy or key file takes its name in one step that never replaces a file, so a stop leaves only files that carry the render's own id, which are cleaned up, or finished ones. Where a drive cannot do even that, an empty file a stop may leave is named and left alone: selamark removes only files it can prove are its own.
- **About** shows the version, written in one place in the source.
- **macOS 15 Sequoia or later** on a Mac: the app now asks for the version its bundled OpenCV library is built for (it said macOS 13 before).
- **The ffmpeg inside is built from source for selamark:** FFmpeg 9.1 with x264 and dav1d on both systems (with NVENC on Windows and VideoToolbox on macOS), and the libraries of every filter the earlier builds had that a Pre-filter can name: zimg (zscale), FreeType, FriBidi, HarfBuzz, Fontconfig and libass (drawtext, subtitles, ass), Little CMS, vid.stab and libvmaf. All from exactly pinned sources. Each release carries the source of every library compiled into it and its build script, and each release run builds both programs again from those files alone, with no network, and checks they are the ones shipped (`THIRD-PARTY-NOTICES.md`).
- **A Pre-filter is checked when you type it:** a filter the bundled ffmpeg does not have is named under the field and the render does not start, instead of every copy failing. A trace whose key file names such a filter says which one.
- **NVIDIA NVENC needs driver 610.0 or later** (FFmpeg 9.1's NVENC interface); when it stops, the message says so.

**For developers**
- Tools to trace files from the command line (`tools/trace_files.py`), make and trace a field-test kit (`tools/make_field_kit.py`, `tools/field_test_trace.py`), and measure chance line-ups (`tools/chance_lineups.py`).
- `tools/check_public.py` checks that nothing private is committed; CI runs it with the fast tests on Windows and Apple silicon. `release.yml` builds and self-tests the installers and drafts a release from a tag.

**Measured on a real 87-minute 2K feature** (Apple silicon Mac): an issued copy, unchanged, was named exactly in under a second; the whole film re-encoded named the right person (9 minutes); 3-minute clips re-encoded the way WhatsApp sends video (848 and 640 pixels wide; simulated, not sent through WhatsApp) named the right person in 1.5 to 3.5 minutes; re-encodes of the unmarked film named nobody ("no mark found"). Simulated phone recordings of 1 and 3 minutes of the 87-minute feature gave "no mark found", nobody named: an honest answer, but the leak was not traced. (A simulated phone recording of the short 3:44 bench excerpt was named earlier: a match.)

## 0.7.0 (4 December 2026)

- **Trace needs only the file.** Drop a leaked file and selamark searches every job on the computer: an exact copy by its fingerprint (SHA-256), then the same film by motion and picture, then the hidden mark, job by job, until one names someone.
- Every answer is true for exactly the jobs it checked: a "nobody" answer never clears a job that was not checked; a job that cannot be checked (a key file on an unplugged drive, a moved original) is listed, with Relink Original where the original is the gap.
- A stretch of your film inside a file of something else is found from about 6 seconds.
- Show Evidence: the suspect and the original side by side at the same moment, Reveal Hidden Mark, the evidence along the film and every recipient against the bar for naming; Export PDF Report keeps the same pictures.
- Packaged for Windows (Setup.exe, per user, no administrator needed) and Apple silicon Macs (dmg, ad-hoc signed), each with its own ffmpeg.
