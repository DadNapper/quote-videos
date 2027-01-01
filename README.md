# My Daily Grace Notes

Write a short message; get a narrated YouTube Short in which the words appear on a note
as they are spoken.

**Status: Phase 2**, publishing to YouTube. Nothing is uploaded unless you approve the day or answer yes.
See [ROADMAP.md](ROADMAP.md) for what comes next and [docs/DECISIONS.md](docs/DECISIONS.md) for
why it works the way it does.

## Setup

Needs Python 3.12+ and FFmpeg. No GPU.

```bash
# FFmpeg:  macOS: brew install ffmpeg   Ubuntu: sudo apt install ffmpeg   Windows: winget install ffmpeg
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env               # then add ELEVENLABS_API_KEY
```

FFmpeg is looked for in `FFMPEG_DIR`, then `.tools/ffmpeg/`, then your `PATH`.

## Try it for free

The `mock` narrator hums a tone per word instead of speaking. It costs nothing and shows the
visuals and the timing.

```bash
daily-notes render --provider mock --input examples/sample-note.txt
daily-notes preview --input examples/sample-note.txt --template journal    # still image only
```

## Choose a narrator

### Import one you perfected on the ElevenLabs website

```bash
daily-notes voices import                        # recent generations; --search TEXT to narrow
daily-notes voices import HISTORY_ITEM_ID        # or go straight to one
```

1. Your recent Text to Speech generations are listed, and `output/auditions/history.html` plays
   each one's existing audio by number. Listening is free: nothing is generated again.
2. Pick a number. Its voice, model and voice settings are shown beside the current ones.
3. Press `a` to audition those settings through the same steps a video uses. This is paid, shows
   the character count first, and also checks that the word timings fit the audio.
4. Press `y` to save them to `config/narrator.yaml`. Every later video uses them. Nothing is
   written before this.

The API key needs **History read access** (`speech_history_read`) in addition to Text to Speech
and Voices read. Edit the key at <https://elevenlabs.io/app/developers/api-keys>.

`ELEVENLABS_VOICE_ID` still outranks `narrator.yaml`. If it names a different voice, the import
says so and offers to comment it out in `.env`.

Settings the chosen model does not use (style, speed and speaker boost on Eleven v3 and v4) are
saved but not sent. Pauses, loudness, seed and pronunciations are not part of the history and stay
as they are. Generation is never exactly repeatable, so expect the same voice and manner, not an
identical take.

### Compare voices here

```bash
daily-notes voices list                          # your voices, each with a free sample link
daily-notes voices audition "First" "Second"     # same message in each; asks before spending
daily-notes voices audition                      # your configured narrator, as a video will use it
```

The audition writes `output/auditions/index.html` to compare them side by side. Put the winner's
ID in `.env` as `ELEVENLABS_VOICE_ID`. If a voice you want is not listed, add it to "My Voices" on
the ElevenLabs website first. ElevenLabs does not offer library voices through the API on its free
plan.

## Make a Short

```bash
daily-notes render --text "Keep going. You are closer than you think."
daily-notes render --input examples/long-note.txt --template minimal --animation phrase
```

Each render writes `output/<date>-<slug>.mp4` and a `.json` manifest beside it holding the word
timings, layout and validation result.

| Command | Purpose |
| --- | --- |
| `render` | Message to finished, validated MP4 |
| `preview` | Still of each finished page, no narration. `--safe-area` shows what Shorts covers |
| `validate FILE` | Re-check a video |
| `templates` | List visual templates |
| `voices import` | Make a generation from your ElevenLabs history the default narrator |
| `voices list`, `voices audition` | Find and compare narrators |
| `usage` | Paid characters used this month |
| `calendar build`, `check`, `render DATE` | Plan the year, check it, make one day's video |
| `calendar review`, `calendar approve` | Watch the finished videos on one page, allow them to be published |
| `youtube login`, `youtube publish [DATE]` | Connect the channel, upload one day's video |
| `youtube auto`, `youtube status` | Schedule all approved days (the timer runs this), see where each day stands |

Animation modes: `word` (default), `phrase`, `line`, `character`.

## Adjusting the look and sound

- `config/templates/*.yaml` is one file per visual theme. Copy one to make your own; the file
  name becomes the template name. Mistakes are reported with the setting that caused them.
- The channel logo is printed on each note from `assets/brand/logo.png`, a transparent PNG. Its
  `width`, `opacity`, `inset` and optional single `color` are under `branding: logo:` in each
  template. Remove that entry to show the `branding` text instead, or use `--signature TEXT` once.
- `config/narrator.yaml` holds the speech model, delivery, pauses, loudness and pronunciations.
  Pauses and loudness are applied locally, so changing them never costs credits.

- `config/music.yaml` holds the background music, which plays quietly under every video. `file`
  chooses the track, `below_voice` how much quieter than the narrator it is (higher is quieter), and
  `start` where in the track to begin. Leave `file` empty for no music. Changing it costs nothing.

To keep the delivery as ElevenLabs made it, leave the three `pauses` at `0`: no silence is then
added. `loudness.max_limiting_db` caps how hard peaks are pressed down to reach the target loudness.
Lower it for more natural dynamics, raise it for a louder video.

Straight quotes and apostrophes are drawn curly on the note. The narrator still gets your exact text.

To credit a quote, end with a line that starts with a dash, such as `— Isaiah 41:10`. It is drawn
smaller and lighter (`text: attribution:` in each template) and appears silently once the quote has been read: the
narrator does not say it, so it costs nothing.

A blank line in a message starts a new paragraph. A single line break is kept.

A line with only `---` turns to a clean page on the same note. Use it between a quote with its credit and
your own reflection:

```text
When I am afraid, I will put my trust in you.

— Psalm 56:3

---

He wrote when, not if.
```

The reflection has its own ink (`text: reflection_color:`) and the quote a faint quotation mark
(`text: quote_mark:`). `timing:` in each template sets the fade (`turn`) and how long the finished note
stays at the end (`hold`). The pause between the pages is `pauses: page:` in `config/narrator.yaml`.

## Content calendar

`content/calendar-2027.yaml` plans one message a day. Edit that file only, then run
`daily-notes calendar build` to update the review document and the JSON beside it.
`daily-notes calendar check --sources` compares every verse and quote with its published source.
`daily-notes calendar render 2027-01-09` makes one day's video in `output/calendar/`; add
`--provider mock` for a free one with placeholder sound. Videos are not made automatically, and only approved ones are published.
See [docs/CONTENT-FRAMEWORK.md](docs/CONTENT-FRAMEWORK.md) for the rules.

## Publish to YouTube

Once, to connect the channel:

1. Create a [Google Cloud project](https://console.cloud.google.com/projectcreate) with the account that
   manages the channel, and enable the
   [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) in it.
2. Set up the [Google Auth Platform](https://console.cloud.google.com/auth/overview) with the audience
   **External**. Under **Audience**, add your own Google address as a test user. The sign-in then works,
   but expires every 7 days. To make it last, click **Publish app**. Google enables that button only
   after the **Branding** page has public links to a homepage and a privacy policy (and perhaps terms
   of service), on a domain you have verified. Then run `login` once more.
3. Under **Clients**, create a **Desktop app** client and download its JSON file. Save it as
   `secrets/youtube-client.json`. Git ignores that folder; never share its contents.
4. Run `daily-notes youtube login`, open the link it prints, and choose the channel. Google warns that
   the app is unverified, which is expected for your own app: choose **Advanced**, then continue.

Google's "Personal" mode is quicker, but it refuses a channel that is a Brand Account, with the error
`client_user_mismatch`. A Personal project cannot be changed to External; make a new one.

Then, for each video:

```bash
daily-notes youtube publish --dry-run     # today's title, description and tags; uploads nothing
daily-notes youtube publish               # today's video; shows everything and asks first
daily-notes youtube publish 2027-01-05    # another day
daily-notes youtube publish --private     # only you can see it, to check it on a phone
```

Before the day's `publish_time` the video is uploaded as private and YouTube makes it public at that
time, with this computer on or off. After that time it is public at once. The question says which.

Running the command again never uploads a day twice, and continues an upload that was interrupted.
Custom thumbnails need a [phone-verified channel](https://www.youtube.com/verify).
`config/youtube.yaml` holds the channel's ID, the category and the "made for kids" and "AI use" answers.
A sign-in to any other channel is refused.

### Publish automatically

Once a month:

```bash
daily-notes calendar review            # makes output/calendar/index.html, to watch every video
daily-notes calendar approve --all --except 2027-01-09
daily-notes youtube login              # the sign-in lasts 7 days
daily-notes youtube auto               # or wait for the timer
```

Every day at 9:00 a timer runs `youtube auto`. It uploads up to 10 approved days as private, each with its
publish time, so a month is on YouTube within three or four days. From then on YouTube publishes them by
itself: the computer may be off and the sign-in may expire. A day that passes unapproved is skipped.
Changing an entry after its upload does not change the video on YouTube.

If one of the next 3 days is not ready, a Windows notification appears. To install the timer:

```bash
cp deploy/grace-notes-*.service deploy/grace-notes-*.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now grace-notes-upload.timer
journalctl --user -u grace-notes-upload -n 30      # what the last run did
systemctl --user disable --now grace-notes-upload.timer    # stop it
```

## Cost

ElevenLabs bills by character. Finished narration is cached in `data/cache/audio`, so rendering the
same message again (new template, new animation) is free. `ELEVENLABS_MONTHLY_CHARACTER_LIMIT`
stops paid requests before the limit is passed.

## Tests

```bash
pytest          # no network, no paid calls
ruff check .
```

## Licences

Fonts are under the SIL Open Font License; each folder in `assets/fonts` includes its licence.
Paper, light and shadows are generated by the code. The logo in `assets/brand` belongs to the channel.
`music/A Quiet Hour.mp3` was made with Suno, according to its own file information.
