#!/usr/bin/env python3
"""Render the menu-bar icons for the SwiftBar plugin.

Run with a Python that has Pillow:   /usr/bin/python3 make_icons.py

One shape, four colours - white when there is nothing to do, green while it
works, amber when it works but is leaving files behind, red when nothing is
moving. Colour IS the state; the mark never changes.

That is a deliberate choice, arrived at after trying the obvious thing. A
warning triangle with a small Nextcloud badge on it looks fine as a drawing and
terrible at 16px: a logo nested inside a badge inside an icon leaves the mark
about 10px across with 2px strokes and 3px holes, which no amount of
supersampling can rescue. Two shapes do not fit in a menu-bar icon. One does.
"""
import base64
import os

from PIL import Image, ImageDraw

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons")

S = 8                  # supersample factor used by the final downscale
H = 44                 # output canvas height (Retina; a ~22pt menu bar)
CONTENT_H = 16         # how much of that height the artwork fills

# The healthy icon ships WHITE and is used as a macOS *template* image: the
# system masks it by alpha and paints it white on a dark menu bar, black on a
# light one. Shipping a literally-white icon as a normal image would make it
# invisible on the default light bar - the exact trap the white badge fell into.
WHITE = (255, 255, 255, 255)
RED = (255, 45, 32, 255)       # attention - stays a real colour, not a template
# The three working colours all ship as REAL colours for the same reason: a
# template image is flattened to the system tint, and the difference between
# them - which is the entire signal - would vanish into one monochrome mark.
#
# GREEN is deliberately a shade darker than the system green: at 16px on a
# WHITE menu bar the brighter one reads as pale grey, and this icon has to be
# unmistakably not-amber on both backgrounds.
GREEN = (40, 185, 75, 255)     # working, and nothing needs you
AMBER = (255, 149, 0, 255)     # working, but leaving files behind

# Mark geometry, in units of the logo's own proportions. DRAW_SCALE is chosen so
# the artwork comes out comfortably LARGER than the final size: the last step
# must be a downscale. The previous version drew small and scaled UP, which is
# exactly what made the rings look like a bad JPEG.
DRAW_SCALE = 4.6
# STROKE must stay well under SMALL_R. PIL draws an ellipse outline INWARD from
# the path, so a stroke equal to the radius fills the circle solid - which is
# what turned the two small rings into blobs and killed the logo's silhouette.
BIG_R, SMALL_R, GAP, STROKE = 26, 13, 34, 8


def mark(colour, fill=None):
    """The Nextcloud mark: one large ring flanked by two smaller ones.

    Kept as rings. Solid dots were tried and are worse - the three circles
    overlap by design, so filled they merge into one blob, and spacing them out
    to fix that loses the silhouette entirely.

    `fill` colours the INSIDE of the big ring, which is otherwise transparent.
    That is the one variation the shape tolerates: it changes nothing about the
    silhouette, so the icon still reads as the same mark at 16px, but the centre
    going solid is obvious at a glance.
    """
    sc = DRAW_SCALE
    big_r, small_r, gap = BIG_R * sc, SMALL_R * sc, GAP * sc
    stroke = max(1, int(round(STROKE * sc)))
    pad = stroke
    width = int(2 * (gap + small_r) + stroke + 2 * pad)
    height = int(2 * big_r + stroke + 2 * pad)

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy = width / 2.0, height / 2.0
    if fill:
        # Drawn FIRST, out to the ring's own path radius, so the three outlines
        # land on top of it. PIL draws outlines inward, so the big ring covers
        # this disc's outer edge exactly and no seam can show between them.
        d.ellipse([cx - big_r, cy - big_r, cx + big_r, cy + big_r], fill=fill)
    for dx, r in ((-gap, small_r), (0.0, big_r), (gap, small_r)):
        d.ellipse([cx + dx - r, cy - r, cx + dx + r, cy + r],
                  outline=colour, width=stroke)
    return img


def save(img, name):
    """Trim, size and write one icon.

    Two things make a menu-bar icon sit badly, and neither is the drawing:

    1. SwiftBar scales the image to the menu-bar HEIGHT. A canvas with
       transparent margins renders at full height with the artwork floating
       inside it - the icon looks oversized, and the title is pushed away by
       padding that is not visibly there.
    2. Any transparent column left or right becomes a gap between icon and text
       that no plugin setting can close.

    So: crop hard to the artwork, then re-pad ONLY vertically. Canvas height
    sets the scale, CONTENT_H decides how much of the bar the mark fills, and
    the width is exactly the artwork - nothing to either side.
    """
    os.makedirs(OUT, exist_ok=True)
    img = img.crop(img.getbbox())
    w, h = img.size
    target_h = CONTENT_H * S
    target_w = max(1, int(round(w * target_h / float(h))))
    img = img.resize((target_w, target_h), Image.LANCZOS)

    canvas = Image.new("RGBA", (target_w, H * S), (0, 0, 0, 0))
    canvas.paste(img, (0, (H * S - target_h) // 2), img)

    final_w = max(1, int(round(target_w / float(S))))
    small = canvas.resize((final_w, H), Image.LANCZOS)
    path = os.path.join(OUT, name + ".png")
    small.save(path)
    # nearest-neighbour preview: shows the real pixels, not a prettied version
    small.resize((final_w * 4, H * 4), Image.NEAREST).save(
        os.path.join(OUT, name + "@preview.png"))
    with open(path, "rb") as fh:
        return base64.b64encode(fh.read()).decode()


if __name__ == "__main__":
    for colour, name in ((WHITE, "ok"), (GREEN, "sync"),
                         (AMBER, "warn"), (RED, "alert")):
        save(mark(colour), name)
        print("wrote %s.png" % name)

    # "Everything is synced, but the client is sitting on a great deal of disk."
    # The healthy mark with its centre filled red - same silhouette, so it reads
    # as the same icon rather than as the alert one, but plainly not plain.
    #
    # It CANNOT be a template image: a template is masked by alpha and repainted
    # in the system tint, which would discard the red that is the entire point.
    #
    # So the rings ship WHITE, like the other real-colour icons - and NOT in two
    # appearance variants, which was tried first and is wrong. `AppleInterface-
    # Style` describes the SYSTEM THEME, which is what the dropdown background
    # follows. The MENU BAR follows the desktop picture instead, so Light mode
    # with a dark wallpaper gives a dark bar - and the "light" variant put black
    # rings on it, invisible. There is no API here that answers the question we
    # actually have, so guess in the direction that degrades gracefully: white
    # rings on a light bar go faint, but the red centre still carries the signal.
    save(mark(WHITE, fill=RED), "okchunks")
    print("wrote okchunks.png")
