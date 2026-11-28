# ExportMessagesFileManager

Tools for chat export files in the `smm-chat-export` XML format, the one written by [ZaloMessagesExport](../ZaloMessagesExport) (and meant for Instagram and other platforms later). Read your chats, extract only your own messages, filter them, and save the result as text, Markdown, CSV, JSON or XML.

There are two ways to use it, with the same features and identical output files:

- **The app** (`ExportMessagesFileManager.html`): a window with a chat list and a chat view. Works on Windows and Mac, with nothing to install.
- **The command line** (`emfm`): for scripts and batch jobs. Needs Python 3.9 or later.

## The app (Windows and Mac)

1. Double-click `ExportMessagesFileManager.html`. It opens in your browser (Chrome, Edge, Safari or Firefox) and works offline. The file is self-contained, so you can copy it to any computer, for example a Windows PC.
2. Click **Open files…** or drag one or more export `.xml` files onto the window. Several exports of the same account are merged without duplicates.
3. Pick a chat on the left to read it. **Overview** shows totals for the open files.

Your files are read by the browser on your computer. Nothing is uploaded.

| Control | What it does |
|---|---|
| **All messages / Only mine** | Everyone's messages, or only yours. With **Only mine**: **Show what I replied to** adds the other person's message that you answered; **Include media without text** adds your photos and stickers (by default only messages with text). |
| **Sender** | In *All messages*: everyone, me, or others |
| **From / to** | Date range (both days included) |
| **Type** | Message type: text, photo, link, voice… |
| **Search message text** | Only messages containing the text, highlighted. Case and accents are ignored ("linh" finds "Lĩnh"). |
| Left panel | Find a chat by name, show friends or groups, sort by message count, your message count, latest activity or name. When filters are on, chats without matching messages are hidden. |
| **Save** | *selected chat* or *all chats in the list* (every chat shown on the left), in the chosen format. The file goes to your Downloads folder. Filters apply. |

Formats: text (`.txt`), Markdown, plain text with one message per line, CSV for Excel/Numbers, JSON, JSON Lines, XML (see [Formats](#formats)).

## The command line (`emfm`)

### Run it

From this folder:

```bash
bin/emfm info ~/Downloads/zalo-chats.xml
```

To use `emfm` from any folder, link it into a folder on your PATH once, for example:

```bash
mkdir -p ~/bin && ln -s "$PWD/bin/emfm" ~/bin/emfm
```

(`~/bin` must be on your PATH: add `export PATH="$HOME/bin:$PATH"` to `~/.zshrc`.) `python3 -m emfm …` run from this folder works too.

### Commands

| Command | What it does |
|---|---|
| `emfm info FILE…` | Summary: chats, messages, how many are yours, date range, message types |
| `emfm chats FILE…` | Table of chats with message counts (yours and in total) and dates |
| `emfm read FILE…` | All messages from everyone, as a readable transcript or data |
| `emfm mine FILE…` | Only your own messages |
| `emfm merge FILE… --out all.xml` | Combine several exports into one file |

Every command accepts several files. The same chat in different files is merged by message ID, so an old and a new export can be read together without duplicates.

#### Examples

```bash
emfm chats zalo.xml --sort mine --limit 20       # the 20 chats where you wrote most
emfm read zalo.xml --chat "linh"                 # one chat (name match ignores case and accents)
emfm read zalo.xml --chat linh --since 2025-06 --format md --out linh.md
emfm read zalo.xml --split chats/                # one text file per chat
emfm read zalo.xml --search "hẹn"                # messages containing a word
emfm mine zalo.xml --out mine.txt                # all your text messages, grouped by chat
emfm mine zalo.xml --context --format csv --out mine.csv   # with the message you were answering
emfm mine zalo.xml --format lines --out mine-plain.txt     # just your text, one message per line
emfm mine zalo.xml --since 2026 --format xml --out mine-2026.xml
```

#### Options

Chats: `--chat TEXT` (chat ID or part of the name; repeatable), `--type friend|group`.

Messages (`read`, `mine`):

| Option | Meaning |
|---|---|
| `--since DATE`, `--until DATE` | `2025`, `2025-03` or `2025-03-14`; both ends included |
| `--search TEXT` | Message text contains TEXT (case and accents ignored) |
| `--msg-type TYPE` | e.g. `text`, or `photo,video` |
| `--sender me\|friend` | `read` only |
| `--include-media` | `mine` only: also your messages without text (photos, stickers…). By default `mine` gives messages with text, including photo captions. |
| `--context` | `mine` only: adds the other person's latest message before each of yours |
| `--format` | `text` (default), `md`, `lines`, `csv`, `json`, `jsonl`, `xml` |
| `--out FILE` / `--split DIR` | Save to one file, or one file per chat; without them the output goes to the screen |

## Formats

- `text`: transcript per chat, `2026-11-18 14:05  Alex: message`. Replies show `[↪ name: quoted text]`, media show `[photo]`.
- `md`: the same in Markdown, grouped by day.
- With **Only mine** / `emfm mine`, `text` and `md` leave out dates, times and names: one `- message` per line, under a heading per chat. With *Show what I replied to* / `--context`, the other person's message is shown above as `> name: text`. (CSV, JSON and XML always keep the time.)
- `lines`: only the message text, one message per line (line breaks inside a message become ` / `). Handy for spell checkers or pasting into an AI tool.
- `csv`, `json`, `jsonl`: one row per message with chat, time, sender, type, text, reply and (with *Show what I replied to* / `--context`) the message being answered. CSV files saved to disk start with a byte order mark so Excel shows Vietnamese text correctly.
- `xml`: the same `smm-chat-export` format as the input, filtered, so it can be read again by `emfm`.

## Development

```bash
python3 -m unittest discover -s tests
```

- `ExportMessagesFileManager.html`: the app, with its HTML, CSS and JavaScript in one file. Its output writers are a port of `emfm/writers.py` and must produce byte-identical files; `window.emfm` exposes `loadText(name, xml)`, `writers` and `writeXml` for checking that from the browser console.

- `emfm/loader.py`: reads and merges XML files.
- `emfm/filters.py`: chat and message filters.
- `emfm/writers.py`: output formats.
- `emfm/cli.py`: commands and options.
