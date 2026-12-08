# Audio mark bench

Run of `bench/audio_bench.py run` on 8 Dec 2026, on a Windows x64 PC shared with other jobs (times are under that load), engine at commit ba3375c. The room chain is simulated: a measured classroom response, then software stand-ins for a phone. Media and results.json stay in `work/audio-bench/`.

60 s of real sound per kind, 48 kHz stereo; marked for r001..r004 (fixed key); r002's copy traced; engine's Tardos score and bound, epsilon 1e-6 over 4 recipients (named when log10 bound <= -6.60). Each cell: who is named / bit errors against r002's codeword, of the bits read / presence t. A bit is read when the suspect covers it and the reader expects it to carry signal. ffmpeg: ffmpeg version 9.1; opus: ffmpeg version 8.1.2-full_build-www.gyan.dev.

## Sources

- music: [File:Brahms - Symphony No. 3 in F major, Op. 90 - III. Poco allegretto (Musopen Symphony).flac](https://commons.wikimedia.org/wiki/File:Brahms_-_Symphony_No._3_in_F_major,_Op._90_-_III._Poco_allegretto_(Musopen_Symphony).flac), Public domain, 90 s to 150 s
- speech: [File:LibriVox - Winnie-the-Pooh (1926) 01.mp3](https://commons.wikimedia.org/wiki/File:LibriVox_-_Winnie-the-Pooh_(1926)_01.mp3), Public domain, 60 s to 120 s
- effects: [File:Summer thunderstorm in the woods.ogg](https://commons.wikimedia.org/wiki/File:Summer_thunderstorm_in_the_woods.ogg), CC BY-SA 4.0, 200 s to 260 s
- quiet: [File:Gymnopedie No. 1..ogg](https://commons.wikimedia.org/wiki/File:Gymnopedie_No._1..ogg), CC0, 0 s to 60 s, -20 dB
- room: [A High-Resolution Spatial Room Impulse Response Database (Zenodo 5031335): classroom, omni microphone, loudspeaker C, position 1](https://zenodo.org/records/5031335), CC BY 4.0

## Pass conditions

| Condition | Result | Number |
|---|---|---|
| 20 s of every digital chain names r002 alone (music) | PASS | 10 of 10 |
| 20 s of every digital chain names r002 alone (speech) | PASS | 10 of 10 |
| 20 s of every digital chain names r002 alone (effects) | PASS | 10 of 10 |
| 20 s of every digital chain names r002 alone (quiet, reported separately) | PASS | 10 of 10 |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, with the picture's offset (music) | PASS | bit errors 15.7 % of 217 bits read, named ['r002'] |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, sound alone (music) | PASS | bit errors 15.7 % of 217 bits read, named ['r002'] |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, with the picture's offset (speech) | PASS | bit errors 18.8 % of 112 bits read, named ['r002'] |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, sound alone (speech) | PASS | bit errors 18.8 % of 112 bits read, named ['r002'] |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, with the picture's offset (effects) | FAIL | bit errors - % of 0 bits read, named nobody |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, sound alone (effects) | FAIL | bit errors - % of 0 bits read, named nobody |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, with the picture's offset (quiet) | FAIL | bit errors 24.6 % of 114 bits read, named nobody |
| room, 10 dB noise: under 20 % bit errors and r002 named from 30 s, sound alone (quiet) | FAIL | bit errors 24.6 % of 114 bits read, named nobody |
| control_unmarked_aac128 names nobody, presence under 5 (music) | PASS | named nobody, highest presence -1.11 |
| control_other_key_aac128 names nobody, presence under 5 (music) | PASS | named nobody, highest presence 0.4 |
| two copies averaged: r002 and/or r003 named, nobody else (music) | PASS | named ['r002', 'r003'] |
| mark at least 24 dB under the programme in every 1 s window (music) | PASS | worst window -31.31 dB |
| true peak not raised above max(-1 dBTP, original) (music) | PASS | original -7.6 dBTP, marked up to -7.5 dBTP |
| integrated loudness changes by under 0.1 LU (music) | PASS | largest change 0.0 LU |
| control_unmarked_aac128 names nobody, presence under 5 (speech) | PASS | named nobody, highest presence 0.44 |
| control_other_key_aac128 names nobody, presence under 5 (speech) | PASS | named nobody, highest presence -0.2 |
| two copies averaged: r002 and/or r003 named, nobody else (speech) | PASS | named ['r002', 'r003'] |
| mark at least 24 dB under the programme in every 1 s window (speech) | PASS | worst window -32.68 dB |
| true peak not raised above max(-1 dBTP, original) (speech) | PASS | original -11.2 dBTP, marked up to -11.1 dBTP |
| integrated loudness changes by under 0.1 LU (speech) | PASS | largest change 0.0 LU |
| control_unmarked_aac128 names nobody, presence under 5 (effects) | PASS | named nobody, highest presence 1.98 |
| control_other_key_aac128 names nobody, presence under 5 (effects) | PASS | named nobody, highest presence 0.57 |
| two copies averaged: r002 and/or r003 named, nobody else (effects) | PASS | named ['r002', 'r003'] |
| mark at least 24 dB under the programme in every 1 s window (effects) | PASS | worst window -42.33 dB |
| true peak not raised above max(-1 dBTP, original) (effects) | PASS | original -13.0 dBTP, marked up to -13.0 dBTP |
| integrated loudness changes by under 0.1 LU (effects) | PASS | largest change 0.0 LU |
| control_unmarked_aac128 names nobody, presence under 5 (quiet) | PASS | named nobody, highest presence 0.59 |
| control_other_key_aac128 names nobody, presence under 5 (quiet) | PASS | named nobody, highest presence 1.47 |
| two copies averaged: r002 and/or r003 named, nobody else (quiet) | PASS | named ['r002', 'r003'] |
| mark at least 24 dB under the programme in every 1 s window (quiet) | PASS | worst window -31.41 dB |
| true peak not raised above max(-1 dBTP, original) (quiet) | PASS | original -22.8 dBTP, marked up to -22.9 dBTP |
| integrated loudness changes by under 0.1 LU (quiet) | PASS | largest change 0.0 LU |

## Chains

| Chain | read | music | speech | effects | quiet |
|---|---|---|---|---|---|
| aac128 | whole | r002 / 0% of 480 / 117.1 | r002 / 1% of 480 / 32.4 | r002 / 0% of 479 / 54.7 | r002 / 0% of 479 / 102.2 |
| aac128 | 20s | r002 / 0% of 160 / 51.6 | r002 / 1% of 159 / 20.6 | r002 / 0% of 160 / 29.1 | r002 / 0% of 160 / 63.7 |
| aac128 | 10s | r002 / 0% of 80 / 42.1 | r002 / 1% of 80 / 17.5 | r002 / 0% of 80 / 22.9 | r002 / 0% of 80 / 49.5 |
| aac64 | whole | r002 / 0% of 480 / 42.5 | r002 / 3% of 466 / 22.8 | r002 / 1% of 479 / 24.2 | r002 / 0% of 479 / 56.7 |
| aac64 | 20s | r002 / 1% of 160 / 24.2 | r002 / 3% of 153 / 14.6 | r002 / 0% of 160 / 14.7 | r002 / 0% of 160 / 32.0 |
| aac64 | 10s | r002 / 0% of 80 / 19.1 | r002 / 3% of 79 / 11.2 | r002 / 0% of 80 / 11.9 | r002 / 0% of 80 / 21.2 |
| opus32 | whole | r002 / 0% of 480 / 32.2 | r002 / 6% of 371 / 14.7 | r002 / 7% of 479 / 16.2 | r002 / 0% of 478 / 25.7 |
| opus32 | 20s | r002 / 1% of 160 / 17.1 | r002 / 7% of 138 / 8.5 | r002 / 6% of 160 / 9.2 | r002 / 1% of 160 / 15.6 |
| opus32 | 10s | r002 / 0% of 80 / 13.2 | r002 / 12% of 64 / 5.1 | r002 / 4% of 80 / 7.3 | r002 / 1% of 80 / 11.5 |
| resample44k_aac128 | whole | r002 / 0% of 480 / 119.8 | r002 / 1% of 480 / 32.0 | r002 / 0% of 479 / 34.3 | r002 / 0% of 479 / 101.6 |
| resample44k_aac128 | 20s | r002 / 0% of 160 / 51.4 | r002 / 1% of 159 / 20.6 | r002 / 0% of 160 / 22.5 | r002 / 0% of 160 / 62.2 |
| resample44k_aac128 | 10s | r002 / 0% of 80 / 44.6 | r002 / 0% of 80 / 16.7 | r002 / 0% of 80 / 15.4 | r002 / 0% of 80 / 46.7 |
| mono16k_aac32 | whole | r002 / 0% of 480 / 64.2 | r002 / 4% of 443 / 18.9 | r002 / 0% of 479 / 42.1 | r002 / 0% of 479 / 44.3 |
| mono16k_aac32 | 20s | r002 / 0% of 160 / 38.1 | r002 / 3% of 150 / 11.4 | r002 / 0% of 160 / 24.4 | r002 / 0% of 160 / 25.6 |
| mono16k_aac32 | 10s | r002 / 0% of 80 / 29.7 | r002 / 5% of 79 / 8.8 | r002 / 0% of 80 / 19.4 | r002 / 0% of 80 / 19.5 |
| speed+4%_aac128 | whole | r002 / 0% of 480 / 114.2 | r002 / 1% of 480 / 31.9 | r002 / 0% of 479 / 54.4 | r002 / 0% of 479 / 80.8 |
| speed+4%_aac128 | 20s | r002 / 0% of 167 / 50.4 | r002 / 2% of 164 / 19.2 | r002 / 0% of 167 / 31.1 | r002 / 0% of 167 / 50.1 |
| speed+4%_aac128 | 10s | r002 / 0% of 83 / 41.8 | r002 / 2% of 83 / 15.9 | r002 / 0% of 83 / 24.7 | r002 / 0% of 83 / 36.3 |
| speed-4%_aac128 | whole | r002 / 0% of 480 / 120.8 | r002 / 1% of 480 / 33.1 | r002 / 0% of 479 / 54.9 | r002 / 0% of 479 / 102.5 |
| speed-4%_aac128 | 20s | r002 / 0% of 154 / 53.6 | r002 / 0% of 154 / 21.5 | r002 / 0% of 154 / 30.2 | r002 / 0% of 154 / 64.1 |
| speed-4%_aac128 | 10s | r002 / 0% of 77 / 45.3 | r002 / 0% of 77 / 17.6 | r002 / 0% of 77 / 22.8 | r002 / 0% of 77 / 50.7 |
| tempo+4%_pitch_kept_aac128 | whole | r002 / 5% of 480 / 17.3 | r002 / 14% of 436 / 11.2 | r002 / 3% of 478 / 20.0 | r002 / 25% of 435 / 9.0 |
| tempo+4%_pitch_kept_aac128 | 20s | r002 / 6% of 165 / 9.4 | r002 / 17% of 151 / 6.4 | r002 / 3% of 165 / 11.7 | r002 / 22% of 155 / 6.0 |
| tempo+4%_pitch_kept_aac128 | 10s | r002 / 6% of 83 / 6.7 | r002 / 15% of 72 / 4.5 | r002 / 2% of 83 / 8.5 | nobody / 25% of 76 / 3.5 |
| tempo-4%_pitch_kept_aac128 | whole | r002 / 8% of 479 / 20.8 | r002 / 13% of 439 / 12.5 | r002 / 2% of 479 / 22.7 | r002 / 24% of 454 / 9.8 |
| tempo-4%_pitch_kept_aac128 | 20s | r002 / 5% of 154 / 11.7 | r002 / 10% of 140 / 6.5 | r002 / 2% of 154 / 13.3 | r002 / 20% of 148 / 6.5 |
| tempo-4%_pitch_kept_aac128 | 10s | r002 / 3% of 76 / 9.3 | r002 / 11% of 71 / 4.7 | r002 / 1% of 76 / 8.6 | r002 / 16% of 74 / 4.2 |
| excerpt20s_aac128 | whole | r002 / 0% of 160 / 53.5 | r002 / 1% of 159 / 18.2 | r002 / 0% of 160 / 31.8 | r002 / 0% of 160 / 54.2 |
| excerpt10s_aac128 | whole | r002 / 0% of 80 / 44.9 | r002 / 0% of 80 / 15.6 | r002 / 0% of 80 / 24.0 | r002 / 0% of 80 / 47.4 |
| room_noise30dB_aac64 | whole | r002 / 2% of 477 / 25.1 | r002 / 18% of 383 / 12.4 | nobody / - of 0 / 1.2 | r002 / 10% of 420 / 12.1 |
| room_noise30dB_aac64 | whole, offset from picture | r002 / 2% of 477 / 25.1 | r002 / 18% of 383 / 12.4 | r002 / 13% of 476 / 12.0 | r002 / 10% of 420 / 12.1 |
| room_noise30dB_aac64 | 30s | r002 / 5% of 240 / 15.6 | r002 / 13% of 201 / 9.6 | r002 / 10% of 240 / 9.2 | r002 / 24% of 159 / 3.9 |
| room_noise30dB_aac64 | 30s, offset from picture | r002 / 5% of 240 / 15.6 | r002 / 13% of 201 / 9.6 | r002 / 10% of 240 / 9.2 | r002 / 24% of 159 / 3.9 |
| room_noise20dB_aac64 | whole | r002 / 5% of 474 / 20.9 | r002 / 18% of 354 / 10.7 | nobody / - of 0 / -0.5 | r002 / 14% of 287 / 7.6 |
| room_noise20dB_aac64 | whole, offset from picture | r002 / 5% of 474 / 20.9 | r002 / 18% of 354 / 10.7 | nobody / 29% of 55 / 1.9 | r002 / 14% of 287 / 7.6 |
| room_noise20dB_aac64 | 30s | r002 / 6% of 237 / 12.8 | r002 / 18% of 188 / 8.6 | nobody / 35% of 105 / 2.6 | r002 / 12% of 186 / 7.5 |
| room_noise20dB_aac64 | 30s, offset from picture | r002 / 6% of 237 / 12.8 | r002 / 18% of 188 / 8.6 | nobody / 35% of 105 / 2.6 | r002 / 12% of 186 / 7.5 |
| room_noise10dB_aac64 | whole | r002 / 9% of 429 / 13.3 | r002 / 22% of 219 / 4.7 | nobody / - of 0 / -0.3 | r002 / 22% of 152 / 4.2 |
| room_noise10dB_aac64 | whole, offset from picture | r002 / 9% of 429 / 13.3 | r002 / 22% of 219 / 4.7 | nobody / - of 0 / -0.5 | r002 / 22% of 152 / 4.2 |
| room_noise10dB_aac64 | 30s | r002 / 16% of 217 / 7.6 | r002 / 19% of 112 / 3.7 | nobody / - of 0 / -0.1 | nobody / 25% of 114 / 4.0 |
| room_noise10dB_aac64 | 30s, offset from picture | r002 / 16% of 217 / 7.6 | r002 / 19% of 112 / 3.7 | nobody / - of 0 / -0.3 | nobody / 25% of 114 / 4.0 |
| control_unmarked_aac128 | whole | nobody / - of 0 / -1.1 | nobody / - of 0 / 0.2 | nobody / - of 0 / -0.2 | nobody / 0% of 1 / 0.6 |
| control_unmarked_aac128 | 20s | nobody / - of 0 / -1.2 | nobody / 100% of 2 / 0.4 | nobody / 44% of 25 / 1.3 | nobody / - of 0 / -0.4 |
| control_unmarked_aac128 | 10s | nobody / - of 0 / -1.6 | nobody / - of 0 / 0.0 | nobody / 47% of 36 / 2.0 | nobody / - of 0 / 0.1 |
| control_other_key_aac128 | whole | nobody / - of 0 / 0.1 | nobody / - of 0 / -0.2 | nobody / - of 0 / 0.1 | nobody / - of 0 / 0.3 |
| control_other_key_aac128 | 20s | nobody / - of 0 / 0.4 | nobody / - of 0 / -1.1 | nobody / - of 0 / 0.6 | nobody / 54% of 28 / 1.5 |
| control_other_key_aac128 | 10s | nobody / - of 0 / -1.7 | nobody / - of 0 / -1.0 | nobody / - of 0 / 0.1 | nobody / 33% of 9 / 0.9 |
| mix_r002_r003_aac128 | whole | r002,r003 / 19% of 480 / 28.2 | r002,r003 / 17% of 478 / 20.1 | r002,r003 / 18% of 479 / 24.2 | r002,r003 / 18% of 479 / 27.8 |
| mix_r002_r003_aac128 | 20s | r002,r003 / 17% of 160 / 16.5 | r002,r003 / 15% of 157 / 12.2 | r002,r003 / 16% of 160 / 14.0 | r002,r003 / 19% of 160 / 16.8 |
| mix_r002_r003_aac128 | 10s | r002 / 19% of 80 / 10.5 | r002,r003 / 20% of 80 / 9.0 | nobody / 15% of 80 / 9.5 | r003 / 26% of 80 / 10.8 |

## Quality and time

| Kind | worst 1 s window | whole | true peak orig -> marked | loudness change | mark 60 s | read 60 s |
|---|---|---|---|---|---|---|
| music | -31.31 dB | -33.41 dB | -7.6 -> -7.5 dBTP | 0.0 LU | 3.39 s | 18.26 s |
| speech | -32.68 dB | -36.65 dB | -11.2 -> -11.1 dBTP | 0.0 LU | 1.77 s | 9.14 s |
| effects | -42.33 dB | -52.83 dB | -13.0 -> -13.0 dBTP | 0.0 LU | 1.12 s | 5.37 s |
| quiet | -31.41 dB | -34.56 dB | -22.8 -> -22.9 dBTP | 0.0 LU | 3.8 s | 22.58 s |
