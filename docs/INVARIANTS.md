# What SELAMARK promises, and how each promise is checked

Each promise below is a rule the code keeps whatever the input. Its status says how it is held:

- **Proved:** a written argument, and a test that checks it numerically.
- **Tested:** a property test (Hypothesis) that tries many generated cases, and a mutant: the same
  code with the rule broken on purpose, which the test must catch. `uv run python tools/mutants.py`
  runs every mutant (listed in `tools/mutants/`); a mutant the tests let through fails the run.
- **Counterexample:** a case that breaks the rule, written as a failing test, then fixed.
- **Stated:** what holds only under an assumption, or what is not promised, said plainly.

## 1. Naming someone

### 1.1 Someone who never had the copy is named with chance at most ε (Proved)

**The rule.** For one search, the chance that SELAMARK names anyone whose copy was not used to make
the file is at most ε (`epsilon`, 1 in a million unless changed in Advanced).

**The argument.** A job's code has n bits. Bit i of recipient r's codeword is X_i = 1 with
probability p_i, drawn from the job's key with HMAC-SHA256 (`keys.codeword`), the biases p_i on an
arcsine law within [c, 1 − c] for the job's cutoff c (`keys.biases`; c is 0.05 unless the key file
says otherwise). A trace reads, for each bit, a soft value y_i in [-1, 1] (`detect.detect`:
y = tanh(z / κ)). Recipient r's score is

    S_r = Σ_i y_i · w_i(X_i),   w_i(1) = √((1 − p_i)/p_i),   w_i(0) = −√(p_i/(1 − p_i))   (keys.score)

1. *The evidence is fixed before any codeword is looked at.* y comes from the suspect, the original
   and the job's patterns (`pattern.segment_pattern`), none of which uses a codeword. Everything that
   chooses what is read is codeword-free too: the time line-up (`align`, `picture_fit`, which uses no
   key; `still_offset`, which uses the job's segment patterns and decoys, no codeword), which frames
   and how many are read, κ (the median |z| of the bits read), whether the sound's bits are added (its
   presence test compares the real carrier with decoys), and which jobs are read and in what order
   (`search.search`: the file's hash, the film's motion and pictures, and the file's name).
2. *An innocent's codeword is independent of the evidence.* Recipient r's copy was not used, so the
   file holds nothing of r's codeword; given the biases, X^(r) is independent of y. (This rests on
   HMAC-SHA256 behaving as a random function of the label, and on the PCG64 stream it seeds
   (`keys._words`) giving bits as good as independent: assumptions about the hash and the generator,
   not a test.)
3. *Chernoff.* For any λ ≥ 0, P(S_r ≥ s | y, p) ≤ e^(−λs) · Π_i E[e^(λ y_i w_i(X_i))]
   = e^(−λs) · Π_i (p_i e^(λ y_i √((1−p_i)/p_i)) + (1 − p_i) e^(−λ y_i √(p_i/(1−p_i)))).
   `keys.log10_false_alarm_bound` computes the logarithm of this right-hand side with `logaddexp` (no
   underflow) and minimises it over λ in [0, 50]. Every λ gives a valid bound, so a minimiser that
   stops short only makes the bound weaker, never wrong; the result, a log10, is capped at 0 (a
   chance of 1).
4. *From a bound at one score to a naming rule.* Write B(s) for the bound on the chance, a number in
   (0, 1], whose log10 the code returns (B(s) = 10^`log10_false_alarm_bound`), and B*(s) for the
   infimum over λ. B(s) ≥ B*(s) for every s, and B* falls as s rises. So
   {B(S) ≤ α} ⊆ {B*(S) ≤ α} = {S ≥ s*} for the smallest s* with B*(s*) ≤ α, and
   P(B(S) ≤ α) ≤ P(S ≥ s*) ≤ B*(s*) ≤ α.
5. *Every recipient, every job.* A job with N recipients names r when B(S_r) ≤ ε / (N · k), where k
   is the number of jobs the search planned to read. The code compares the logs: r is named when
   `log10_false_alarm_bound` ≤ `bar` = log10 ε − log10 N − log10 k (`detect`).
   k is fixed before the first job is read (`search._search`: `k = len(plan)`). By the union bound over
   the at most N innocents of each of the k jobs, P(anyone innocent named) ≤ Σ_jobs N · ε/(N·k) = ε.
   A file found to be an issued copy byte for byte is named by its SHA-256 instead, with no chance
   involved, unless two people were issued the same bytes: then nobody is named.

**Checked by** `tests/test_bound.py`:
- for codes of up to 8 bits, any evidence and biases Hypothesis draws, the exact chance of every score
  an innocent can reach, summed over all 2^n codewords, is within the bound, and the naming rule names
  an innocent at most as often as its bar says (no sampling error);
- on a 2,000-bit code with trace-like evidence, 200,000 innocent codewords reach bars of 1 in 100 and
  1 in 1,000 no more often than that;
- the bound falls as the score rises and never exceeds 1; a codeword's bits follow their biases, and
  longer draws begin with the shorter ones.

Mutants I01 to I04 (a bound 30 % too strong, a bit's weights swapped, codeword bits drawn wrong, the
score counted twice) are each caught.

**Stated, not promised:**
- The promise is per search. Tracing the same file again (other settings, another day) is another
  search with its own ε; every read is written in the job's checks log, and the card and the report
  name the earlier checks of the same file, so a reader can see how many were made.
- Several files traced at once are several searches, each with its own ε.
- A guilty person's codeword is of course not independent of the file; the promise is about the
  innocent only. Several people mixing their copies is covered by the same argument: each innocent's
  codeword is still independent of the mix.

### 1.2 "Mark not found" never clears anyone (Tested by examples)

**The rule.** No answer says a person did not leak. A trace that names nobody says why (no mark of
ours found, too damaged, a mark that fits no single copy, not our film, could not check), and each of
these says "nobody named" and, where the mark could be there, "nobody cleared".

**Checked by** the examples of `tests/app/test_decide.py`: every kind of finding, alone and in pairs
both ways round, with the words each answer gives. No property test or mutant here yet; one that
checks no job left unread or unchecked lets the answer clear anyone is added with the search's
properties.

### 1.3 Only a match stops the search (Tested)

**The rule.** Jobs are read one after another until a job's mark names someone. A mark that names
nobody, too little to read, and a failed read all go on to the next job.

**Checked by** `tests/app/test_search_properties.py::test_the_budget_is_fixed_first_and_only_a_match_stops_the_search`
over any number of jobs (1 to 5), any verdict each gives, any order and any file name. Mutants I30
(a mark that names nobody ends the search, the bug fixed in 0.13) and I31 (each read told only the
jobs read so far) are caught.

### 1.4 The job order and the file name are never evidence (Tested)

**The rule.** The file's name only chooses which job is read first; the order the jobs are listed in
chooses nothing. Neither changes the answer.

**Checked by** the same test (each case run with the jobs in two orders and under a name that names
no job) and `test_the_answer_never_depends_on_the_order_of_what_was_found` (decide() over any findings
in any order). Mutants I32 (a job the file name names is the only one read) and I33 (the answer looks
at the first job's finding only) are caught.

**Stated:** when two jobs' marks would each name someone (a file mixed from copies of two jobs of the
same film), the search stops at the first, so the person named can depend on which job is read first.
Both would be named within the same bound.

## 2. Making copies

### 2.1 A copy is fixed by the film, the key, the settings and the person (Tested, slow)

**The rule.** The frames sent to a copy's encoder are the same bit for bit on every run and however
many copies one decode feeds at once. Changes that make renders faster are held to this.

**Checked by** `tests/test_copy_determinism.py` (the encoders replaced by sinks that keep the SHA-256
of every byte; 5 people at once, in batches of 1, 2 and 8, with the classic and the fine pattern).
Mutants I40 (the copies of one batch all given the first one's signs) and I41 (the fade at a segment's
edge made to depend on the batch) are caught.

**Stated:** the encoded file is the encoder's: x264 gives the same bytes for the same frames and
settings; NVENC and VideoToolbox are not promised to.

### 2.2 Progress never goes back (Tested)

**Checked by** `tests/test_progress_properties.py`: `progress.Meter` driven by any sequence of stage
reports, counters (any totals, ticks past their total or negative), notes and a finish. Mutant I20
(a report replaces the progress instead of raising it) is caught.

### 2.3 An engine run ends once, and Cancel always ends it in time (Tested)

**The rule.** Every render, trace and Make Reference runs in an engine process. Whatever that process
does, the window gets exactly one last word from the run (finished, failed or cancelled), as its last
event, and nothing after it. When the engine says its own last word, that word is the one given. After
Cancel the engine has 10 seconds to stop on its own (`runner.GRACE_S`); it is killed only then, never
before, and the run has ended by the grace plus the clean-up time (`CLEANUP_S`). A run that ends
without the engine's own word has tried to remove every file it can prove its own, and names those it
could not remove.

**Checked by** `tests/app/test_engine_run_properties.py`: a stateful test of the real
`runner.EngineProcess` over any order of what its engine does (reports, says its last word, dies with
or without one, hears Cancel or not), files that are slow to remove, the window's polls, Cancel, and
clock steps (the process, its queue and the clock stood in for). Mutants I50 to I54 (Cancel kills at
once; an ended engine taken for crashed before its word is read; leftovers not removed; a run that
keeps reporting after its last word; an engine that ignores Cancel never killed) are each caught.

### 2.4 The render queue never makes a job twice (Tested)

**The rule.** Render Queue starts the queued jobs in order, each at most once, and none after one
that was cancelled. A job leaves the queue only when its copies are made: it finished, or it was
stopped hard with every copy and its key in place. A job that failed, was cancelled, lost its source
or left only some of its copies stays, and the queue on disk is always the queue the page shows. A job
whose copies were made is never started again.

**Checked by** `tests/app/test_queue_properties.py`: any queue of up to four jobs, each of which
renders, fails, has lost its source, is stopped hard after publishing every copy or only one, or is
cancelled, rendered and then rendered again (the engine and the sources stood in for). Mutants I60 (a
job that failed leaves the queue), I61 (a job stopped hard with all its copies made stays and is tried
again, the bug fixed in 0.10) and I62 (the run takes each job out of the queue as it starts it) are
caught.

### 2.5 The saved reference's plain copy never outlives what it was opened for (Tested)

**The rule.** A job's saved reference is kept encrypted. A trace, or Show Evidence, opens a plain copy
in a private temporary folder of its own (`reference.opened`) and removes it when it ends: well, with
an error or with a cancel. A reference that does not open (damaged, another job's) leaves nothing. A
run that was killed leaves its folder; the app sweeps it when it next starts (`reference.sweep`),
and a sweep never removes a folder a live run holds, one being opened this moment, or one of its own
process.

**Checked by** `tests/test_reference_properties.py`: a stateful test of the real `opened` and `sweep`
over any interleaving of references opened (several at once, as a search over several jobs holds
them) and ended each way, references that do not open, folders other runs left (live, killed, being
opened, left long ago), a reader that holds its file a while, and sweeps. Mutants I70 to I73 (the plain
copy left after the trace; a live run's folder swept; one being opened swept; a folder with no owner
kept forever) are caught. In the app, each way the pictures stop showing it removes it at once:
`tests/app/test_reference_app.py` (hiding the evidence, leaving the page, a report written with the
evidence hidden, leaving the page or closing the app while it opens, a killed run's folder removed at
start).

**Stated:** on Windows a reader that has just been stopped may hold the file for a moment; the folder
is tried for two seconds, and if it is still held it stays until the app next starts and sweeps it.

## 3. The watched folder

### 3.1 One version of a file is traced once (Tested)

**The rule.** A version of a file (its path, size and modified time) is handed to the Trace page at
most once by a scan in one run of the app; once its trace has ended it is never handed over again, in
this run or after a restart; Trace What's There never hands over a version whose trace is under way or
ended; and a version that has been still for the settle time, not dealt with in this run and not there
before watching began, is handed over by the next scan.

**Checked by** `tests/app/test_watch_properties.py`: a stateful test of the real `FolderWatch` over
any sequence of files landing, changing and going, scans, time passing, traces ending or cancelled,
Trace What's There, and the app closing and opening again (the folder's listing and the clock stood
in for; the store on disk). Mutants I10 to I13 are caught.

## 4. Key files

### 4.1 A key file of every release reads as that release read it (Tested)

**The rule.** A job's key file, written by any release since 0.8, loads with today's code, and what a
trace takes from it (the biases, each person's codeword, the patterns and decoys, the tiles, the area
left out under the card, and the sound's biases, codewords and carrier) is what that release's own code
took from it: bit for bit for the codewords, within 1e-5 for everything computed in floating point
(the last bits of sin, exp, a blur and an FFT differ between machines, by up to 7e-7 measured).

**Checked by** `tests/test_old_key_files.py`, over the key files in `tests/data/old_key_files/`: one per
release from 0.8.0 to 0.14.1 and per pattern it offered (classic 2 x 2 from the first, 0.13's 2 x 2
every half second, the fine 8 x 8 from 0.14), each made and read by that release's own code with
`tools/old_key_files.py`, which is run again for each new release. Mutants I80 (a tile's soft edge one
width for every layout again), I81 (a codeword drawn under another label) and I82 (the area under the
card edged differently) are caught.

**Stated:** 0.14 made a tile's soft edge narrower for layouts of more than 2 x 2 tiles. No earlier
release made such a layout (its app and command line made 2 x 2 only), and for 2 x 2 the width is
unchanged, so no key file a release wrote reads differently.

## 5. Updates

### 5.1 An update installs only what the release key signed (Tested)

**The rule.** The release key signs a release only when everything in it is what GitHub's own runners
built from the tag's own commit (all 40 hex digits), in the newest successful release run of that tag,
with exactly the listed files. The app installs an update only from bytes whose SHA-256 the signed list
names: any byte changed, inserted or deleted in the installer, the list or the signature is refused,
nothing is kept, and the installer is never fetched before the list is checked. A download writes only
a new file, never over one already there, and Setup starts only from the bytes that were checked.

**Checked by** `tests/test_sign_properties.py` (signing, against generated GitHub API answers) and
`tests/app/test_upddl_properties.py` (the download). Mutants U20 to U33 in `tools/mutants/update.toml`
are caught, among them the bugs fixed before: a commit named by a prefix (U20), a self-hosted runner's
build (U25), the artifact not checked (U27), a download written over a file already there (U29).

### 5.2 No update or link reaches this computer or the local network (Tested)

**The rule.** The update check stays on GitHub's API, a download on GitHub's file hosts, and a link the
Trace page fetches is followed only out on the internet, also when an IPv4 address hides inside an IPv6
one (mapped, compatible, 6to4, NAT64). Get It opens only a release's page.

**Checked by** `tests/app/test_localurl_properties.py` against a model of the address layouts. Mutants
U13 to U19 are caught.

### 5.3 What the app reads back after an update, or from its queue file, never stops it (Tested)

**The rule.** The note an update leaves for the next start, and the queue file, are read from any bytes
without raising; only checked fields are taken, a note larger than it can be is never trusted, and a
queue file changed by hand gives only jobs the Mark page could have queued. An installer still at work
is left alone; one that has ended is not waited for.

**Checked by** `tests/app/test_updnote_properties.py` and `tests/app/test_queuefile_properties.py`.
Mutants U01 to U12 are caught.
