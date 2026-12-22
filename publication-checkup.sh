#!/usr/bin/env bash
# ---------------------------------------------------------------------------
#  Publication Checkup — Linux launcher.
#
#  Keep this file in the SAME FOLDER as publication_checkup.py.
#  A small progress window appears. The report is saved to your Downloads
#  folder and opens when it is ready.
#
#  Optional: put your OpenAlex API key between the quotes below if you would
#  rather not use Settings -> My details. Anything set here overrides the
#  saved settings file.
#
#  Make it runnable once with:  chmod +x publication-checkup.sh
#  (install.sh does this for you.)
# ---------------------------------------------------------------------------

OPENALEX_KEY_HERE=""
MAILTO_HERE=""

# Days to look back. Preselected in the picker; change to 90, 150, 365 as you like.
DAYS=30

# ---------------------------------------------------------------------------
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1

[ -n "$OPENALEX_KEY_HERE" ] && export OPENALEX_API_KEY="$OPENALEX_KEY_HERE"
[ -n "$MAILTO_HERE" ]       && export PUBLICATION_CHECKUP_MAILTO="$MAILTO_HERE"

# When launched from the applications menu there is no terminal, so a plain
# echo vanishes. Show problems in a dialog if a dialog tool is available.
notify() {
    if command -v zenity >/dev/null 2>&1; then
        zenity --error --title="Publication Checkup" --text="$1" 2>/dev/null
    elif command -v notify-send >/dev/null 2>&1; then
        notify-send "Publication Checkup" "$1"
    fi
    printf '%s\n' "$1" >&2
}

if [ ! -f "publication_checkup.py" ]; then
    notify "publication_checkup.py is not in this folder:
$(pwd)

Your browser may have saved it as \"publication_checkup (1).py\" - rename it."
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    notify "python3 is not installed. Install it with:  sudo apt install python3"
    exit 1
fi

if ! python3 -c "import tkinter" >/dev/null 2>&1; then
    notify "The progress window needs tkinter, which is not installed.
On Mint, Ubuntu or Debian:  sudo apt install python3-tk

Running without the window instead - the report will still open when done."
    exec python3 publication_checkup.py "$DAYS" --open
fi

exec python3 publication_checkup.py "$DAYS" --gui
