#!/usr/bin/env python3
"""Careful edits to Klipper / Moonraker / KlipperScreen config files.

Used by install.sh. Every edit keeps comments and layout, never touches the
auto-generated blocks (Klipper's SAVE_CONFIG block, KlipperScreen's #~# block),
and is idempotent: running it twice changes nothing the second time.

  cfgtool.py ensure-line FILE LINE [--after REGEX]
  cfgtool.py remove-line FILE LINE
  cfgtool.py has-section FILE SECTION
  cfgtool.py get FILE SECTION KEY
  cfgtool.py set FILE SECTION KEY VALUE
  cfgtool.py add-block FILE SECTION BLOCKFILE      (adds if the section is missing)
  cfgtool.py remove-section FILE SECTION
  cfgtool.py includes FILE                         (prints [include ...] targets)
"""
import os
import re
import sys

PROTECTED_MARKERS = (
    "#*# <---------------------- SAVE_CONFIG",   # Klipper
    "#~# --- Do not edit below this line",        # KlipperScreen
)
SECTION_RE = re.compile(r"^\[([^\]]+)\]\s*(#.*)?$")


def read(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return f.read().split("\n")


def write(path, lines):
    text = "\n".join(lines)
    if not text.endswith("\n"):
        text += "\n"
    tmp = path + ".afcs_tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    if os.path.exists(path):
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
    os.replace(tmp, path)


def editable_end(lines):
    """Index of the first line of an auto-generated block, or len(lines)."""
    for i, line in enumerate(lines):
        if any(line.startswith(marker) for marker in PROTECTED_MARKERS):
            return i
    return len(lines)


def insert_before_protected(lines, new_lines):
    end = editable_end(lines)
    # keep exactly one blank line before the protected block
    while end > 0 and lines[end - 1].strip() == "":
        end -= 1
    block = list(new_lines)
    if end > 0:
        block = [""] + block
    rest = lines[end:]
    while rest and rest[0].strip() == "":
        rest.pop(0)
    if rest:
        block = block + [""]
    return lines[:end] + block + rest


def find_section(lines, section):
    """(start, end) line indexes of a section's body in the editable part."""
    limit = editable_end(lines)
    start = None
    for i in range(limit):
        m = SECTION_RE.match(lines[i].strip())
        if m:
            if start is not None:
                return start, i
            if m.group(1).strip() == section:
                start = i
    if start is not None:
        return start, limit
    return None


def cmd_ensure_line(path, line, after=None):
    lines = read(path)
    if any(x.strip() == line.strip() for x in lines[:editable_end(lines)]):
        return 0
    if after:
        rx = re.compile(after)
        for i in range(editable_end(lines)):
            if rx.search(lines[i]):
                lines.insert(i + 1, line)
                write(path, lines)
                return 0
    write(path, insert_before_protected(lines, [line]))
    return 0


def cmd_remove_line(path, line):
    lines = read(path)
    changed = False
    i = 0
    while i < editable_end(lines):
        if lines[i].strip() == line.strip():
            del lines[i]
            changed = True
            # don't leave a run of blank lines where the line was
            while 0 < i < len(lines) and lines[i - 1].strip() == "" and lines[i].strip() == "":
                del lines[i]
        else:
            i += 1
    if changed:
        write(path, lines)
    return 0


def cmd_has_section(path, section):
    return 0 if find_section(read(path), section) else 1


def cmd_get(path, section, key):
    lines = read(path)
    span = find_section(lines, section)
    if not span:
        return 1
    rx = re.compile(r"^\s*%s\s*[:=]\s*(.*?)\s*(#.*)?$" % re.escape(key))
    for i in range(span[0] + 1, span[1]):
        m = rx.match(lines[i])
        if m:
            print(m.group(1))
            return 0
    return 1


def cmd_set(path, section, key, value):
    lines = read(path)
    span = find_section(lines, section)
    if not span:
        write(path, insert_before_protected(lines, ["[%s]" % section, "%s: %s" % (key, value)]))
        return 0
    start, end = span
    rx = re.compile(r"^(\s*)%s(\s*)[:=]" % re.escape(key))
    commented = re.compile(r"^\s*#\s*%s\s*[:=]" % re.escape(key))
    for i in range(start + 1, end):
        m = rx.match(lines[i])
        if m:
            comment = ""
            if "#" in lines[i]:
                comment = "  " + lines[i][lines[i].index("#"):]
            lines[i] = "%s%s: %s%s" % (m.group(1), key, value, comment)
            # drop continuation lines of the old (multi-line) value
            j = i + 1
            while j < end and lines[j][:1] in (" ", "\t") and lines[j].strip() \
                    and not lines[j].strip().startswith("#"):
                del lines[j]
                end -= 1
            write(path, lines)
            return 0
    # replace a commented-out default if there is one, else add after the header
    for i in range(start + 1, end):
        if commented.match(lines[i]):
            lines.insert(i + 1, "%s: %s" % (key, value))
            write(path, lines)
            return 0
    # after the last real option of the section, not after trailing comments
    # that introduce the next section
    insert_at = start + 1
    for i in range(start + 1, end):
        text = lines[i].strip()
        if text and not text.startswith(("#", ";")):
            insert_at = i + 1
    lines.insert(insert_at, "%s: %s" % (key, value))
    write(path, lines)
    return 0


def cmd_add_block(path, section, block_file):
    lines = read(path)
    if find_section(lines, section):
        return 0
    with open(block_file, encoding="utf-8") as f:
        block = f.read().rstrip("\n").split("\n")
    write(path, insert_before_protected(lines, block))
    return 0


def cmd_remove_section(path, section):
    lines = read(path)
    span = find_section(lines, section)
    if not span:
        return 0
    start, end = span
    # also remove comment lines directly above that belong to the block
    while start > 0 and lines[start - 1].strip().startswith("# AFC Spool Suite"):
        start -= 1
    while end > start and lines[end - 1].strip() == "":
        end -= 1
    del lines[start:end]
    # collapse a double blank line left behind
    if 0 < start < len(lines) and lines[start - 1].strip() == "" and \
            lines[start].strip() == "":
        del lines[start]
    write(path, lines)
    return 0


def cmd_includes(path):
    for line in read(path)[:editable_end(read(path))]:
        m = re.match(r"^\s*\[include\s+([^\]]+)\]", line)
        if m:
            print(m.group(1).strip())
    return 0


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    cmd, path = argv[1], os.path.expanduser(argv[2])
    rest = argv[3:]
    if cmd == "ensure-line":
        after = None
        if "--after" in rest:
            idx = rest.index("--after")
            after = rest[idx + 1]
            rest = rest[:idx] + rest[idx + 2:]
        return cmd_ensure_line(path, rest[0], after)
    if cmd == "remove-line":
        return cmd_remove_line(path, rest[0])
    if cmd == "has-section":
        return cmd_has_section(path, rest[0])
    if cmd == "get":
        return cmd_get(path, rest[0], rest[1])
    if cmd == "set":
        return cmd_set(path, rest[0], rest[1], rest[2])
    if cmd == "add-block":
        return cmd_add_block(path, rest[0], rest[1])
    if cmd == "remove-section":
        return cmd_remove_section(path, rest[0])
    if cmd == "includes":
        return cmd_includes(path)
    print("unknown command %s" % cmd)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
