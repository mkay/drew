# SPDX-FileCopyrightText: 2026 Kreuder <mk@singular.de>
# SPDX-License-Identifier: GPL-3.0-only

"""Output sizes: "50%", "600w", "800h" or "1200x800".

A size is kept as its canonical string, so it can be a menu action's state
as it is. The empty string means the image's own size. Every size keeps
the aspect ratio; "1200x800" fits the image inside that box.
"""

import re

#: Longest side ever written, so a slip like "6000%" can't exhaust memory.
MAX_SIDE = 16384

_FORMS = (
    (re.compile(r"0*([1-9]\d*)%"), "{}%"),
    (re.compile(r"0*([1-9]\d*)(?:w|x)?"), "{}w"),
    (re.compile(r"(?:x0*([1-9]\d*)|0*([1-9]\d*)h)"), "{}h"),
    (re.compile(r"0*([1-9]\d*)x0*([1-9]\d*)"), "{}x{}"),
)


def parse(text):
    """The canonical form of what was typed, or None if it is not a size.
    A bare number is a width."""
    text = re.sub(r"\s+|px", "", text.lower()).replace("×", "x")
    # Nine digits are plenty, and keep the arithmetic within a float.
    if len(text) > 20 or re.search(r"\d{10}", text):
        return None
    for pattern, form in _FORMS:
        match = pattern.fullmatch(text)
        if match:
            return form.format(*(g for g in match.groups() if g))
    return None


def apply(size, width, height):
    """(width, height) in whole pixels after resizing to a canonical size."""
    if not size:
        return width, height
    if size.endswith("%"):
        scale = int(size[:-1]) / 100
    elif size.endswith("w"):
        scale = int(size[:-1]) / width
    elif size.endswith("h"):
        scale = int(size[:-1]) / height
    else:
        box_w, box_h = map(int, size.split("x"))
        scale = min(box_w / width, box_h / height)
    if scale > 1:
        # Only enlarging is capped; an image that is already bigger stays so.
        scale = max(1, min(scale, MAX_SIDE / max(width, height)))
    return max(1, round(width * scale)), max(1, round(height * scale))
