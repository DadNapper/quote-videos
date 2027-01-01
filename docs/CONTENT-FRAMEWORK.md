# Content framework

How entries for the calendar are chosen, checked and approved. The vision, themes and tone are in
[CONTENT-VISION.md](CONTENT-VISION.md).

## Files

| File | Purpose |
| --- | --- |
| [calendar-2027.yaml](../content/calendar-2027.yaml) | The only file to edit |
| [calendar-2027.md](../content/calendar-2027.md) | For reading and review, generated |
| [calendar-2027.json](../content/calendar-2027.json) | For the video software, generated |

```bash
daily-notes calendar build             # write the two generated files
daily-notes calendar check             # rules, and whether the generated files are current
daily-notes calendar check --sources   # also compare every text with its published source
```

Word counts, lengths, titles, descriptions, hashtags and links are worked out from the entry, so they
cannot be wrong in one file and right in another. Uploading is a separate step, described in the
[README](../README.md#publish-to-youtube).

Each entry has two lines for search. `search` ends the YouTube title: a plain phrase someone would type,
with the verse or author. `keywords` are 3 to 8 tags, and the first becomes a hashtag. They must
describe what is really in the video.

```bash
daily-notes calendar render 2027-01-09                   # make that day's video (paid narration)
daily-notes calendar render 2027-01-09 --provider mock   # free, with placeholder sound
```

## How each format looks

- **Verse or author, then reflection:** two pages on one note. The quotation has a faint quotation mark
  and its credit, which is shown but not read. The words fade, and the reflection is written in brown ink.
- **Original message or prayer:** one page that flows on without a break.

## Where wording comes from

1. **Bible verses:** the World English Bible files published by eBible.org. The current edition prints
   "the LORD", not "Yahweh".
2. **Author quotes:** the full text of the book, from Project Gutenberg or a scan of a dated printing
   at the Internet Archive.
3. **CCEL:** good for finding passages, but compare with a dated printing. Its copy of *The Christian's
   Secret of a Happy Life* rewords the sentence used on January 10.
4. **Quote websites:** ideas only, never proof.

Check the edition as well as the work. Project Gutenberg's #5657 of *The Practice of the Presence of
God* is a 2002 edition under copyright; #13871 is free to use.

## Rules

**Checked by the software**

- At most 60 words narrated and 40 seconds of video, and every page fits the sticky note.
- Quotations have a reflection at least as long as they are.
- No missing or repeated dates, repeated verses or titles, entries that begin the same way, or entries
  that share too many of their main words.
- Themes come from the agreed list, and the credit matches the author of the source.
- Each quotation is found in its source, word for word. Only the shape of quotation marks may differ
  without being declared. Changes such as "to-morrow" to "tomorrow" must be written down in the entry.
- Nothing can be approved before it is verified.

**Checked by judgement:** context, tone, similar ideas in different words, order, and balance through
the month.

**Length:** `pace` in the YAML holds the narrator's speed, measured on the four January samples. The
five videos made so far came within 1.3 seconds of the estimate. If the narrator changes, `calendar check`
says so: make a few videos again and update `pace`.

## Copyright test

An author quote must pass both parts. This is a working rule, not legal advice.

1. **United States:** published in 1931 or earlier.
2. **Most other countries:** the author, and any translator, died in 1956 or earlier.

Anything else stays out of the calendar until permission is clear. Brother Lawrence is an example: his
English translator is not named, so the second part cannot be confirmed.

## Sources for the rest of the year

These texts were located on January 1, 2027. "Used" means a quote has been checked against it. The
others still need the copyright test and a dated edition. Some were used in the first plan, which is kept
in [content/archive](../content/archive/january-2027-first-plan.yaml).

| Author | Text |
| --- | --- |
| Augustine | Confessions, tr. Pusey, Gutenberg 3296 (used) |
| Bounds | Gutenberg 65115, 66112, 70657, 73032, 73271 |
| Brother Lawrence | Gutenberg 13871 (used) |
| Bunyan | The Pilgrim's Progress, Gutenberg 131 |
| Carmichael | Gutenberg 29426, 29427 |
| Chambers | Internet Archive: Biblical Psychology (1920), My Utmost for His Highest (1927). Many copies of the second are later editions |
| Chesterton | Gutenberg 470 (used), 45811 (used), 16769 |
| Edwards | Works, volume 1, CCEL (used); sermons, Gutenberg 34632 |
| Francis of Assisi | The Writings (1906), Internet Archive; check the translator |
| Julian of Norwich | Revelations of Divine Love, ed. Warrack, Gutenberg 52958 |
| MacDonald | Gutenberg 5773 (used) |
| Meyer | John the Baptist, Gutenberg 25904 |
| Miller | Gutenberg 27349 (used), 19193, 9386 |
| Moody | Gutenberg 30449 (used), 19830, 61883 |
| Müller | Gutenberg 20379, 22034, 22148, 20245, 25891 |
| Murray | Gutenberg 12854, 19572, 26709, 26990, 29296, 57121; Waiting on God, CCEL |
| Newton | Cardiphonia (1814), Internet Archive; Olney Hymns, CCEL |
| Pascal | Gutenberg 46921, 18269. The second has a later introduction by T. S. Eliot: avoid the introduction |
| Smith | The Christian's Secret of a Happy Life (1888), Internet Archive (used) |
| Spurgeon | Gutenberg 42657 (used), 60669, 42518; Morning and Evening, CCEL |
| Taylor | Gutenberg 26744, 23438, 57109 |
| Teresa of Ávila | Gutenberg 8120; two works on CCEL, check the translators |
| Thérèse of Lisieux | The Story of a Soul, Gutenberg 16772; check when the translator died |
| Thomas à Kempis | The Imitation of Christ, tr. Benham, Gutenberg 1653 |
| Torrey | Gutenberg 55743, 30241, 51931 |
| Wesley | Journal and sermons, CCEL |
| Wilberforce | A Practical View, Gutenberg 25709 |

## Popular quotes to avoid

Wikiquote lists these as disputed, misattributed or not found in the author's writings.

- "Preach the gospel at all times; if necessary, use words" and "Lord, make me an instrument of thy
  peace": not traced to Francis of Assisi.
- "Do all the good you can...": no evidence that Wesley wrote it.
- "The world is a book, and those who do not travel read only one page": not found in Augustine.
- "Christ has no body now but yours": not established as Teresa of Ávila's.

## YouTube rules

Read on January 1, 2027. Copyright clearance alone does not make a channel eligible to earn money.

- [Monetization policies](https://support.google.com/youtube/answer/1311392) say that these do not
  qualify:
  - "Content that exclusively features readings of other materials you did not originally create".
  - "Scrolling text with minimal or no narrative, commentary, or educational value".
  - AI-generated content from generic templates "without adding the creator's original, authentic
    insights or perspective".
- They judge the channel as a whole. This is why every quotation now has an original reflection, and
  why reflections should not follow one template.
- [AI disclosure](https://support.google.com/youtube/answer/14328491) is required for realistic
  AI content. The narrator is a synthetic voice, so decide the "AI use" answer before the first upload.
  YouTube says disclosure alone does not limit reach or earnings.
- The reflections were drafted with AI. Edit them until they say what you would say: YouTube asks for the
  creator's own insight, and no check here can measure that.
