"""Make the phone icons from the user's artwork (brand/surflex-icon.png).

The artwork is a rounded square with transparent corners (a Mac icon). Phones mask icons themselves, so:
  assets/icon-full.png  full-bleed square: the artwork's inner area, for iOS and older Android
  assets/icon-fg.png    the same on a padded canvas for Android's adaptive icon (safe zone ~66%)
  assets/icon.png       the artwork as-is, for the in-app logo
"""
from pathlib import Path
from PIL import Image

here = Path(__file__).resolve().parent.parent
src = Image.open(here.parent / "brand" / "surflex-icon.png").convert("RGBA")
n = src.width
inset = round(n * 0.12)
full = src.crop((inset, inset, n - inset, n - inset)).resize((1024, 1024), Image.LANCZOS)
bg = full.getpixel((8, 8))[:3]
flat = Image.new("RGB", full.size, bg)
flat.paste(full, mask=full.split()[3])
flat.save(here / "assets" / "icon-full.png")

fg = Image.new("RGB", (1024, 1024), bg)
inner = flat.resize((700, 700), Image.LANCZOS)
fg.paste(inner, (162, 162))
fg.save(here / "assets" / "icon-fg.png")
src.resize((256, 256), Image.LANCZOS).save(here / "assets" / "icon.png")
print("background", "#%02X%02X%02X" % bg)
