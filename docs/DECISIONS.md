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

**The author line is shown, not read.** A line starting with a dash at the end of a page is left out of
the narration request and written 0.4 s after the speech ends, or sooner if the page is about to turn.
The closing hold starts after that.

**A quote and its reflection are two pages of one note.** Both on one page would make the letters too
small. The note keeps its size and place, so only the words change. Both pages are narrated in one
request, so the voice stays the same. A quote is checked to be complete and readable before it fades.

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
their manifest. `youtube publish` refuses them, and any video whose text differs from the calendar.

**YouTube does the timing.** A video is uploaded early as private with a publish time. The clock that
matters is then YouTube's, not this computer's. API uploads from projects Google has not audited may be
public since 2 November 2026; older guides say they are locked as private.

**Videos go out at 4 PM Pacific, 7 PM Eastern.** The studies disagree, so this is a slot that does well in
both time zones. [Buffer](https://buffer.com/resources/best-time-to-post-on-youtube/) (1.8 million videos)
has 7 PM among its three best times for Shorts on every day but Monday, and Friday 4 PM as the best of all.
[PostEverywhere](https://posteverywhere.ai/blog/best-time-to-schedule-youtube-shorts) (6,500 Shorts) finds
evenings weaker, and 3-6 PM average or better on five days. None covers devotional channels, and Buffer adds
that Shorts keep being shown for weeks, so the time matters less than the video. After a month, compare with
the channel's own audience times in YouTube Studio. The time is `publish_time` in the calendar.

**The timer uploads everything approved, not one video a day.** The Google app stays in "Testing", where a
sign-in lasts 7 days. Uploading early means that one sign-in covers a month.

**An upload is written down before the file is sent.** If the connection or the computer fails, the next
run asks YouTube whether that upload finished, and sends only what is missing. If YouTube no longer
knows, the owner is asked to look rather than risk publishing twice.

**The app asks for two permissions: upload and read.** Playlists and caption files would need one that
also allows deleting videos, so they are left out.

**Search wording is written for each day, not made from its theme.** Every title ends with what someone
would type, and the description repeats it and includes the message, so each one is unique. YouTube
says tags matter little and that piles of them are spam, so there are at most eight of our own.

## Assumptions to confirm

- **Safe area** (top 288, right 192, bottom 480, left 48 px; bottom 370 for the sticky note). Third-party
  guides quote 288/192/672/48 from Google's *ads* diagram. The bottom is smaller here because ordinary
  Shorts have no call-to-action button. Measured on the owner's iPhone on 2027-01-01: the icons end at
  about y=223 and the channel's name starts at about y=1660. The sticky note is centered between them, at
  y=941; at 839 it looked too high and touched the icons. Other phones have not been checked.
- **Timestamps with v3.** The documentation neither confirms nor rules this out. Eleven v4 does return
  them: checked with a real narration on 2026-12-31, word starts after a pause were within about 60 ms
  of the sound. If timing is missing, rendering stops with an error rather than guessing. An audition during `voices import`
  checks this for the chosen model before a video is made.

## Known limits

- One note per video; about 50-60 words on each page of the sticky note.
- No emoji, and only scripts the template's font covers. Anything else is reported by character.
- Right-to-left scripts are not supported.
- "Text visible" compares the first and last frames of the video; it does not read the words.
