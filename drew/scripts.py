# SPDX-FileCopyrightText: 2026 Kreuder <mk@singular.de>
# SPDX-License-Identifier: GPL-3.0-only

"""User scripts: every executable in the scripts folder can be run on the
finished image, whose path it gets as its only argument.

The image is not deleted when the script exits: it may have handed the file
to a program that is still loading it, and Drew may be gone by then anyway.
Instead each run first clears out what earlier ones left behind.
"""

import os
import shutil
import tempfile
import time
from pathlib import Path

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from drew import export

#: Images from earlier runs are kept this long, in seconds.
KEEP = 60 * 60


def folder(settings):
    return settings.path.parent / "scripts"


def names(settings):
    """File names of the runnable scripts, sorted as a person would."""
    try:
        found = [p.name for p in folder(settings).iterdir()
                 if not p.name.startswith(".") and p.is_file()
                 and os.access(p, os.X_OK) and _is_utf8(p.name)]
    except OSError:
        return []
    return sorted(found, key=str.casefold)


def run(settings, doc, name, on_failed):
    """Start script `name` on the rendered document and return at once.

    Raises GLib.Error or OSError if it can't be started; calls
    `on_failed(message)` if it later exits with an error, with the last
    line it wrote to stderr (or "").
    """
    root = _output_root()
    _sweep(root)
    # A folder per run: the file name is the script's to use, say in a URL,
    # so it can't carry anything to keep two runs apart.
    directory = Path(tempfile.mkdtemp(dir=root))
    image = directory / export.default_name(settings)
    export.save_to_file(doc, image)

    # stdout may be where Drew's own image goes (-o -), so keep scripts off
    # it. stderr goes to a file, not a pipe: a pipe would break when Drew is
    # closed first, and stay open for as long as any background child.
    errors = directory / "stderr"
    launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_SILENCE)
    launcher.set_stderr_file_path(str(errors))
    process = launcher.spawnv([str(folder(settings) / name), str(image)])

    def on_exit(process, result):
        try:
            process.wait_check_finish(result)
        except GLib.Error:
            on_failed(_last_line(errors))

    process.wait_check_async(None, on_exit)


def _output_root():
    # Its own folder, so the sweep can't touch anything else of Drew's.
    root = Path(GLib.get_user_runtime_dir()) / "drew" / "scripts"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def _sweep(root):
    limit = time.time() - KEEP
    for directory in root.iterdir():
        try:
            if directory.stat().st_mtime < limit:
                shutil.rmtree(directory, ignore_errors=True)
        except OSError:
            pass  # another Drew got there first


def _last_line(path):
    try:
        lines = path.read_text(errors="replace").split("\n")
    except OSError:
        return ""
    return next((line.strip() for line in reversed(lines) if line.strip()), "")


def _is_utf8(name):
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True
