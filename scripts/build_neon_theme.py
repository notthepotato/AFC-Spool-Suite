#!/usr/bin/env python3
"""Build the afc-neon KlipperScreen theme.

Copies style.css / style.conf from this repo, writes the colors chosen in the
installer into style.css, and creates the icon set by recoloring the icons of
an installed KlipperScreen theme (material-darker by default), optionally with
a soft neon glow.

Usage:
  build_neon_theme.py --klipperscreen ~/KlipperScreen --out <theme dir>
                      [--settings ~/printer_data/config/afc_suite/suite.conf]
"""
import argparse
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
THEME_SRC = os.path.join(REPO, "klipperscreen", "styles", "afc-neon")

COLOR_KEYS = {
    # suite.conf key -> @define-color name in style.css
    "NEON_BG": "neon_bg",
    "NEON_SURFACE": "neon_surface",
    "NEON_SURFACE2": "neon_surface2",
    "NEON_ACCENT": "neon_accent",
    "NEON_ACCENT2": "neon_accent2",
    "NEON_ACCENT3": "neon_accent3",
    "NEON_ACCENT4": "neon_accent4",
    "NEON_WARN": "neon_warn",
    "NEON_ERROR": "neon_error",
    "NEON_TEXT": "neon_text",
    "NEON_DIM": "neon_dim",
}
# Light greys/whites used for the icon artwork in KlipperScreen's dark themes.
ICON_BASE_COLORS = ("#e2e2e2", "#e8eaed", "#ffffff", "#fff", "#dddddd", "#e0e0e0",
                    "#eeeeee", "#f5f5f5", "#fafafa", "#bebebe")
HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")

GLOW_DEFS = (
    '<defs><filter id="afcNeonGlow" x="-30%" y="-30%" width="160%" height="160%">'
    '<feGaussianBlur in="SourceGraphic" stdDeviation="{blur}" result="blur"/>'
    '<feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>'
    '</filter></defs><g filter="url(#afcNeonGlow)">'
)


def read_settings(path):
    settings = {}
    if path and os.path.exists(path):
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                settings[key.strip()] = value.strip().strip('"').strip("'")
    return settings


def normalize_hex(value):
    if value and HEX_RE.match(value):
        return "#" + value.lstrip("#").lower()
    return None


def write_css(out_dir, settings):
    with open(os.path.join(THEME_SRC, "style.css")) as f:
        css = f.read()
    for key, name in COLOR_KEYS.items():
        value = normalize_hex(settings.get(key))
        if value:
            css = re.sub(r"(@define-color %s )#[0-9a-fA-F]{3,8};" % re.escape(name),
                         r"\g<1>%s;" % value, css)
    with open(os.path.join(out_dir, "style.css"), "w") as f:
        f.write(css)
    shutil.copy(os.path.join(THEME_SRC, "style.conf"), os.path.join(out_dir, "style.conf"))


def recolor_svg(text, icon_color, glow):
    for base in ICON_BASE_COLORS:
        pattern = re.compile(re.escape(base) + r"(?![0-9a-fA-F])", re.IGNORECASE)
        text = pattern.sub(icon_color, text)
    if glow > 0:
        match = re.search(r"<svg\b[^>]*>", text)
        end = text.rfind("</svg>")
        if match and end > match.end():
            text = (text[:match.end()] + GLOW_DEFS.format(blur=glow)
                    + text[match.end():end] + "</g>" + text[end:])
    return text


def build_icons(ks_dir, out_dir, source_theme, icon_color, glow):
    candidates = [source_theme, "material-darker", "material-dark", "z-bolt"]
    src = None
    for name in candidates:
        path = os.path.join(ks_dir, "styles", name, "images")
        if os.path.isdir(path):
            src = path
            break
    if src is None:
        raise SystemExit("No KlipperScreen theme icons found under %s/styles" % ks_dir)
    images = os.path.join(out_dir, "images")
    os.makedirs(images, exist_ok=True)
    count = 0
    for name in sorted(os.listdir(src)):
        source = os.path.join(src, name)
        target = os.path.join(images, name)
        if name.lower().endswith(".svg"):
            with open(source, encoding="utf-8") as f:
                text = f.read()
            with open(target, "w", encoding="utf-8") as f:
                f.write(recolor_svg(text, icon_color, glow))
        elif os.path.isfile(source):
            shutil.copy(source, target)
        else:
            continue
        count += 1
    return src, count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--klipperscreen", required=True, help="KlipperScreen directory")
    parser.add_argument("--out", required=True, help="theme directory to create")
    parser.add_argument("--settings", help="suite.conf with NEON_* colors")
    parser.add_argument("--source-theme", default="material-darker")
    args = parser.parse_args(argv)

    settings = read_settings(args.settings)
    icon_color = normalize_hex(settings.get("NEON_ICON")) or \
        normalize_hex(settings.get("NEON_ACCENT")) or "#00f0ff"
    try:
        glow = float(settings.get("NEON_GLOW", "0.6"))
    except ValueError:
        glow = 0.6

    out = os.path.expanduser(args.out)
    if os.path.islink(out):
        os.unlink(out)
    os.makedirs(out, exist_ok=True)
    write_css(out, settings)
    src, count = build_icons(os.path.expanduser(args.klipperscreen), out,
                             args.source_theme, icon_color, glow)
    print("afc-neon theme: %d icons from %s, icon color %s, glow %s"
          % (count, src, icon_color, glow))
    return 0


if __name__ == "__main__":
    sys.exit(main())
