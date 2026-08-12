#!/usr/bin/env python3
"""SwiftBar menu-bar front end for ncstatus.

<xbar.title>Nextcloud Sync Status</xbar.title>
<xbar.author>ncstatus</xbar.author>
<xbar.desc>Shows Nextcloud upload progress and files that exist only locally.</xbar.desc>
<xbar.dependencies>python3</xbar.dependencies>

Renders `ncstatus --json`. All the logic lives in the CLI; this only formats.
The menu bar is glanceable state, so it answers one question at a time - but
"anything stranded?" turned out to be the wrong question to ask ALONE. A file
queued behind a 37 GB upload is also "not on the server", and answering yes to
that painted the bar red for days on end, which taught the eye to ignore it.

So the question is now "is this sync healthy, busy, or in trouble?", in three
states: up to date, working (with how far along and how much longer), and needs
attention. Red means red again.
"""
import base64
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NCSTATUS = os.path.join(HERE, "ncstatus")
ICON_DIR = os.path.join(HERE, "icons")
OPEN = "/usr/bin/open"
GB = 1024 ** 3
MB = 1024 ** 2
TOP_FOLDERS = 6
FILES_PER_FOLDER = 12

# Sample history and last-rendered menu, kept out of the repo and out of the
# sync folder. ncstatus writes the first only because we pass --state.
CACHE_DIR = os.path.expanduser("~/Library/Caches/ncstatus")
STATE_FILE = os.path.join(CACHE_DIR, "samples.json")
MENU_CACHE = os.path.join(CACHE_DIR, "menu.json")

# Every reading costs a full `fileproviderctl dump`: ~4 seconds of work by the
# very daemon that is doing the transfer. Early-exiting the dump saves nothing
# (the cost is the daemon composing it, not us reading it), so the only lever is
# how often we ask. The plugin file is named .30s.sh and throttles itself from
# there: refresh at that rate while bytes are actually moving, and drop to every
# other tick when nothing is - which is the cadence it had before, for the case
# where there is nothing new to say.
FAST_EVERY = 25
SLOW_EVERY = 55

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


LINES = []


def emit(text="", depth=0, **params):
    """Queue one menu row. Buffered rather than printed, because the whole menu
    gets cached verbatim and replayed on the ticks we choose not to work."""
    prefix = "--" * depth
    if params:
        parts = " ".join("%s=%s" % (k, v) for k, v in params.items())
        LINES.append("%s%s | %s" % (prefix, clean(text), parts))
    else:
        LINES.append("%s%s" % (prefix, clean(text)))


def flush():
    sys.stdout.write("\n".join(LINES) + "\n")


def short_time(seconds):
    """Compact ETA for the bar itself - '6h18m', '42m', '30s'."""
    if not seconds or seconds != seconds or seconds < 0:
        return None
    seconds = int(seconds)
    if seconds < 90:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    return "%dh%02dm" % (seconds // 3600, (seconds % 3600) // 60)


def load_cache():
    try:
        with open(MENU_CACHE, "r") as fh:
            blob = json.load(fh)
    except (OSError, ValueError):
        return None
    return blob if isinstance(blob, dict) and blob.get("out") else None


def save_cache(fast):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = MENU_CACHE + ".tmp"
        with open(tmp, "w") as fh:
            json.dump({"t": time.time(), "fast": fast,
                       "out": "\n".join(LINES)}, fh)
        os.replace(tmp, MENU_CACHE)
    except OSError:
        pass          # a menu bar that cannot cache still has to render


def open_folder(path):
    """Params that make a row open `path` in the Finder."""
    return {"bash": quote(OPEN), "param1": quote(path), "terminal": "false"}


def reveal_file(path):
    """Params that make a row reveal (select) `path` in the Finder."""
    return {"bash": quote(OPEN), "param1": "-R", "param2": quote(path),
            "terminal": "false"}


def fail(headline, detail):
    """Report a problem with the TOOL - never cached, so a transient hiccup
    cannot stick around pretending to be the sync's state."""
    emit(headline, color=RED)
    emit("---")
    emit(detail, font="Menlo", size=12)
    emit("Refresh now", refresh="true")
    flush()
    sys.exit(0)


def main():
    # Cheap path first: if the last render is still fresh for the cadence it was
    # taken at, replay it and do not wake the daemon at all.
    cached = load_cache()
    if cached:
        age = time.time() - cached.get("t", 0)
        if age < (FAST_EVERY if cached.get("fast") else SLOW_EVERY):
            sys.stdout.write(cached["out"] + "\n")
            return

    if not os.access(NCSTATUS, os.X_OK):
        fail("⚠︎ ncstatus", "not found or not executable at %s" % NCSTATUS)
    try:
        proc = subprocess.run([NCSTATUS, "--json", "--state", STATE_FILE],
                              capture_output=True, text=True, timeout=45)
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
    archived = d.get("archived_folders") or []
    pending = d.get("pending_deletes", 0)

    def abspath(rel):
        if not root or not rel or rel == "?":
            return None
        return rel if os.path.isabs(rel) else os.path.join(root, rel)

    prog = d.get("progress") or {}
    state = prog.get("state", "ok")
    pct, direction = prog.get("percent"), prog.get("direction")
    eta = short_time(prog.get("eta_seconds"))
    rate = prog.get("rate_bytes_per_s")
    left = prog.get("remaining_bytes")
    still = short_time(prog.get("still_for_seconds"))
    fast = bool(direction)          # bytes in flight = worth watching closely

    # ---- menu bar -----------------------------------------------------------
    # Colour is the state; text is only there when it is live information.
    # Notably the backlog count is NOT in the bar: it was 5050 for days during
    # one ordinary music upload, and a number that never changes is furniture.
    # A percentage that climbs and a time that falls are worth a glance.
    # No leading space in the text: SwiftBar already inserts its own gap after
    # the image, and anything extra reads as a floating number.
    alert, working, ok = icon("alert"), icon("sync"), icon("ok")
    if state == "error":
        text = "%d stuck" % gave_up if gave_up else ""
        emit(text, image=alert) if alert else emit("⚠︎ " + text, color=RED)
    elif state == "stalled":
        emit("stalled", image=alert) if alert else emit("⚠︎ stalled", color=RED)
    elif state == "syncing":
        bits = []
        if pct is not None:
            bits.append("%d%%" % round(pct))
        if eta:
            bits.append(eta)
        text = " · ".join(bits) or "syncing"
        emit(text, image=working) if working else emit("↑ " + text, color=AMBER)
    else:
        emit("", templateImage=ok) if ok else emit("☁︎")

    # ---- dropdown -----------------------------------------------------------
    emit("---")
    if root:
        emit(os.path.basename(root), size=13, **open_folder(root))
    else:
        emit("no live sync folder", size=13, color=AMBER)

    verb = {"up": "Uploading", "down": "Downloading",
            "both": "Transferring"}.get(direction, "Syncing")
    if state == "syncing":
        emit("%s   %s of %s" % (verb, human(prog.get("done_bytes")),
                                human(prog.get("total_bytes"))),
             size=13, color=AMBER)
        detail = []
        if pct is not None:
            detail.append("%.1f%% done" % pct)
        if left:
            detail.append("%s left" % human(left))
        if eta:
            detail.append("~%s at %s/s" % (eta, human(rate)))
        elif not rate:
            # One reading cannot make a rate. Say so rather than show a zero.
            detail.append("measuring rate…")
        emit("   ".join(detail), size=12, color=MUTED)
    elif state == "stalled":
        emit("Stalled", size=13, color=RED)
        emit("nothing has moved for %s" % (still or "a while"),
             size=12, color=MUTED)
    elif state == "error":
        emit("Sync needs attention", size=13, color=RED)
    else:
        emit("Up to date", size=13, color=GREEN)

    emit("---")
    if n_stuck:
        # The same files, described by what is actually happening to them. While
        # the queue is draining they are a backlog, not a loss risk.
        if state == "syncing":
            emit("%d file%s queued   %s"
                 % (n_stuck, "" if n_stuck == 1 else "s",
                    human(stuck.get("bytes"))), size=14, color=AMBER)
            emit("not on the server yet — %s"
                 % ("being uploaded now" if direction in ("up", "both")
                    else "waiting in the queue"), size=12, color=MUTED)
        else:
            emit("%d file%s not on server   %s"
                 % (n_stuck, "" if n_stuck == 1 else "s",
                    human(stuck.get("bytes"))), size=14, color=RED)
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

    save_cache(fast)
    flush()


if __name__ == "__main__":
    main()
