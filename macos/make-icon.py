"""Makes every Surflex icon from the artwork in brand/surflex-icon.png.

The artwork is a rounded square on a black page. This finds the square, gives it clean transparent
corners, and writes:
  macos/AppIcon.iconset/          Mac app icon (the square at 824 px on Apple's 1024 grid, with a soft shadow)
  macos/Mark.png                  the bare square, 256 px, for the app's own screens
  surflex/web/icon-256.png        favicon and the logo in the web app
  surflex/web/apple-touch-icon.png  180 px, opaque, for iPhone and iPad home screens
"""
import os
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "brand", "surflex-icon.png")
RADIUS = 0.232  # corner radius of the artwork's square, as a share of its side


def square(src: Image.Image) -> Image.Image:
    """The rounded square, cropped, with transparent corners."""
    grey = src.convert("L")
    w, h = grey.size
    bright = grey.point(lambda v: 255 if v > 4 else 0)
    mid_row = [bright.getpixel((x, h // 2)) for x in range(w)]
    mid_col = [bright.getpixel((w // 2, y)) for y in range(h)]
    left = mid_row.index(255)
    right = w - 1 - mid_row[::-1].index(255)
    top = mid_col.index(255)
    bottom = h - 1 - mid_col[::-1].index(255)
    side = min(right - left, bottom - top) + 1
    box = (left, top, left + side, top + side)
    body = src.convert("RGBA").crop(box)
    big = side * 4  # draw the mask large and shrink it, for smooth corners
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, big - 1, big - 1], radius=int(big * RADIUS), fill=255)
    mask = mask.resize((side, side), Image.LANCZOS)
    body.putalpha(ImageChops.multiply(body.getchannel("A"), mask))
    return body


def app_icon(sq: Image.Image, size: int = 1024) -> Image.Image:
    inner = round(size * 824 / 1024)
    off = (size - inner) // 2
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    a = sq.resize((inner, inner), Image.LANCZOS).getchannel("A")
    shadow.paste((0, 0, 0, 110), (off, off + round(size * 0.012)), a)
    shadow = shadow.filter(ImageFilter.GaussianBlur(size * 0.014))
    canvas = Image.alpha_composite(canvas, shadow)
    canvas.alpha_composite(sq.resize((inner, inner), Image.LANCZOS), (off, off))
    return canvas


def main() -> None:
    src = Image.open(sys.argv[1] if len(sys.argv) > 1 else SRC)
    sq = square(src)
    sq.resize((256, 256), Image.LANCZOS).save(os.path.join(HERE, "Mark.png"))
    web = os.path.join(ROOT, "surflex", "web")
    sq.resize((256, 256), Image.LANCZOS).save(os.path.join(web, "icon-256.png"), optimize=True)
    touch = Image.new("RGBA", (180, 180), (0, 0, 0, 255))  # iOS rounds the corners itself
    inset = sq.crop((int(sq.width * .035),) * 2 + (int(sq.width * .965),) * 2).resize((180, 180), Image.LANCZOS)
    touch.alpha_composite(inset)
    touch.convert("RGB").save(os.path.join(web, "apple-touch-icon.png"), optimize=True)
    out = os.path.join(HERE, "AppIcon.iconset")
    os.makedirs(out, exist_ok=True)
    full = app_icon(sq)
    for pt in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = pt * scale
            name = f"icon_{pt}x{pt}{'@2x' if scale == 2 else ''}.png"
            full.resize((px, px), Image.LANCZOS).save(os.path.join(out, name))
    print("icons written from", SRC)


if __name__ == "__main__":
    main()
