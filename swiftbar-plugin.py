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

So the question is now "is this sync healthy, busy, or in trouble?" - and
"busy" needed splitting too, because a queue can be draining nicely and still be
leaving files behind it. Four colours:

    white   nothing to do, everything local is on the server
    green   working, and nothing needs you
    amber   working, but some files have been given up on
    red     nothing is going to finish without you

Red is the only one that means act now, and it is the rarest. That is the point.
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
NCSTATUS = os.path.join(HERE, "ncstatus")
CLEANUP = os.path.join(HERE, "ncstatus-cleanup")
ICON_DIR = os.path.join(HERE, "icons")
OPEN = "/usr/bin/open"
GB = 1024 ** 3
MB = 1024 ** 2
TOP_FOLDERS = 6
# Five per section, everywhere. A dropdown is read at a glance, and a dozen
# rows of near-identical filenames is a wall - the count and the "… N more" row
# carry the scale, the five carry the specifics.
FILES_PER_FOLDER = 5
GIVEN_UP_SHOWN = 5             # abandoned files named outright, largest first
SKIPPED_SHOWN = 5              # excluded files named before the "… N more" row
BROKEN_SHOWN = 5               # files with no data behind them
REJECTED_SHOWN = 5             # files whose changes the server refused
CHUNKS_WORTH_SAYING = GB       # leaked upload staging worth a row
CHUNKS_ALERT_BYTES = 10 * GB   # ...and worth marking the icon over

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

# A dropdown is drawn over a very different grey in each appearance, so one
# fixed colour is always wrong in one of them. SwiftBar's "light,dark" pair
# syntax is meant to solve exactly that and, on 2.0.1 in Light mode, did not:
# the pale half came through and amber and red were barely legible on the light
# grey. Which half a given build picks is not worth reverse-engineering, so the
# appearance is read here and ONE colour is emitted. No pair, nothing to
# misinterpret - and the value can be checked against the background by hand.
#
# Dark on light, light on dark. Anything not in this table carries no colour at
# all: the system default is legible in both, and it should stay the majority.
LIGHT = {"red": "#8c1008",     # dark red    - on ~#f2f2f2
         "amber": "#5f3a00",   # dark brown
         "green": "#14561a",
         "muted": "#4a4e52"}
DARK = {"red": "#ff9a8f",      # on ~#2c2c2e
        "amber": "#ffc46b",
        "green": "#7ee787",
        "muted": "#b9c0c7"}


def dark_appearance():
    """True when macOS is drawing menus dark.

    In Light mode the key is ABSENT rather than set to some other value, so a
    non-zero exit is the answer, not an error. Anything that goes wrong reading
    it means Light: the dark palette on a light background is the unreadable
    direction, and a guess should fail towards the legible one.
    """
    try:
        proc = subprocess.run(["/usr/bin/defaults", "read", "-g",
                               "AppleInterfaceStyle"],
                              capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and "dark" in proc.stdout.lower()


DARK_NOW = dark_appearance()
_P = DARK if DARK_NOW else LIGHT
RED, AMBER, GREEN, MUTED = _P["red"], _P["amber"], _P["green"], _P["muted"]

# The states in which the queue is still being worked through. Every "is a
# backlog normal right now?" test goes through this - testing for "syncing"
# alone is what would make the amber state describe its own queue as stranded.
MOVING = ("syncing", "syncing_stuck")


def human(n):
    if n is None:
        return "?"
    if n >= GB:
        return "%.2f GB" % (n / GB)
    if n >= MB:
        return "%.0f MB" % (n / MB)
    if n >= 1024:
        return "%.0f KB" % (n / 1024.0)
    # Below a kilobyte, "0 KB" reads as an empty file and invites the wrong
    # conclusion. A 94-byte file that will not sync is a real file.
    return "%d B" % n


def clean(text):
    # Labels occupy exactly one row and cannot introduce SwiftBar parameters.
    return "".join(c if c.isprintable() else " " for c in str(text)).replace("|", "¦")


def quote(value):
    """Quote ordinary paths; disable actions for ambiguous SwiftBar syntax."""
    value = str(value)
    if any(not c.isprintable() or c in '"\\|' for c in value):
        return None
    return '"%s"' % value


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
    # Never serialize an unsafe path or a second menu row through parameters.
    if any(v is None or any(not c.isprintable() or c == "|" for c in str(v))
           for v in params.values()):
        params = {}
    if params:
        parts = " ".join("%s=%s" % (k, v) for k, v in params.items())
        LINES.append("%s%s | %s" % (prefix, clean(text), parts))
    else:
        LINES.append("%s%s" % (prefix, clean(text)))


def flush():
    sys.stdout.write("\n".join(LINES) + "\n")


def percent(pct, done, places=0):
    """A percentage that never rounds UP, and never reaches 100 while there is
    still work left.

    Both halves of that are the same rule. 99.6% displayed as "100%" next to a
    running ETA reads as a bug in the tool - the sync is plainly not finished,
    so the number is plainly wrong. Truncating instead of rounding fixes the
    common case; the clamp catches the rest, because with tens of thousands of
    files the last fraction of a percent can be the better part of an hour.
    """
    if pct is None:
        return None
    scale = 10.0 ** places
    shown = int(pct * scale) / scale          # floor - 99.97 is not 100
    if not done and shown >= 100.0:
        shown = 100.0 - 1.0 / scale           # 99, or 99.9 at one decimal
    return shown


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
    if (not isinstance(blob, dict) or blob.get("version") != 1
            or not blob.get("out")):
        return None
    # Colours are baked into the cached text, so a render made under the other
    # appearance is not merely stale, it is unreadable. Switching themes costs
    # one extra dump; leaving pale-on-pale rows there for a minute does not.
    return blob if blob.get("dark") == DARK_NOW else None


def save_cache(fast):
    tmp = None
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", prefix=".ncstatus-menu-",
                                         dir=CACHE_DIR, delete=False) as fh:
            tmp = fh.name
            json.dump({"version": 1, "t": time.time(), "fast": fast, "dark": DARK_NOW,
                       "out": "\n".join(LINES)}, fh)
        os.replace(tmp, MENU_CACHE)
        tmp = None
    except OSError:
        pass          # a menu bar that cannot cache still has to render
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def open_folder(path):
    """Params that make a row open `path` in the Finder."""
    return {"bash": quote(OPEN), "param1": quote(path), "terminal": "false"}


def reveal_file(path):
    """Params that make a row reveal (select) `path` in the Finder.

    Falls back to opening the enclosing folder. `open -R` on a path that does
    not exist fails silently, so the row just does nothing when clicked - and a
    name is not always recoverable (the dump redacts it, and un-redacting needs
    a unique match on shape and size). Landing in the right folder beats
    landing nowhere.
    """
    if os.path.lexists(path):
        return {"bash": quote(OPEN), "param1": "-R", "param2": quote(path),
                "terminal": "false"}
    return open_folder(os.path.dirname(path))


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
    # Files the server HAS, whose new contents it refuses. They are in none of
    # the other sections by construction - nothing is missing - so before this
    # existed the whole dropdown could read green over a refused edit.
    rej = d.get("rejected") or {}
    rej_files = rej.get("file_list") or []
    if not isinstance(rej_files, list):
        rej_files = []
    archived = d.get("archived_folders") or []
    pending = d.get("pending_deletes", 0)
    cc = d.get("chunk_cache") or {}
    cc_bytes = cc.get("bytes") or 0

    def abspath(rel):
        if not root or not rel or rel == "?":
            return None
        return rel if os.path.isabs(rel) else os.path.join(root, rel)

    prog = d.get("progress") or {}
    state = prog.get("state", "ok")
    # Decided by the CLI, never re-derived here: two renderers that each add up
    # "what needs a human" their own way are two renderers that will disagree.
    needs_you = prog.get("needs_you", gave_up)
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
    alert, caution = icon("alert"), icon("warn")
    working, ok = icon("sync"), icon("ok")
    if state == "error":
        text = "%d stuck" % gave_up if gave_up else "stuck"
        emit(text, image=alert) if alert else emit("⚠︎ " + text, color=RED)
    elif state == "stalled":
        emit("stalled", image=alert) if alert else emit("⚠︎ stalled", color=RED)
    elif state in MOVING:
        bits = []
        whole = percent(pct, done=False)
        if whole is not None:
            bits.append("%d%%" % whole)
        if eta:
            bits.append(eta)
        hurt = state == "syncing_stuck"
        if hurt and needs_you:
            # The one number in the bar that does not change from tick to tick,
            # and it earns the exception: it is the entire reason the icon is
            # amber and not green, and hue alone is a poor thing to have to
            # notice. It disappears again the moment the count does.
            #
            # "105!" rather than "105 stuck": the word is three times the width
            # of the number and says nothing the amber icon has not already
            # said. The dropdown spells it out for anyone who needs it.
            bits.append("%d!" % needs_you)
        text = " · ".join(bits) or "syncing"
        img = caution if hurt else working
        if img:
            emit(text, image=img)
        else:
            emit("↑ " + text, color=AMBER if hurt else GREEN)
    else:
        # Synced - but if the client is sitting on a large pile of leaked
        # chunks, the mark says so instead of leaving it to the dropdown, which
        # nobody opens when the icon looks fine. Same silhouette, centre filled:
        # not the alert mark, and not plain white either.
        #
        # It CANNOT be a templateImage: a template is masked by alpha and
        # repainted in the system tint, discarding the red that is the whole
        # point. So it is a real-colour image with WHITE rings, and deliberately
        # NOT chosen by dark_appearance() - that reads the SYSTEM THEME, which
        # the dropdown background follows but the MENU BAR does not. The bar
        # follows the desktop picture, so Light mode over a dark wallpaper gives
        # a dark bar, and picking the "light" icon put black rings on it.
        spotted = (icon("okchunks")
                   if cc_bytes >= CHUNKS_ALERT_BYTES else None)
        if spotted:
            emit("", image=spotted)
        elif ok:
            emit("", templateImage=ok)
        else:
            emit("☁︎")

    # ---- dropdown -----------------------------------------------------------
    emit("---")
    if root:
        emit(os.path.basename(root), size=13, **open_folder(root))
    else:
        emit("no live sync folder", size=13, color=AMBER)

    verb = {"up": "Uploading", "down": "Downloading",
            "both": "Transferring"}.get(direction, "Syncing")
    if state in MOVING:
        emit("%s   %s of %s" % (verb, human(prog.get("done_bytes")),
                                human(prog.get("total_bytes"))),
             size=13, color=AMBER if state == "syncing_stuck" else GREEN)
        detail = []
        fine = percent(pct, done=False, places=1)
        if fine is not None:
            detail.append("%.1f%% done" % fine)
        if left:
            detail.append("%s left" % human(left))
        if eta:
            detail.append("~%s at %s/s" % (eta, human(rate)))
        elif not rate:
            # One reading cannot make a rate. Say so rather than show a zero.
            detail.append("measuring rate…")
        emit("   ".join(detail), size=12, color=MUTED)
        if state == "syncing_stuck":
            # Said here as well as in the file list below, because this line is
            # next to the progress - the thing that otherwise reads as "fine".
            # Split by KIND: "will not be retried" is false for a refused edit
            # the daemon is still retrying hourly, and a wrong reason is worse
            # than a vague one when the whole point is to explain the amber.
            if gave_up:
                emit("%d file%s will NOT be retried — the rest is still going"
                     % (gave_up, "" if gave_up == 1 else "s"),
                     size=12, color=AMBER)
            if rej.get("files"):
                emit("%d file%s changed here that the server keeps refusing"
                     % (rej["files"], "" if rej["files"] == 1 else "s"),
                     size=12, color=AMBER)
    elif state == "stalled":
        emit("Stalled", size=13, color=RED)
        emit("nothing has moved for %s" % (still or "a while"),
             size=12, color=MUTED)
    elif state == "error":
        emit("Nothing left is being retried", size=13, color=RED)
        emit("the queue has been given up on — it needs you", size=12,
             color=MUTED)
    else:
        emit("Up to date", size=13, color=GREEN)

    emit("---")
    if n_stuck:
        # The same files, described by what is actually happening to them. While
        # the queue is draining they are a backlog, not a loss risk.
        if state in MOVING:
            emit("%d file%s queued   %s"
                 % (n_stuck, "" if n_stuck == 1 else "s",
                    human(stuck.get("bytes"))),
                 size=14, color=AMBER if state == "syncing_stuck" else GREEN)
            emit("not on the server yet — %s"
                 % ("being uploaded now" if direction in ("up", "both")
                    else "waiting in the queue"), size=12, color=MUTED)
        else:
            emit("%d file%s not on server   %s"
                 % (n_stuck, "" if n_stuck == 1 else "s",
                    human(stuck.get("bytes"))), size=14, color=RED)
            emit("these exist only on this Mac", size=12, color=MUTED)
        # The abandoned files, listed first and on their own. In the amber state
        # they are a small minority inside a much larger healthy backlog, and
        # the folder breakdown below is ranked by size - so the files that
        # actually need a human would be buried among hundreds that need
        # nothing. Naming them is the whole difference between "something is
        # stuck" and "this is stuck".
        abandoned = sorted((f for f in files if f.get("gave_up")),
                           key=lambda f: -f.get("bytes", 0))
        if gave_up and not abandoned:
            # No file list to name them with (an older CLI, or --json without
            # one): the count is still worth saying.
            emit("%d given up on — no more retries" % gave_up, size=12, color=RED)
        if abandoned:
            emit("---")
            emit("%d given up on — no more retries" % len(abandoned),
                 size=13, color=RED)
            for f in abandoned[:GIVEN_UP_SHOWN]:
                rel = os.path.join(f.get("folder", "?"), f.get("name", "?"))
                fpath = abspath(rel)
                flabel = "%s   %s" % (human(f.get("bytes")), rel)
                if fpath:
                    emit(flabel, size=12, **reveal_file(fpath))
                else:
                    emit(flabel, size=12)
            if len(abandoned) > GIVEN_UP_SHOWN:
                emit("… %d more" % (len(abandoned) - GIVEN_UP_SHOWN),
                     size=12, color=MUTED)
            if state in MOVING:
                emit("everything else below is only waiting its turn",
                     size=11, color=MUTED)

        # ...and when that list already names every file there is, the folder
        # breakdown would be the same names a second time, indented.
        fully_named = (abandoned and len(abandoned) == n_stuck
                       and len(abandoned) <= GIVEN_UP_SHOWN)

        by_folder = {}
        for f in files:
            by_folder.setdefault(f.get("folder", "?"), []).append(f)
        ranked = [] if fully_named else sorted(
            (stuck.get("by_folder") or {}).items(), key=lambda kv: -kv[1]["bytes"])
        if ranked:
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
    elif rej.get("files"):
        # True to the letter and misleading on its own: every local file IS on
        # the server - at an older version. Green here is what let a refused
        # edit hide behind a clean-looking dropdown.
        emit("Every local file exists on the server", size=14, color=AMBER)
        emit("but not every local change — see below", size=12, color=MUTED)
    else:
        emit("Everything local is on the server", size=14, color=GREEN)

    # Refused updates, first of the problem sections and above broken files: it
    # is the one where the only copy of the data is the one on this Mac, and
    # nothing else in this dropdown reports it - the file is not missing, so
    # every "not on server" count is legitimately zero while it sits here.
    if rej.get("files"):
        emit("---")
        emit("%d change%s the server refused   %s"
             % (rej["files"], "" if rej["files"] == 1 else "s",
                human(rej.get("bytes"))), size=13, color=RED)
        emit("these edits exist only on this Mac", size=11, color=MUTED)
        for f in rej_files[:REJECTED_SHOWN]:
            rel = os.path.join(f.get("folder", "?"), f.get("name", "?"))
            fpath = abspath(rel)
            emit("%s   %s" % (human(f.get("bytes")), rel), size=12,
                 **(reveal_file(fpath) if fpath else {}))
            if f.get("why"):
                emit(f["why"], depth=1, size=11, color=MUTED)
            if f.get("retry"):
                emit("%d attempts · %s" % (f.get("attempts") or 0, f["retry"]),
                     depth=1, size=11, color=MUTED)
        if len(rej_files) > REJECTED_SHOWN:
            emit("… %d more" % (len(rej_files) - REJECTED_SHOWN),
                 size=12, color=MUTED)

    # Broken: no data behind the file, so it can never upload however often it
    # is retried. Red, because unlike skipped these genuinely need a human - and
    # unlike the stuck list, retrying is not the answer.
    #
    # NO bulk delete here, on purpose. Skipped files are known junk the client
    # itself refuses; a broken file is a document whose contents are missing,
    # and the right response is to look at it and find the original. A one-click
    # "delete all" over that is a way to lose the only record that it existed.
    brk = d.get("broken") or {}
    brk_files = brk.get("file_list") or []
    if brk.get("files"):
        emit("---")
        emit("%d broken   %s" % (brk["files"], human(brk.get("bytes"))),
             size=13, color=RED)
        emit("no data on disk — these can never upload", size=11, color=MUTED)
        for f in brk_files[:BROKEN_SHOWN]:
            rel = os.path.join(f.get("folder", "?"), f.get("name", "?"))
            fpath = abspath(rel)
            emit("%s   %s" % (human(f.get("bytes")), rel), size=12,
                 **(reveal_file(fpath) if fpath else {}))
        if len(brk_files) > BROKEN_SHOWN:
            emit("… %d more" % (len(brk_files) - BROKEN_SHOWN),
                 size=12, color=MUTED)
        emit("empty here and absent on the server — fix these by hand",
             size=11, color=MUTED)

    # Skipped: excluded by the client's own rules, so deliberately muted and
    # kept well away from the red/amber rows. Nothing here is broken - but a
    # file that will never sync lives only on this Mac, which is worth knowing.
    skipped = d.get("skipped") or {}
    sk_files = skipped.get("file_list") or []
    if skipped.get("files"):
        emit("---")
        emit("%d skipped   %s" % (skipped["files"], human(skipped.get("bytes"))),
             size=13, color=MUTED)
        emit("excluded by sync rules — these will never upload",
             size=11, color=MUTED)
        for f in sk_files[:SKIPPED_SHOWN]:
            rel = os.path.join(f.get("folder", "?"), f.get("name", "?"))
            fpath = abspath(rel)
            emit(rel, size=12, color=MUTED,
                 **(reveal_file(fpath) if fpath else {}))
        if len(sk_files) > SKIPPED_SHOWN:
            emit("… %d more" % (len(sk_files) - SKIPPED_SHOWN),
                 size=12, color=MUTED)
        # The only row in this plugin that changes anything. It shells out to a
        # separate script on purpose: `ncstatus` itself stays read-only, and the
        # deleting lives somewhere you can read in one sitting.
        #
        # RED, not MUTED: every other row in this section is a filename, and an
        # action that deletes must not be mistaken for one more of them. RED is
        # dark (#8c1008) on a light menu and light (#ff9a8f) on a dark one - the
        # palette flips rather than pairing, because a genuinely dark red is
        # unreadable against a dark menu bar.
        if os.path.exists(CLEANUP):
            emit("Delete skipped files…", size=12, color=RED,
                 bash=quote(CLEANUP), terminal="false", refresh="true")

    # Leaked upload staging. Shown ALWAYS above the threshold, not only when the
    # queue is idle: "a third of your disk is gone" is worth knowing mid-sync,
    # and hiding it until the queue happens to be empty means it is never seen.
    # The ACTION is gated though - while a transfer runs, some of these chunks
    # are the transfer.
    if cc_bytes >= CHUNKS_WORTH_SAYING:
        emit("---")
        emit("%s in upload chunks   %d folders"
             % (human(cc["bytes"]), cc.get("dirs", 0)), size=13, color=AMBER,
             **open_folder(cc["path"]))
        emit("staged by the client and never cleaned up — desktop#8995",
             size=11, color=MUTED)
        if state == "ok":
            emit("Remove upload chunks…", size=12, color=RED,
                 bash=quote(CLEANUP), param1="--chunks",
                 terminal="false", refresh="true")
        else:
            emit("cannot clean while syncing — some of these are in use",
                 size=11, color=MUTED)

    if pending or d.get("errors"):
        emit("---")
    if pending:
        emit("%d deletions queued to the server" % pending, size=12, color=AMBER)
    # The key already carries its domain ("FP -2005", "Cocoa 512") - prefixing
    # a hard-coded "FP" here mislabelled every error raised anywhere else.
    for code, count in sorted((d.get("errors") or {}).items(),
                              key=lambda kv: -kv[1]):
        emit("%d × %s" % (count, code), size=12, color=AMBER)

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
