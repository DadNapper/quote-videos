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

**Loudness is static gain plus a limiter** at -14 LUFS, rather than dynamic normalisation, which
would flatten a gentle read.

**Text never moves.** The complete layout is computed first and each word is a pre-rendered mask
that is uncovered in place. The same message always produces the same layout.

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
- **Timestamps with v3 and v4.** The documentation neither confirms nor rules this out. If timing is
  missing, rendering stops with an error rather than guessing.

## Known limits

- One note per video; about 50-60 words on the sticky note.
- No emoji, and only scripts the template's font covers. Anything else is reported by character.
- Right-to-left scripts are not supported.
- "Text visible" compares the first and last frames of the video; it does not read the words.
