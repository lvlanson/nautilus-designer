#!/usr/bin/env python3
"""Nautilus Designer: click together a look for GNOME Files, with live preview.

Apply writes a marked block into ~/.config/gtk-4.0/gtk.css, scoped to Nautilus
windows, and sets a few GNOME settings. "Restore original" undoes all of it.
"""
import base64
import colorsys
import functools
import json
import os
import random
import re
import shutil
import signal
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

CONFIG_HOME = Path(GLib.get_user_config_dir())
GTK_CSS = CONFIG_HOME / "gtk-4.0" / "gtk.css"
STATE_FILE = CONFIG_HOME / "nautilus-designer" / "config.json"
CACHE = Path(GLib.get_user_cache_dir()) / "nautilus-designer"
ICON_THEME = "NautilusDesigner"
ICON_THEME_DIR = Path(GLib.get_user_data_dir()) / "icons" / ICON_THEME
ADWAITA_PLACES = Path("/usr/share/icons/Adwaita/scalable/places")
BEGIN = "/* >>> nautilus-designer >>> (managed, do not edit) */"
END = "/* <<< nautilus-designer <<< */"

HYPR_DIR = CONFIG_HOME / "hypr"
HYPR_MAIN = HYPR_DIR / "hyprland.lua"
HYPR_RULE = HYPR_DIR / "nautilus-designer.lua"
HYPR_BLOCK = ('-- >>> nautilus-designer >>>\nrequire("nautilus-designer")\n'
              '-- <<< nautilus-designer <<<\n')

# None means "leave Nautilus' own value alone".
DEFAULTS = {
    "accent": None, "content": None, "sidebar": None, "header": None,
    "text": None, "folder": None,
    "content_opacity": 100, "sidebar_opacity": 100, "blur": False, "xray": False, "surface": "none",
    "effect": "none",
    "image": None, "image_dim": 50,
    "item_radius": 12, "sidebar_radius": 9, "sidebar_height": 36,
    "grid_spacing": 6, "list_padding": 6,
    "selection": "default", "pathbar_pill": True,
    "font": None, "font_size": 11,
}
# Options of Hyprland's blur effects, as "blur:<path below decoration.blur>".
# Numbers: (title, lowest, highest, decimals, unit, hint); colors: (title, hint)
SHARED_BLUR = {
    "blur:size": ("Blur size", 0, 100, 0, "px", "Lower keeps the effect crisp"),
    "blur:passes": ("Blur passes", 0, 10, 0, "", "More is smoother, but uses more GPU"),
    "blur:noise": ("Noise", 0, 1, 4, "", ""),
    "blur:contrast": ("Contrast", 0, 2, 2, "", ""),
    "blur:brightness": ("Brightness", 0, 2, 2, "", ""),
    "blur:vibrancy": ("Vibrancy", 0, 1, 2, "", "Stronger background colors"),
    "blur:vibrancy_darkness": ("Vibrancy in dark areas", 0, 1, 2, "", ""),
}
GLASS = {
    "blur:glass:refraction": ("Glass refraction", 0, 20, 0, "px", "Shared by the glass effects"),
    "blur:glass:size": ("Glass pattern size", 4, 512, 0, "px", "Shared by the glass effects"),
    "blur:glass:roughness": ("Glass roughness", 0, 1, 2, "", "Shared by the glass effects"),
}
EFFECT_OPTIONS = {
    "kawase": {},
    "frost": GLASS,
    "prism": GLASS,
    "acrylic": {
        "blur:acrylic:refraction": ("Edge refraction", 0, 48, 0, "px", ""),
        "blur:acrylic:bulb": ("Curved edge width", 4, 256, 0, "px", ""),
        "blur:acrylic:clarity": ("Clarity", 0, 1, 2, "", "Higher shows a sharper background"),
        "blur:acrylic:aberration": ("Color fringes", 0, .25, 3, "", ""),
        "blur:acrylic:tint": ("Tint", "Its opacity sets the strength"),
    },
    "haze": {
        "blur:haze:intensity": ("Sheen", 0, 1, 2, "", ""),
        "blur:haze:iridescence": ("Color shift", 0, 1, 2, "", ""),
    },
    "aurora": {
        "blur:aurora:speed": ("Speed", 0, 10, 2, "", "0 stops the animation"),
        "blur:aurora:intensity": ("Intensity", 0, 1, 2, "", ""),
        "blur:aurora:color1": ("First color", "Its opacity sets the strength"),
        "blur:aurora:color2": ("Second color", "Its opacity sets the strength"),
        **GLASS,
    },
    "drops": {"blur:drops:speed": ("Speed", 0, 10, 2, "", "0 stops the animation"), **GLASS},
    "water": {
        "blur:water:strength": ("Strength", 0, 32, 0, "px", "Ripples start when you click or drag"),
        "blur:water:radius": ("Pointer radius", 1, 1000, 0, "px", "Large values flatten the ripples"),
        "blur:water:speed": ("Speed", 0, 10, 2, "", ""),
        "blur:water:damping": ("Damping", 0, 1, 2, "", "Higher lets ripples last longer"),
        "blur:water:duration": ("Longest duration", .5, 60, 1, "s", ""),
    },
    "ripple": {
        "blur:ripple:strength": ("Strength", 0, 32, 0, "px", "Ripples start when you click"),
        "blur:ripple:radius": ("Largest radius", 1, 1000, 0, "px", ""),
        "blur:ripple:width": ("Wave width", 1, 200, 0, "px", ""),
        "blur:ripple:duration": ("Duration", .05, 5, 2, "s", ""),
    },
    "heat_shimmer": {
        "blur:heat_shimmer:speed": ("Speed", 0, 10, 2, "", "0 stops the animation"), **GLASS},
    "fluid_jar": {
        "blur:fluid_jar:color": ("Fluid color", ""),
        "blur:fluid_jar:fill_amount": ("Fill amount", 0, 1, 2, "", ""),
        "blur:fluid_jar:speed": ("Speed", 0, 10, 2, "", ""),
        "blur:fluid_jar:mass": ("Mass", .1, 10, 1, "", "Higher reacts more slowly"),
        "blur:fluid_jar:turbulence": ("Turbulence", 0, 5, 2, "", ""),
        "blur:fluid_jar:distortion": ("Distortion", 0, 10, 1, "", ""),
        "blur:fluid_jar:precision": ("Precision", .5, 8, 1, "x", "Above 2 uses much more GPU"),
    },
}
# Every option once, effect-specific ones first
BLUR_OPTIONS = {key: option for options in (*EFFECT_OPTIONS.values(), SHARED_BLUR)
                for key, option in options.items()}
BLUR_COLORS = {key for key, option in BLUR_OPTIONS.items() if len(option) == 2}
DEFAULTS.update(dict.fromkeys(BLUR_OPTIONS))

# Stored in GSettings rather than CSS: key -> (schema, gsettings key)
GSETTINGS = {
    "viewer": ("org.gnome.nautilus.preferences", "default-folder-viewer"),
    "zoom": ("org.gnome.nautilus.icon-view", "default-zoom-level"),
    "click": ("org.gnome.nautilus.preferences", "click-policy"),
    "hidden": ("org.gnome.nautilus.preferences", "show-hidden-files"),
    "icons": ("org.gnome.desktop.interface", "icon-theme"),
}
ZOOM = {"small": 48, "small-plus": 64, "medium": 96, "large": 168, "extra-large": 256}


def palette(content, sidebar, header, text, accent, folder, **extra):
    return dict(content=content, sidebar=sidebar, header=header, text=text,
                accent=accent, folder=folder, **extra)


PRESETS = {
    "Default": {},
    "Nord": palette("#2e3440", "#272c36", "#2e3440", "#eceff4", "#88c0d0", "#81a1c1"),
    "Catppuccin": palette("#1e1e2e", "#181825", "#1e1e2e", "#cdd6f4", "#cba6f7", "#cba6f7",
                          item_radius=16, sidebar_radius=12),
    "Gruvbox": palette("#282828", "#1d2021", "#282828", "#ebdbb2", "#fe8019", "#d79921",
                       item_radius=4, sidebar_radius=4),
    "Dracula": palette("#282a36", "#21222c", "#282a36", "#f8f8f2", "#ff79c6", "#bd93f9"),
    "Forest": palette("#1f2a24", "#18211c", "#1f2a24", "#dfe8e0", "#8fbf7f", "#8fbf7f",
                      item_radius=18, sidebar_radius=18),
    "Glass": palette("#14161c", "#14161c", None, "#ffffff", "#7cc4ff", "#9ec9f0",
                     content_opacity=55, sidebar_opacity=35, blur=True, item_radius=16,
                     sidebar_radius=14),
    "Frosted": palette("#1b1c20", "#1b1c20", None, "#f2f3f5", "#63d0df", "#8fb8c9",
                       content_opacity=78, sidebar_opacity=66, blur=True, surface="frosted",
                       item_radius=10, sidebar_radius=8),
    "Frosted light": palette("#f4f5f7", "#e9ebee", None, "#1d1f23", "#00687a", "#7fb0c4",
                             content_opacity=78, sidebar_opacity=66, blur=True,
                             surface="frosted", item_radius=10, sidebar_radius=8),
    "Clear glass": palette("#10141a", "#10141a", None, "#ffffff", "#9fdcff", "#b9d8ee",
                           content_opacity=24, sidebar_opacity=14, blur=True, surface="glass",
                           item_radius=18, sidebar_radius=16, selection="outline"),
    "Smoked glass": palette("#08080a", "#08080a", None, "#f5f5f7", "#d0d4dc", "#a9afba",
                            content_opacity=56, sidebar_opacity=44, blur=True, surface="glass",
                            item_radius=18, sidebar_radius=16),
    "Paper": palette("#fbf7ee", "#f0e9da", "#fbf7ee", "#3b352b", "#b4552d", "#d9a066",
                     item_radius=6, sidebar_radius=6, selection="outline"),
    "Terminal": palette("#0b0f0c", "#0b0f0c", "#0b0f0c", "#8df7a5", "#33d17a", "#33d17a",
                        item_radius=0, sidebar_radius=0, selection="outline",
                        sidebar_height=28, grid_spacing=2, font="Monospace", font_size=10,
                        pathbar_pill=False),
}


# ---------------------------------------------------------------- colours

def rgb(hex_color):
    return tuple(int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def to_hex(channels):
    return "#" + "".join(f"{round(max(0, min(1, c)) * 255):02x}" for c in channels)


def luminance(hex_color):
    lin = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb(hex_color)]
    return .2126 * lin[0] + .7152 * lin[1] + .0722 * lin[2]


def readable_on(hex_color):
    return "#1c1c1f" if luminance(hex_color) > .18 else "#ffffff"


def recolor_svg(svg, target):
    """Move the blues of an Adwaita folder onto target, keeping its shading."""
    _, base_l, base_s = colorsys.rgb_to_hls(*rgb("#a4caee"))
    th, tl, ts = colorsys.rgb_to_hls(*rgb(target))

    def swap(match):
        h, l, s = colorsys.rgb_to_hls(*rgb(match[0]))
        if not (.5 < h < .67 and s > .2):
            return match[0]
        return to_hex(colorsys.hls_to_rgb(th, min(.97, tl * l / base_l),
                                          min(1, ts * max(.8, min(1.2, s / base_s)))))

    return re.sub(r"#[0-9a-fA-F]{6}\b", swap, svg)


# ---------------------------------------------------------------- CSS

def css_string(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


@functools.cache
def grain():
    """A small tile of faint light and dark specks as a data: URI."""
    size, rng = 96, random.Random(7)
    raw = b"".join(b"\0" + bytes(v for _ in range(size) for v in (rng.choice((0, 255)),
                                                                 rng.randrange(13)))
                   for _ in range(size))

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 4, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode()


# Drawn inside the window, so these never affect other apps.
# surface -> (background layers as (image, size, repeat), edge highlight)
def surface_layers(surface):
    if surface == "frosted":
        return ([(f'url("{grain()}")', "96px 96px", "repeat"),
                 ("linear-gradient(to bottom, rgba(255,255,255,.07), rgba(255,255,255,.02))",
                  "100% 100%", "no-repeat")],
                "inset 0 0 0 1px rgba(255,255,255,.09)")
    if surface == "glass":
        return ([("linear-gradient(115deg, rgba(255,255,255,.20) 0%, rgba(255,255,255,.05) 22%, "
                  "rgba(255,255,255,0) 40%, rgba(255,255,255,0) 68%, rgba(255,255,255,.07) 86%, "
                  "rgba(255,255,255,.13) 100%)", "100% 100%", "no-repeat")],
                "inset 0 1px 0 0 rgba(255,255,255,.50), inset 1px 0 0 0 rgba(255,255,255,.22), "
                "inset 0 -1px 0 0 rgba(255,255,255,.14), inset 0 0 22px 0 rgba(255,255,255,.07)")
    return [], None


@functools.cache
def supports_blur():
    """Older GTK versions do not know backdrop-filter."""
    errors = []
    provider = Gtk.CssProvider()
    provider.connect("parsing-error", lambda *args: errors.append(args))
    provider.load_from_string("window { backdrop-filter: blur(20px); }")
    return not errors


def build_css(design, scope="window.view"):
    d = {**DEFAULTS, **design}
    out = []

    def rule(selectors, **props):
        sel = ",\n".join(f"{scope} {s}".strip() for s in selectors.split(","))
        body = "".join(f"  {k.replace('_', '-')}: {v};\n" for k, v in props.items())
        out.append(f"{sel} {{\n{body}}}")

    # Variables: everything libadwaita derives its colours from.
    variables = {}
    content, sidebar = d["content"], d["sidebar"]
    text = d["text"] or (readable_on(content) if content else None)
    side_text = d["text"] or (readable_on(sidebar) if sidebar else None)
    if content:
        for name in ("window", "view", "dialog", "popover", "headerbar"):
            variables[f"{name}-bg-color"] = content
        variables["headerbar-backdrop-color"] = content
    if d["header"]:
        variables["headerbar-bg-color"] = variables["headerbar-backdrop-color"] = d["header"]
    if sidebar:
        variables["sidebar-bg-color"] = variables["sidebar-backdrop-color"] = sidebar
    if text:
        for name in ("window", "view", "dialog", "popover", "headerbar"):
            variables[f"{name}-fg-color"] = text
    if side_text:
        variables["sidebar-fg-color"] = side_text
    if d["accent"]:
        variables["accent-bg-color"] = variables["accent-color"] = d["accent"]
        variables["accent-fg-color"] = readable_on(d["accent"])
    if variables:
        out.append(f"{scope} {{\n" + "".join(f"  --{k}: {v};\n" for k, v in variables.items()) + "}")
    if text:
        rule("", color=text)
        rule(".content-pane", color=text)
    if side_text:
        rule(".sidebar-pane,.overlay-pane", color=side_text)

    # Backgrounds: the window goes transparent and each pane paints itself.
    if (content or sidebar or d["image"]
            or d["content_opacity"] < 100 or d["sidebar_opacity"] < 100
            or d["surface"] != "none"):
        def mix(var, percent):
            return f"color-mix(in srgb, var(--{var}) {percent}%, transparent)"

        rule("", background="none")
        layers, edge = surface_layers(d["surface"])

        def paint(layers):
            if not layers:
                return {}
            images, sizes, repeats = zip(*layers)
            return dict(background_image=", ".join(images), background_size=", ".join(sizes),
                        background_repeat=", ".join(repeats), background_position="center")

        shine = {"box_shadow": edge} if edge else {}
        if d["image"]:
            dim = mix("view-bg-color", d["image_dim"])
            uri = Gio.File.new_for_path(d["image"]).get_uri()
            picture = [(f"linear-gradient({dim}, {dim})", "cover", "no-repeat"),
                       (f"url({css_string(uri)})", "cover", "no-repeat")]
        else:
            picture = []
        rule(".content-pane", background_color=mix("view-bg-color", d["content_opacity"]),
             **paint(layers + picture), **shine)
        rule(".sidebar-pane", background_color=mix("sidebar-bg-color", d["sidebar_opacity"]),
             **paint(layers), **shine)
        if d["surface"] == "glass" and text and luminance(text) > .5:
            rule(".content-pane label,.sidebar-pane label",
                 text_shadow="0 1px 2px rgba(0,0,0,.55)")
        # Narrow windows float the sidebar above the files: keep that readable.
        rule(".overlay-pane", background_color="var(--sidebar-bg-color)")
        rule(".content-pane scrolledwindow,.content-pane gridview,.content-pane columnview,"
             ".content-pane columnview > listview,.content-pane .nautilus-view,"
             ".sidebar-pane scrolledwindow,.sidebar-pane .navigation-sidebar", background="none")
    if d["blur"] and supports_blur():
        # GTK asks the compositor to blur behind the window; without this, Hyprland
        # does not blur GTK windows, whatever its rules say. How strongly is up
        # to the compositor: 5px and less did nothing, 20px and 80px looked the same.
        rule("", backdrop_filter="blur(20px)")
    if d["header"]:
        rule(".content-pane headerbar",
             background=f"color-mix(in srgb, {d['header']} {d['content_opacity']}%, transparent)")

    # Shape and spacing
    def changed(key):
        return d[key] != DEFAULTS[key]

    grid, rows = ".nautilus-grid-view gridview", ".nautilus-list-view columnview > listview"
    if changed("item_radius"):
        r = f"{d['item_radius']}px"
        rule(f"{grid} > child,.nautilus-grid-view .nautilus-view-cell,{rows} > row",
             border_radius=r)
        rule(".nautilus-pathbar,.content-pane headerbar button,.sidebar-pane headerbar button",
             border_radius=r)
        rule(".nautilus-path-button", border_radius=f"{max(0, d['item_radius'] - 2)}px")
    if changed("sidebar_radius"):
        rule(".navigation-sidebar > row", border_radius=f"{d['sidebar_radius']}px")
    if changed("sidebar_height"):
        rule(".navigation-sidebar > row", min_height=f"{d['sidebar_height']}px")
    if changed("grid_spacing"):
        rule(grid, border_spacing=f"{d['grid_spacing']}px")
    if changed("list_padding"):
        rule(".nautilus-list-view .nautilus-view-cell",
             padding_top=f"{d['list_padding']}px", padding_bottom=f"{d['list_padding']}px")
    if not d["pathbar_pill"]:
        rule(".nautilus-pathbar", background="none", box_shadow="none")

    selected = (f"{grid} > child:selected,{rows} > row:selected,"
                ".navigation-sidebar > row:selected")
    if d["selection"] == "solid":
        rule(selected, background_color="var(--accent-bg-color)", color="var(--accent-fg-color)")
    elif d["selection"] == "outline":
        rule(selected, background_color="color-mix(in srgb, var(--accent-bg-color) 10%, transparent)",
             box_shadow="inset 0 0 0 2px var(--accent-bg-color)")
    elif d["selection"] == "tint":
        rule(selected, background_color="color-mix(in srgb, var(--accent-bg-color) 30%, transparent)")

    font = {}
    if d["font"]:
        font["font_family"] = css_string(d["font"])
    if changed("font_size"):
        font["font_size"] = f"{d['font_size']}pt"
    if font:
        rule("", **font)
    return "\n\n".join(out) + ("\n" if out else "")


# ---------------------------------------------------------------- disk

def strip_block(css):
    return re.sub(r"\n*" + re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", "\n", css,
                  flags=re.S).lstrip("\n")


def write_css(css):
    old = GTK_CSS.read_text() if GTK_CSS.exists() else ""
    rest = strip_block(old)
    if css:
        rest = (rest.rstrip("\n") + "\n\n" if rest.strip() else "") + f"{BEGIN}\n{css}{END}\n"
    if rest == old:
        return
    if not rest.strip() and not GTK_CSS.is_symlink():
        GTK_CSS.unlink(missing_ok=True)
        return
    GTK_CSS.parent.mkdir(parents=True, exist_ok=True)
    GTK_CSS.write_text(rest)


# decoration:blur:variant. Hyprland has no per-window version of this.
EFFECTS = {
    "none": "Off", "kawase": "Plain blur", "frost": "Frosted glass", "acrylic": "Acrylic", "prism": "Prism",
    "haze": "Haze", "aurora": "Aurora (animated)", "drops": "Raindrops (animated)",
    "water": "Water (animated)", "ripple": "Click ripples (animated)",
    "heat_shimmer": "Heat shimmer (animated)", "fluid_jar": "Fluid (animated)",
}


@functools.cache
def supports_effects():
    """Hyprland 0.57 and newer."""
    return on_hyprland() and "int:" in hyprctl("getoption", "decoration:blur:variant")


def blur_values(field="current"):
    """Hyprland's own idea of every blur option: what is set now, or its "default"."""
    try:
        listed = json.loads(hyprctl("descriptions"), strict=False)
    except ValueError:
        return {}
    values = {o["name"].removeprefix("decoration:"): o.get(field) for o in listed}
    values = {key: values[key] for key in BLUR_OPTIONS if values.get(key) is not None}
    for key in BLUR_COLORS & values.keys():
        argb = values[key].zfill(8)
        values[key] = f"#{argb[2:]}{argb[:2]}"
    return values


def chosen_options(design):
    """The options set in this design that its effect uses."""
    effect = design.get("effect", "none")
    if effect == "none":
        return {}
    return {key: design[key] for key in (*EFFECT_OPTIONS[effect], *SHARED_BLUR)
            if design.get(key) is not None}


def effect_lua(design, own=None):
    """The config line for the chosen effect, or None without one.

    Options missing in the design are left to the user's config, or spelled
    out if their values are given in own.
    """
    effect = design.get("effect", "none")
    if effect == "none":
        return None
    values = {key: own[key] for key in (*EFFECT_OPTIONS[effect], *SHARED_BLUR) if key in own
              } if own else {}
    groups = {}
    for key, value in {**values, **chosen_options(design)}.items():
        *group, name = key.split(":")[1:]
        text = f'"rgba({value[1:]})"' if key in BLUR_COLORS else f"{value:g}"
        groups.setdefault("".join(group), []).append(f"{name} = {text}")
    parts = [f'variant = "{effect}"', *groups.pop("", [])]
    parts += [f"{group} = {{ {', '.join(options)} }}" for group, options in groups.items()]
    return f"hl.config({{ decoration = {{ blur = {{ {', '.join(parts)} }} }} }})"


def applied_effect():
    """The effect line in our installed rule, or None if the user's config decides."""
    if not HYPR_RULE.exists():
        return None
    found = re.search(r"^hl\.config\(.*$", HYPR_RULE.read_text(), re.M)
    return found[0] if found else None


def hypr_rule(design):
    """A rule that matches only Nautilus, plus the global effect if chosen."""
    effect = effect_lua(design)
    everywhere = ""
    if effect and supports_effects():
        everywhere = ("\n-- GLOBAL: changes the blur of every window, not just Nautilus\n"
                      f"{effect}\n")
    xray = "true" if design.get("xray") else "false"
    return ("-- Written by Nautilus Designer; replaced on every Apply.\n"
            "hl.window_rule({\n"
            '\tname = "nautilus-designer",\n'
            '\tmatch = { class = "^org\\\\.gnome\\\\.Nautilus$" },\n'
            "\tno_blur = false,\n"
            "\t-- true: show only the wallpaper, not the windows behind\n"
            f"\txray = {xray},\n"
            "\t-- Nautilus sets its own transparency, so text stays fully opaque\n"
            '\topacity = "1.0 override 1.0 override 1.0 override",\n'
            "})\n" + everywhere)


def on_hyprland():
    return bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl")
                and HYPR_MAIN.exists())


def hyprctl(*args):
    try:
        return subprocess.run(["hyprctl", *args], capture_output=True, text=True,
                              timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def remove_hypr_rule():
    """Returns True if there was a rule."""
    found = HYPR_RULE.exists()
    if HYPR_MAIN.exists():
        text = HYPR_MAIN.read_text()
        if HYPR_BLOCK in text:
            found = True
            HYPR_MAIN.write_text(text.replace("\n" + HYPR_BLOCK, "").replace(HYPR_BLOCK, ""))
    HYPR_RULE.unlink(missing_ok=True)
    return found


def sync_hypr_rule(design):
    """Install, update or remove the rule. Returns an error text, or None."""
    wanted = hypr_rule(design) if design.get("blur") and on_hyprland() else None
    if wanted is None:
        if remove_hypr_rule() and on_hyprland():
            hyprctl("reload")
        return None
    main = HYPR_MAIN.read_text()
    if HYPR_RULE.exists() and HYPR_RULE.read_text() == wanted and HYPR_BLOCK in main:
        return None
    before = hyprctl("configerrors")
    HYPR_RULE.write_text(wanted)  # first, so the require below always finds it
    if HYPR_BLOCK not in main:
        HYPR_MAIN.write_text(main + ("" if main.endswith("\n") else "\n") + "\n" + HYPR_BLOCK)
    hyprctl("reload")
    errors = hyprctl("configerrors")
    if errors != before and "nautilus-designer" in errors:
        remove_hypr_rule()
        hyprctl("reload")
        return "Hyprland rejected the window rule, so it was removed again"
    return None


def write_icon_theme(color, base):
    shutil.rmtree(ICON_THEME_DIR, ignore_errors=True)
    if not color:
        return
    places = ICON_THEME_DIR / "scalable" / "places"
    places.mkdir(parents=True)
    for svg in ADWAITA_PLACES.glob("*.svg"):
        (places / svg.name).write_text(recolor_svg(svg.read_text(), color))
    (ICON_THEME_DIR / "index.theme").write_text(
        f"[Icon Theme]\nName={ICON_THEME}\nComment=Generated by Nautilus Designer\n"
        f"Inherits={base},Adwaita,hicolor\nDirectories=scalable/places\n\n"
        "[scalable/places]\nContext=Places\nSize=128\nMinSize=8\nMaxSize=512\nType=Scalable\n")


def installed_icon_themes():
    names = {"Adwaita"}
    roots = [Path(GLib.get_user_data_dir()) / "icons", Path.home() / ".icons"]
    roots += [Path(p) / "icons" for p in GLib.get_system_data_dirs()]
    for root in roots:
        for index in root.glob("*/index.theme"):
            if (index.parent.name not in ("default", "hicolor", "AdwaitaLegacy", ICON_THEME)
                    and re.search(r"^Directories=", index.read_text(errors="ignore"), re.M)):
                names.add(index.parent.name)
    return sorted(names)


# Slider limits, also enforced on loaded files.
RANGES = {
    "content_opacity": (0, 100), "sidebar_opacity": (0, 100), "image_dim": (0, 100),
    "item_radius": (0, 32), "sidebar_radius": (0, 24), "sidebar_height": (20, 56),
    "grid_spacing": (0, 40), "list_padding": (0, 20), "font_size": (7, 20),
    **{key: option[1:3] for key, option in BLUR_OPTIONS.items() if key not in BLUR_COLORS},
}
DECIMALS = {key: BLUR_OPTIONS[key][3] for key in BLUR_OPTIONS if key not in BLUR_COLORS}
COLORS = ("accent", "content", "sidebar", "header", "text", "folder")


def export_settings(design, system):
    return json.dumps({"format": "nautilus-designer", "version": 1,
                       "design": design, "view": system}, indent=2) + "\n"


def import_settings(text):
    """Parse a settings file, which may come from a stranger.

    Returns (design, view, skipped names); raises ValueError if it is not ours.
    """
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("format") != "nautilus-designer":
        raise ValueError("not a Nautilus Designer file")
    raw_design, raw_view = data.get("design", {}), data.get("view", {})
    if not isinstance(raw_design, dict) or not isinstance(raw_view, dict):
        raise ValueError("damaged file")

    def valid(key, value):
        if key in COLORS:
            return isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value)
        if key in BLUR_COLORS:
            return isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{8}", value)
        if key in RANGES:
            kinds = (int, float) if DECIMALS.get(key) else (int,)
            return type(value) in kinds and RANGES[key][0] <= value <= RANGES[key][1]
        if key == "effect":
            return isinstance(value, str) and value in EFFECTS
        if key == "surface":
            return value in ("none", "frosted", "glass")
        if key == "selection":
            return value in ("default", "tint", "solid", "outline")
        if key in ("pathbar_pill", "blur", "xray", "hidden"):
            return isinstance(value, bool)
        if key == "font":
            return isinstance(value, str) and value.isprintable()
        if key == "image":
            return isinstance(value, str) and value.isprintable() and os.path.isfile(value)
        if key == "viewer":
            return value in ("icon-view", "list-view")
        if key == "zoom":
            return isinstance(value, str) and value in ZOOM
        if key == "click":
            return value in ("single", "double")
        return key == "icons" and value in installed_icon_themes()

    design, view, skipped = {}, {}, []
    for source, target, known in ((raw_design, design, DEFAULTS), (raw_view, view, GSETTINGS)):
        for key, value in source.items():
            if key in known and valid(key, value):
                target[key] = value
            elif value is not None:
                skipped.append(key)
    return {k: v for k, v in design.items() if v != DEFAULTS[k]}, view, skipped


def default_system():
    values = {}
    for key in GSETTINGS:
        settings, name = gsetting(key)
        values[key] = settings.get_default_value(name).unpack()
    return values


def gsetting(key):
    schema, name = GSETTINGS[key]
    return Gio.Settings.new(schema), name


def read_system():
    values = {}
    for key in GSETTINGS:
        settings, name = gsetting(key)
        values[key] = settings.get_value(name).unpack()
    return values


def write_system(values):
    for key, value in values.items():
        settings, name = gsetting(key)
        if settings.get_value(name).unpack() != value:
            if isinstance(value, bool):
                settings.set_boolean(name, value)
            else:
                settings.set_string(name, value)
    Gio.Settings.sync()


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2))
    tmp.replace(STATE_FILE)


def restore_system(state):
    """Undo everything Apply did; saved designs stay in the state file."""
    write_css("")
    sync_hypr_rule({})
    original = state.pop("original", None)
    if original:
        write_system(original)
    write_icon_theme(None, None)
    state.pop("design", None)
    if STATE_FILE.exists():
        save_state(state)


# ---------------------------------------------------------------- preview

PREVIEW_BASE_CSS = """
.nd-desktop { background: linear-gradient(135deg, #3a1c71, #d76d77 55%, #ffaf7b); border-radius: 12px; }
window.nd-preview { border-radius: 12px; background-color: var(--view-bg-color);
  color: var(--view-fg-color); box-shadow: 0 6px 24px rgba(0,0,0,.45); }
window.nd-preview .sidebar-pane { background-color: var(--sidebar-bg-color); }
window.nd-preview gridview, window.nd-preview columnview,
window.nd-preview columnview > listview { background: none; }
.nautilus-pathbar { background-color: color-mix(in srgb, currentColor 10%, transparent); border-radius: 9px; }
.nautilus-path-button { margin: 3px; border-radius: 7px; padding-top: 0; padding-bottom: 0; background: none; }
.nautilus-grid-view gridview { padding: 18px; border-spacing: 6px; }
.nautilus-grid-view gridview > child { padding: 0; border-radius: 12px; }
.nautilus-grid-view .nautilus-view-cell { padding: 6px; border-radius: 12px; }
.nautilus-list-view columnview { padding-left: 24px; padding-right: 24px; }
.nautilus-list-view columnview > listview { padding-top: 16px; border-spacing: 8px; }
.nautilus-list-view columnview > listview > row { border-radius: 9px; }
.nautilus-list-view columnview > listview > row > cell { padding: 0; }
.nautilus-list-view .nautilus-view-cell { padding: 6px; }
/* On Hyprland a translucent design is previewed over the real desktop. */
window.nd-live { background: none; }
.nd-live .nd-bar, .nd-live .nd-controls { background: var(--window-bg-color); }
.nd-live .nd-desktop { background: none; }
.nd-swatch { padding: 6px; }
.nd-global .subtitle { color: var(--warning-color); opacity: 1; }
spinbutton.nd-value > button { min-width: 20px; padding: 0 2px; }
"""
FILES = [("Documents", "folder-documents", "12 items"), ("Downloads", "folder-download", "48 items"),
         ("Music", "folder-music", "230 items"), ("Pictures", "folder-pictures", "1,024 items"),
         ("Projects", "folder", "28 items"), ("Videos", "folder-videos", "9 items"),
         ("notes.txt", "text-x-generic", "2.1 kB"), ("photo.jpg", "image-x-generic", "3.4 MB"),
         ("backup.zip", "package-x-generic", "88 MB")]
PLACES = [("Home", "user-home-symbolic"), ("Recent", "document-open-recent-symbolic"),
          ("Starred", "starred-symbolic"), ("Documents", "folder-documents-symbolic"),
          ("Downloads", "folder-download-symbolic"), ("Music", "folder-music-symbolic"),
          ("Pictures", "folder-pictures-symbolic"), ("Trash", "user-trash-symbolic")]


class Preview(Gtk.Box):
    """A mock Nautilus with the same CSS nodes and classes as the real one."""
    __gtype_name__ = "NdPreview"

    def __init__(self):
        super().__init__(css_name="window", overflow=Gtk.Overflow.HIDDEN)
        self.add_css_class("nd-preview")
        self.look = None
        self.icon_theme = Gtk.IconTheme()
        split = Adw.OverlaySplitView(hexpand=True, vexpand=True, sidebar_width_fraction=.24,
                                     min_sidebar_width=170)
        self.append(split)

        side = Adw.ToolbarView()
        bar = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False,
                            title_widget=Adw.WindowTitle(title="Files"))
        bar.pack_start(Gtk.Button(icon_name="edit-find-symbolic"))
        bar.pack_end(Gtk.Button(icon_name="open-menu-symbolic"))
        side.add_top_bar(bar)
        places = Gtk.ListBox(css_classes=["navigation-sidebar"])
        for name, icon in PLACES:
            row = Gtk.Box(spacing=8)
            row.append(Gtk.Image(icon_name=icon))
            row.append(Gtk.Label(label=name, xalign=0, hexpand=True))
            places.append(row)
        places.select_row(places.get_row_at_index(0))
        side.set_content(Gtk.ScrolledWindow(child=places, hscrollbar_policy=Gtk.PolicyType.NEVER))
        split.set_sidebar(side)

        main = Adw.ToolbarView()
        bar = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        bar.pack_start(Gtk.Button(icon_name="go-previous-symbolic"))
        bar.pack_start(Gtk.Button(icon_name="go-next-symbolic"))
        path = Gtk.Box(css_classes=["nautilus-pathbar"], valign=Gtk.Align.CENTER, height_request=34)
        for label in ("Home", "Projects"):
            path.append(Gtk.Button(label=label, css_classes=["nautilus-path-button", "flat"]))
        bar.set_title_widget(path)
        bar.pack_end(Gtk.Button(icon_name="view-grid-symbolic"))
        main.add_top_bar(bar)

        self.stack = Gtk.Stack()
        model = Gtk.StringList.new([f[0] for f in FILES])
        self.selection = Gtk.SingleSelection(model=model, selected=4)
        self.grid = Gtk.GridView(model=self.selection, max_columns=8)
        self.columns = Gtk.ColumnView(model=self.selection)
        self.name_column = Gtk.ColumnViewColumn(title="Name", expand=True)
        self.columns.append_column(self.name_column)
        size = Gtk.ColumnViewColumn(title="Size")
        size.set_factory(self.factory(lambda f: Gtk.Label(label=f[2], xalign=0)))
        self.columns.append_column(size)
        for name, css, view in (("icon-view", "nautilus-grid-view", self.grid),
                                ("list-view", "nautilus-list-view", self.columns)):
            box = Adw.Bin(css_classes=[css, "nautilus-view"])
            box.set_child(Gtk.ScrolledWindow(child=view))
            self.stack.add_named(box, name)
        main.set_content(self.stack)
        split.set_content(main)

    @staticmethod
    def factory(make):
        factory = Gtk.SignalListItemFactory()

        def bind(_factory, item):
            cell = Adw.Bin(css_classes=["nautilus-view-cell"])
            file = next(f for f in FILES if f[0] == item.get_item().get_string())
            cell.set_child(make(file))
            item.set_child(cell)

        factory.connect("bind", bind)
        return factory

    def icon(self, name, size, folder):
        if folder and (ADWAITA_PLACES / f"{name}.svg").exists():
            target = CACHE / folder[1:] / f"{name}.svg"
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(recolor_svg((ADWAITA_PLACES / f"{name}.svg").read_text(), folder))
            paintable = Gtk.IconPaintable.new_for_file(
                Gio.File.new_for_path(str(target)), size, self.get_scale_factor())
        else:
            paintable = self.icon_theme.lookup_icon(
                name, ["folder"] if name.startswith("folder") else None, size,
                self.get_scale_factor(), Gtk.TextDirection.NONE, 0)
        return Gtk.Image(paintable=paintable, pixel_size=size)

    def update(self, folder, system):
        self.stack.set_visible_child_name(system["viewer"])
        look = (folder, system["zoom"], system["icons"])
        if look == self.look:
            return
        self.look = look
        self.icon_theme.set_theme_name(system["icons"])
        size = ZOOM.get(system["zoom"], 96)

        def grid_cell(file):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                          width_request=max(size, 88))
            box.append(self.icon(file[1], size, folder))
            box.append(Gtk.Label(label=file[0], ellipsize=Pango.EllipsizeMode.MIDDLE))
            return box

        def name_cell(file):
            box = Gtk.Box(spacing=6)
            box.append(self.icon(file[1], 32, folder))
            box.append(Gtk.Label(label=file[0], xalign=0))
            return box

        self.grid.set_factory(self.factory(grid_cell))
        self.name_column.set_factory(self.factory(name_cell))


# ---------------------------------------------------------------- window

class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Nautilus Designer",
                         default_width=1240, default_height=780)
        self.state = load_state()
        self.design = {k: v for k, v in self.state.get("design", {}).items() if k in DEFAULTS}
        self.system = read_system()
        if self.system["icons"] == ICON_THEME:
            self.system["icons"] = self.state.get("base_icons", "Adwaita")
        self.undo_stack = []
        # Already applied earlier means the warning was already accepted.
        self.effect_accepted = self.design.get("effect", "none") != "none"
        self.effect_pending = False  # the warning is open
        if supports_effects():
            self.live_effect = None  # config line set live as a preview; None: as configured
            self.own_blur = {}
            app.connect("shutdown", lambda *_: self.drop_preview())
        self.syncing = False
        self.refreshers = []

        display = Gdk.Display.get_default()
        base = Gtk.CssProvider()
        base.load_from_string(PREVIEW_BASE_CSS)
        Gtk.StyleContext.add_provider_for_display(display, base, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.provider = Gtk.CssProvider()
        self.provider.connect("parsing-error", lambda _p, section, error: print(
            "CSS error:", section.to_string(), error.message))
        Gtk.StyleContext.add_provider_for_display(
            display, self.provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)

        header = Adw.HeaderBar(css_classes=["nd-bar"])
        self.undo_button = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text="Undo (Ctrl+Z)",
                                      sensitive=False)
        self.undo_button.connect("clicked", lambda *_: self.undo())
        header.pack_start(self.undo_button)
        surprise = Gtk.Button(label="Surprise me", tooltip_text="Generate a random color scheme")
        surprise.connect("clicked", lambda *_: self.surprise())
        header.pack_start(surprise)
        apply = Gtk.Button(label="Apply", css_classes=["suggested-action"],
                           tooltip_text="Use this design in Nautilus")
        apply.connect("clicked", lambda *_: self.apply())
        header.pack_end(apply)
        menu = Gio.Menu()
        for entries in ((("Load settings…", "load", self.load_file),
                         ("Save settings…", "save", self.save_file)),
                        (("Reset all settings", "reset", self.reset_all),
                         ("Restore original look…", "restore", self.confirm_restore))):
            section = Gio.Menu()
            for label, name, callback in entries:
                action = Gio.SimpleAction(name=name)
                action.connect("activate", lambda _a, _p, run=callback: run())
                self.add_action(action)
                section.append(label, f"win.{name}")
            menu.append_section(None, section)
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Load, save and reset", primary=True))

        self.preview = Preview()
        for side in ("start", "end", "top", "bottom"):
            getattr(self.preview, f"set_margin_{side}")(36)
        desktop = Adw.Bin(child=self.preview, css_classes=["nd-desktop"], hexpand=True,
                          margin_end=12, margin_bottom=12, margin_top=6)
        controls = Gtk.ScrolledWindow(child=self.build_controls(), width_request=440, css_classes=["nd-controls"],
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)
        body = Gtk.Box()
        body.append(controls)
        body.append(desktop)
        self.toasts = Adw.ToastOverlay(child=body)
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(header)
        self.set_content(view)

        app.set_accels_for_action("win.load", ["<Control>o"])
        app.set_accels_for_action("win.save", ["<Control>s"])
        keys = Gtk.ShortcutController()
        keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string("<Control>z"),
                                           Gtk.CallbackAction.new(lambda *_: self.undo() or True)))
        self.add_controller(keys)
        self.refresh()

    # -- state changes

    def get(self, key):
        return self.system[key] if key in GSETTINGS else self.design.get(key, DEFAULTS[key])

    def remember(self, key=None):
        """Push an undo step; consecutive changes of one control form one step."""
        if key is None or not self.undo_stack or self.undo_stack[-1][0] != key:
            self.undo_stack.append((key, dict(self.design), dict(self.system)))

    def set(self, key, value):
        if self.syncing or self.get(key) == value:
            return
        self.remember(key)
        if key in GSETTINGS:
            self.system[key] = value
        elif value == DEFAULTS[key]:
            self.design.pop(key, None)
        else:
            self.design[key] = value
        self.refresh()

    def use_design(self, design):
        self.remember()
        # A wallpaper is a personal choice; colour presets do not remove it.
        image = {k: self.design[k] for k in ("image", "image_dim") if k in self.design}
        self.design = {**(image if design else {}), **{k: v for k, v in design.items()
                                                       if v != DEFAULTS[k]}}
        self.refresh()

    def reset_all(self):
        self.remember()
        self.design, self.system = {}, default_system()
        self.refresh()
        self.notify_user("Everything reset. Click Apply to use it, or Undo to go back.")

    def notify_user(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False))

    def file_dialog(self, title):
        json_files = Gtk.FileFilter(name="Settings files (*.json)")
        json_files.add_pattern("*.json")
        return Gtk.FileDialog(title=title, default_filter=json_files)

    def save_file(self):
        self.set_focus(None)  # commits a number still being typed

        def chosen(dialog, result):
            try:
                path = dialog.save_finish(result).get_path()
            except GLib.Error:
                return  # cancelled
            self.save_to(path)

        dialog = self.file_dialog("Save settings")
        dialog.set_initial_name("my-design.json")
        dialog.save(self, None, chosen)

    def save_to(self, path):
        try:
            Path(path).write_text(export_settings(self.design, self.system))
        except (OSError, TypeError) as error:
            self.notify_user(f"Could not save: {error}")
        else:
            self.notify_user(f"Saved {os.path.basename(path)}")

    def load_file(self):
        def chosen(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return  # cancelled
            self.load_from(path)

        self.file_dialog("Load settings").open(self, None, chosen)

    def load_from(self, path):
        try:
            design, view, skipped = import_settings(Path(path).read_text())
        except (OSError, TypeError, ValueError) as error:
            self.notify_user(f"Could not load: {error}")
            return
        self.remember()
        self.design = design
        self.system = {**self.system, **view}
        self.refresh()
        self.notify_user("Loaded. Click Apply to use it." if not skipped else
                         f"Loaded, but not available here: {', '.join(skipped)}")

    def undo(self):
        if self.undo_stack:
            _key, self.design, self.system = self.undo_stack.pop()
            self.refresh()

    def surprise(self):
        hue = random.random()
        dark = random.random() < .75
        accent_hue = (hue + random.choice((.08, .33, .5, .6))) % 1

        def hls(h, l, s):
            return to_hex(colorsys.hls_to_rgb(h, l, s))

        sat = random.uniform(.1, .35)
        radius = random.choice((0, 6, 12, 18, 24))
        self.use_design(palette(
            hls(hue, .14 if dark else .96, sat), hls(hue, .10 if dark else .91, sat), None,
            hls(hue, .92 if dark else .15, .2), hls(accent_hue, .68 if dark else .42, .7),
            hls(accent_hue, .7, .6), item_radius=radius, sidebar_radius=radius,
            selection=random.choice(("default", "solid", "outline", "tint"))))

    def read_own_blur(self):
        """What blur options are without this design, as far as Hyprland can tell."""
        if self.live_effect is not None:
            return  # Hyprland would report the preview
        self.own_blur = blur_values()
        if applied_effect():
            # Our rule hides the user's own values; the defaults are the best guess.
            defaults = blur_values("default")
            for key in chosen_options(self.state.get("design", {})):
                if key in defaults:
                    self.own_blur[key] = defaults[key]

    def refresh(self):
        if supports_effects():
            self.read_own_blur()
        self.syncing = True
        for refresher in self.refreshers:
            refresher()
        self.syncing = False
        self.undo_button.set_sensitive(bool(self.undo_stack))
        self.provider.load_from_string(build_css(self.design, "window.nd-preview"))
        self.preview.update(self.design.get("folder"), self.system)
        translucent = min(self.get("content_opacity"), self.get("sidebar_opacity")) < 100
        if translucent and on_hyprland():
            self.add_css_class("nd-live")
        else:
            self.remove_css_class("nd-live")
        self.check_effect()
        if supports_effects() and not self.effect_pending:
            self.show_effect()

    def show_effect(self):
        """Switch the effect live, without writing any config."""
        design = self.design if self.get("blur") else {}
        wanted = effect_lua(design)
        if wanted == applied_effect():
            self.drop_preview()
            return
        if wanted is None:
            # Our rule hides the user's own variant until Apply removes it, so
            # preview Hyprland's default.
            design = {"effect": "kawase"}
        # With every option spelled out, resetting one also shows right away.
        live = effect_lua(design, self.own_blur)
        if live != self.live_effect:
            self.live_effect = live
            hyprctl("eval", live)

    def drop_preview(self):
        """Go back to the config files, which may have changed since we started."""
        if supports_effects() and self.live_effect is not None:
            self.live_effect = None
            hyprctl("reload")

    def check_effect(self):
        """Warn about the global effect, however it got set (menu, file, undo)."""
        effect = self.get("effect")
        if effect == "none" or not supports_effects():
            self.effect_accepted = False
            return
        if self.effect_accepted:
            return
        self.effect_accepted = self.effect_pending = True  # one dialog at a time
        dialog = Adw.AlertDialog(
            heading="This changes all windows",
            body=f"Hyprland can only set “{EFFECTS[effect]}” globally: every window with blur gets "
                 "this effect, not just Nautilus. It can also use more GPU power, especially the "
                 "animated ones.\n\nYou see it right away as a preview. Apply keeps it; closing "
                 "this app without Apply undoes it.",
            default_response="cancel", close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("use", "Use for all windows")
        dialog.set_response_appearance("use", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_dialog, response):
            self.effect_pending = False
            if response != "use":
                self.set("effect", "none")
            elif not self.get("blur"):
                self.set("blur", True)  # the effect is part of blur
            else:
                self.refresh()

        dialog.connect("response", done)
        self.effect_dialog = dialog
        dialog.present(self)

    # -- controls

    def build_controls(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_start=12,
                       margin_end=12, margin_top=6, margin_bottom=18)
        group = Adw.PreferencesGroup(title="Start from a design")
        save = Gtk.Button(icon_name="list-add-symbolic", css_classes=["flat"],
                          tooltip_text="Save the current design here")
        save.connect("clicked", lambda *_: self.ask_save())
        group.set_header_suffix(save)
        self.swatches = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                    min_children_per_line=3, max_children_per_line=3)
        group.add(self.swatches)
        page.append(group)
        self.fill_swatches()

        page.append(self.group(
            "Colors",
            self.color_row("Accent", "accent", "#3584e4"),
            self.color_row("Folders", "folder", "#a4caee"),
            self.color_row("File area", "content", "#1d1d20"),
            self.color_row("Sidebar", "sidebar", "#2e2e32"),
            self.color_row("Top bar", "header", "#1d1d20"),
            self.color_row("Text", "text", "#ffffff", "Automatic if unset")))
        page.append(self.group(
            "Transparency and background",
            self.slider("File area opacity", "content_opacity", "%"),
            self.slider("Sidebar opacity", "sidebar_opacity", "%"),
            self.switch("Blur behind window", "blur",
                        "Not supported by your GTK version" if not supports_blur()
                        else "Adds a Hyprland window rule just for Nautilus" if on_hyprland()
                        else "Needs opacity below 100% and desktop support", supports_blur()),
            *([self.switch("See through to the wallpaper", "xray",
                           "With blur on: hide windows behind Nautilus")] if on_hyprland() else []),
            self.combo("Surface", "surface",
                       {"none": "Plain", "frosted": "Frosted", "glass": "Glass"},
                       "Grain or reflections, drawn by Nautilus"),
            self.image_row(),
            self.slider("Dim image", "image_dim", "%")))
        if supports_effects():
            page.append(self.group("Hyprland effect", self.effect_row(), *self.option_rows()))
        page.append(self.group(
            "Shape and spacing",
            self.slider("File corners", "item_radius", "px"),
            self.slider("Sidebar corners", "sidebar_radius", "px"),
            self.slider("Sidebar row height", "sidebar_height", "px"),
            self.slider("Grid spacing", "grid_spacing", "px"),
            self.slider("List row padding", "list_padding", "px"),
            self.combo("Selected items", "selection",
                       {"default": "Standard", "tint": "Tinted", "solid": "Solid", "outline": "Outline"}),
            self.switch("Path bar background", "pathbar_pill")))
        page.append(self.group(
            "Font", self.font_row(), self.slider("Size", "font_size", "pt")))
        page.append(self.group(
            "View",
            self.combo("Layout", "viewer", {"icon-view": "Grid", "list-view": "List"}),
            self.combo("Grid icon size", "zoom",
                       {"small": "Small", "small-plus": "Small +", "medium": "Medium",
                        "large": "Large", "extra-large": "Extra large"}),
            self.combo("Icon theme", "icons", {n: n for n in installed_icon_themes()},
                       "Affects all apps"),
            self.combo("Open items with", "click", {"double": "Double click", "single": "Single click"}),
            self.switch("Show hidden files", "hidden")))
        return page

    @staticmethod
    def group(title, *rows):
        group = Adw.PreferencesGroup(title=title)
        for row in rows:
            group.add(row)
        return group

    def reset_button(self, key, row):
        button = Gtk.Button(icon_name="edit-clear-symbolic", valign=Gtk.Align.CENTER,
                            css_classes=["flat", "circular"], tooltip_text="Back to default")
        button.connect("clicked", lambda *_: self.set(key, DEFAULTS[key]))
        row.add_suffix(button)
        self.refreshers.append(lambda: button.set_visible(self.get(key) != DEFAULTS[key]))

    def shown(self, key):
        """The value to display: an unset blur option shows what Hyprland uses."""
        value = self.get(key)
        return self.own_blur.get(key) if value is None and key in BLUR_OPTIONS else value

    def option_rows(self):
        available = blur_values()  # other Hyprland versions may lack some
        rows = []
        for key, (title, *option, hint) in BLUR_OPTIONS.items():
            if key not in available:
                continue
            row = (self.color_row(title, key, available[key], hint) if key in BLUR_COLORS
                   else self.slider(title, key, option[3], hint))
            users = [effect for effect, options in EFFECT_OPTIONS.items()
                     if key in options or key in SHARED_BLUR]
            self.refreshers.append(
                lambda row=row, users=users: row.set_visible(self.get("effect") in users))
            rows.append(row)
        return rows

    def color_row(self, title, key, fallback, subtitle=""):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        self.reset_button(key, row)
        button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=key in BLUR_COLORS, title=title),
                                       valign=Gtk.Align.CENTER)
        row.add_suffix(button)
        row.set_activatable_widget(button)

        def refresh():
            color = Gdk.RGBA()
            color.parse(self.shown(key) or fallback)
            button.set_rgba(color)

        def picked(*_):
            if not self.syncing:
                c = button.get_rgba()
                alpha = (c.alpha,) if key in BLUR_COLORS else ()
                self.set(key, to_hex((c.red, c.green, c.blue, *alpha)))

        button.connect("notify::rgba", picked)
        self.refreshers.append(refresh)
        return row

    def slider(self, title, key, unit, subtitle=""):
        low, high = RANGES[key]
        decimals = DECIMALS.get(key, 0)
        step, width = 10 ** -decimals, max(3, len(f"{high:.{decimals}f}"))

        def rounded(value):
            return round(value, decimals) if decimals else round(value)

        row = Adw.ActionRow(title=title, subtitle=subtitle)
        self.reset_button(key, row)
        # One adjustment drives both, so slider and input box never disagree.
        adjustment = Gtk.Adjustment(lower=low, upper=high, step_increment=step,
                                    page_increment=5 * step, value=low)
        scale = Gtk.Scale(adjustment=adjustment, draw_value=False, width_request=100)
        scale.update_property([Gtk.AccessibleProperty.LABEL], [title])
        box = Gtk.SpinButton(adjustment=adjustment, numeric=True, digits=decimals,
                             width_chars=width, max_width_chars=width,
                             valign=Gtk.Align.CENTER, css_classes=["nd-value"],
                             tooltip_text=f"Type a value from {low} to {high}, then press Enter")
        box.update_property([Gtk.AccessibleProperty.LABEL], [f"{title} ({unit})"])
        box.get_delegate().set_enable_undo(False)  # Ctrl+Z undoes the design instead
        row.add_suffix(scale)
        row.add_suffix(box)
        row.add_suffix(Gtk.Label(label=unit, width_chars=2, xalign=0, css_classes=["dim-label"]))
        adjustment.connect("value-changed", lambda a: self.set(key, rounded(a.get_value())))

        def refresh():
            value = self.shown(key)
            if value is not None and rounded(adjustment.get_value()) != rounded(value):
                adjustment.set_value(rounded(value))

        self.refreshers.append(refresh)
        return row

    def combo(self, title, key, options, subtitle=""):
        keys = list(options)
        row = Adw.ComboRow(title=title, subtitle=subtitle,
                           model=Gtk.StringList.new(list(options.values())))
        row.connect("notify::selected", lambda *_: self.set(key, keys[row.get_selected()]))
        self.refreshers.append(lambda: row.set_selected(
            keys.index(self.get(key)) if self.get(key) in keys else Gtk.INVALID_LIST_POSITION))
        return row

    def effect_row(self):
        row = self.combo("Hyprland effect", "effect", EFFECTS)

        def refresh():
            active = self.get("effect") != "none"
            opacity = min(self.get("content_opacity"), self.get("sidebar_opacity"))
            row.set_subtitle("Real distortion, but for all windows" if not active
                             else "⚠ Global: changes every blurred window" if opacity <= 60
                             else "⚠ Global. Lower the opacity to see it clearly")
            (row.add_css_class if active else row.remove_css_class)("nd-global")

        self.refreshers.append(refresh)
        return row

    def switch(self, title, key, subtitle="", sensitive=True):
        row = Adw.SwitchRow(title=title, subtitle=subtitle, sensitive=sensitive)
        row.connect("notify::active", lambda *_: self.set(key, row.get_active()))
        self.refreshers.append(lambda: row.set_active(self.get(key)))
        return row

    def font_row(self):
        row = Adw.ActionRow(title="Family")
        self.reset_button("font", row)
        button = Gtk.FontDialogButton(dialog=Gtk.FontDialog(), level=Gtk.FontLevel.FAMILY,
                                      valign=Gtk.Align.CENTER)
        row.add_suffix(button)
        system_font = Gtk.Settings.get_default().props.gtk_font_name
        default = Pango.FontDescription.from_string(system_font).get_family()

        def refresh():
            description = Pango.FontDescription()
            description.set_family(self.get("font") or default)
            button.set_font_desc(description)

        def picked(*_):
            if not self.syncing:
                self.set("font", button.get_font_desc().get_family())

        button.connect("notify::font-desc", picked)
        self.refreshers.append(refresh)
        return row

    def image_row(self):
        row = Adw.ActionRow(title="Background image", activatable=True)
        self.reset_button("image", row)
        row.add_suffix(Gtk.Image(icon_name="document-open-symbolic"))

        def chosen(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return
            if path:
                self.set("image", path)

        def choose(*_):
            images = Gtk.FileFilter(name="Images")
            for kind in ("png", "jpeg", "webp", "svg+xml"):
                images.add_mime_type(f"image/{kind}")
            Gtk.FileDialog(title="Background image", default_filter=images).open(self, None, chosen)

        row.connect("activated", choose)
        self.refreshers.append(lambda: row.set_subtitle(
            GLib.markup_escape_text(os.path.basename(self.get("image") or "None"))))
        return row

    # -- presets

    def fill_swatches(self):
        self.swatches.remove_all()
        own = self.state.get("saved", {})
        for name, design in [*PRESETS.items(), *own.items()]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            area = Gtk.DrawingArea(content_height=44, content_width=90)
            area.set_draw_func(self.draw_swatch, design)
            box.append(area)
            box.append(Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=11,
                                 css_classes=["caption"]))
            button = Gtk.Button(child=box, css_classes=["flat", "nd-swatch"])
            button.connect("clicked", lambda _b, d=design: self.use_design(d))
            if name in own:
                button.set_tooltip_text("Right click to delete")
                click = Gtk.GestureClick(button=3)
                click.connect("pressed", lambda *_a, n=name: self.ask_delete(n))
                button.add_controller(click)
            self.swatches.append(button)

    @staticmethod
    def draw_swatch(_area, cr, width, height, design):
        def rect(color, x, y, w, h):
            cr.set_source_rgb(*rgb(color))
            cr.rectangle(x, y, w, h)
            cr.fill()

        rect(design.get("content") or "#1d1d20", 0, 0, width, height)
        rect(design.get("sidebar") or "#2e2e32", 0, 0, width * .3, height)
        rect(design.get("accent") or "#3584e4", 4, 8, width * .3 - 8, 6)
        for i in range(3):
            rect(design.get("folder") or "#a4caee", width * .38 + i * width * .2, 12, width * .14, 12)
            rect(design.get("text") or "#ffffff", width * .38 + i * width * .2, 29, width * .14, 2)

    def ask_save(self):
        entry = Gtk.Entry(placeholder_text="Name", activates_default=True)
        dialog = Adw.AlertDialog(heading="Save design", extra_child=entry,
                                 default_response="save", close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def done(_dialog, response):
            name = entry.get_text().strip()
            if response != "save" or not name:
                return
            if name in PRESETS:
                self.toasts.add_toast(Adw.Toast(title="That name belongs to a built-in design"))
                return
            self.state.setdefault("saved", {})[name] = dict(self.design)
            save_state(self.state)
            self.fill_swatches()

        dialog.connect("response", done)
        dialog.present(self)

    def ask_delete(self, name):
        dialog = Adw.AlertDialog(heading="Delete design?", body=name, close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_dialog, response):
            if response == "delete":
                del self.state["saved"][name]
                save_state(self.state)
                self.fill_swatches()

        dialog.connect("response", done)
        dialog.present(self)

    # -- applying

    def apply(self):
        self.set_focus(None)  # commits a number still being typed
        try:
            # Snapshot once, before the first change, so restore is exact.
            self.state.setdefault("original", read_system())
            self.state.update(design=dict(self.design), base_icons=self.system["icons"])
            save_state(self.state)
            folder = self.design.get("folder")
            write_icon_theme(folder, self.system["icons"])
            write_css(build_css(self.design))
            problem = sync_hypr_rule(self.design)
            self.drop_preview()
            self.refresh()  # the config was just written, so own values may show again
            write_system({**self.system, "icons": ICON_THEME if folder else self.system["icons"]})
        except (OSError, GLib.Error) as error:
            self.toasts.add_toast(Adw.Toast(title=f"Could not apply: {error}", use_markup=False))
            return
        if problem:
            self.notify_user(problem)
        self.offer_restart("Design applied")

    def confirm_restore(self):
        dialog = Adw.AlertDialog(
            heading="Restore original look?", close_response="cancel",
            body="Removes this tool's CSS and folder icons and resets the view settings to what "
                 "they were before your first Apply. Saved designs are kept.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("restore", "Restore")
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda _d, r: self.restore() if r == "restore" else None)
        dialog.present(self)

    def restore(self):
        restore_system(self.state)
        self.remember()
        self.design = {}
        self.drop_preview()
        self.system = read_system()
        self.refresh()
        self.offer_restart("Original look restored")

    def offer_restart(self, title):
        toast = Adw.Toast(title=f"{title}. Visible after Files restarts.",
                          button_label="Restart Files", timeout=10)
        toast.connect("button-clicked", lambda *_: self.restart_files())
        self.toasts.add_toast(toast)

    def restart_files(self):
        def reopen(process, result):
            try:
                process.wait_finish(result)
            except GLib.Error:
                pass
            GLib.timeout_add(600, lambda: subprocess.Popen(
                ["nautilus", "--new-window"], start_new_session=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) and False)

        Gio.Subprocess.new(["nautilus", "--quit"], Gio.SubprocessFlags.STDERR_SILENCE
                           ).wait_async(None, reopen)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id="io.github.nautilus_designer")

        for number in (signal.SIGINT, signal.SIGTERM):  # quit cleanly, undoing live previews
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, number, lambda: self.quit() or False)

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()


if __name__ == "__main__":
    if "--restore" in sys.argv[1:]:
        restore_system(load_state())
        print("Original look restored.")
    else:
        App().run()
