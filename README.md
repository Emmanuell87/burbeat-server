# Burbeat's server

The part of [Burbeat](https://github.com/Emmanuell87/burbeat), a personal
music player, that finds songs, gets their audio and lyrics, and keeps the
library shared between a PC and its phones. It's a small
[FastAPI](https://fastapi.tiangolo.com/) program for one person's own devices,
not a service to put on the internet.

> **Work in progress.** This is a personal project, shared as it is.

## Run it

You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), and in your
`PATH`:

- [FFmpeg](https://ffmpeg.org/);
- [QuickJS-ng](https://github.com/quickjs-ng/quickjs/releases) (`qjs`) or
  [Deno](https://deno.com/), which yt-dlp needs for most songs.

```bash
uv sync
uv run python main.py      # port 43817
```

Settings are environment variables: `BURBEAT_PORT`, `BURBEAT_DATA_DIR` and the
others in `config.py`.

## Who may use it

Every request goes through `shared/gate.py`, which lets in:

- the PC it runs on;
- devices paired with it (with a code the PC shows, good for five minutes), over
  [Tailscale](https://tailscale.com/) or, once the app turns on *Share with my
  phone*, from the home network (`shared/sharing.py`).

It refuses the rest: devices that aren't paired, web pages, even ones open
on the same PC, and addresses that try too many wrong keys. Still, don't open
its port to the internet.

## Inside the app

`serve.py` is the same server for the copy that goes in the app: it only listens
on the device itself (and on the home network, once it's shared with a phone),
sleeps while nothing is asked, and closes with the app.

It keeps yt-dlp up to date by itself: every twelve hours it looks on PyPI for a
newer one, checks it against the SHA-256 published there, tries it apart, and
uses it from its next start (`engine.py`).

- `packaging/build_server.py` makes the one for Windows;
- `packaging/build_phone.py`, the one for Android;
- `packaging/build_ffmpeg.sh`, the small FFmpeg both bring, with no GPL parts.

The first lines of each say what it needs. None of them downloads anything.

## What it talks to

- YouTube, for searches, audio, artwork and some lyrics;
- Google Translate, only when a translation is asked for: it's sent the lyrics;
- PyPI, for yt-dlp's updates, and only from inside the app.

The server sends nothing about you or your library anywhere else.

## Tests

```bash
uv run python -m unittest discover -s tests -t .
```

They use made-up songs and a fake server: nothing goes out to the internet.

## Built with

[FastAPI](https://fastapi.tiangolo.com/) ·
[yt-dlp](https://github.com/yt-dlp/yt-dlp) ·
[ytmusicapi](https://github.com/sigma67/ytmusicapi) ·
[QuickJS-ng](https://github.com/quickjs-ng/quickjs) ·
[FFmpeg](https://ffmpeg.org/)

## Legal

This is an independent project. It is not affiliated with, endorsed by or
connected to YouTube, Google, or any other service or company; their names
belong to their owners and appear here only to say what works with what.

It hosts and distributes no music. What it finds comes from YouTube, through
yt-dlp and ytmusicapi; using it this way may go against YouTube's terms of
service or the law where you live. Use it only with content you have the right
to use: how you use it is your responsibility.

## License

Copyright (C) 2026 Emmanuell87.

The source code is under the [GNU General Public License, version 3](LICENSE):
you may use, change and share it, and whoever shares a changed version has to
share its source code too, under this same license. It comes with no warranty.

What it's built with keeps its own licenses; `packaging/` puts them beside each
part.
