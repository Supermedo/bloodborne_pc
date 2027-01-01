# SPDX-License-Identifier: GPL-2.0-or-later
"""The port's pictures in the Steam library: cover, wide cover, the game page's background and the logo on it. They are
drawn from the launcher's own art and font when they are needed. Steam finds them in userdata/<account>/config/grid by the
game's number. A picture the player chose there stays: ours are known by MARK."""
import functools
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from PIL.PngImagePlugin import PngInfo

import bbport_textfile as textfile
import bbport_theme as theme

MARK = 'bbport launcher: library picture'
DRAWN = f'{MARK} 1'  # another number when the pictures change: the older ones of ours are then drawn anew
KINDS = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tga'}  # what a player's own can be
BONE, NIGHT = '#ece5d8', '#050608'
BOLD, SEMI = 'Cinzel-Bold.ttf', 'Cinzel-SemiBold.ttf'


# ---- drawing them ------------------------------------------------------------------------------------------
def letters(text, size, width, spacing, name):
    """(font, gap between the letters, width): the largest size up to `size` at which `text` fits `width`."""
    while True:
        face, gap = ImageFont.truetype(str(theme.ASSETS / 'fonts' / name), size), size * spacing
        total = sum(face.getlength(letter) for letter in text) + gap * (len(text) - 1)
        if total <= width or size <= 8:
            return face, gap, total
        size -= 1


def write(image, text, center, top, size, width, color, spacing, name=BOLD, shadow=True):
    """`text` around `center`, its capitals' top at `top`, on a soft dark shadow. Returns their bottom."""
    face, gap, total = letters(text, size, width, spacing, name)
    box = face.getbbox('H')
    layer = Image.new('RGBA', image.size, (0, 0, 0, 0))
    draw, x = ImageDraw.Draw(layer), center - total / 2
    for letter in text:
        draw.text((x, top - box[1]), letter, font=face, fill=color)
        x += face.getlength(letter) + gap
    if shadow:
        dark = Image.new('RGBA', image.size, (0, 0, 0, 0))
        blurred = layer.getchannel('A').filter(ImageFilter.GaussianBlur(face.size * 0.09))
        dark.putalpha(blurred.point(lambda alpha: min(255, alpha * 2)))
        image.alpha_composite(dark)
    image.alpha_composite(layer)
    return top + box[3] - box[1]


def plate(image, text, center, middle, height, width):
    """The word that tells this game from the others, on a small blood-red plate."""
    size, inside = round(height * 0.62), width - height * 1.3
    face, _gap, total = letters(text, size, inside, 0.22, BOLD)
    w, box = round(total + height * 1.3), face.getbbox('H')
    image.alpha_composite(theme.rounded((w, height), round(height * 0.18), theme.rgba(theme.BLOOD, 235),
                                        theme.rgba('#d9b98a', 150)), (round(center - w / 2), round(middle - height / 2)))
    write(image, text, center, middle - (box[3] - box[1]) / 2, size, inside, BONE, 0.22, shadow=False)


def crop(name, size, left, top, width):
    """A piece of the art `width` pixels wide, in the shape of `size` and at that size."""
    source = theme.art(name)
    width = min(width, source.width - left, (source.height - top) * size[0] / size[1])
    return source.resize(size, Image.LANCZOS, box=(left, top, left + width, top + width * size[1] / size[0]))


def cover(label=None):
    image = theme.fade(crop('hero.jpg', (600, 900), 296, 0, 683), NIGHT,
                       [(0, 120), (0.35, 20), (0.60, 0), (0.80, 60), (1, 215)])
    mark = theme.emblem(350)
    image.alpha_composite(mark, ((600 - mark.width) // 2, 70))
    below = write(image, 'BLOODBORNE', 300, 500, 84, 508, BONE, 0.02)
    write(image, 'PC PORT', 300, below + 24, 27, 508, theme.GOLD_LIGHT, 0.30, SEMI)
    if label:
        plate(image, label, 300, 812, 56, 500)
    return image


def wide(label=None):
    image = theme.fade(crop('hero.jpg', (920, 430), 0, 306, 1536), NIGHT, [(0, 190), (0.55, 95), (1, 30)],
                       horizontal=True)
    image = theme.fade(image, NIGHT, [(0, 60), (0.5, 0), (1, 120)])
    mark = theme.emblem(290)
    image.alpha_composite(mark, (906 - mark.width, (430 - mark.height) // 2))
    below = write(image, 'BLOODBORNE', 302, 168, 90, 500, BONE, 0.02)
    write(image, 'PC PORT', 302, below + 22, 26, 500, theme.GOLD_LIGHT, 0.30, SEMI)
    if label:
        plate(image, label, 302, 332, 46, 420)
    return image


def background(_label=None):
    return theme.fade(crop('header.jpg', (1920, 620), 0, 40, 1920), NIGHT, [(0, 40), (0.4, 0), (1, 90)])


def logo(label=None):
    image = Image.new('RGBA', (980, 260), (0, 0, 0, 0))
    mark = theme.emblem(250, glow=False)
    image.alpha_composite(mark, (0, 5))
    middle, width = (mark.width + 30 + 980) / 2, 980 - mark.width - 40
    below = write(image, 'BLOODBORNE', middle, 82, 108, width, BONE, 0.02)
    if label:
        plate(image, label, middle, below + 56, 50, width)
    else:
        write(image, 'PC PORT', middle, below + 24, 28, width, theme.GOLD_LIGHT, 0.30, SEMI)
    return image


PICTURES = {'p': cover, '': wide, '_hero': background, '_logo': logo}  # what Steam puts behind the number: the picture


def picture(kind, label):
    """One of PICTURES, or None when the launcher's art cannot be read: the game is then added without it."""
    try:
        return PICTURES[kind](label)
    except (OSError, AttributeError, ValueError):
        return None


@functools.lru_cache(maxsize=12)
def png(kind, label):
    """The same as a file's bytes, with the mark that it is ours."""
    image = picture(kind, label)
    if image is None:
        return None
    note, data = PngInfo(), io.BytesIO()
    note.add_text('Software', DRAWN)
    (image if kind == '_logo' else image.convert('RGB')).save(data, 'PNG', pnginfo=note)
    return data.getvalue()


# ---- the files ---------------------------------------------------------------------------------------------
def ours(path, mark=MARK):
    try:
        with open(path, 'rb') as file:
            return mark.encode() in file.read(1024)
    except OSError:
        return False


def missing(folder, number):
    """The pictures the game `number` does not have yet, or has from an older launcher."""
    kinds = []
    for kind in PICTURES:
        there = [path for path in Path(folder).glob(f'{number}{kind}.*') if path.suffix.lower() in KINDS]
        if all(ours(path) for path in there) and not any(ours(path, DRAWN) for path in there):
            kinds.append(kind)
    return kinds


def put(folder, number, label):
    for kind in missing(folder, number):
        data = png(kind, label)
        if data:
            Path(folder).mkdir(parents=True, exist_ok=True)
            textfile.write_bytes(Path(folder) / f'{number}{kind}.png', data)


def remove(folder, number):
    """Our pictures of a game that left the library; the player's own stay."""
    for kind in PICTURES:
        path = Path(folder) / f'{number}{kind}.png'
        if ours(path):
            try:
                path.unlink()
            except OSError:
                pass
