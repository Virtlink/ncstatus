# ncstatus — manual

- [The problem it solves](#the-problem-it-solves)
- [Install](#install)
- [Command reference](#command-reference)
- [Reading the output](#reading-the-output)
- [Menu-bar icon (SwiftBar)](#menu-bar-icon-swiftbar)
- [JSON output](#json-output)
- [How it works](#how-it-works)
- [Troubleshooting](#troubleshooting)
- [Limitations](#limitations)

---

## The problem it solves

Modern macOS Nextcloud clients don't keep an ordinary folder any more. They plug
into Apple's **File Provider** framework — the same mechanism iCloud Drive and
Dropbox use — and your files live under `~/Library/CloudStorage/`.

The pieces:

- **`fileproviderd`** — an Apple system daemon. It owns the folder, the database,
  the scheduling and the retry logic. It is in charge.
- **The client's File Provider extension** — a plugin the daemon loads, whose job
  is to speak WebDAV to your server when asked. It does not decide *when*.
- **The app you see** — largely settings and status.

This matters when sync misbehaves: the interesting state belongs to **Apple's
daemon**, not to the client. The client's own logs can look perfectly clean while
the daemon has quietly given up.

### The three states

| State | Bytes on disk | Reported size |
|---|---|---|
| Materialized | Yes | Real size |
| **Dataless** (placeholder) | **None** | **Also the real size** |
| Never uploaded | Yes | Real size |

That second row causes most of the confusion. A cloud-only file reports its full
size to everything that asks. `ls -l` says 2 GB. Get Info says 2 GB. Add up a
folder and the total includes files that aren't there.

The truth lives in two less obvious places: the file's **block count** is zero
(space reported, none allocated) and macOS sets the **`SF_DATALESS`** flag on it.
That flag is what `ncstatus --scan` uses to separate real files from placeholders.

### Why sync stops silently

Failed operations are throttled with exponential backoff. Retry intervals stretch
out and eventually reach `next: 'never'` — permanent throttling. The daemon has
stopped trying and will not resume on its own. This is deliberate (it avoids
hammering a server that keeps refusing), but it means **a stalled sync doesn't
announce itself**. `ncstatus` reports those items explicitly as *given up on*.

### Anything reading a file downloads it

Opening, copying, checksumming, Quick Look, a backup tool walking the tree — any
read of a placeholder blocks until the bytes arrive. This is why `ncstatus` never
opens files, and why `--scan` is opt-in.

---

## Install

Requires macOS and Python 3 (system Python is fine). No third-party packages.

```sh
git clone https://github.com/<you>/ncstatus.git
cd ncstatus
./ncstatus
ln -s "$PWD/ncstatus" /usr/local/bin/ncstatus   # optional
```

---

## Command reference

| Flag | Meaning |
|---|---|
| *(none)* | Summary: progress, stranded files by folder, errors, archived folders |
| `--files` | List individual stuck files, with real filenames recovered |
| `--all` | Show every affected folder instead of the top 12 |
| `--limit N` | Number of folders to show (default 12) |
| `--limit-files N` | Number of files to show with `--files` (default 40) |
| `--watch SECS` | Refresh every SECS; adds a live transfer rate and ETA |
| `--state PATH` | Remember readings in PATH: rate, ETA, and moving vs stalled |
| `--json` | Machine-readable output |
| `--scan` | Also tally materialized vs cloud-only on disk — **slow**, see below |
| `--domain UUID` | Pick a domain explicitly (needed if you have more than one) |
| `--root PATH` | Point at a sync folder explicitly |
| `--list-domains` | List registered Nextcloud File Provider domains |
| `--no-color` | Disable ANSI colour (also automatic when piped) |

### On `--watch`, `--state`, and the ETA

An ETA needs a **rate**, and a rate needs two samples. A single reading is a
photograph: it can say what is queued, never whether the queue is moving.

`--watch` samples in memory while it runs. `--state PATH` carries samples
*between* runs, which is what lets a one-shot invocation — a menu-bar refresh, a
cron job — report a rate, an ETA, and the difference between a queue that is
draining and one that nothing is happening to. It is the only thing in the tool
that writes, and only to the path you name.

Two numbers in there are deliberate, and both came from measuring a real 37 GB
upload every 60 seconds for 42 minutes:

- **The rate is averaged over 15 minutes**, not over the last tick. Per-tick
  deltas on that healthy transfer ranged from 6 MB to 198 MB — an ETA taken from
  a single pair of readings flapped between 40 minutes and 40 hours.
- **"Stalled" means ten minutes without movement.** Two of those 41 ticks showed
  *exactly* zero movement while nothing whatsoever was wrong. A tool that cried
  stalled on one quiet minute would do so several times an hour, and you would
  quite correctly stop believing it.

Movement counts if *any* of these changed: bytes transferred, the number of files
in the backlog, or the bytes in it.

### On `--scan` being slow

`--scan` walks the whole sync folder. On a File Provider volume every directory
listing can make the daemon fetch metadata from the server. On a freshly
re-registered domain this took **over six minutes** in testing. Everything else
`ncstatus` does is near-instant, so the walk is opt-in rather than default.

---

## Reading the output

### The headline

```
Nextcloud  SYNCING   /Users/you/Library/CloudStorage/Nextcloud-…
```

One of five verdicts, and they are not interchangeable:

| Word | Meaning |
|---|---|
| `UP TO DATE` | Nothing queued, nothing transferring. |
| `SYNCING` | There is a backlog and it is being worked through. |
| `SYNCING - N STUCK` | The queue is being worked through, but `N` files are being left behind: the OS has given up on them (`next: never`), or the server keeps refusing their changes. They will still be there when the rest finishes. |
| `STALLED` | There is a backlog and nothing has moved for ten minutes. |
| `STUCK` | Nothing left in the queue is still being retried, and no transfer is running. This one will not resolve itself. |

`SYNCING` is also what you get before there is enough history to judge: a tool
that has just started watching has no grounds to call anything stuck.

**Why `STUCK` is the strict one.** An earlier version raised it the moment *any*
file was abandoned, which sounds right and is not: during a large upload a
handful of failures sits behind hundreds of files that are transferring
perfectly well, and a red light that is on while everything is working is a red
light you learn to ignore. `STUCK` now means the queue has nothing left in it
that anybody is still trying to send — the amber verdict is where "some of this
needs you, eventually" lives.

### The progress bar

```
████████████░░░░░░░░░░░░  61.2% ↑ 2.68 GB / 4.38 GB   1.1 MB/s   ~26m12s left
```

The daemon's byte progress through the transfer session it is currently running,
with `↑` upload, `↓` download, `↕` both. Within a session the counter is
cumulative and the denominator is the whole job; when the daemon starts a fresh
session it publishes a new progress object and the counter restarts, which
`ncstatus` detects and refuses to measure a rate across (it would produce a
negative rate and a nonsense ETA).

The rate and ETA appear only once there is history to compute them from — under
`--watch`, or with `--state`. Until then the line says `measuring…` rather than
showing a zero.

### QUEUED / NOT ON SERVER

The same set of files under two headings, because the same fact means two very
different things.

**`QUEUED`** (amber, shown while the queue is moving — `SYNCING` with or without
stuck files) — not on the server *yet*. This is simply what a file waiting its
turn looks like, and during a large first upload it can be thousands of files for
days. Nothing to do. In the `SYNCING - N STUCK` state the `N` abandoned files are
counted here too, and called out separately on the `GIVEN UP` line below the
folder list.

**`NOT ON SERVER`** (red, shown when the state is anything else) — these exist
**only on this Mac** and nothing is currently working to change that. If they
matter, copy them somewhere outside the sync folder before doing anything else,
especially before any repair that rebuilds the domain.

Grouped by folder and sorted by size. `--files` lists them individually.

### GIVEN UP

macOS will not retry these. They need the underlying cause fixed and the client
restarted. Age of the last attempt is shown, because "given up 20 hours ago" and
"given up 20 seconds ago" mean different things.

### CHANGES NOT UPLOADED

```
CHANGES NOT UPLOADED  1 file   60 KB   the server has these files, but not your edits
       60 KB  Notes/ledger.xlsx
      update-item → Upload rejected: the file changed on the server since it was last synced.
      12 attempts, last 18m40s ago, next retry in 1h8min
  the copy on the server is an older version - these changes are only here
```

The quietest way to lose work this tool knows about. The file is **on the
server** — so it is not "not on server", it is not missing, and nothing else in
the report has any reason to mention it — but the server will not accept its new
contents. Usually that means the file changed on both sides and the client
refuses to guess which version wins.

Everything looks synced. The folder is complete, the file is there, and your
edits are on one disk only.

Each entry names the operation that is failing, quotes the server's own reason
verbatim, and says how many times it has been tried and when it will be tried
again. `no further retries` means the daemon has stopped: nothing will change
until you act.

**Fixing it is a judgement call, so the tool does not offer to.** Compare your
copy with the one on the server, keep the version you want (saving yours
somewhere outside the sync folder first, since it is the only copy), and let the
other one be replaced.

#### When the entry names a file you excluded on purpose

If a `CHANGES NOT UPLOADED` entry names a **backup file** — `foo.blend1`, `foo~`,
`foo.bak` — that you deliberately put on the exclude list, the natural reading is
that the tool is complaining about something you already decided you did not care
about. It is not. That entry is the visible end of a mechanism that silently
strands the *real* file, and it is the only warning you get.

Applications in this family save by renaming the old version aside and writing a
new file under the original name. From the File Provider's side that rename is an
`update-item` on the item that carries the **server-side identity of the original
file**. When the destination name is excluded, the client rejects it with
`-2005 cannotSynchronize` rather than the benign `-2010 excludedFromSync` it
correctly returns for an excluded *create* — and macOS responds to the generic
refusal by marking the operation `permanentThrottling` / `next: never`.

From there:

- the rename never reaches the server, so the **original filename stays occupied**
  there by an item whose contents are now a generation old;
- the newly written file cannot be created under that name, and sits at
  `pathMatching` with no server counterpart at all;
- the server serves the previous version indefinitely, and each further save
  strands another one;
- and the client reports the account as fully synced the entire time.

The distinguishing detail in the dump is that the stuck item's `sver:` names a
file with the **primary** extension while its local name has the backup one:

```
<s:docID(90210) … n:"d{5}t.blend1" doc sz:6900123 …>
 docID(90210) fields:filename|structure  sver:fileID(1234)/d{5}t.blend
                                         ⧗throttling|⧗permanentThrottling>
```

`fields:filename|structure` — the pending operation is the rename, not a content
upload. That is the signature.

This was reported as
[nextcloud/desktop#10645](https://github.com/nextcloud/desktop/issues/10645). The
suggested fix is to propagate a rename into an excluded name as a server-side
**delete** — the item has left the synced set — which frees the name, and to
return `-2010` rather than `-2005` for any excluded-path rejection so macOS stops
permanently throttling something it could otherwise reconcile.

Until a client ships that, the durable workaround is to **stop excluding the
backup pattern** (the rename then succeeds and the name frees normally, at the
cost of syncing the backups), or to turn the application's backup files off so no
rename happens at all. Note that clearing the exclude rule does not by itself
revive already-abandoned items: `next: never` lives in `fileproviderd`, and a
client restart may not reset it.

> **Known limitation.** ncstatus prints the item's *local* name, so these entries
> read `Foo.blend1` when the file actually at risk is `Foo.blend`. Prefer the
> `sver:` name when acting on one. The sizes and byte totals are already correct —
> they are read from the current file on disk — so only the names mislead.

### PENDING DELETES

Deletions queued against the server. A large stuck number usually means a big
folder was deleted and the deletion never finished propagating. Note that
**deleted files still occupy server quota until the trash is purged** — so a
stuck delete backlog can be the reason uploads start failing.

### ERRORS

Apple's `NSFileProviderError` codes, with plain-English names:

| Code | Meaning |
|---|---|
| `-1000` | not authenticated |
| `-1001` | filename collision (already exists on server) |
| `-1003` | insufficient quota |
| `-1004` | server unreachable |
| `-1005` | no such item (already gone on server) |
| `-2005` | cannot synchronize — generic; the server refused the operation |
| `-2010` | excluded from sync (ignore list) |

`-2005` causes the most confusion. It is genuinely generic — it means the server
refused the operation and nothing more. Resist reading a cause into it: it is not
reliably about capacity. In testing, a 900 MB file uploaded successfully while a
9 MB file in the same account kept failing with `-2005`.

**Errors from other domains are shown too**, prefixed with the domain, e.g.
`Cocoa 512`. These come with a real sentence of their own, which is printed
verbatim rather than translated — `NSFileProviderError` needs the table above
because its messages say nothing useful; `NSCocoaErrorDomain` does not.

Codes are only unique **within** a domain, which is why the prefix is not
decoration: `Cocoa 512` and a hypothetical `FP -512` would otherwise be tallied
as the same error.

### ARCHIVED

When a client upgrade re-registers the File Provider domain, macOS does not
delete the old folder — it renames it with a timestamp in brackets, e.g.
`Nextcloud-… (01.01.26 12:00)`, and leaves it behind. Nothing syncs it any more.
`ncstatus` names these and deliberately **does not walk them**, so a stale 30 GB
folder costs nothing to have around. Anything still in one exists nowhere else.

---

## Menu-bar icon (SwiftBar)

Optional. Requires [SwiftBar](https://github.com/swiftbar/SwiftBar).

Put a wrapper in your SwiftBar plugin folder (the number is the refresh interval):

```sh
cat > "$PLUGIN_DIR/ncstatus.30s.sh" <<'EOF'
#!/bin/bash
exec "/path/to/ncstatus/swiftbar-plugin.py"
EOF
chmod +x "$PLUGIN_DIR/ncstatus.30s.sh"
```

Then refresh SwiftBar (`open -g "swiftbar://refreshallplugins"`; a newly *added*
plugin may need SwiftBar restarted).

### Why 30 seconds, and why the plugin ignores it half the time

A reading costs one full `fileproviderctl dump`: **about four seconds** — and it
is four seconds of work by the very daemon that is doing your transfer. The
obvious optimisation does not exist: the progress figures sit at line 93 of a
35,000-line dump, but stopping the dump there saves nothing, because the cost is
the daemon composing it rather than us reading it (measured: 3.6 s versus 4.0 s).

So the only lever is how often to ask, and the plugin makes that decision itself:

- **Bytes moving** → do the real work on every 30-second tick. There is something
  new to show: at a typical rate the percentage and ETA visibly change.
- **Nothing moving** → replay the previous render and go back to sleep, so the
  effective rate is 60 seconds, exactly what it was before.

The render is cached in `~/Library/Caches/ncstatus/`, alongside the sample
history the plugin passes to `--state`.

What you get:

- The Nextcloud mark in the bar, one colour per verdict: **white** up to date,
  **green with a live percentage and ETA** while syncing, **amber** when it is
  syncing but leaving files behind (`91% · 24m · 12!`), **red** when
  stalled or when nothing left is being retried
- Abandoned files named first, largest first — the ones that need you are not
  buried under the ones that are merely waiting
- Stranded files grouped by folder — **click a folder to open it in the Finder**,
  or a file in the submenu to reveal it
- Pending deletes, error codes and archived folders
- *Open full report…* runs `ncstatus --files` in Terminal

The plugin has a 45-second timeout on the call, so a wedged daemon cannot wedge
your menu bar.

### Icons

`icons/ok.png`, `icons/sync.png`, `icons/warn.png` and `icons/alert.png`,
generated by `make_icons.py` (needs Pillow):

```sh
/usr/bin/python3 make_icons.py
```

One shape, four colours — colour *is* the state. `ok` ships white and is used as
a macOS **template** image, so the system paints it white on a dark menu bar and
black on a light one. `sync` (green), `warn` (amber) and `alert` (red) are normal
images: as templates they would all be flattened to the same system tint, and the
difference between "working", "working but losing files" and "in trouble" would
disappear.

Two knobs at the top of that file: `CONTENT_H` (how much of the bar height the
mark fills) and `STROKE` (ring weight).

---

## JSON output

`ncstatus --json` emits:

```jsonc
{
  "root": "/Users/you/Library/CloudStorage/Nextcloud-…",
  "uploaded_bytes": 2884988507,          // current transfer session
  "upload_total_bytes": 3536903790,
  "downloaded_bytes": null,              // null when nothing is downloading
  "download_total_bytes": null,
  "progress": {                          // the verdict, decided in the CLI
    // ok | syncing | syncing_stuck | stalled | error
    "state": "syncing",
    "direction": "up",                   // up | down | both | null
    "percent": 61.2,
    "eta_seconds": 1572.0,               // null until a rate exists
    "rate_bytes_per_s": 1153433.6,       // averaged over 15 minutes
    "moving": true,                      // null = not enough history to judge
    "still_for_seconds": null,           // set when moving is false
    "remaining_bytes": 651915283,
    "done_bytes": 2884988507,
    "total_bytes": 3536903790,
    "gave_up": 0,                        // retries exhausted
    "rejected": 0,                       // server refuses the new contents
    "needs_you": 0,                      // gave_up + rejected: what the amber
                                         // badge counts. Use this rather than
                                         // adding the two up yourself.
    "failing": 0                         // errored, still being retried
  },
  "not_on_server": {
    "files": 3,                          // COUNT
    "bytes": 1524000000,
    "gave_up": 2,                        // no further retries
    "by_folder": { "Projects/Foo": { "files": 2, "bytes": 1400000000 } },
    "file_list": [                       // individual files
      { "folder": "Projects/Foo", "name": "scene.blend",
        "bytes": 891023360, "error": -2005, "gave_up": true }
    ]
  },
  "rejected": {                          // on the server, but not your edits
    "files": 1,
    "bytes": 61416,
    "file_list": [
      { "folder": "Notes", "name": "ledger.xlsx", "bytes": 61416,
        "op": "update-item",
        "error": 512, "error_domain": "Cocoa",
        "why": "Upload rejected: the file changed on the server since it was last synced.",
        "attempts": 12, "last_attempt": 1786883296,
        "retry": "next retry in 1h17min", "gave_up": false }
    ]
  },
  "broken": {                            // no data on disk - can never upload
    "files": 2,
    "bytes": 4900000,
    "file_list": [
      { "folder": "Reading", "name": "manual.pdf", "bytes": 2400000 }
    ]
  },
  "skipped": {                           // excluded by rule, NOT failures
    "files": 15,
    "bytes": 774,
    "file_list": [
      { "folder": "Archive/Letters", "name": ".directory",
        "bytes": 94, "error": -2010 }
    ]
  },
  "chunk_cache": {                       // leaked upload staging, see below
    "path": "/Users/you/Library/Containers/com.nextcloud.desktopclient.FileProviderExt/Data/tmp",
    "dirs": 472,
    "files": 1575,
    "bytes": 143840000000
  },
  "pending_deletes": 2057,
  "errors": { "FP -2005": 2, "Cocoa 512": 1 },
  "on_disk": null,                       // populated only with --scan
  "archived_folders": ["Nextcloud-… (01.01.26 12:00)"]
}
```

Note `not_on_server.files` is a **count** and `not_on_server.file_list` is the
**array** — they are separate keys on purpose.

`rejected` files are the ones **the server already has, at an older version**.
Your copy has changes; the server refuses to take them — most often because it
changed too, and the client will not silently pick a winner. Nothing is
*missing* anywhere, so every other section of the report is legitimately empty
while this sits there, which is exactly what makes it easy to miss: the folder
looks synced, the file looks synced, and the only copy of your edit is the one
on your Mac. `error_domain` is reported alongside `error` because the code alone
is ambiguous — `Cocoa 512` and an `FP -512` are unrelated things.

`errors` keys are domain-qualified for the same reason (`"FP -2005"`,
`"Cocoa 512"`). Before v1.3.0 only `NSFileProviderErrorDomain` codes were parsed
at all, and anything raised elsewhere was dropped silently — which is how a
refused upload could sit behind a `STALLED` verdict that named no file.

`broken` files have a size but **no blocks allocated on disk** — the client opens
one to upload it, finds nothing, and fails with `NSCocoaErrorDomain 256`. They
are also absent from the server, so the content is in neither place: this is a
question about your files, not about your sync. The verdict is still
`st_blocks == 0` rather than the error, because a file with no data behind it is
broken whether or not the daemon has got round to complaining about it. No bulk
action is offered for them on purpose.

`chunk_cache` is the client's **leaked upload staging**. Large uploads are cut
into 100 MB chunks written under the File Provider extension's container, and
the client does not delete them afterwards — not even after a transfer that
succeeded, and every retry stages another copy. This is
[nextcloud/desktop#8995](https://github.com/nextcloud/desktop/issues/8995) —
reported November 2025 and **fixed in client 34.0.2** via
[PR #10565](https://github.com/nextcloud/desktop/pull/10565), so it still affects
34.0.1 and earlier. It is reported **always**, not only when the queue is
empty: a third of a disk going missing is worth knowing about mid-sync too.
Only `__fpfsdocID*` directories are counted, so the figure matches exactly what
`ncstatus-cleanup --chunks` would remove. Measured at most once an hour when
`--state` is in use.

`skipped` is kept **out of** `not_on_server`, and its error code never appears in
`errors`. A file the client excludes on purpose has not failed at anything, so it
must not colour the verdict — and, more practically, it never leaves the queue,
so counting it as backlog would mean the queue could never empty and the tool
could never report `ok`. They are still listed, because a file that will never
sync exists only on your Mac, and that is worth knowing.

---

## How it works

### Reading the daemon

`fileproviderctl dump <domain>` produces a few megabytes of state. The useful
sections are:

- `+ reconciliation` — pending operations, pairing the local side against the
  server side. An entry whose server side is `<unknown>` has **no server
  counterpart**: it exists only locally.
- `+ throttling` — failed operations, with error code, attempt count and next
  retry time (`never` meaning given up).
- `+ snapshot fs` — the local filesystem tree as the daemon sees it.

### Resolving inodes without walking

The daemon identifies an item's parent by `fileID`, which on APFS is the inode.
The obvious way back to a path is to walk the tree looking for it — and that is a
trap: walking a File Provider folder makes the daemon fetch directory metadata
from the server, which took **6 minutes 38 seconds** on a freshly re-registered
domain.

macOS can answer directly. `/.vol/<device>/<inode>` addresses a file by id, and
the `F_GETPATH` fcntl returns its path — **O(1), no server traffic**, and it never
opens file contents so it cannot trigger a download. Same report, 2.5 seconds.

### Recovering redacted filenames

The dump elides filenames as `0{5}).blend` — first character, count of hidden
characters, then the literal tail. `--files` recovers the real name by finding the
single entry in that directory matching both the shape **and** the exact byte
count. `0{5}).blend` → `001 (4).blend`.

### Choosing the right folder

A Mac can have several Nextcloud folders — an upgrade that re-registers the domain
leaves the old one behind. Name affinity only breaks ties; what decides is which
candidate root actually **contains** the resolved paths. The answer is observed,
not guessed.

---

## Troubleshooting

**"no live Nextcloud folder found"** — every folder present looks archived (a
timestamp in brackets). Pass `--root` to force one.

**"N domains found - pick one with --domain"** — you have more than one
registered domain. `--list-domains` shows them.

**"fileproviderctl returned nothing"** — the domain id is wrong, or the daemon is
not running. Check `--list-domains`.

**The menu-bar item doesn't appear** — SwiftBar needs a restart to notice a newly
added plugin: `killall SwiftBar && open -a SwiftBar`.

**It reports files as stranded that I know are fine** — they may have uploaded
since the last run; the state is live. Re-run it.

---

## Limitations

- **macOS only** — it depends on `fileproviderctl` and `/.vol`.
- **Nextcloud only**, by design. Other providers' folders are left strictly
  alone; walking a Google Drive or OneDrive tree is slow and can pull data down.
- **ETA and "stalled" require history** — `--watch`, or `--state PATH`. A single
  cold reading can only report a percentage; it has nothing to compare against.
- **"Stalled" takes ten minutes to declare**, by design. A sync that dies the
  instant you look at it will show as `SYNCING` for one more grace period.
- **It reports; it does not fix.** Nothing here changes your sync.
