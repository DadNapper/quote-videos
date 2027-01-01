# Decisions, assumptions and limits

## Decisions

**Package is `daily_notes/`, not `app/`.** `app` is too generic for an installable package. Folders
for later phases are created when they have something in them.

**Free checks come before paid ones.** Text, fonts and layout are validated before narration is
requested, so a message that does not fit never costs anything.

**Pauses are made locally.** ElevenLabs v3 and v4 do not support SSML breaks. Instead, the quiet
stretch after each sentence is found in the audio and lengthened with its own background sound, and
all later timings move with it. This works with any provider and is free to retune.

**Words are timed by their letters.** Punctuation timings often include the surrounding pause.
After a pause, the next word is pinned to the point where sound resumes.

**Loudness is static gain plus a limiter** aiming for -14 LUFS, rather than dynamic normalisation,
which would flatten a gentle read. The limiter may lower peaks by at most `max_limiting_db` (6).
Without that cap the first real narration needed 11 dB of gain with its peaks already near full
scale, and 34% of its speech was pressed down by more than 1 dB, which is heavy compression. With the
cap it is 7%, at -18 LUFS instead of -14. YouTube does not turn quiet videos up, so this trades some
volume for natural delivery. `narrator.yaml` sets 3 for the current Eleven v4 voice: 7% of its speech
is lowered by more than 1 dB, against 27% at 6, for 1.4 LUFS less volume.

**Music is levelled against the voice, not to a fixed volume.** Narrations differ in loudness, so the
part of the track a video uses is measured and set `below_voice` (10) LUFS under that narration. At 18 the voice overpowered it. The
voice itself is exactly as loud as without music. The track is checked before narration is paid for.
Because music also plays under the last word, "narration complete" requires sound clearly above the
music's own peak under that word; otherwise a video with its voice missing would pass.

**An imported narrator comes only from the chosen generation.** Settings ElevenLabs did not record
take its documented defaults, never the previous configuration. Anything recorded that the app cannot
send is shown. `narrator.yaml` is edited line by line to keep its comments, then parsed again and
compared before it replaces the old file.

**Text never moves.** The complete layout is computed first and each word is a pre-rendered mask
that is uncovered in place. The same message always produces the same layout.

**The logo is printed on the note, not laid over the frame's corner.** The corners are covered by the
Shorts interface. It replaces the text signature, since both say the same name. It is checked like
text: inside the safe area, on the note, and never touching the message.

**Curly quotes are for drawing only.** The narrator, timings and manifest keep the message as typed,
so the change cannot alter a reading or make cached narration be paid for again.

**The author line is shown, not read.** A last line starting with a dash is left out of the narration
request and written 0.4 s after the speech ends. The closing hold starts after that.

**Text is never shrunk below the template's minimum size.** The message is refused, with an
estimate of how many words fit.

**No default voice ID.** ElevenLabs says its Default voices expire on 31 December 2026, so shipping
one would break. The voice must be chosen from the account.

**Default model is `eleven_multilingual_v2`.** It is the documented default of the timestamp
endpoint and accepts speed and style. `eleven_v4` is described as more expressive but takes neither.
Compare with `voices audition --model eleven_v4`.

**A request that times out after being sent is not repeated automatically,** because it may already
have been billed.

**Videos made with placeholder audio or the safe-area overlay are marked `publishable: false`** in
their manifest. Uploading (Phase 2) must honour that.

## Assumptions to confirm

- **Safe area** (top 288, right 192, bottom 480, left 48 px). Third-party guides quote 288/192/672/48
  from Google's *ads* diagram. The bottom is smaller here because ordinary Shorts have no
  call-to-action button. Check on a phone with a private upload in Phase 2.
- **Timestamps with v3.** The documentation neither confirms nor rules this out. Eleven v4 does return
  them: checked with a real narration on 2026-12-31, word starts after a pause were within about 60 ms
  of the sound. If timing is missing, rendering stops with an error rather than guessing. An audition during `voices import`
  checks this for the chosen model before a video is made.

## Known limits

- One note per video; about 50-60 words on the sticky note.
- No emoji, and only scripts the template's font covers. Anything else is reported by character.
- Right-to-left scripts are not supported.
- "Text visible" compares the first and last frames of the video; it does not read the words.
