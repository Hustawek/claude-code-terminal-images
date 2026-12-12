# Tests the painter's parts with iTerm2's Python, without connecting to iTerm2. Run on the Mac:
# ~/.config/iterm2/AppSupport/uv/venvs/3.12/bin/python painter_test.py (next to chat_pictures.py).
import base64
import os
import re
import sys
import tempfile

import Quartz
from Foundation import NSMutableData

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chat_pictures as cp  # noqa: E402

ok = True


def check(name, got, want):
    global ok
    good = got == want
    ok &= good
    print(("ok  " if good else "BAD ") + name + ("" if good else f": got {got!r}, want {want!r}"))


def make_png(path, width, height):
    """A test picture: a colour gradient, as a PNG file."""
    context = Quartz.CGBitmapContextCreate(
        None, width, height, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(), Quartz.kCGImageAlphaNoneSkipLast
    )
    for y in range(0, height, 8):
        Quartz.CGContextSetRGBFillColor(context, y / height, 0.5, 1 - y / height, 1)
        Quartz.CGContextFillRect(context, Quartz.CGRectMake(0, y, width, 8))
    out = NSMutableData.data()
    destination = Quartz.CGImageDestinationCreateWithData(out, "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(destination, Quartz.CGBitmapContextCreateImage(context), None)
    Quartz.CGImageDestinationFinalize(destination)
    open(path, "wb").write(bytes(out))


cp.PICS = tempfile.mkdtemp()
make_png(os.path.join(cp.PICS, "0f473bb9.png"), 1400, 720)

# 1. The kitty message decodes back to exactly the PNG, in chunks of at most 4096.
png = open(os.path.join(cp.PICS, "0f473bb9.png"), "rb").read()
seq = cp.transmit_seq(0x0F473B, 100, 22, png)
codes = re.findall(rb"\x1b_G([^;]*);([^\x1b]*)\x1b\\", seq)
check("whole message is kitty codes", b"".join(b"\x1b_G%s;%s\x1b\\" % c for c in codes), seq)
check("first keys", codes[0][0], b"a=T,U=1,f=100,t=d,i=1001275,c=100,r=22,q=2,m=1")
check("later keys", {k for k, _ in codes[1:-1]}, {b"m=1"})
check("last keys", codes[-1][0], b"m=0")
check("chunk sizes", max(len(d) for _, d in codes) <= 4096 and all(len(d) % 4 == 0 for _, d in codes[:-1]), True)
check("no padding before the end", any(b"=" in d for _, d in codes[:-1]), False)
check("decodes to the PNG", base64.b64decode(b"".join(d for _, d in codes)), png)
check("small picture: one code", len(re.findall(rb"\x1b_G", cp.transmit_seq(5, 3, 2, b"\x89PNG" + b"x" * 100))), 1)

# 2. Pictures: sent as they are unless much wider than the box; missing -> None.
check("1400 px for a 100-column box: as is", cp.png_for("0f473bb9", 100), png)
small = cp.png_for("0f473bb9", 40)
check("1400 px for a 40-column box: scaled to 800 px", (small[:4], int.from_bytes(small[16:20], "big")), (b"\x89PNG", 800))
check("missing file", cp.png_for("deadbeef", 100), None)

# 3. Tags as iTerm2 keeps them (all 11 marks in one cell, with or without the blank).
mark = lambda n: chr(0xE0100 + n)  # noqa: E731
idm = "".join(mark(int(c, 16)) for c in "0f69d4fc")
check("tag, blank kept", cp.row_tag("\U0010eeee" * 5 + " " + idm + " " + mark(7) + mark(22) + mark(100)), ("0f69d4fc", 7, 22, 100))
check("tag, blank dropped", cp.row_tag(" " + idm + mark(0) + mark(3) + mark(9)), ("0f69d4fc", 0, 3, 9))
check("row past the box", cp.row_tag(" " + idm + mark(3) + mark(3) + mark(9)), None)
check("no tag", cp.row_tag("plain text"), None)
check("image number", (cp.image_number("0f69d4fc"), cp.image_number("000000ab")), (0x0F69D4, 1))
print("ALL OK" if ok else "SOME FAILED")
