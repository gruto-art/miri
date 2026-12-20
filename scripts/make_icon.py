"""Render Miri's glass-eyes app icon (core/eyes.render_app_icon) to a PNG: python3 scripts/make_icon.py out.png [size]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
out = Path(sys.argv[1])
size = int(sys.argv[2]) if len(sys.argv) > 2 else 1024

from AppKit import NSApplication, NSBitmapImageRep, NSPNGFileType  # noqa: E402

NSApplication.sharedApplication()
from core.eyes import render_app_icon  # noqa: E402

img = render_app_icon(size)
rep = NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
data = rep.representationUsingType_properties_(NSPNGFileType, {})
data.writeToFile_atomically_(str(out), True)
print(out)
