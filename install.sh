#!/usr/bin/env bash
# Publication Checkup — one-time setup for Linux (Mint, Ubuntu, Debian and relatives).
#
#   bash install.sh
#
# Checks what's needed, offers to install the one missing package if there is
# one, and adds Publication Checkup to your applications menu. Safe to run twice.

set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1

say()  { printf '%s\n' "$*"; }
ok()   { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [!]    %s\n' "$*"; }
bad()  { printf '  [fail] %s\n' "$*"; }

say
say "Publication Checkup — setup"
say "====================="
say

# ---------------------------------------------------------------- files ----
missing_files=0
for f in publication_checkup.py publication-checkup.sh; do
    if [ -f "$f" ]; then
        ok "found $f"
    else
        bad "missing $f — keep all the files in one folder"
        missing_files=1
    fi
done
[ -f publication-checkup.png ] && ok "found publication-checkup.png (icon)" \
                         || warn "no publication-checkup.png — the launcher will use a default icon"
if [ "$missing_files" -ne 0 ]; then
    say
    say "Cannot continue until the missing files are in this folder:"
    say "  $(pwd)"
    exit 1
fi

# ------------------------------------------------------ earlier settings ---
# Before 1.3 this was called Journal Brief. Bring its saved lists and key along.
for kind in lists config; do
    new="publication-checkup-$kind.json"
    for dir in . "$HOME/journal-brief" "$HOME/Journal-Brief"; do
        if [ ! -f "$new" ] && [ -f "$dir/journals-brief-$kind.json" ]; then
            cp "$dir/journals-brief-$kind.json" "$new" \
                && ok "kept your saved $kind from Journal Brief"
        fi
    done
done

# --------------------------------------------------------------- python ----
say
if command -v python3 >/dev/null 2>&1; then
    ok "python3 $(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
else
    bad "python3 not found. Install it with:  sudo apt install python3"
    exit 1
fi

# --------------------------------------------------------------- tkinter ---
# Mint's own tools use GTK, so python3-tk is usually absent. Without it the
# progress window can't open, though the command line still works.
if python3 -c "import tkinter" >/dev/null 2>&1; then
    ok "tkinter (the progress window will work)"
else
    warn "tkinter is missing — needed for the progress window and settings"
    say
    if command -v apt >/dev/null 2>&1; then
        printf "  Install it now with apt? [Y/n] "
        read -r reply || reply="n"
        case "${reply:-Y}" in
            [Nn]*) warn "skipped — install later with: sudo apt install python3-tk" ;;
            *)
                say
                sudo apt install -y python3-tk || warn "apt failed; install python3-tk by hand"
                say
                python3 -c "import tkinter" >/dev/null 2>&1 \
                    && ok "tkinter installed" \
                    || warn "tkinter still missing — the tool will run without the window"
                ;;
        esac
    else
        warn "no apt here; install your distribution's python3-tk equivalent"
    fi
fi

# ------------------------------------------------------------ executable ---
say
chmod +x publication-checkup.sh 2>/dev/null \
    && ok "publication-checkup.sh is now executable" \
    || warn "could not chmod publication-checkup.sh"

# --------------------------------------------------------------- launcher --
say
say "Adding Publication Checkup to your applications menu..."
python3 publication_checkup.py --desktop-shortcut | sed 's/^/  /'

# ---------------------------------------------------------------- done -----
say
say "Setup finished."
say
say "Run it any of these ways:"
say "  - Search \"Publication Checkup\" in your applications menu"
say "  - Double-click the desktop icon (right-click -> Allow Launching first)"
say "  - ./publication-checkup.sh"
say "  - python3 publication_checkup.py 30"
say
say "The author section needs a free OpenAlex API key. Add it under"
say "Settings -> My details, or run:  python3 publication_checkup.py --setup-keys"
say
