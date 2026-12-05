# Jips

Jips is an audio server for Japanese word pronunciations.

It is designed for use with the [Yomitan](https://yomitan.wiki/) pop-up
dictionary but also works with other immersion learning tools, including
[Memento](https://github.com/ripose-jp/Memento).

## Why use a (local) audio server?

Yomitan comes built in with the ability to retrieve audio from online sources,
including JapanesePod101, Jisho and Wiktionary.

So why use a separate audio server?

The trouble is that these audio sources are not great.  They have sound issues,
such as clicks and reverb, that will drive you nuts when you include the audio
on a mined card in Anki.  They are slow to load - breaking your focus when
you're concentrating on some difficult Japanese.  And they have incomplete
coverage.

Jips is designed to improve on all of this.

## Features

1. Jips is easy to run
   - Just place the dictionary files and run `docker compose up -d`
2. Jips is simple
   - Doesn't try to run from within Anki
     - this is not necessary as people create their cards outside anki and then add them via ankiconnect
   - Uses standard HTTP libraries for Python
     - Flask, Gunicorn, etc, super duper boring stuff
3. Jips is fast
   - a lookup takes about 0.3ms and serving a clip about 0.2ms (single thread)
     - so lookups are instant
     - no rewrite-in-rust is necessary
   - and sets HTTP cache headers so that browsers cache the audio
4. Jips gets the pitch right
   - each clip is labelled with its pitch accent, e.g. `[nhk16] 箸 [1]`
   - where dictionaries disagree, the pitch most of them agree on plays first
   - it never guesses between homophones with different pitch (橋 / 箸 / 端
     are all はし): if it can't tell which word you mean, it returns nothing
     rather than risk teaching you the wrong pitch
   - where the pitch depends on meaning (あした is [3] as a noun, [0] as an
     adverb), the clips are labelled with a usage example and listed last
5. Jips is high quality
   - complete test suite, run in CI against small fake dictionaries
   - static analysis
   - conforms to Yomitan's own json schema
6. Jips has massive coverage
   - with the three supported dictionaries, about 190,000 word/reading
     combinations have audio
   - more than enough for your Japanese learning journey

## Supported dictionaries

| File | Dictionary | Words | Clips |
|---|---|---|---|
| `nhk16.zip` | NHK 日本語発音アクセント新辞典 (2016) | ~75k | ~77k |
| `daijisen.zip` | 大辞泉 第二版 | ~122k | ~58k |
| `shinmeikai8.zip` | 新明解国語辞典 第八版 | ~130k | ~67k |

NHK16 and Daijisen are preferred; Shinmeikai 8 is used after them. Any subset
works.

## Getting up and running

### Starting Jips

1. Check out repo
2. Place dictionary files into `./dicts`
   - for copyright reasons these are distributed [elsewhere](https://github.com/aramrw/yomichan_audio_server/releases)
3. `docker compose up --build -d`
   - the first start builds an index next to each ZIP, which takes a few seconds

Then try it out by visiting this url:

    http://localhost:1989/audio.json?term=%E6%97%A5%E6%9C%AC&reading=%E3%81%AB%E3%81%BB%E3%82%93

### Configuring Yomitan

Inside Yomitan's settings, under `Audio` > `Configure audio playback sources`
add the following url as `Custom URL (JSON)`:

    http://localhost:1989/audio.json?term={term}&reading={reading}

Jips needs both the term and the reading to unambiguously locate the
appropriate audio in dictionaries.

![Yomitan configuration](assets/yomitan-config.png)

### Reading the labels

Each clip in Yomitan's audio menu is named like `[nhk16] 箸 は＼し [1]`: the
dictionary, the word, the reading with the pitch drop marked, and the pitch
accent number - the mora after which the pitch drops.

| Label | Pattern | Example |
|---|---|---|
| `は＼し [1]` | high, then drops | 箸 (chopsticks) |
| `はし＼ [2]` | rises, drops on a following particle (はしが) | 橋 (bridge) |
| `はし￣ [0]` | rises, never drops (heiban) | 端 (edge) |

橋 and 端 sound the same on their own; the difference only shows on the next
word. `[1,0]` means either is acceptable; `[2+0]` is a phrase with two
accent units (no pattern shown). No number means the dictionary doesn't say.
