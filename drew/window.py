# SPDX-FileCopyrightText: 2026 Kreuder <mk@singular.de>
# SPDX-License-Identifier: GPL-3.0-only

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from drew import APP_NAME
from drew.i18n import _
from drew import export, resize, scripts
from drew.canvas import MARGIN, Canvas
from drew.document import Document
from drew.model import Crop
from drew.pin import pin_document
from drew.preferences import PreferencesDialog
from drew.stylebox import StyleButton
from drew.tools import TOOLS as TOOL_CLASSES

#: Tool name, icon, tooltip — in toolbar order.
TOOLS = [
    ("select", "drew-tool-select-symbolic", _("Select (V)")),
    ("arrow", "drew-tool-arrow-symbolic", _("Arrow (A)")),
    ("line", "drew-tool-line-symbolic", _("Line (L)")),
    ("rect", "drew-tool-rect-symbolic", _("Rectangle (R)")),
    ("ellipse", "drew-tool-ellipse-symbolic", _("Ellipse (E)")),
    ("text", "drew-tool-text-symbolic", _("Text (T)")),
    ("marker", "drew-tool-marker-symbolic", _("Numbered Marker (M)")),
    ("highlighter", "drew-tool-highlighter-symbolic", _("Highlighter (H)")),
    ("spotlight", "drew-tool-spotlight-symbolic", _("Spotlight (S)")),
    ("blur", "drew-tool-blur-symbolic", _("Blur (B)")),
    ("pixelate", "drew-tool-pixelate-symbolic", _("Pixelate (P)")),
    ("crop", "drew-tool-crop-symbolic", _("Crop (C)")),
]

#: Height of the header bar, for sizing the window to the image.
HEADER_HEIGHT = 47
#: Below this width the tools leave the header bar for a bar of their own.
NARROW_WIDTH = 760
#: …plus this much while the header also shows the output size.
SIZE_BADGE_WIDTH = 140
#: The window never opens smaller than this, however tiny the image.
MIN_WIDTH, MIN_HEIGHT = 640, 400
#: …nor larger than this share of the monitor.
MAX_SHARE = 0.9


class Window(Adw.ApplicationWindow):
    def __init__(self, app, doc=None, output=None):
        super().__init__(application=app,
                         default_width=MIN_WIDTH, default_height=MIN_HEIGHT)
        self.doc = None
        self.settings = app.settings
        #: Path from `-o`, "-" for stdout, or None → ask / timestamped file.
        self.output = output
        self._last_saved = None

        # No title widget: the header is for tools and actions, and on a
        # small screenshot the title would only squeeze them.
        header = Adw.HeaderBar(show_title=False)

        self._tools = Adw.ToggleGroup(valign=Gtk.Align.CENTER)
        self._tools.add_css_class("flat")
        for name, icon, tooltip in TOOLS:
            self._tools.add(Adw.Toggle(name=name, icon_name=icon,
                                       tooltip=tooltip))
        self._tools.connect("notify::active-name", self._on_toggle_changed)
        # Tools and style travel together between header and bottom bar.
        self._toolbox = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self._toolbox.append(self._tools)
        header.pack_start(self._toolbox)


        # The main click saves; the arrow offers the "and then" variants.
        save_menu = Gio.Menu()
        then = Gio.Menu()
        then.append(_("Save and Show in Folder"), "win.save-show")
        then.append(_("Save and Copy Path"), "win.save-copy-path")
        save_menu.append_section(None, then)
        self._folder_section = Gio.Menu()
        save_menu.append_section(None, self._folder_section)
        self._save_button = save_button = Adw.SplitButton(icon_name="drew-save-symbolic",
                                      tooltip_text=_("Save (Ctrl+S)"),
                                      menu_model=save_menu)
        save_button.add_css_class("suggested-action")
        save_button.set_action_name("win.save")
        header.pack_end(save_button)
        # Shown only while a temporary save folder is in effect.
        self._folder_badge = Gtk.Image(icon_name="drew-folder-symbolic",
                                       valign=Gtk.Align.CENTER)
        self._folder_badge.add_css_class("accent")
        header.pack_end(self._folder_badge)
        # Shown only while a resize is in effect; the canvas doesn't show it.
        self._size_badge = Gtk.Button(
            valign=Gtk.Align.CENTER, visible=False,
            tooltip_text=_("Output size — click to change"))
        self._size_badge.add_css_class("flat")
        self._size_badge.add_css_class("numeric")
        self._size_badge.set_action_name("win.resize-custom")
        header.pack_end(self._size_badge)
        self._update_save_folder()

        copy_button = Gtk.Button(icon_name="drew-copy-symbolic",
                                 tooltip_text=_("Copy to Clipboard (Ctrl+C)"))
        copy_button.set_action_name("win.copy")
        header.pack_end(copy_button)

        menu = Gio.Menu()
        file = Gio.Menu()
        file.append(_("Open…"), "win.open")
        file.append(_("Save As…"), "win.save-as")
        file.append(_("Save and Show in Folder"), "win.save-show")
        file.append(_("Save and Copy Path"), "win.save-copy-path")
        menu.append_section(None, file)
        sizes = Gio.Menu()
        presets = Gio.Menu()
        presets.append(_("Original Size"), "win.resize('')")
        for percent in (75, 50, 25):
            presets.append(f"{percent}%", f"win.resize('{percent}%')")
        for width in (1920, 1280, 800):
            presets.append(_("{width} px Wide").format(width=width),
                           f"win.resize('{width}w')")
        sizes.append_section(None, presets)
        custom = Gio.Menu()
        custom.append(_("Custom…"), "win.resize-custom")
        sizes.append_section(None, custom)
        output = Gio.Menu()
        output.append_submenu(_("Resize"), sizes)
        menu.append_section(None, output)
        pin = Gio.Menu()
        pin.append(_("Pin to Screen"), "win.pin")
        # Filled in when the menu opens, from what is in the folder then.
        self._script_names = None
        self._script_section = Gio.Menu()
        script_menu = Gio.Menu()
        script_menu.append_section(None, self._script_section)
        script_folder = Gio.Menu()
        script_folder.append(_("Open Scripts Folder"), "win.open-scripts")
        script_menu.append_section(None, script_folder)
        pin.append_submenu(_("Scripts"), script_menu)
        self._update_scripts()
        menu.append_section(None, pin)
        history = Gio.Menu()
        history.append(_("Undo"), "win.undo")
        history.append(_("Redo"), "win.redo")
        menu.append_section(None, history)
        order = Gio.Menu()
        order.append(_("Bring to Front"), "win.front")
        order.append(_("Raise"), "win.raise")
        order.append(_("Lower"), "win.lower")
        order.append(_("Send to Back"), "win.back")
        menu.append_section(None, order)
        zoom = Gio.Menu()
        zoom.append(_("Zoom In"), "win.zoom-in")
        zoom.append(_("Zoom Out"), "win.zoom-out")
        zoom.append(_("Actual Size"), "win.zoom-100")
        zoom.append(_("Fit to Window"), "win.zoom-fit")
        menu.append_section(None, zoom)
        settings = Gio.Menu()
        settings.append(_("Preferences"), "win.preferences")
        settings.append(_("About Drew"), "app.about")
        menu.append_section(None, settings)
        menu_button = Gtk.MenuButton(icon_name="drew-menu-symbolic",
                                     menu_model=menu, primary=True)
        menu_button.connect("notify::active", self._update_scripts)
        header.pack_end(menu_button)

        self.canvas = Canvas()
        self.canvas.connect("tool-request", lambda _c, name: self._set_tool(name))
        self.canvas.connect("selection-changed", self._on_selection_changed)
        self.canvas.connect("history-changed", self._on_history_changed)
        self.canvas.connect("zoom-changed", self._on_zoom_changed)

        self.canvas.style = self.settings.style()
        self._style = StyleButton(self.canvas.style)
        self._style.connect("style-changed", self._on_style_changed)
        self._toolbox.append(self._style)
        self._empty = Adw.StatusPage(
            icon_name="drew-image-symbolic",
            title=_("No Image"),
            description=_("Open an image, or pipe one in: grim - | drew -"),
        )
        self._stack = Gtk.Stack()
        self._stack.add_named(self._empty, "empty")
        scrolled = Gtk.ScrolledWindow(child=self.canvas,
                                      hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                      vscrollbar_policy=Gtk.PolicyType.AUTOMATIC)
        self._stack.add_named(scrolled, "canvas")

        self._toasts = Adw.ToastOverlay(child=self._stack)
        view = Adw.ToolbarView(content=self._toasts)
        view.add_top_bar(header)
        # Narrow windows: the tools get a bar of their own under the image.
        self._bottom = Gtk.CenterBox(margin_top=3, margin_bottom=3,
                                     visible=False)
        self._bottom.add_css_class("toolbar")
        view.add_bottom_bar(self._bottom)
        self.set_content(view)

        self._header = header
        self._breakpoint = breakpoint = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f"max-width: {NARROW_WIDTH}px"))
        breakpoint.connect("apply", lambda *_: self._place_tools(narrow=True))
        breakpoint.connect("unapply", lambda *_: self._place_tools(narrow=False))
        self.add_breakpoint(breakpoint)

        self._add_actions()
        self.set_document(doc)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)

    # ----------------------------------------------------------------- state

    def set_document(self, doc):
        self.doc = doc
        self.canvas.set_document(doc)
        has_doc = doc is not None
        self._stack.set_visible_child_name("canvas" if has_doc else "empty")
        for name in ("save", "save-as", "save-show", "save-copy-path",
                     "save-temp"):
            self.lookup_action(name).set_enabled(has_doc)
        self.lookup_action("copy").set_enabled(has_doc)
        self.lookup_action("pin").set_enabled(has_doc)
        self.lookup_action("run-script").set_enabled(has_doc)
        self.lookup_action("resize").set_enabled(has_doc)
        self.lookup_action("resize-custom").set_enabled(has_doc)
        # Each image starts at its own size.
        self._set_resize(doc.resize if has_doc else "")
        for name in ("zoom-in", "zoom-out", "zoom-100", "zoom-fit"):
            self.lookup_action(name).set_enabled(has_doc)
        self._tools.set_sensitive(has_doc)
        self._style.set_sensitive(has_doc)
        if has_doc:
            self.set_title(doc.display_name or APP_NAME)
            self._size_to(doc)
        else:
            self.set_title(APP_NAME)

    def _place_tools(self, narrow):
        parent = self._toolbox.get_parent()
        if narrow and parent is not self._bottom:
            self._header.remove(self._toolbox)
            self._bottom.set_center_widget(self._toolbox)
            self._bottom.set_visible(True)
        elif not narrow and parent is not self._header:
            self._bottom.set_center_widget(None)
            self._bottom.set_visible(False)
            self._header.pack_start(self._toolbox)

    def _size_to(self, doc):
        """Open at the image's own size, so it is shown 1:1 without letterbox.

        Capped to a share of the monitor, and floored so a tiny crop still
        gets a usable window.
        """
        cap_w, cap_h = 10_000, 10_000
        monitors = Gdk.Display.get_default().get_monitors()
        if monitors.get_n_items():
            geometry = monitors.get_item(0).get_geometry()
            cap_w, cap_h = geometry.width * MAX_SHARE, geometry.height * MAX_SHARE
        width = doc.width + 2 * MARGIN
        height = doc.height + 2 * MARGIN + HEADER_HEIGHT
        self.set_default_size(int(max(MIN_WIDTH, min(cap_w, width))),
                              int(max(MIN_HEIGHT, min(cap_h, height))))

    def _toast(self, text):
        self._toasts.add_toast(Adw.Toast(title=text))

    # --------------------------------------------------------------- actions

    def _add_actions(self):
        for name, handler in (
            ("open", self._on_open),
            ("save", self._on_save),
            ("save-as", self._on_save_as),
            ("save-temp", self._on_save_temp),
            ("save-temp-reset", self._on_reset_save_folder),
            ("save-show", lambda *_: self._on_save(after=self._show_in_folder)),
            ("save-copy-path", lambda *_: self._on_save(after=self._copy_path)),
            ("show-saved", lambda *_: self._show_in_folder(self._last_saved)),
            ("preferences", self._on_preferences),
            ("copy", self._on_copy),
            ("pin", self._on_pin),
            ("resize-custom", self._on_resize_custom),
            ("open-scripts", self._on_open_scripts),
            ("undo", lambda *_: self.canvas.undo()),
            ("redo", lambda *_: self.canvas.redo()),
            ("zoom-in", lambda *_: self.canvas.zoom_by(1.25)),
            ("zoom-out", lambda *_: self.canvas.zoom_by(1 / 1.25)),
            ("zoom-100", lambda *_: self.canvas.set_zoom(1.0)),
            ("zoom-fit", lambda *_: self.canvas.set_zoom(None)),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)

        tool = Gio.SimpleAction.new_stateful(
            "tool", GLib.VariantType("s"), GLib.Variant("s", "select"))
        tool.connect("change-state", self._on_tool_action)
        self.add_action(tool)

        script = Gio.SimpleAction.new("run-script", GLib.VariantType("s"))
        script.connect("activate", self._on_run_script)
        self.add_action(script)

        size = Gio.SimpleAction.new_stateful(
            "resize", GLib.VariantType("s"), GLib.Variant("s", ""))
        size.connect("change-state",
                     lambda _a, value: self._set_resize(value.get_string()))
        self.add_action(size)

        delete = Gio.SimpleAction.new("delete", None)
        delete.connect("activate", lambda *_: self.canvas.delete_selection())
        delete.set_enabled(False)
        self.add_action(delete)

        duplicate = Gio.SimpleAction.new("duplicate", None)
        duplicate.connect("activate",
                          lambda *_: self.canvas.duplicate_selection())
        duplicate.set_enabled(False)
        self.add_action(duplicate)

        for name in ("raise", "lower", "front", "back"):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate",
                           lambda _a, _p, where=name: self.canvas.restack_selection(where))
            action.set_enabled(False)
            self.add_action(action)

    # Three things track the active tool — the action (for accelerators),
    # the toggle group (for the toolbar), the canvas (for behaviour). The
    # action is the source of truth; the others follow it.
    def _set_tool(self, name):
        self.lookup_action("tool").change_state(GLib.Variant("s", name))

    def _on_tool_action(self, action, value):
        if action.get_state() == value:
            return
        action.set_state(value)
        name = value.get_string()
        self._tools.set_active_name(name)
        self.canvas.set_tool(name)
        self._show_style_context()

    def _on_toggle_changed(self, group, _pspec):
        self._set_tool(group.get_active_name())

    def _on_style_changed(self, _button, key, value):
        self.canvas.apply_style(**{key: value})
        # What was picked last is the default next time.
        self.settings.save_style(self.canvas.style)

    def _on_selection_changed(self, canvas):
        selected = canvas.selection is not None
        for name in ("delete", "raise", "lower", "front", "back"):
            self.lookup_action(name).set_enabled(selected)
        self.lookup_action("duplicate").set_enabled(
            selected and not isinstance(canvas.selection, Crop))
        self._show_style_context()

    def _show_style_context(self):
        """The popover offers what the selection uses — or, with nothing
        selected, what the active tool is about to draw."""
        selection = self.canvas.selection
        if selection is not None:
            props, style = selection.props(), selection.style
        else:
            shape = TOOL_CLASSES[self.lookup_action("tool").get_state().get_string()].shape
            props = shape.props() if shape else ("stroke", "width", "fill")
            style = self.canvas.style
        # Nothing to adjust (the crop frame): no button rather than an
        # empty popover.
        self._style.set_visible(bool(props))
        self._style.show_for(props, style)

    def _on_history_changed(self, canvas):
        self.lookup_action("undo").set_enabled(canvas.history.can_undo)
        self.lookup_action("redo").set_enabled(canvas.history.can_redo)
        # Cropping changes what the resize works out to.
        self._update_size_badge()

    # ---------------------------------------------------------------- resize

    def _set_resize(self, size):
        self.lookup_action("resize").set_state(GLib.Variant("s", size))
        if self.doc is not None:
            self.doc.resize = size
        self._update_size_badge()

    def _update_size_badge(self):
        active = self.doc is not None and bool(self.doc.resize)
        if active:
            width, height = self.doc.output_size()
            self._size_badge.set_label(f"→ {width} × {height}")
        if active == self._size_badge.get_visible():
            return
        self._size_badge.set_visible(active)
        limit = NARROW_WIDTH + (SIZE_BADGE_WIDTH if active else 0)
        self._breakpoint.set_condition(
            Adw.BreakpointCondition.parse(f"max-width: {limit}px"))

    def _on_resize_custom(self, *_args):
        entry = Gtk.Entry(text=self.doc.resize, activates_default=True,
                          placeholder_text="600w, 800h, 20%, 1200x800")
        preview = Gtk.Label()
        preview.add_css_class("dim-label")
        preview.add_css_class("numeric")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(entry)
        box.append(preview)
        dialog = Adw.AlertDialog(
            heading=_("Resize"),
            body=_("Width (600w), height (800h), percentage (20%) or a box to fit into (1200x800). Applied when saving, copying or pinning."),
            extra_child=box, default_response="resize", close_response="cancel")
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("resize", _("Resize"))
        dialog.set_response_appearance("resize",
                                       Adw.ResponseAppearance.SUGGESTED)

        def on_changed(*_args):
            # Empty means no resize, so clearing the field is a way back.
            text = entry.get_text().strip()
            size = resize.parse(text) if text else ""
            dialog.set_response_enabled("resize", size is not None)
            if size is None:
                preview.set_label(_("Not a size"))
                return
            old_w, old_h = self.doc.output_size("")
            new_w, new_h = self.doc.output_size(size)
            preview.set_label(f"{old_w} × {old_h} → {new_w} × {new_h}")

        def on_response(_dialog, response):
            if response == "resize":
                self._set_resize(resize.parse(entry.get_text()) or "")

        entry.connect("changed", on_changed)
        dialog.connect("response", on_response)
        on_changed()
        dialog.set_focus(entry)
        dialog.present(self)

    # --------------------------------------------------------------- scripts

    def _update_scripts(self, *_args):
        names = scripts.names(self.settings)
        if names == self._script_names:
            return
        self._script_names = names
        self._script_section.remove_all()
        for name in names:
            # A single underscore would be taken for a mnemonic.
            item = Gio.MenuItem.new(name.replace("_", "__"), None)
            item.set_action_and_target_value("win.run-script",
                                             GLib.Variant("s", name))
            self._script_section.append_item(item)

    def _on_run_script(self, _action, target):
        name = target.get_string()

        def failed(message):
            text = _("{script} failed: {error}") if message \
                else _("{script} failed")
            # Not ours to trust as markup.
            self._toasts.add_toast(Adw.Toast(
                title=text.format(script=name, error=message),
                use_markup=False))

        try:
            scripts.run(self.settings, self.doc, name, failed)
        except (GLib.Error, OSError) as e:
            failed(getattr(e, "message", None) or str(e))

    def _on_open_scripts(self, *_args):
        folder = scripts.folder(self.settings)
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._toast(_("Could not open folder: {error}").format(error=e))
            return
        launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(folder)))
        launcher.launch(self, None, self._on_scripts_opened)

    def _on_scripts_opened(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as e:
            self._toast(_("Could not open folder: {error}").format(error=e.message))

    def _on_zoom_changed(self, _canvas, zoom):
        if self.doc is None:
            return
        name = self.doc.display_name or APP_NAME
        self.set_title(f"{name} · {zoom:.0%}" if zoom else name)

    def _on_copy(self, *_args):
        export.copy_to_clipboard(self.doc, self.get_clipboard())
        self._toast(_("Copied to clipboard"))

    def _on_pin(self, *_args):
        pin_document(self.get_application(), self.doc, near=self)
        self._toast(_("Pinned — drag to move, scroll for opacity, Esc closes"))

    def _on_preferences(self, *_args):
        PreferencesDialog(self.settings).present(self)

    def _on_key(self, _controller, keyval, _keycode, state):
        # Keys a dialog's entry leaves over (Up, Down) aren't for the canvas.
        if self.doc is None or self.get_visible_dialog() is not None:
            return False
        step = 10 if state & Gdk.ModifierType.SHIFT_MASK else 1
        nudge = {
            Gdk.KEY_Left: (-step, 0), Gdk.KEY_Right: (step, 0),
            Gdk.KEY_Up: (0, -step), Gdk.KEY_Down: (0, step),
        }.get(keyval)
        if nudge and self.canvas.selection is not None:
            self.canvas.nudge_selection(*nudge)
            return True
        if keyval == Gdk.KEY_Escape and self.canvas.selection is not None:
            self.canvas.select(None)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.canvas.framing():
            self.canvas.apply_crop()
            return True
        return False

    def _on_open(self, *_args):
        dialog = Gtk.FileDialog(title=_("Open Image"))
        images = Gtk.FileFilter(name=_("Images"))
        images.add_mime_type("image/*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(images)
        dialog.set_filters(filters)
        dialog.open(self, None, self._on_open_done)

    def _on_open_done(self, dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return  # cancelled
        try:
            self.set_document(Document.from_path(file.get_path()))
        except GLib.Error as e:
            self._toast(_("Could not open image: {error}").format(error=e.message))

    def _on_save(self, *_args, after=None):
        if self.output == "-":
            # stdout is a one-shot sink: write and leave, like a pipe expects.
            export.save_to_stdout(self.doc)
            self.close()
            return
        path = self.output or export.default_save_path(self.settings)
        if self._save_to(path) and after:
            after(path)

    def _update_save_folder(self):
        """Keep the Save menu, tooltip and badge in step with the temporary folder."""
        temp = export.temp_save_dir()
        self._folder_section.remove_all()
        self._folder_section.append(_("Save to Temp Folder"), "win.save-temp")
        if temp:
            self._folder_section.append(_("Reset to Default Folder"),
                                        "win.save-temp-reset")
            self._save_button.set_tooltip_text(
                _("Save to {folder} (Ctrl+S)").format(folder=temp))
        else:
            self._save_button.set_tooltip_text(_("Save (Ctrl+S)"))
        self._folder_badge.set_visible(bool(temp))
        self._folder_badge.set_tooltip_text(
            _("Saving to {folder}").format(folder=temp) if temp else None)

    def _on_save_temp(self, *_args):
        # Already set: it is just a Save. Otherwise pick the folder first.
        if export.temp_save_dir():
            self._on_save()
            return
        dialog = Gtk.FileDialog(title=_("Save to Temp Folder"))
        dialog.set_initial_folder(
            Gio.File.new_for_path(str(export.save_dir(self.settings))))
        dialog.select_folder(self, None, self._on_temp_folder_picked)

    def _on_temp_folder_picked(self, dialog, result):
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return  # cancelled
        export.set_temp_save_dir(folder.get_path())
        self._update_save_folder()
        self._on_save()

    def _on_reset_save_folder(self, *_args):
        export.set_temp_save_dir(None)
        self._update_save_folder()

    def _on_save_as(self, *_args):
        dialog = Gtk.FileDialog(title=_("Save Image"))
        initial = self.output if self.output and self.output != "-" \
            else export.default_save_path(self.settings)
        dialog.set_initial_file(Gio.File.new_for_path(str(initial)))
        dialog.save(self, None, self._on_save_as_done)

    def _on_save_as_done(self, dialog, result):
        try:
            file = dialog.save_finish(result)
        except GLib.Error:
            return  # cancelled
        path = file.get_path()
        if self._save_to(path):
            # Subsequent Ctrl+S goes to the same place.
            self.output = path

    def _save_to(self, path):
        try:
            export.save_to_file(self.doc, path)
        except GLib.Error as e:
            self._toast(_("Could not save: {error}").format(error=e.message))
            return False
        self._last_saved = str(path)
        toast = Adw.Toast(title=_("Saved to {path}").format(path=path),
                          button_label=_("Show in Folder"),
                          action_name="win.show-saved")
        self._toasts.add_toast(toast)
        return True

    def _show_in_folder(self, path):
        # OpenURI portal: the file manager opens with the file selected.
        launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(path)))
        launcher.open_containing_folder(self, None, self._on_folder_opened)

    def _on_folder_opened(self, launcher, result):
        try:
            launcher.open_containing_folder_finish(result)
        except GLib.Error as e:
            self._toast(_("Could not open folder: {error}").format(error=e.message))

    def _copy_path(self, path):
        self.get_clipboard().set_content(
            Gdk.ContentProvider.new_for_value(str(path)))
        self._toast(_("Path copied to clipboard"))
