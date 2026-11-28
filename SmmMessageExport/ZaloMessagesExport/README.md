# ZaloMessagesExport

Exports your Zalo chats to XML, for analysing your own messages (mistakes, phrasing, speech habits). There are two ways to run it:

- **Zalo PC (recommended):** a Node script runs the exporter inside the Zalo desktop app, which has your full local history. See [Export from Zalo PC](#export-from-zalo-pc).
- **Zalo Web:** a Chrome extension for [chat.zalo.me](https://chat.zalo.me/). It only has messages from when that browser was linked to your account.

Both export friend (1:1) chats only by default; group chats are optional.

## Export from Zalo PC

Requires Node.js 22 or later (it uses the built-in `fetch` and `WebSocket`) and Zalo PC signed in.

```bash
node zalo-pc/export-from-zalo-pc.mjs --restart
```

`--restart` quits Zalo PC and reopens it with Chrome DevTools debugging on `127.0.0.1:9229`. The script then opens each chat, scrolls up to the oldest message, and saves `zalo-chats-YYYYMMDD-HHMM.xml` in the current folder. Progress is printed in the terminal. Press Ctrl+C to stop early and still save.

Useful options: `--name "Linh"` (one chat), `--max 3` (trial run), `--groups`, `--skip-unread`, `--out file.xml`. Run with `--help` for all options.

While debugging is on, other programs on this Mac can control Zalo PC through that port. Quit and reopen Zalo PC normally when you're done.

On Windows, start Zalo PC yourself with `Zalo.exe --remote-debugging-port=9229 --remote-debugging-address=127.0.0.1` and run the script without `--restart`.

Long chats take a while: Zalo loads roughly 30–40 messages per scroll step.

## Install the Chrome extension (Zalo Web)

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and choose this folder (`SmmMessageExport/ZaloMessagesExport`).
3. Open https://chat.zalo.me/ and sign in.

## Use the Chrome extension

1. On the Zalo tab, click the extension icon.
2. Choose the options and click **Start export**:
   - **Include group chats** / **Include the "Other" (Khác) tab**
   - **Skip chats with unread messages**: opening a chat marks it as read, so use this to leave unread chats untouched.
   - **Only chats whose name contains**: export a single chat or a few.
   - **Max chats**: handy for a quick trial run.
3. A progress panel appears on the Zalo page. The exporter opens each chat in turn and scrolls up until no older messages load. Don't use the tab while it runs. **Stop and download** saves what has been collected so far.
4. The file `zalo-chats-YYYYMMDD-HHMM.xml` is downloaded.

## Limitations

- **Zalo Web only has recent history.** At the top of each chat Zalo shows "Sử dụng Zalo PC để tìm tin nhắn trước ngày dd/mm/yyyy" ("use Zalo PC to find messages before …"). Older messages exist only in Zalo PC or on the phone, so use the Zalo PC export for full history. Such chats are exported with `historyComplete="false"` and `historyLimitedBefore="yyyy-mm-dd"`.
- Opening a chat marks it as read (see **Skip chats with unread messages**).
- Media is not downloaded: photos, files and voice messages appear as `<attachment>` placeholders.
- The exporter reads Zalo's own React data, so a Zalo Web redesign may break it. All selectors are in `SEL` at the top of `src/zaloExporter.js`.

## How it works

The popup injects `src/chatExportXml.js` and `src/zaloExporter.js` into the page's main world, because the message objects live in React props on the DOM nodes. Isolated content scripts can't see them.

- Chat list: rows are `#conversationList .msg-item`, and `anim-data-id` is the conversation ID (`g…` for groups). The list is virtualized, so its parent element is scrolled to collect every row. Both tabs ("Ưu tiên" and "Khác") are covered.
- Messages: each bubble `.chat-message[id^="bb_msg_id_"]` has Zalo's message object in its React props (`msgId`, `fromUid`, where `"0"` means you, `toUid`, `dName`, `sendDttm`, `originMsgType`, `message`, `quote`).
- History: setting `scrollTop = 0` on `#messageViewContainer .transform-gpu` makes Zalo load the previous page of messages.
- Zalo's IndexedDB (`zdb_<yourId>`) is **not** used as the source, because Zalo prunes that cache while running.
- Zalo PC is an Electron app with the same UI. Its local database (`~/Library/Application Support/ZaloData/Database/…`, one file per chat) is encrypted, so the PC export drives the UI over DevTools instead of reading those files.

## XML format (`smm-chat-export` 1.0)

The same format is meant for all platforms (Instagram etc.). Only `platform` and the IDs differ. The builder `src/chatExportXml.js` is platform-neutral.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<chatExport schemaVersion="1.0" platform="zalo" exportedAt="2026-11-27T22:57:35+07:00"
            exporter="ZaloMessagesExport/1.0.0" friendChats="12" groupChats="5">
  <owner id="100000000000000001" name="Alex"/>

  <conversation id="200000000000000002" type="friend" title="Linh Tran" messageCount="9"
                firstMessageAt="2026-11-14T19:49:51+07:00" lastMessageAt="2026-11-18T14:03:12+07:00"
                historyComplete="false" historyLimitedBefore="2026-11-13">
    <participants>
      <participant id="100000000000000001" name="Alex" isMe="true"/>
      <participant id="200000000000000002" name="Linh Tran"/>
    </participants>
    <message id="1001" sender="friend" senderId="200000000000000002"
             time="2026-11-18T14:03:12+07:00" type="text">
      <text>Did you get the tickets?</text>
    </message>
    <message id="1002" sender="me" senderId="100000000000000001"
             time="2026-11-18T14:05:40+07:00" type="text" replyTo="1001">
      <quote senderName="Linh Tran">Did you get the tickets?</quote>
      <text>Yes, two for Saturday!</text>
    </message>
    <message id="1003" sender="me" senderId="100000000000000001"
             time="2026-11-18T14:06:02+07:00" type="photo">
      <attachment kind="photo"/>
    </message>
  </conversation>

  <conversation id="g300000000000000003" type="group" title="Board games" …>
    …
  </conversation>
</chatExport>
```

| Element / attribute | Meaning |
|---|---|
| `chatExport@friendChats`, `@groupChats` | Number of 1:1 chats and group chats in the file |
| `conversation@type` | `friend` = 1:1 chat with one person, `group` = group chat. Friend chats are listed first, then groups. |
| `conversation@historyComplete` | `false` if older messages exist that weren't available (see `historyLimitedBefore`) |
| `participant@isMe` | Marks you; in group chats `participants` lists everyone who wrote a message |
| `message@sender` | `me` or `friend` (in groups, `friend` means any other member; use `senderId` to tell them apart) |
| `message@time` | ISO 8601 with your local UTC offset |
| `message@type` | `text`, `photo`, `album`, `video`, `gif`, `sticker`, `voice`, `file`, `link`, `webcontent`, `location`, `poll`, `card`, `todo`, `drawing`, `recalled`, `other` (`sourceType` then holds Zalo's raw type) |
| `message@replyTo` + `<quote>` | ID and snippet of the message being replied to |
| `<text>` | Message text exactly as written (typos and emoji kept); captions for photos and links |
| `<attachment kind name url>` | Media placeholder; `url` only for shared links |

For language analysis, use `//message[@sender='me'][@type='text']/text`. Keep corrections and analysis in a separate file that refers to message `id`s, so the export stays raw and can be regenerated.

## Development

```bash
node --test tests/*.test.js
```
