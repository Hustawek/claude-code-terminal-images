# claude-code-terminal-images

Full-resolution images in Claude Code's chat in the terminal, when Claude Code
runs on a remote server and you reach it from iTerm2 on a Mac over mosh (or ssh).
The Claude Code mod in this repository is called chat-pictures.

mosh carries text only: it drops every picture escape code. Over plain ssh, a
picture drawn with an escape code is sent again on every redraw, which lags on a
slow link. chat-pictures sends each picture to the Mac once, through a folder a
sync tool mirrors (Syncthing, for one). The chat itself carries only text
placeholders. iTerm2 draws the picture in them and scrolls it with the text.

Status: a working prototype, tested on iTerm2 3.7.

## How it works

1. **The mod** (`mod/`, a Claude Code hooks module) gives Claude a `show_image`
   tool that takes the path of a PNG. On a call it copies the PNG into the shared
   folder as `<id>.png` and draws, under the call, a caption line and a box sized
   to the picture. The box is filled with
   [kitty Unicode placeholders](https://sw.kovidgoyal.net/kitty/graphics-protocol/#unicode-placeholders):
   the first cell of each row carries the row and column as diacritics, the
   picture's number travels in the text colour, and the rest of each row is bare
   placeholders, so mosh resends very little when the chat scrolls. Each row ends
   in two blank cells carrying invisible marks (U+E0100 on): the picture's id,
   the row and the box's size.
2. **The wrapper** (`host/placeholders.py`). Claude Code's Text element refuses
   the placeholder character U+10EEEE, so the mod draws a stand-in, a space
   carrying U+E01EF. The wrapper runs Claude Code in its own terminal and swaps
   the stand-in for U+10EEEE in its output. Both are one cell wide, so the layout
   holds. Keys, window size changes and the exit status pass through.
3. **The painter** (`mac/chat_pictures.py`, an iTerm2 Python API script) watches
   iTerm2's sessions for the row marks. The first time a picture shows up in a
   session, it sends iTerm2 the PNG from the Mac's copy of the shared folder with
   the kitty graphics protocol (a virtual placement, replies off), injected
   locally through the API. From then on iTerm2 draws the picture wherever its
   placeholders scroll. It sends a picture again when its box or the window
   changes size.

## Requirements

- Server: a Claude Code version that loads hooks-module mods
  (`claude plugin validate mod` passes), Python 3.9 or later, and 24-bit colour
  in the session (`COLORTERM=truecolor`), since the picture's number is a colour.
- Mac: iTerm2 3.7 or later (kitty Unicode placeholders), with the Python API
  enabled (Settings > General > Magic) and its Python runtime, which iTerm2
  offers to install the first time you run a script.
- A folder synced from the server to the Mac.

## Setup

1. Clone this repository on the server.
2. Choose the shared folder on each machine. Each side looks, in this order, at
   `CHAT_PICTURES_DIR`, the first line of `~/.config/chat-pictures/folder`, and
   `~/claude-pictures`; a leading `~` means the home folder. The two paths may
   differ, as long as the sync tool mirrors one to the other.
3. On the Mac, copy `mac/chat_pictures.py` into
   `~/Library/Application Support/iTerm2/Scripts/` (or `Scripts/AutoLaunch/` to
   start it with iTerm2) and start it from iTerm2's Scripts menu. Only one copy
   runs at a time.
4. On the server, in the folder you want to work in, start Claude Code with
   `<repo>/run.sh` (arguments go to `claude`). It runs
   `python3 host/placeholders.py claude --plugin-dir <repo>/mod`.
5. Ask Claude to show you a PNG.

## Logs and tests

- The painter logs to `painter.log` in the Mac's shared folder: what it sent,
  and what it saw when something doesn't come through.
- `mac/painter_test.py` tests the painter's parts without connecting to iTerm2;
  run it with iTerm2's Python
  (`~/Library/Application Support/iTerm2/uv/venvs/<version>/bin/python`).

## Limits

- PNG only.
- iTerm2 only: the painter uses iTerm2's Python API to hand iTerm2 the picture.
- Without the wrapper the boxes stay empty. Without the painter they show
  nothing in iTerm2, and placeholder glyphs in other terminals.
- Selecting text across a picture copies placeholder characters.
- iTerm2 keeps a limited cache of kitty pictures. A picture it drops comes back
  when the painter sends it again: in a new session, after a box or window size
  change, or after a painter restart.
- The box's shape assumes a cell about 0.43 times as wide as it is tall.
- The painter reads the text of every iTerm2 session to find the marks. It
  stays on the Mac; the log records picture ids and positions only.

## Licence

MIT, see `LICENSE`.
