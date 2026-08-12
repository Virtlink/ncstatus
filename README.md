# ncstatus

**See what your Nextcloud sync is actually doing on macOS.**

With virtual files enabled, a Nextcloud folder always *looks* complete. It isn't.
Every file is in one of three states, and the Finder shows all three identically:

| State | Where the bytes are | Safe? |
|---|---|---|
| Cloud-only placeholder | Server only | Yes — the server has it |
| Materialized and synced | Both | Yes — two copies |
| **Never uploaded** | **This Mac only** | **No — one copy, nowhere else** |

All three report their full size to `ls`, to the Finder, and to every backup tool.
A folder can show 40 GB while holding 6 GB of real data — and a file you believe
is "in the cloud" may exist only on the disk in front of you.

Worse, sync can stop without telling you. macOS retries a failed upload with an
exponential backoff and eventually marks it `next: never` — it has given up.
There is no error dialog. The folder still looks complete.

`ncstatus` reads Apple's File Provider daemon, which is what actually schedules
the sync, and reports what it knows. Because it asks the OS rather than scanning
your files, the whole report takes about **two seconds**.

> **For the File Provider (virtual files) client only.** Modern Nextcloud clients
> on macOS sync through Apple's File Provider framework, with your files under
> `~/Library/CloudStorage/`. If you use the older sync method — an ordinary
> folder anywhere else on disk — this tool has nothing to read and will not
> report on it.

```
$ ncstatus

Nextcloud  STUCK   /Users/you/Library/CloudStorage/Nextcloud-cloud.example.com-you
████████████░░░░░░░░░░░░  61.2% ↑ 2.68 GB / 4.38 GB

 NOT ON SERVER   3 files   1.42 GB   these exist ONLY on this Mac
     1.31 GB    2  Projects/RenderAssets/Interiors
      112 MB    1  Documents/Scans
  why: create-item → cannot synchronize (the server refused the operation)
  2 of them have been GIVEN UP on (no further retries), last tried 21h25m ago

PENDING DELETES  2057 queued against the server
ERRORS
      2 x  FP -2005  cannot synchronize (the server refused the operation)

ARCHIVED  1 old sync folder(s) left behind by a domain re-registration, not scanned:
  Nextcloud-cloud.example.com-you (01.01.26 12:00)
  no live domain owns these - anything still in them exists nowhere else
```

## Not finished is not the same as stuck

A file waiting its turn in a large upload and a file the OS has abandoned look
identical in a single reading: neither is on the server. Telling them apart takes
a *second* reading — so give it somewhere to remember one, and it will:

```
$ ncstatus --state ~/.cache/ncstatus.json

Nextcloud  SYNCING   /Users/you/Library/CloudStorage/Nextcloud-cloud.example.com-you
███████░░░░░░░░░░░░░░░░░  28.5% ↑ 6.10 GB / 21.40 GB   865 KB/s   ~4h52m left

 QUEUED   1284 files   15.30 GB   waiting to upload - the queue is moving
```

Three verdicts, and they mean different things:

| | |
|---|---|
| `SYNCING` | The queue is being worked through. Percentage and ETA are measured over 15 minutes, not one tick. |
| `STALLED` | There is a backlog and **nothing has moved for ten minutes**. Nobody will tell you this otherwise. |
| `STUCK` | The OS has stopped retrying (`next: never`). These need you. |

There is also an optional **menu-bar icon** (SwiftBar) in the same three states —
amber with a live percentage and ETA while it works, red only when it is not.
Click through to jump straight to the affected files in the Finder.

## Read-only, and it stays that way

It runs `fileproviderctl dump` and `lstat()`s. It **never opens a file**, because
opening a placeholder downloads it. It makes **no network connections of its
own**. The people most likely to run this are the ones whose sync is already
broken, and a diagnostic must not be able to make that worse.

It writes **nothing at all** unless you pass `--state PATH`, which keeps a small
list of past readings at a path you choose — the only way a one-shot run can know
whether the queue is moving. No config file, no implicit cache, nothing outside
that path.

It touches **only Nextcloud folders**. Google Drive and OneDrive are network
filesystems where merely walking the tree is slow and can pull data down.

## Install

Requires macOS and Python 3. No third-party packages.

```sh
git clone https://github.com/<you>/ncstatus.git
cd ncstatus
./ncstatus
```

To have it on your `PATH`:

```sh
ln -s "$PWD/ncstatus" /usr/local/bin/ncstatus
```

## Usage

```
ncstatus                 # the report above
ncstatus --files         # list individual stuck files, with real filenames
ncstatus --all           # every affected folder, not just the top 12
ncstatus --watch 10      # refresh every 10s, with a live rate and ETA
ncstatus --state PATH    # remember readings there: rate, ETA, moving vs stalled
ncstatus --json          # machine-readable, for scripts and dashboards
ncstatus --scan          # also tally materialized vs cloud-only on disk (SLOW)
ncstatus --list-domains  # show registered File Provider domains
```

**See [MANUAL.md](MANUAL.md)** for what every line of the output means, the menu-bar
setup, the JSON schema, and how it works internally.

## Licence

MIT — see [LICENSE](LICENSE).

Not affiliated with or endorsed by Nextcloud GmbH. "Nextcloud" and its logo are
trademarks of their respective owner; the menu-bar icon depicts the mark solely
to identify which sync client is being reported on.
