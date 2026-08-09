#!/usr/bin/env python3
"""SwiftBar menu-bar front end for ncstatus.

<xbar.title>Nextcloud Sync Status</xbar.title>
<xbar.author>ncstatus</xbar.author>
<xbar.desc>Shows Nextcloud upload progress and files that exist only locally.</xbar.desc>
<xbar.dependencies>python3</xbar.dependencies>

Renders `ncstatus --json`. All the logic lives in the CLI; this only formats.
The menu bar is glanceable state, so it answers one question at a time: is
anything stranded on this Mac? That outranks progress, because a file with no
server copy is the only condition here that can actually lose data.
"""
import base64
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NCSTATUS = os.path.join(HERE, "ncstatus")
ICON_DIR = os.path.join(HERE, "icons")
OPEN = "/usr/bin/open"
GB = 1024 ** 3
MB = 1024 ** 2
TOP_FOLDERS = 6
FILES_PER_FOLDER = 12

# SwiftBar accepts "light,dark" colour pairs, and a dropdown is drawn over a
# very different background in each theme - one fixed colour is always wrong in
# one of them. Grey was the worst: barely visible either way. So most rows now
# carry NO colour at all (the system default is always legible), and the few
# that do use a pair picked for contrast against both backgrounds.
RED = "#b3261e,#ff9a8f"
AMBER = "#7a4b00,#ffc46b"
GREEN = "#1b5e20,#7ee787"
MUTED = "#54585c,#b9c0c7"      # replaces "gray" - a real pair, not a guess


def human(n):
    if n is None:
        return "?"
    if n >= GB:
        return "%.2f GB" % (n / GB)
    if n >= MB:
        return "%.0f MB" % (n / MB)
    return "%.0f KB" % (n / 1024.0)


def clean(text):
    # "|" separates text from parameters in SwiftBar's format, so it can never
    # appear in a filename we echo back.
    return str(text).replace("|", "¦")


def quote(value):
    """Quote a parameter value - these paths have spaces and non-ASCII in them."""
    return '"%s"' % str(value).replace('"', '\\"')


def icon(name):
    """base64 PNG for the menu bar, or None if the file is missing.

    Regenerate with `/usr/bin/python3 make_icons.py` (needs Pillow).

    The healthy mark is drawn white and shown as a TEMPLATE image, so macOS
    paints it white on a dark menu bar and black on a light one. The alert mark
    is a normal image, because a template would be flattened to the system tint
    and the red - which is the entire signal - would be lost.
    """
    try:
        with open(os.path.join(ICON_DIR, name + ".png"), "rb") as fh:
            return base64.b64encode(fh.read()).decode()
    except OSError:
        return None


def emit(text="", depth=0, **params):
    prefix = "--" * depth
    if params:
        parts = " ".join("%s=%s" % (k, v) for k, v in params.items())
        print("%s%s | %s" % (prefix, clean(text), parts))
    else:
        print("%s%s" % (prefix, clean(text)))


def open_folder(path):
    """Params that make a row open `path` in the Finder."""
    return {"bash": quote(OPEN), "param1": quote(path), "terminal": "false"}


def reveal_file(path):
    """Params that make a row reveal (select) `path` in the Finder."""
    return {"bash": quote(OPEN), "param1": "-R", "param2": quote(path),
            "terminal": "false"}


def fail(headline, detail):
    emit(headline, color=RED)
    emit("---")
    emit(detail, font="Menlo", size=12)
    emit("Refresh now", refresh="true")
    sys.exit(0)


def main():
    if not os.access(NCSTATUS, os.X_OK):
        fail("⚠︎ ncstatus", "not found or not executable at %s" % NCSTATUS)
    try:
        proc = subprocess.run([NCSTATUS, "--json"], capture_output=True,
                              text=True, timeout=45)
    except subprocess.TimeoutExpired:
        # Never let a wedged daemon wedge the menu bar too.
        fail("⚠︎ ncstatus",
             "timed out after 45s - the File Provider daemon is not responding")
    if proc.returncode != 0 or not proc.stdout.strip():
        fail("⚠︎ ncstatus", (proc.stderr or "no output").strip()[:400])
    try:
        d = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        fail("⚠︎ ncstatus", "bad JSON: %s" % exc)

    root = d.get("root")
    stuck = d.get("not_on_server") or {}
    n_stuck = stuck.get("files", 0)
    gave_up = stuck.get("gave_up", 0)
    files = stuck.get("file_list") or []
    if not isinstance(files, list):
        files = []
    up, tot = d.get("uploaded_bytes"), d.get("upload_total_bytes")
    archived = d.get("archived_folders") or []
    pending = d.get("pending_deletes", 0)

    def abspath(rel):
        if not root or not rel or rel == "?":
            return None
        return rel if os.path.isabs(rel) else os.path.join(root, rel)

    # ---- menu bar -----------------------------------------------------------
    # Icon only when something is wrong - no count. The number was noise: one
    # stranded file and twenty are the same call to action, and the detail is
    # one click away.
    alert, ok = icon("alert"), icon("ok")
    if n_stuck:
        if alert:
            emit("", image=alert)
        else:
            emit("⚠︎", color=RED)
    elif tot and up is not None and up < tot:
        # Percentage stays only while a transfer is running: it is live
        # information, not a problem count, and it is the thing Nextcloud 34
        # stopped showing.
        # No leading space: SwiftBar already inserts its own gap between the
        # image and the title, and anything extra reads as a floating number.
        pct = "%d%%" % round(100.0 * up / tot)
        emit(pct, templateImage=ok) if ok else emit("☁︎ " + pct)
    else:
        emit("", templateImage=ok) if ok else emit("☁︎")

    # ---- dropdown -----------------------------------------------------------
    emit("---")
    if root:
        emit(os.path.basename(root), size=13, **open_folder(root))
    else:
        emit("no live sync folder", size=13, color=AMBER)

    if tot and up is not None and up < tot:
        emit("Uploading   %s of %s" % (human(up), human(tot)), size=13)
    elif tot:
        emit("Up to date   %s" % human(tot), size=13, color=GREEN)
    else:
        emit("Nothing transferring", size=13, color=GREEN)

    emit("---")
    if n_stuck:
        emit("%d file%s not on server   %s"
             % (n_stuck, "" if n_stuck == 1 else "s", human(stuck.get("bytes"))),
             size=14, color=RED)
        emit("these exist only on this Mac", size=12, color=MUTED)
        if gave_up:
            emit("%d given up on — no more retries" % gave_up, size=12, color=RED)

        by_folder = {}
        for f in files:
            by_folder.setdefault(f.get("folder", "?"), []).append(f)
        ranked = sorted((stuck.get("by_folder") or {}).items(),
                        key=lambda kv: -kv[1]["bytes"])
        emit("---")
        for name, agg in ranked[:TOP_FOLDERS]:
            target = abspath(name)
            label = "%s   %s" % (human(agg["bytes"]), name)
            if target:
                emit(label, size=13, **open_folder(target))
            else:
                emit(label, size=13)
            for f in sorted(by_folder.get(name, []),
                            key=lambda f: -f.get("bytes", 0))[:FILES_PER_FOLDER]:
                fpath = abspath(os.path.join(name, f.get("name", "")))
                flabel = "%s   %s" % (human(f.get("bytes")), f.get("name", "?"))
                if fpath:
                    emit(flabel, depth=1, size=12, **reveal_file(fpath))
                else:
                    emit(flabel, depth=1, size=12)
        if len(ranked) > TOP_FOLDERS:
            emit("… %d more folders" % (len(ranked) - TOP_FOLDERS),
                 size=12, color=MUTED)
    else:
        emit("Everything local is on the server", size=14, color=GREEN)

    if pending or d.get("errors"):
        emit("---")
    if pending:
        emit("%d deletions queued to the server" % pending, size=12, color=AMBER)
    for code, count in sorted((d.get("errors") or {}).items(),
                              key=lambda kv: -kv[1]):
        emit("%d × FP %s" % (count, code), size=12, color=AMBER)

    if archived:
        emit("---")
        emit("%d archived folder%s — no live domain syncs these"
             % (len(archived), "" if len(archived) == 1 else "s"),
             size=12, color=MUTED)
        base = os.path.expanduser("~/Library/CloudStorage")
        for name in archived:
            emit(name, size=12, **open_folder(os.path.join(base, name)))

    emit("---")
    emit("Open full report…", bash=quote(NCSTATUS), param1="--files",
         terminal="true")
    emit("Refresh now", refresh="true")


if __name__ == "__main__":
    main()
