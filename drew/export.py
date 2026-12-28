# SPDX-FileCopyrightText: 2026 Kreuder <mk@singular.de>
# SPDX-License-Identifier: GPL-3.0-only

"""Turn a Document into image bytes or a file."""

import os
import sys
from datetime import datetime
from pathlib import Path

import cairo
import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, GObject

from drew.filters import scale_surface
from drew.render import render

#: Pixbuf writer name and file extension per supported output format.
FORMATS = {
    "png": ("png", ".png"),
    "jpeg": ("jpeg", ".jpg"),
}


def render_to_pixbuf(doc, fmt="png"):
    x, y, width, height = doc.output_bounds()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    # The crop frame, if any, becomes the origin.
    cr.translate(-x, -y)
    render(cr, doc)
    surface.flush()
    # Resize the finished picture, so annotations keep their proportions.
    size = doc.output_size()
    if size != (width, height):
        width, height = size
        surface = scale_surface(surface, width, height)
    if fmt == "jpeg":
        surface = _flatten(surface)
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, width, height)


def _flatten(source):
    """`source` on white, without alpha: JPEG has none, and the encoder
    rejects RGBA input outright. From an opaque surface
    pixbuf_get_from_surface produces an RGB pixbuf."""
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, source.get_width(),
                                 source.get_height())
    cr = cairo.Context(surface)
    cr.set_source_rgb(1, 1, 1)
    cr.paint()
    cr.set_source_surface(source, 0, 0)
    cr.paint()
    surface.flush()
    return surface


def copy_to_clipboard(doc, clipboard):
    """Put the rendered image on the clipboard.

    The value must be typed as GdkTexture, not the concrete GdkMemoryTexture
    it actually is: GTK finds its PNG/TIFF/JPEG serializers by exact GType,
    and with the subclass it finds none and offers nothing to the compositor.
    """
    texture = Gdk.Texture.new_for_pixbuf(render_to_pixbuf(doc))
    value = GObject.Value(Gdk.Texture, texture)
    clipboard.set_content(Gdk.ContentProvider.new_for_value(value))


def format_for_path(path):
    """Pick the output format from a filename; PNG unless told otherwise."""
    suffix = Path(path).suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        return "jpeg"
    return "png"


def save_to_file(doc, path, fmt=None):
    fmt = fmt or format_for_path(path)
    pixbuf = render_to_pixbuf(doc, fmt)
    pixbuf.savev(str(path), FORMATS[fmt][0], [], [])


def save_to_stdout(doc, fmt="png"):
    pixbuf = render_to_pixbuf(doc, fmt)
    ok, data = pixbuf.save_to_bufferv(FORMATS[fmt][0], [], [])
    if not ok:
        raise RuntimeError("encoding failed")
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def pictures_dir():
    pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES)
    return Path(pictures) if pictures else Path.home()


def default_save_dir(settings):
    """The permanent folder: the preference, else Pictures."""
    return Path(settings.get("save_dir") or pictures_dir())


def _temp_file():
    # XDG_RUNTIME_DIR is per login session and cleared at logout or reboot,
    # which is exactly how long a temporary folder should last. Every Drew
    # launch is its own process, so the override has to live outside one.
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return Path(runtime) / "drew" / "save-dir" if runtime else None


def temp_save_dir():
    """The temporary save folder if one is set and still exists, else None."""
    path = _temp_file()
    try:
        folder = Path(path.read_text().strip()) if path else None
    except (OSError, ValueError):
        return None
    return folder if folder and folder.is_dir() else None


def set_temp_save_dir(folder):
    """Set the temporary folder, or clear it with None."""
    path = _temp_file()
    if path is None:
        return
    if folder is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(folder))


def save_dir(settings):
    """Where Save writes now: the temporary folder, else the permanent one."""
    return temp_save_dir() or default_save_dir(settings)


def default_name(settings, fmt="png"):
    """<prefix>-YYYYMMDD-HHMMSS.png"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{settings.get('filename_prefix')}-{stamp}{FORMATS[fmt][1]}"


def default_save_path(settings, fmt="png"):
    """The default name in the save folder — never collides with the input."""
    return save_dir(settings) / default_name(settings, fmt)
