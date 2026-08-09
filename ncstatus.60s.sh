#!/bin/bash
# SwiftBar wrapper. Copy this into your SwiftBar plugin folder and edit the path
# below to point at your checkout. The "60s" in the filename is the refresh
# interval - each refresh costs a couple of seconds of fileproviderctl, so do not
# make it much shorter.
exec "$HOME/ncstatus/swiftbar-plugin.py"
