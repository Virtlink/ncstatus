#!/bin/bash
# SwiftBar wrapper. Copy this into your SwiftBar plugin folder and edit the path
# below to point at your checkout.
#
# The "30s" is how often SwiftBar RUNS this; it is not how often the daemon gets
# asked. A reading costs ~4s of fileproviderctl, so the plugin throttles itself:
# it does the real work at this rate only while bytes are actually moving, and
# replays its last render on alternate ticks when nothing is happening. Renaming
# this to something much shorter would defeat that and lean on the same daemon
# that is doing your transfer.
exec "$HOME/ncstatus/swiftbar-plugin.py"
