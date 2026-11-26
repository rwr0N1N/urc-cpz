#!/usr/bin/env python3
"""Capture the CardputerZero screen (/dev/fb0) to a 320x170 PNG.

usage: python3 shot.py NAME [SECONDS]
Waits SECONDS (default 5) so you can get the screen into the state you want,
then saves ~/urc/screenshots/NAME.png
"""
import os, struct, sys, time
from PIL import Image

name = sys.argv[1] if len(sys.argv) > 1 else "shot"
wait = float(sys.argv[2]) if len(sys.argv) > 2 else 5
out_dir = os.path.expanduser("~/urc/screenshots")
os.makedirs(out_dir, exist_ok=True)
for i in range(int(wait), 0, -1):
    print("capturing in %d..." % i, flush=True)
    time.sleep(1)
try:
    stride = int(open("/sys/class/graphics/fb0/stride").read())
except Exception:
    stride = 640
raw = open("/dev/fb0", "rb").read(stride * 170)
im = Image.new("RGB", (320, 170))
px = im.load()
for y in range(170):
    row = struct.unpack_from("<320H", raw, y * stride)
    for x, v in enumerate(row):
        px[x, y] = ((v >> 11 & 31) * 255 // 31, (v >> 5 & 63) * 255 // 63, (v & 31) * 255 // 31)
path = os.path.join(out_dir, name + ".png")
im.save(path)
print("saved", path)
