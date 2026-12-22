#!/usr/bin/env python3
"""
publication_checkup.py — what's new in the economics, political science and game
theory journals, from Crossref.

Python 3.8+. Standard library only: no pip install. Journals need no account;
tracked authors need a free OpenAlex API key.

    python3 publication_checkup.py                 # last 30 days
    python3 publication_checkup.py 90              # last 90 days
    python3 publication_checkup.py 90 --open
    python3 publication_checkup.py --discipline game-theory
    python3 publication_checkup.py --only "econometrica,games"
    python3 publication_checkup.py --new-only            # just the delta since last run
    python3 publication_checkup.py --list-journals

Writes a self-contained HTML report to your Downloads folder.

The built-in lists live in this file. Changes made under Settings are saved
beside it, in publication-checkup-lists.json and publication-checkup-config.json.

Every run reports everything published in the window, so running it twice in a
day gives the same answer twice.

Articles are selected by PUBLICATION date only — online publication where
available (advance access is the peer-reviewed version of record), otherwise the
print issue date. Crossref deposit and index dates are ignored.

Weekly, via cron:
    0 7 * * 1 cd ~/briefs && /usr/bin/python3 ~/bin/publication_checkup.py --days 30 --new-only
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import unicodedata
import urllib.request
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))

# Nothing is written to disk unless you ask for it. The journal list lives in
# SEED_JOURNALS below; --journals FILE overrides it, --new-only writes a
# seen-DOI file next to wherever you run the script. No hidden directories.
VERSION = "1.3"

DEFAULT_SEEN = "publication-checkup-seen.json"

# Written by the setup windows, kept beside this script so they travel together
# and are easy to find. Both are optional: without them the built-in lists and
# the environment variables are used, exactly as before.
CONFIG_PATH = os.path.join(HERE, "publication-checkup-config.json")
LISTS_PATH = os.path.join(HERE, "publication-checkup-lists.json")
ICON_PATH = os.path.join(HERE, "publication-checkup.ico")
ICON_PNG = os.path.join(HERE, "publication-checkup.png")


def create_desktop_entry() -> tuple:
    """Write a .desktop launcher, the Linux equivalent of a shortcut.

    Goes in ~/.local/share/applications so it appears in the menu, and is copied
    to the desktop folder if there is one. Cinnamon and GNOME require the copy
    on the desktop to be executable and trusted before they will run it.
    """
    import subprocess

    home = os.path.expanduser("~")
    # Point at publication-checkup.sh when it's alongside, exactly as the Windows
    # shortcut points at Publication Checkup.bat. Otherwise the menu would bypass the
    # launcher, and anything set there — a pasted API key, the preselected day
    # count — would apply from a terminal but silently not from the menu.
    launcher = os.path.join(HERE, "publication-checkup.sh")
    if os.path.exists(launcher):
        try:
            os.chmod(launcher, os.stat(launcher).st_mode | 0o111)
        except OSError:
            pass
        exec_line = desktop_quote(launcher)
    else:
        exec_line = "{} {} --gui".format(
            desktop_quote(sys.executable), desktop_quote(os.path.abspath(__file__)))
    icon = ICON_PNG if os.path.exists(ICON_PNG) else (
        ICON_PATH if os.path.exists(ICON_PATH) else "")

    entry = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Publication Checkup\n"
        "Comment=Recent articles from your journals and authors\n"
        "Exec={exec_line}\n"
        "Path={here}\n"
        "Terminal=false\n"
        "Categories=Education;Science;\n"
        "{icon}"
    ).format(exec_line=exec_line, here=HERE,
             icon=("Icon={}\n".format(icon) if icon else ""))

    written = []
    old = "journal-brief.desktop"       # this program's launcher before 1.3
    apps = os.path.join(os.environ.get(
        "XDG_DATA_HOME", os.path.join(home, ".local", "share")), "applications")
    for folder in (apps, desktop_dir()):
        if not folder:
            continue
        try:
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "publication-checkup.desktop")
            with open(path, "w", encoding="utf-8") as f:
                f.write(entry)
            os.chmod(path, 0o755)
            written.append(path)
            if os.path.exists(os.path.join(folder, old)):
                os.remove(os.path.join(folder, old))
            if folder != apps:
                # Cinnamon and GNOME hide launchers they do not trust.
                try:
                    subprocess.run(["gio", "set", path,
                                    "metadata::trusted", "true"],
                                   capture_output=True, timeout=5)
                except (OSError, subprocess.SubprocessError):
                    pass
        except OSError as e:
            return False, "Could not write the launcher: {}".format(e)

    if not written:
        return False, "Could not find anywhere to write the launcher."
    return True, ("Launcher created.\n\n" + "\n".join(written) +
                  "\n\nIf the desktop icon does not run, right-click it and "
                  "choose Allow Launching.")


def desktop_dir() -> str:
    """The desktop folder, localised, or "" if there isn't one."""
    home = os.path.expanduser("~")
    cfg = os.path.join(
        os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")),
        "user-dirs.dirs")
    try:
        with open(cfg, "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("XDG_DESKTOP_DIR"):
                    raw = line.split("=", 1)[1].strip().strip('"')
                    path = os.path.expandvars(raw.replace("$HOME", home)).strip()
                    if os.path.isdir(path):
                        return path
    except OSError:
        pass
    d = os.path.join(home, "Desktop")
    return d if os.path.isdir(d) else ""


def desktop_quote(s: str) -> str:
    """Quote a path for a .desktop Exec line, which only allows double quotes."""
    for c in '\\"`$':
        s = s.replace(c, "\\" + c)
    return '"{}"'.format(s).replace("%", "%%")


def create_desktop_shortcut() -> tuple:
    """Put a shortcut on the Desktop, with the app icon. Returns (ok, message).

    Windows only. The Desktop path is asked of Windows rather than assumed to be
    ~/Desktop, because OneDrive redirects it on many machines.
    """
    import subprocess

    if os.name != "nt":
        return create_desktop_entry()

    launcher = os.path.join(HERE, "Publication Checkup.bat")
    if os.path.exists(launcher):
        target, args = launcher, ""
    else:
        # No launcher alongside: point at the script itself via pythonw.
        target = os.path.join(sys.base_prefix, "pythonw.exe")
        if not os.path.exists(target):
            target = sys.executable
        args = '"{}" --gui'.format(os.path.abspath(__file__))

    icon = ICON_PATH if os.path.exists(ICON_PATH) else ""
    ps = (
        "$d=[Environment]::GetFolderPath('Desktop');"
        "$s=(New-Object -ComObject WScript.Shell)"
        ".CreateShortcut((Join-Path $d 'Publication Checkup.lnk'));"
        "$s.TargetPath=@'\n{target}\n'@.Trim();"
        "$s.Arguments=@'\n{args}\n'@.Trim();"
        "$s.WorkingDirectory=@'\n{here}\n'@.Trim();"
        "{icon}"
        "$s.Description='Recent articles from your journals and authors';"
        "$s.WindowStyle=7;"
        "$s.Save();"
        "Write-Output (Join-Path $d 'Publication Checkup.lnk')"
    ).format(
        target=target, args=args, here=HERE,
        icon=("$s.IconLocation=@'\n{}\n'@.Trim();".format(icon) if icon else ""),
    )

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", ps],
            capture_output=True, text=True, timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:
        return False, "Could not run PowerShell: {}".format(e)

    if out.returncode != 0:
        return False, (out.stderr or "PowerShell reported an error.").strip()[:150]
    where = (out.stdout or "").strip().splitlines()
    return True, "Shortcut created on your Desktop.{}".format(
        "\n\n" + where[-1] if where else "")


_ICON_CACHE = {}


def apply_icon(window) -> None:
    """Give a tkinter window the app icon.

    Windows takes the .ico through iconbitmap. X11 does not — iconbitmap there
    expects an XBM bitmap and quietly ignores an .ico — so Linux and macOS get
    the PNG through iconphoto instead. The PhotoImage must be kept alive or Tk
    drops it, hence the cache.
    """
    try:
        if os.name == "nt" and os.path.exists(ICON_PATH):
            window.iconbitmap(ICON_PATH)
            return
        if os.path.exists(ICON_PNG):
            import tkinter as tk
            img = _ICON_CACHE.get("png")
            if img is None:
                img = tk.PhotoImage(file=ICON_PNG)
                _ICON_CACHE["png"] = img
            window.iconphoto(True, img)
    except Exception:                                # noqa: BLE001
        pass                                          # cosmetic on any platform


def load_json_file(path: str) -> dict:
    # Until 1.3 this program was called Journal Brief. Settings saved under the
    # old file names are still read; saving writes the new ones.
    if not os.path.exists(path):
        folder, name = os.path.split(path)
        path = os.path.join(
            folder, name.replace("publication-checkup-", "journals-brief-"))
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def save_json_file(path: str, data: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def default_outdir() -> str:
    """The Downloads folder, or the current directory if there isn't one.

    Double-clicking a launcher starts in an unpredictable working directory, so
    the report needs a fixed home. On Linux the folder is localised — a
    Portuguese desktop calls it Transferencias, not Downloads — so ask the
    system rather than guessing the English name.
    """
    home = os.path.expanduser("~")

    if os.name != "nt":
        # 1. The XDG user-dirs config, which is what the file manager reads.
        cfg = os.path.join(
            os.environ.get("XDG_CONFIG_HOME", os.path.join(home, ".config")),
            "user-dirs.dirs")
        try:
            with open(cfg, "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("XDG_DOWNLOAD_DIR"):
                        raw = line.split("=", 1)[1].strip().strip('"')
                        path = os.path.expandvars(
                            raw.replace("$HOME", home)).strip()
                        if os.path.isdir(path):
                            return path
        except OSError:
            pass
        # 2. The helper, if user-dirs.dirs was absent or unhelpful.
        try:
            import subprocess
            out = subprocess.run(["xdg-user-dir", "DOWNLOAD"],
                                 capture_output=True, text=True, timeout=5)
            path = (out.stdout or "").strip()
            if path and os.path.isdir(path) and path != home:
                return path
        except (OSError, subprocess.SubprocessError, ImportError):
            pass

    for name in ("Downloads", "downloads"):
        d = os.path.join(home, name)
        if os.path.isdir(d):
            return d
    return os.getcwd()

API = "https://api.crossref.org"
# Authors are looked up in OpenAlex, not Crossref. Crossref's orcid: filter only
# sees ORCIDs a publisher deposited at DOI registration, and most don't: a
# 365-day query across six prolific economists returned seven records in total.
# OpenAlex indexes Crossref and other sources and runs its own author
# disambiguation, so it links a person's work even when the publisher omitted
# the iD.
OPENALEX = "https://api.openalex.org"
# Crossref asks for a contact address so they can reach you about heavy usage,
# and polite-pool requests get better rate limits. Set it with --mailto or the
# PUBLICATION_CHECKUP_MAILTO environment variable. Optional but recommended.
MAILTO = (os.environ.get("PUBLICATION_CHECKUP_MAILTO")
          or os.environ.get("JOURNALS_BRIEF_MAILTO", ""))    # its old name
# OpenAlex ignores mailto. It answers small queries without a key, but a free one
# raises the daily allowance tenfold (December 2026) and avoids HTTP 429 partway
# through a run. Sign up at openalex.org and copy it from /settings/api-key.
OPENALEX_KEY = os.environ.get("OPENALEX_API_KEY", "")


def user_agent() -> str:
    return "publication-checkup/{} (mailto:{})".format(
        VERSION, MAILTO or "unset@example.com")


# The tracked list. Edit here to add or drop journals; an entry with no ISSN is
# resolved against Crossref at run time.
# (title, discipline) or (title, discipline, issn). A third element pre-fills the
# ISSN so no lookup is needed. The three below are verified against the ISSN
# register; the AEJ family is the case that defeats title matching, since the
# register files it as "American economic journal. Microeconomics".
SEED_JOURNALS = [
    # (title, discipline, [ISSNs]). Both print and electronic ISSNs are listed
    # where known: Crossref's issn: filter matches any ISSN on the record, and
    # publishers are inconsistent about which one they deposit, so giving both
    # is strictly safer. Verified August 2026 against the ISSN register and
    # publisher pages. Re-check if a journal changes publisher.
    #
    # These are the PRIMARY journals, always searched. The second tier lives in
    # SEED_SECONDARY below and is only searched when asked for. Both render
    # merged into one alphabetical "Journals" section, with no marker
    # distinguishing them — the split governs what gets searched, not how the
    # report looks.
    ("American Economic Review", "economics", ["0002-8282", "1944-7981"]),
    ("Econometrica", "economics", ["0012-9682", "1468-0262"]),
    ("Journal of Political Economy", "economics", ["0022-3808", "1537-534X"]),
    ("The Quarterly Journal of Economics", "economics", ["0033-5533", "1531-4650"]),
    ("The Review of Economic Studies", "economics", ["0034-6527", "1467-937X"]),
    ("The Review of Economics and Statistics", "economics", ["0034-6535", "1530-9142"]),
    ("American Economic Journal: Microeconomics", "economics", ["1945-7669", "1945-7685"]),
    ("Journal of Economic Literature", "economics", ["0022-0515"]),
    ("Journal of Economic Perspectives", "economics", ["0895-3309", "1944-7965"]),
    ("Journal of Economic Theory", "economics", ["0022-0531", "1095-7235"]),
    ("Journal of Development Economics", "economics", ["0304-3878"]),

    ("American Political Science Review", "political-science", ["0003-0554", "1537-5943"]),
    ("American Journal of Political Science", "political-science", ["0092-5853", "1540-5907"]),
    ("Quarterly Journal of Political Science", "political-science", ["1554-0626", "1554-0634"]),
    ("Public Choice", "political-science", ["0048-5829", "1573-7101"]),

    ("Games and Economic Behavior", "game-theory", ["0899-8256", "1090-2473"]),
]

# Second-tier journals: same structure and same handling as SEED_JOURNALS, but
# only searched when --secondary is passed (the front-page checkbox). Results
# merge into the same "Journals" section, indistinguishable from primary ones.
SEED_SECONDARY = [
    ("American Economic Review: Insights", "economics", ["2640-205X", "2640-2068"]),
    ("The Economic Journal", "economics", ["0013-0133", "1468-0297"]),
    ("American Economic Journal: Applied Economics", "economics", ["1945-7782", "1945-7790"]),
    ("American Economic Journal: Macroeconomics", "economics", ["1945-7707", "1945-7715"]),
    ("American Economic Journal: Economic Policy", "economics", ["1945-7731", "1945-774X"]),
    ("Theoretical Economics", "economics", ["1933-6837", "1555-7561"]),
    ("Journal of Mathematical Economics", "economics", ["0304-4068"]),
    ("Economic Theory", "economics", ["0938-2259", "1432-0479"]),
    ("The Journal of Law and Economics", "economics", ["0022-2186", "1537-5285"]),
    ("The Scandinavian Journal of Economics", "economics", ["0347-0520", "1467-9442"]),

    ("The Journal of Politics", "political-science", ["0022-3816", "1468-2508"]),
    ("Political Analysis", "political-science", ["1047-1987", "1476-4989"]),
    ("Political Science Research and Methods", "political-science", ["2049-8470", "2049-8489"]),
    ("Journal of Theoretical Politics", "political-science", ["0951-6298", "1460-3667"]),

    ("Social Choice and Welfare", "game-theory", ["0176-1714", "1432-217X"]),
]

# Working paper series, tracked by the depositing organization rather than by
# ISSN. Confirmed against a live Crossref record (10.3386/w35637, August 2026):
# NBER working papers carry no ISSN field and an empty container-title —
# Crossref identifies them by "institution" (name "National Bureau of Economic
# Research", acronym "NBER"), by Crossref member id 1960, and by DOI prefix
# 10.3386. member: is the filter Crossref documents for this and it ORs across
# values the same way issn: does, so more series can be added the same way.
# type is "report", not "journal-article" — NBER has no journal-article output.
#
# This is deliberately NOT part of SEED_JOURNALS: a working paper is not a
# journal article, it is not peer reviewed, and mixing the two would put
# unrefereed drafts in the same list as published work.
SEED_SERIES = [
    {"title": "NBER Working Papers", "discipline": "economics",
     "member": "1960", "work_type": "report",
     "match": ["NBER", "National Bureau of Economic Research"]},
]


# Tracked authors, followed wherever they publish — any journal, plus books and
# chapters that carry a DOI.
#
# An ORCID is REQUIRED. Name matching was tried and abandoned: even with local
# surname and given-initial re-checking, it returned work by other scholars with
# the same name. Robinson, Restrepo, Sánchez de la Sierra and Verdier were all
# dropped for that reason, not because they aren't wanted. Any of them can be
# added back the moment they register an ORCID.
#
# An entry without an ORCID is skipped with a warning rather than guessed at.
#
# "openalex" is the disambiguated OpenAlex Author ID and is what actually gets
# queried. The ORCID is only used to find that ID, so once the ID is filled in
# the ORCID is documentation. An ORCID that resolves to no author is reported
# rather than passed over silently — that is how the wrong iD for Sant'Anna was
# caught.
AUTHORS = [
    # "openalex" is optional: the disambiguated Author ID (e.g. "A5023888391").
    # Leave it out and it is resolved from the ORCID on each run, at the cost of
    # one extra request per author. Paste the IDs printed on a run to skip that.
    # The ORCID below is correct — it is the one QJE prints on his articles.
    # OpenAlex just has not attached it to his Author entity, so a lookup by
    # ORCID finds nothing even though publishers deposit it. OpenAlex also files
    # him as "Daron Acemoğlu" (Turkish ğ). The first ID is the main cluster; the
    # rest are fragments it has not merged. A list is ORed into one query.
    {"name": "Daron Acemoglu", "orcid": "0000-0003-0908-7491",
     "openalex": ["A5012301204", "A5127795222", "A5015118449",
                  "A5020599276", "A5112965318", "A5126602477",
                  "A5140116220"],  # NBER papers land here
     "family": ["Acemoglu"], "given": "Daron"},
    {"name": "Salvador Barberà", "orcid": "0000-0001-6586-2398",
     "openalex": "A5049144790",
     "family": ["Barberà", "Barbera"], "given": "Salvador"},
    {"name": "Matthew O. Jackson", "orcid": "0000-0001-9846-4249",
     "openalex": "A5044618645",
     "family": ["Jackson"], "given": "Matthew"},
    # The ORCID first supplied for him (0000-0003-2415-3733) matched no author
    # in either Crossref or OpenAlex. The one below belongs to the Emory
    # econometrician, confirmed via --find-author.
    {"name": "Pedro H. C. Sant'Anna", "orcid": "0000-0002-7280-7431",
     "openalex": "A5039227022",
     "family": ["Sant'Anna", "Sant Anna", "SantAnna"], "given": "Pedro"},
    {"name": "Raphael Corbi", "orcid": "0000-0001-5032-6373",
     "openalex": "A5022069222",
     "family": ["Corbi"], "given": "Raphael"},
    # No OpenAlex author entity carries his ORCID (as with Acemoglu), so this ID
    # came from --find-author: UBC, 156 works. "Ferraz" is a common Brazilian
    # surname and that search returns several unrelated academics — an anatomist
    # at USP, others at UNESP and IFPI — so match on the UBC affiliation rather
    # than the name.
    {"name": "Claudio Ferraz", "orcid": "0000-0002-4975-0908",
     "openalex": "A5112382034",
     "family": ["Ferraz"], "given": "Claudio"},
    {"name": "David Van Dijcke", "orcid": "0000-0001-5825-3447",
     "openalex": "A5044640610",
     "family": ["Van Dijcke", "van Dijcke", "Dijcke"], "given": "David"},
    {"name": "Barry R. Weingast", "orcid": "0000-0002-4991-2444",
     "openalex": "A5090224756",
     "family": ["Weingast"], "given": "Barry"},
    {"name": "Roger B. Myerson", "orcid": "0000-0003-0254-7184",
     "openalex": "A5065795188",
     "family": ["Myerson"], "given": "Roger"},
]

# Work types worth reporting. posted-content (preprints/working papers) is left
# out unless --preprints is passed.
WORK_TYPES = ["journal-article", "book", "book-chapter", "monograph",
              "edited-book", "reference-book", "proceedings-article"]
BOOK_TYPES = {"book", "book-chapter", "monograph", "edited-book", "reference-book"}


def fold(s: str) -> str:
    """Accent- and punctuation-insensitive key for comparing personal names."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return re.sub(r"\s+", " ", s).strip()


def issn_list(j: dict) -> list:
    """A journal's ISSNs. The field accepts a string or a list, historically."""
    v = j.get("issn")
    if not v:
        return []
    return [v] if isinstance(v, str) else list(v)


def member_list(j: dict) -> list:
    """A source's Crossref member id(s), for organizations tracked without an
    ISSN — NBER working papers carry none. Same string-or-list acceptance as
    issn_list."""
    v = j.get("member")
    if not v:
        return []
    return [v] if isinstance(v, str) else list(v)


def is_institutional(j: dict) -> bool:
    """True for a source tracked by Crossref member id rather than ISSN."""
    return bool(member_list(j)) and not issn_list(j)

BATCH_SIZE = 16         # ISSNs per combined request (~8 journals)
ROWS = 200              # max records per request

DISCIPLINE_LABELS = {
    "economics": "Economics",
    "political-science": "Political Science",
    "game-theory": "Game Theory",
}

# Titles that are front matter, not articles.
JUNK_PATTERNS = [
    r"^front matter", r"^back matter", r"^issue information", r"^editorial board",
    r"^table of contents$", r"^contents$", r"^masthead", r"^index to volume",
    r"^acknowledgment(s)? (of|to) referees", r"^referee list", r"^list of reviewers",
    r"^forthcoming articles", r"^announcements?$", r"^publisher'?s note",
    r"^books received", r"^book review", r"^volume \d+ issue \d+",
    r"^issue \d+", r"^copyright page", r"^title page", r"^cover image",
    r"^subscription", r"^information for authors", r"^editor'?s note",
]
JUNK_RE = re.compile("|".join(JUNK_PATTERNS), re.IGNORECASE)

CORRECTION_RE = re.compile(
    r"^(corrigend(um|a)|errat(um|a)|correction to|retraction|expression of concern)",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

# When launched with pythonw there is no console, so sys.stderr is None and any
# print(file=sys.stderr) would raise. Swallow those writes instead.
if sys.stderr is None:
    import io as _io
    sys.stderr = _io.StringIO()

# Progress hook. The CLI leaves it None and prints to stderr as usual; the GUI
# installs a callback so the same milestones drive a progress bar.
PROGRESS = None
LAST_OUTPUT = ""


def step(label: str) -> None:
    if PROGRESS:
        try:
            PROGRESS(label)
        except Exception:
            pass


def pause() -> None:
    """Wait between requests. Crossref allows list queries at 1 a second, or 3
    a second when a contact address is sent (limits as of July 2026)."""
    time.sleep(0.4 if MAILTO else 1.05)


def redact(url: str) -> str:
    """Never print an API key, in logs, warnings or error messages."""
    return re.sub(r"(api_key=)[^&]+", r"\1***", url)


class BadCredentials(RuntimeError):
    """The API key was rejected. Retrying will not help."""


class BudgetExhausted(RuntimeError):
    """The daily OpenAlex credit allowance is spent. Retrying will not help."""


class NetworkBlocked(ConnectionError):
    """Outbound access to Crossref is unavailable (no route, or blocked upstream)."""


BLOCK_CODES = {403, 407, 451}

BLOCKED_MSG = (
    "Cannot reach the metadata APIs ({}).\n"
    "Check your internet connection, then whether a proxy, VPN or firewall is\n"
    "intercepting outbound HTTPS. The services are occasionally down: try\n"
    "  curl -sI https://api.crossref.org/journals/0002-8282\n"
    "to tell the two apart. Nothing is wrong with the journal list."
)


def get_json(url: str, timeout: int = 30, attempts: int = 4) -> dict:
    """Fetch JSON, retrying on rate limits and transient server errors.

    429 means the host is throttling us. Both APIs run a "polite pool" keyed on
    a contact address: set --mailto or PUBLICATION_CHECKUP_MAILTO and you get much
    higher limits. Without one, a run with two passes per author will be
    throttled — which is exactly what happened before this retry existed.
    """
    host = urllib.parse.urlparse(url).netloc or "the API"
    delay = 2.0
    last = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(
            url, headers={"User-Agent": user_agent(), "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in BLOCK_CODES:
                raise NetworkBlocked(BLOCKED_MSG.format("HTTP {}".format(e.code)))
            if e.code in (401, 403) and "api_key" in url:
                raise BadCredentials(
                    "OpenAlex rejected the API key (HTTP {}).\n"
                    "The key currently in use starts {!r}. If that looks like a "
                    "placeholder rather than your key, the shell is holding a "
                    "stale value:\n"
                    "  setx only affects NEW windows \u2014 open a fresh "
                    "PowerShell and check with:  $env:OPENALEX_API_KEY"
                    .format(e.code, (OPENALEX_KEY or "")[:6] + "..."))
            if e.code == 429:
                # 429 means two different things. Rate limiting is temporary and
                # worth a backoff; an exhausted daily budget lasts until midnight
                # UTC, so retrying only wastes time. The rate-limit headers tell
                # them apart.
                hdrs = e.headers or {}
                remaining = hdrs.get("X-RateLimit-Remaining-USD")
                reset = hdrs.get("X-RateLimit-Reset")
                spent = False
                try:
                    spent = remaining is not None and float(remaining) <= 0
                except ValueError:
                    pass
                if spent:
                    mins = ""
                    try:
                        mins = " Resets in about {:.0f} minutes.".format(
                            float(reset) / 60)
                    except (TypeError, ValueError):
                        pass
                    raise BudgetExhausted(
                        "OpenAlex daily budget is spent.{}\n"
                        "A free key from openalex.org/settings/api-key raises the "
                        "allowance tenfold. Add it under Settings, My details."
                        .format(mins))
            if e.code in (429, 500, 502, 503, 504) and attempt < attempts:
                wait = delay
                retry_after = e.headers.get("Retry-After") if e.headers else None
                if retry_after:
                    try:
                        wait = max(wait, float(retry_after))
                    except ValueError:
                        pass
                print("    {} returned HTTP {}; waiting {:.0f}s and retrying "
                      "({}/{})".format(host, e.code, wait, attempt, attempts - 1),
                      file=sys.stderr)
                time.sleep(wait)
                delay = min(delay * 2, 30.0)
                last = e
                continue
            raise RuntimeError("{} returned HTTP {} for {}".format(
                host, e.code, redact(url))) from e
        except (urllib.error.URLError, OSError) as e:
            if attempt < attempts:
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
                last = e
                continue
            raise NetworkBlocked(BLOCKED_MSG.format(e)) from e
    raise RuntimeError("{} kept returning errors ({}) for {}".format(
        host, last, redact(url)))


def polite(url: str) -> str:
    if MAILTO:
        sep = "&" if "?" in url else "?"
        return "{}{}mailto={}".format(url, sep, urllib.parse.quote(MAILTO))
    return url


# --------------------------------------------------------------------------
# Journal list / ISSN resolution
# --------------------------------------------------------------------------

def load_journals(path: str = "") -> dict:
    """The tracked list: the setup file if present, else SEED_JOURNALS."""
    if not path:
        saved = load_json_file(LISTS_PATH).get("journals")
        if saved is not None:
            return {"journals": saved}
        return {"journals": [{"title": e[0], "discipline": e[1],
                              "issn": (e[2] if len(e) > 2 else None)}
                             for e in SEED_JOURNALS]}

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    # Fill in ISSNs we already ship, so a hand-written file needs only titles.
    # Both tiers are consulted: a journal moved to secondary should still have
    # its ISSNs filled in from the built-in tables.
    known = {norm_title(e[0]): e[2]
             for e in list(SEED_JOURNALS) + list(SEED_SECONDARY) if len(e) > 2}
    for j in data.get("journals", []):
        if not j.get("issn") and norm_title(j["title"]) in known:
            j["issn"] = known[norm_title(j["title"])]
    return data


def load_secondary() -> list:
    """Second-tier journals: the setup file if present, else the built-in list.

    Structurally identical to a primary journal entry — same ISSN matching,
    same fetching, same rendering. The only difference is that these are
    skipped unless asked for.
    """
    lists = load_json_file(LISTS_PATH)
    if lists.get("secondary") is not None:
        return lists["secondary"]
    # Lists saved before the secondary tier existed hold every journal as a main
    # one. Leave those out here, or they would be counted in both tiers.
    main_titles = {norm_title(j["title"]) for j in lists.get("journals") or []}
    return [{"title": e[0], "discipline": e[1],
             "issn": (e[2] if len(e) > 2 else None)} for e in SEED_SECONDARY
            if norm_title(e[0]) not in main_titles]


def load_series() -> list:
    """The tracked working paper series: the setup file if present, else the
    built-in list. Kept separate from load_journals so the two never merge."""
    saved = load_json_file(LISTS_PATH).get("series")
    if saved is not None:
        return saved
    return [dict(s) for s in SEED_SERIES]


def save_journals(data: dict, path: str) -> None:
    """Only ever called for a file the user named."""
    if not path:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def norm_title(s: str) -> str:
    """Fold a journal title to a comparable key.

    Registries and publishers disagree on punctuation and articles for the same
    journal: "American Economic Journal: Microeconomics" (publisher) vs
    "American economic journal. Microeconomics" (ISSN register) vs
    "American Economic Journal Microeconomics" (some deposits). Strip every
    separator and any leading article so all three collapse to one key.
    """
    s = (s or "").lower().strip()
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9]+", " ", s)          # colons, periods, dashes, commas
    s = re.sub(r"^(the|a|an)\s+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def resolve_issns(data: dict, verbose: bool = True, path: str = "") -> list:
    """Fill in null ISSNs by querying the Crossref /journals endpoint.

    Institutional sources (tracked by member id, e.g. NBER) are skipped: they
    have no ISSN by design, and /journals is a title search that would just
    waste a request and print a spurious "no match" for them.
    """
    unresolved = [j for j in data["journals"]
                  if not j.get("issn") and not member_list(j)]
    if not unresolved:
        return []

    if verbose:
        print("Resolving {} ISSN(s) — this happens once.".format(len(unresolved)), file=sys.stderr)

    resolved = []
    for j in unresolved:
        url = polite("{}/journals?query={}&rows=20".format(
            API, urllib.parse.quote(j["title"])))
        try:
            payload = get_json(url)
        except NetworkBlocked:
            raise
        except RuntimeError as e:
            print("  ! {}: {}".format(j["title"], e), file=sys.stderr)
            continue

        items = payload.get("message", {}).get("items", [])
        want = norm_title(j["title"])
        match = None

        # 1. Exact match on the folded title.
        for it in items:
            if norm_title(it.get("title", "")) == want:
                match = it
                break

        # 2. Some registers file series titles as "Parent. Subtitle" or drop the
        #    subtitle entirely. Accept a unique containment match either way.
        if not match:
            cands = [it for it in items
                     if norm_title(it.get("title", "")).startswith(want)
                     or want.startswith(norm_title(it.get("title", "")))]
            if len(cands) == 1:
                match = cands[0]
                print("  ~ {}: matched loosely to \"{}\" — verify".format(
                    j["title"], match.get("title")), file=sys.stderr)
            elif len(cands) > 1:
                print("  ? {}: {} ambiguous candidates ({}) — set the ISSN by hand"
                      .format(j["title"], len(cands),
                              "; ".join(c.get("title", "?") for c in cands[:3])),
                      file=sys.stderr)

        if not match:
            print("  ? {}: no match — look it up at portal.issn.org and paste the "
                  "ISSN into the SEED_JOURNALS list".format(j["title"]),
                  file=sys.stderr)
            continue

        issns = match.get("ISSN") or []
        if not issns:
            print("  ? {}: matched but no ISSN listed".format(j["title"]), file=sys.stderr)
            continue

        j["issn"] = issns[:2]
        j["_resolved_title"] = match.get("title")
        j["_publisher"] = match.get("publisher")
        resolved.append(j)
        if verbose:
            print("  + {} -> {} ({})".format(
                j["title"], j["issn"], match.get("publisher", "?")), file=sys.stderr)
        pause()

    if resolved:
        save_journals(data, path)
    return resolved


# --------------------------------------------------------------------------
# Fetching works
# --------------------------------------------------------------------------

SELECT = ",".join([
    "DOI", "title", "author", "container-title", "published-online",
    "published-print", "created", "indexed", "URL", "volume", "issue",
    "page", "type", "ISSN", "ISBN", "publisher",
])
# "institution" and "member" were tried here and both together produced a
# hard HTTP 400 on every batch, journals and series alike — reverted rather
# than debugged further, since select= validates field names against an
# undocumented whitelist and there's no way to test live from here to find
# out which one (or both) was rejected. Nothing downstream requires them:
# shape()'s institution-name fallback also tries "publisher", which is
# already selected and carries the same organization name for these
# records; and series attribution below tries ISSN before falling back to
# name matching, so it degrades safely when "member" isn't present.


def build_url(issns: list, since: str, cursor: str = "*") -> str:
    """One page of results for a batch of ISSNs.

    Filters on publication date, NOT index date. from-index-date matches every
    record Crossref has *touched* recently, and publishers continually re-deposit
    decades of back catalogue to add ORCIDs, licences and references. In practice
    that returned >12,000 records for eight journals over 30 days, so the genuinely
    new articles were being cut off by the row limit before any local date filter
    could see them. from-pub-date asks the question we actually mean.
    """
    filters = ["issn:" + s for s in issns]
    filters.append("from-pub-date:" + since)
    filters.append("type:journal-article")
    q = urllib.parse.urlencode({
        "filter": ",".join(filters),
        "rows": ROWS,
        "select": SELECT,
        "cursor": cursor,
    })
    return polite("{}/works?{}".format(API, q))


def build_url_print(issns: list, since: str, cursor: str = "*") -> str:
    """Articles whose PRINT ISSUE date is recent, however long ago they went online.

    Advance access means an article can appear online months before it is
    assigned to an issue: QJE qjag006 went online well before the window but
    belongs to the May issue. from-pub-date keys on the earliest date, so it
    misses these. from-print-pub-date catches the issue assignment itself.
    """
    filters = ["issn:" + s for s in issns]
    filters.append("from-print-pub-date:" + since)
    filters.append("type:journal-article")
    q = urllib.parse.urlencode({
        "filter": ",".join(filters), "rows": ROWS,
        "select": SELECT, "cursor": cursor,
    })
    return polite("{}/works?{}".format(API, q))


def build_url_created(issns: list, since: str, cursor: str = "*") -> str:
    """Same journals, filtered on first DOI registration instead of publication.

    Forthcoming articles — accepted, peer-reviewed, posted, but not yet assigned
    to an issue — often carry no publication date, or only a bare year. A
    from-pub-date filter cannot match a record on a date it does not have, so
    they are invisible to the main query. from-created-date finds them by when
    the DOI was registered. Unlike from-index-date this does not resurface old
    articles, because re-depositing a 1998 paper does not give it a new creation
    date.
    """
    filters = ["issn:" + s for s in issns]
    filters.append("from-created-date:" + since)
    filters.append("type:journal-article")
    q = urllib.parse.urlencode({
        "filter": ",".join(filters), "rows": ROWS,
        "select": SELECT, "cursor": cursor,
    })
    return polite("{}/works?{}".format(API, q))


def build_url_member(members: list, since: str, cursor: str = "*",
                     work_type: str = "report") -> str:
    """Same shape as build_url, but for an organization tracked by Crossref
    member id rather than journal ISSN. Needed for NBER: its working papers
    carry no ISSN and no container-title, so an issn: filter can never match
    them. member: is repeated the same way issn: is, and Crossref ORs repeated
    values of the same filter key, so several sources can share one request.
    """
    filters = ["member:" + m for m in members]
    filters.append("from-pub-date:" + since)
    filters.append("type:" + work_type)
    q = urllib.parse.urlencode({
        "filter": ",".join(filters), "rows": ROWS,
        "select": SELECT, "cursor": cursor,
    })
    return polite("{}/works?{}".format(API, q))


def build_url_member_created(members: list, since: str, cursor: str = "*",
                             work_type: str = "report") -> str:
    """The member: equivalent of build_url_created — catches a report that has
    no publication date yet by when its DOI was registered instead."""
    filters = ["member:" + m for m in members]
    filters.append("from-created-date:" + since)
    filters.append("type:" + work_type)
    q = urllib.parse.urlencode({
        "filter": ",".join(filters), "rows": ROWS,
        "select": SELECT, "cursor": cursor,
    })
    return polite("{}/works?{}".format(API, q))


def fetch_institutional(sources: list, since: str, forthcoming: bool = True,
                        verbose: bool = True) -> tuple:
    """Fetch every institutional source's output. No issue-date pass: reports
    are never assigned to a print issue, so from-print-pub-date would only
    waste a request. Grouped by work_type, since the type filter is fixed per
    request and different organizations could in principle use different ones.
    """
    items, failures = [], []
    by_type = {}
    for s in sources:
        by_type.setdefault(s.get("work_type", "report"), []).extend(
            member_list(s))

    batches = []
    for work_type, members in by_type.items():
        for i in range(0, len(members), BATCH_SIZE):
            batches.append((work_type, members[i:i + BATCH_SIZE]))

    for n, (work_type, batch) in enumerate(batches, 1):
        def pub_url(m, s, c, wt=work_type):
            return build_url_member(m, s, c, wt)

        def new_url(m, s, c, wt=work_type):
            return build_url_member_created(m, s, c, wt)

        items.extend(_page_all(pub_url, batch, since, "org-pub", n,
                               len(batches), failures, verbose))
        if forthcoming:
            items.extend(_page_all(new_url, batch, since, "org-new", n,
                                   len(batches), failures, verbose))
    return items, failures


def _page_all(url_fn, issns, since, label, n, total_batches, failures,
              verbose=True) -> list:
    items, cursor, pages, got, total = [], "*", 0, 0, None
    while True:
        try:
            payload = get_json(url_fn(issns, since, cursor))
        except NetworkBlocked:
            raise
        except RuntimeError as e:
            failures.append("Batch {} ({}): {}".format(n, label, e))
            break
        msg = payload.get("message", {})
        page = msg.get("items", [])
        if total is None:
            total = msg.get("total-results", 0)
        items.extend(page)
        got += len(page)
        pages += 1
        cursor = msg.get("next-cursor")
        if not page or not cursor or got >= (total or 0):
            break
        if pages > 50:
            failures.append(
                "Batch {} ({}): stopped after {} pages ({} of {} records)."
                .format(n, label, pages, got, total))
            break
        pause()
    if verbose:
        print("  batch {}/{} {}: {} records{}".format(
            n, total_batches, label, got,
            "" if pages <= 1 else " over {} pages".format(pages)), file=sys.stderr)
    step("Journals: batch {} of {} ({})".format(n, total_batches, label))
    pause()
    return items


def fetch_works(issns: list, since: str, forthcoming: bool = True,
                issues: bool = True, verbose: bool = True) -> tuple:
    """Two passes: articles published in the window, plus undated new deposits."""
    items, failures = [], []
    batches = [issns[i:i + BATCH_SIZE] for i in range(0, len(issns), BATCH_SIZE)]

    for n, batch in enumerate(batches, 1):
        items.extend(_page_all(build_url, batch, since, "pub", n, len(batches),
                               failures, verbose))
        if issues:
            items.extend(_page_all(build_url_print, batch, since, "issue", n,
                                   len(batches), failures, verbose))
        if forthcoming:
            items.extend(_page_all(build_url_created, batch, since, "new", n,
                                   len(batches), failures, verbose))
    return items, failures


OA_SELECT = ",".join([
    "id", "doi", "title", "display_name", "publication_date", "publication_year",
    "type", "authorships", "primary_location", "biblio", "ids",
])

# OpenAlex work types worth reporting. It uses "article" where Crossref says
# "journal-article"; both are accepted so the set survives either vocabulary.
OA_TYPES = {"article", "journal-article", "book", "book-chapter", "monograph",
            "edited-book", "reference-book", "proceedings-article", "report",
            "review"}
OA_PREPRINT_TYPES = {"preprint", "posted-content"}

# Working-paper venues worth labelling separately in the report. Matched against
# the OpenAlex source name, lowercased.
WORKING_PAPER_SOURCES = [
    ("ssrn", "SSRN"),
    ("national bureau of economic research", "NBER"),
    ("nber working paper", "NBER"),
    ("cepr", "CEPR"),
    ("iza", "IZA"),
    ("cesifo", "CESifo"),
    ("research papers in economics", "RePEc"),
    ("arxiv", "arXiv"),
]


def working_paper_label(rec: dict) -> str:
    """SSRN / NBER / etc., or a generic label for any other preprint."""
    src = (rec.get("journal") or "").lower()
    pub = (rec.get("publisher") or "").lower()
    for needle, label in WORKING_PAPER_SOURCES:
        if needle in src or needle in pub:
            return label
    if rec.get("type") in OA_PREPRINT_TYPES:
        return "working paper"
    return ""


def openalex_author_lookup(orcid: str) -> dict:
    """Resolve an ORCID to an OpenAlex Author entity.

    This indirection is the whole point. Filtering works by author.orcid only
    matches records where an ORCID was attached to the authorship, which depends
    on publisher deposits — Acemoglu returned one work for a full year that way.
    OpenAlex's own disambiguation clusters everything it believes is the same
    person under one Author ID, whether or not the iD travelled with the record.
    """
    params = {"filter": "orcid:https://orcid.org/" + orcid, "per_page": 1}
    if OPENALEX_KEY:
        params["api_key"] = OPENALEX_KEY
    url = "{}/authors?{}".format(OPENALEX, urllib.parse.urlencode(params))
    payload = get_json(url)
    results = payload.get("results") or []
    return results[0] if results else {}


ISSN_RE = re.compile(r"^\s*(\d{4})\s*-?\s*(\d{3}[\dXx])\s*$")


def crossref_journal_search(query: str, rows: int = 8) -> list:
    """Candidate journals for a title *or* an ISSN.

    Three routes, because no single one is reliable:

    1. An ISSN goes to /journals/{issn} directly. /journals?query= searches
       titles only, so an ISSN pasted there matches nothing.
    2. /journals?query= for a title. Crossref's journal-title index is thin and
       misses plenty, including "Journal of Business & Economic Statistics".
    3. Failing that, search actual articles with query.container-title and
       collect the journals they belong to. The works index is far better
       populated, so this finds titles the journals endpoint cannot.
    """
    query = (query or "").strip()
    if not query:
        return []

    m = ISSN_RE.match(query)
    if m:
        issn = "{}-{}".format(m.group(1), m.group(2).upper())
        try:
            msg = get_json(polite("{}/journals/{}".format(API, issn))
                           ).get("message") or {}
            return [msg] if msg else []
        except RuntimeError:
            return []                      # unknown ISSN: 404 from Crossref

    # Registry conventions like "(Online)" or "(Print)" are not part of the
    # publisher's title and only hurt the match.
    cleaned = re.sub(r"\((online|print|electronic)\)", " ", query, flags=re.I)
    cleaned = re.sub(r"^(the|a|an)\s+", "", cleaned.strip(), flags=re.I)
    cleaned = cleaned.replace("&", "and")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    seen, out = set(), []

    def add(title, issns, publisher):
        title = (title or "").strip()
        key = tuple(sorted(i.upper() for i in issns)) or norm_title(title)
        if not title or not issns or key in seen:
            return
        seen.add(key)
        out.append({"title": title, "ISSN": list(issns),
                    "publisher": publisher or ""})

    for term in [t for t in (query, cleaned) if t]:
        try:
            items = get_json(polite("{}/journals?query={}&rows={}".format(
                API, urllib.parse.quote(term), rows))
            ).get("message", {}).get("items") or []
        except RuntimeError:
            items = []
        for it in items:
            add(it.get("title"), it.get("ISSN") or [], it.get("publisher"))
        if out:
            return out[:rows]

    # Route 3: find articles published in something by that name.
    for term in [t for t in (cleaned, query) if t]:
        try:
            payload = get_json(polite(
                "{}/works?query.container-title={}&rows=40"
                "&select=container-title,ISSN,publisher".format(
                    API, urllib.parse.quote(term))))
        except RuntimeError:
            continue
        wanted = norm_title(term)
        for it in payload.get("message", {}).get("items") or []:
            title = first(it.get("container-title"), "")
            folded = norm_title(title)
            # The works index ranks loosely; keep only plausible name matches.
            if wanted not in folded and folded not in wanted:
                continue
            add(title, it.get("ISSN") or [], it.get("publisher"))
        if out:
            return out[:rows]

    return out[:rows]


def crossref_member_search(query: str, rows: int = 8) -> list:
    """Candidate Crossref members (depositing organizations) for a name.

    Working paper series are tracked by member id because they have no ISSN.
    /members?query= searches organization names and returns the numeric id,
    so nobody has to know that NBER is member 1960.
    """
    url = polite("{}/members?query={}&rows={}".format(
        API, urllib.parse.quote(query or ""), rows))
    try:
        return get_json(url).get("message", {}).get("items") or []
    except RuntimeError:
        return []


def openalex_author_search(name: str, rows: int = 8) -> list:
    """Candidate OpenAlex authors for a name, for picking an ID by hand."""
    params = {"search": name, "per_page": rows,
              "select": "id,display_name,orcid,works_count,cited_by_count,"
                        "last_known_institutions"}
    if OPENALEX_KEY:
        params["api_key"] = OPENALEX_KEY
    url = "{}/authors?{}".format(OPENALEX, urllib.parse.urlencode(params))
    return (get_json(url).get("results") or [])


def check_doi(doi: str) -> int:
    """Ask both APIs what they hold for one DOI, and why it would or wouldn't
    reach the report. Single-work lookups are cheap and path-based."""
    doi = doi.strip().replace("https://doi.org/", "").replace("http://doi.org/", "")
    print("DOI: {}\n".format(doi))

    tracked_issns = {i.upper() for j in load_journals()["journals"]
                     for i in issn_list(j)}
    tracked_ids, tracked_orcids = set(), set()
    for a in AUTHORS:
        oa = a.get("openalex")
        for x in ([oa] if isinstance(oa, str) else (oa or [])):
            tracked_ids.add(x)
        if a.get("orcid"):
            tracked_orcids.add(a["orcid"])

    # ---- Crossref ----
    try:
        msg = get_json("{}/works/{}".format(API, urllib.parse.quote(doi))
                       ).get("message", {})
        issns = [i.upper() for i in (msg.get("ISSN") or [])]
        online = date_parts(msg, "published-online")
        printd = date_parts(msg, "published-print")
        print("Crossref: found")
        print("   type            {}".format(msg.get("type", "?")))
        print("   container       {}".format(first(msg.get("container-title"), "(none)")))
        print("   ISSNs           {}".format(", ".join(issns) or "(none deposited)"))
        print("   published-online {}".format(online or "(none)"))
        print("   published-print  {}".format(printd or "(none)"))
        print("   created          {}".format(date_parts(msg, "created") or "?"))
        hit = [i for i in issns if i in tracked_issns]
        if not issns:
            print("   -> no ISSN on the record, so an ISSN-filtered query "
                  "cannot match it.")
        elif not hit:
            print("   -> ISSNs are not in the tracked list.")
        else:
            print("   -> matches tracked ISSN {}.".format(hit[0]))
            if not (online or printd):
                print("      No publication date: only the forthcoming pass "
                      "can find it.")
    except RuntimeError as e:
        print("Crossref: not found ({})".format(e))
    except NetworkBlocked as e:
        print(str(e))
        return 2

    # ---- OpenAlex ----
    print()
    params = {"api_key": OPENALEX_KEY} if OPENALEX_KEY else {}
    url = "{}/works/https://doi.org/{}".format(OPENALEX, doi)
    if params:
        url += "?" + urllib.parse.urlencode(params)
    try:
        w = get_json(url)
        print("OpenAlex: found")
        print("   type             {}".format(w.get("type", "?")))
        print("   publication_date {}".format(w.get("publication_date") or "(none)"))
        print("   publication_year {}".format(w.get("publication_year") or "(none)"))
        src = ((w.get("primary_location") or {}).get("source") or {})
        print("   source           {}".format(src.get("display_name", "(none)")))
        print("   authors:")
        matched = False
        for a in (w.get("authorships") or []):
            au = a.get("author") or {}
            aid = (au.get("id") or "").rsplit("/", 1)[-1]
            orc = (au.get("orcid") or "").rsplit("/", 1)[-1]
            mark = ""
            if aid in tracked_ids:
                mark, matched = "  <-- tracked ID", True
            elif orc and orc in tracked_orcids:
                mark = "  <-- tracked ORCID, but this ID is not in the list"
            print("     {:<14} {:<30} {}{}".format(
                aid, (au.get("display_name") or "")[:30], orc or "", mark))
        if not matched:
            print("   -> no tracked author ID on this work. Add the ID above to "
                  "that author's \"openalex\" list.")
        if not w.get("publication_date"):
            print("   -> no publication date: reaches the report only via the "
                  "forthcoming pass.")
    except RuntimeError as e:
        print("OpenAlex: NOT INDEXED ({})".format(e))
        print("   -> nothing the script does can surface it. OpenAlex ingests "
              "from Crossref with a lag of days to weeks;\n"
              "      very recent deposits are simply not there yet.")
    except NetworkBlocked as e:
        print(str(e))
        return 2
    return 0


def audit_authors() -> int:
    """Look for OpenAlex clusters that match a tracked author but aren't listed.

    OpenAlex splits prolific people across clusters and creates new ones over
    time — Acemoglu's NBER working papers turned up in a seventh cluster after
    six were already listed. Run this occasionally; work in an unlisted cluster
    is invisible to the report.
    """
    rc = 0
    for author in AUTHORS:
        known = author.get("openalex")
        known = {known} if isinstance(known, str) else set(known or [])
        try:
            cands = openalex_author_search(author["name"], rows=10)
        except NetworkBlocked as e:
            print(str(e), file=sys.stderr)
            return 2
        except RuntimeError as e:
            print("{}: lookup failed ({})".format(author["name"], e))
            rc = 1
            continue

        surname = fold((author.get("family") or [author["name"]])[0])
        missing = []
        for c in cands:
            cid = (c.get("id") or "").rsplit("/", 1)[-1]
            if cid in known or not cid:
                continue
            # Only flag clusters whose name plausibly matches, so unrelated
            # people ranked by the search don't create noise.
            if surname and surname not in fold(c.get("display_name", "")):
                continue
            missing.append((cid, c.get("display_name", ""), c.get("works_count", 0)))

        print("{} \u2014 {} listed".format(author["name"], len(known)))
        if missing:
            rc = 1
            for cid, nm, n in missing:
                print("    UNLISTED  {:<14} {:<30} {:>6} works".format(cid, nm[:30], n))
        else:
            print("    no unlisted clusters found")
        pause()
    if rc:
        print("\nAdd any cluster that is really the same person to their "
              "\"openalex\" list.")
    return 0


def print_author_candidates(name: str) -> int:
    try:
        results = openalex_author_search(name)
    except NetworkBlocked as e:
        print(str(e), file=sys.stderr)
        return 2
    except RuntimeError as e:
        print("Lookup failed: {}".format(e), file=sys.stderr)
        return 2
    if not results:
        print("No OpenAlex authors match {!r}.".format(name))
        return 1
    print("Candidates for {!r} — paste the ID into the author's \"openalex\" "
          "field:\n".format(name))
    for r in results:
        inst = (r.get("last_known_institutions") or [{}])
        inst = inst[0].get("display_name", "") if inst else ""
        print("  {:<14} {:<34} {:>6} works  {}{}".format(
            (r.get("id") or "").rsplit("/", 1)[-1],
            (r.get("display_name") or "")[:34],
            r.get("works_count", 0),
            inst[:34],
            "  [orcid {}]".format((r.get("orcid") or "").rsplit("/", 1)[-1])
            if r.get("orcid") else ""))
    return 0


def openalex_url(ids: list, since: str, page: int = 1) -> str:
    """One page of works by any of these OpenAlex Author IDs.

    OpenAlex ORs up to 100 values joined with "|", so every tracked author fits
    in one query. Numbered pages are used rather than cursors because following
    a cursor needs an API key.
    """
    params = {
        "filter": "authorships.author.id:{},from_publication_date:{}".format(
            "|".join(ids), since),
        "per_page": OA_PAGE,
        "page": page,
        "select": OA_SELECT,
    }
    if OPENALEX_KEY:
        params["api_key"] = OPENALEX_KEY
    return "{}/works?{}".format(OPENALEX, urllib.parse.urlencode(params))


OA_PAGE = 100            # the documented maximum
OA_IDS = 90              # Author IDs per query; the documented maximum is 100


def openalex_ids(author: dict) -> list:
    """An author's OpenAlex IDs. The field accepts a string or a list."""
    v = author.get("openalex")
    if not v:
        return []
    return [v] if isinstance(v, str) else list(v)


def work_is_by(work: dict, author: dict) -> bool:
    """Name check, used only when a returned work carries none of the IDs asked
    for. That happens when OpenAlex merges an old Author ID into a new one."""
    families = [f for f in (fold(x) for x in author.get("family") or []) if f]
    given = fold(author.get("given") or "")[:1]
    for a in work.get("authorships") or []:
        name = fold((a.get("author") or {}).get("display_name") or "")
        if given and not name.startswith(given):
            continue
        if any(name.endswith(" " + f) for f in families):
            return True
    return False


def shape_openalex(item: dict) -> dict:
    """Convert an OpenAlex work into the same record shape as a Crossref one."""
    loc = item.get("primary_location") or {}
    src = loc.get("source") or {}
    biblio = item.get("biblio") or {}

    names = []
    for a in (item.get("authorships") or [])[:4]:
        nm = (a.get("author") or {}).get("display_name") or ""
        if nm:
            parts = nm.split()
            names.append("{} {}".format(parts[0][:1] + ".", parts[-1])
                         if len(parts) > 1 else nm)
    authors = ", ".join(names[:3]) + (" et al." if len(
        item.get("authorships") or []) > 3 else "")

    date_str = item.get("publication_date") or ""
    pub = None
    precision = 0
    if date_str:
        try:
            pub = date(*[int(x) for x in date_str.split("-")])
            precision = 3
        except (ValueError, TypeError):
            pub = None
    if not pub and item.get("publication_year"):
        pub = date(int(item["publication_year"]), 1, 1)
        precision = 1
        date_str = str(item["publication_year"])

    doi = (item.get("doi") or "").replace("https://doi.org/", "")
    title = item.get("title") or item.get("display_name") or ""
    return {
        "doi": doi or item.get("id", ""),
        "title": title.strip(),
        "authors": authors,
        "journal": src.get("display_name", ""),
        "publisher": src.get("host_organization_name", "") or "",
        "volume": biblio.get("volume"),
        "issue": biblio.get("issue"),
        "page": biblio.get("first_page"),
        "url": item.get("doi") or item.get("id", ""),
        "published": date_str,
        "pub_date": pub,
        "precision": precision,
        "advance": not biblio.get("issue"),
        "type": item.get("type", ""),
        "isbn": "",
        "is_correction": bool(CORRECTION_RE.match(title)),
    }


def fetch_openalex_authors(authors: list, since: str, types: set,
                           verbose: bool = True, show_urls: bool = False) -> tuple:
    """Every tracked author's works, in one OpenAlex query, sorted out locally."""
    failures, dropped = [], {}
    found = {a["name"]: (a, []) for a in authors}
    owner = {}                      # Author ID -> author name
    stopped = False

    for author in authors:
        ids = openalex_ids(author)
        if not ids and author.get("orcid") and not stopped:
            try:
                ent = openalex_author_lookup(author["orcid"])
                ids = [ent["id"].rsplit("/", 1)[-1]] if ent.get("id") else []
            except (BudgetExhausted, BadCredentials) as e:
                failures.append(str(e))
                stopped = True
            except RuntimeError as e:
                failures.append("{}: author lookup failed ({})".format(
                    author["name"], e))
            pause()
        if not ids and not stopped:
            failures.append(
                "{}: no OpenAlex ID, so not searched. Remove and add them again "
                "under Settings, Journals and authors.".format(author["name"]))
        for i in ids:
            owner[i] = author["name"]

    works, all_ids = {}, list(owner)
    for n in range(0, len(all_ids), OA_IDS):
        if stopped:
            break
        got, page = 0, 1
        while True:
            url = openalex_url(all_ids[n:n + OA_IDS], since, page)
            if show_urls:
                print("    {}".format(redact(urllib.parse.unquote(url))),
                      file=sys.stderr)
            try:
                payload = get_json(url)
            except (BudgetExhausted, BadCredentials) as e:
                failures.append(str(e))
                stopped = True
                break
            except RuntimeError as e:
                failures.append("Authors: {}".format(e))
                break
            results = payload.get("results") or []
            for w in results:
                works[w.get("id") or w.get("doi")] = w
            got += len(results)
            page += 1
            total = (payload.get("meta") or {}).get("count", 0)
            if not results or got >= total or page > 100:
                break
            pause()

    unplaced = 0
    for w in works.values():
        names = {owner.get(((a.get("author") or {}).get("id") or "")
                           .rsplit("/", 1)[-1])
                 for a in w.get("authorships") or []} - {None}
        if not names:
            names = {a["name"] for a in authors if work_is_by(w, a)}
        if not names:
            unplaced += 1
            continue
        kind = w.get("type") or "(none)"
        if kind not in types:
            dropped[kind] = dropped.get(kind, 0) + 1
            continue
        for name in names:
            found[name][1].append(w)
    if unplaced:
        failures.append("Authors: {} work(s) found but not matched to anyone on "
                        "your list.".format(unplaced))

    for name, (_, kept) in found.items():
        if verbose:
            print("  {}: {} works".format(name, len(kept)), file=sys.stderr)
        step("Authors: {}".format(name))
    if dropped and verbose:
        print("  work types excluded: {}".format(", ".join(
            "{} \u00d7{}".format(k, v)
            for k, v in sorted(dropped.items(), key=lambda x: -x[1]))),
            file=sys.stderr)
    return found, failures


def author_url(author: dict, since: str, cursor: str = "*",
               orcid_form: str = "bare") -> str:
    """One page of an author's output, by ORCID.

    Deliberately minimal: only the date and the ORCID are filtered server-side.
    An earlier version also sent seven ORed `type:` values and every author came
    back with exactly zero records while the journals query — which sends a
    single type — worked fine. Rather than guess whether Crossref ORs or ANDs
    repeated type filters, work types are now filtered locally, where the
    behaviour is ours to control.

    orcid_form: Crossref accepts the bare identifier; some deployments want the
    full URI. Try bare, fall back to the URI if nothing comes back.
    """
    oid = author["orcid"]
    if orcid_form == "uri":
        oid = "https://orcid.org/" + oid
    params = {"rows": ROWS, "select": SELECT, "cursor": cursor,
              "filter": "from-pub-date:{},orcid:{}".format(since, oid)}
    return polite("{}/works?{}".format(API, urllib.parse.urlencode(params)))


def author_matches(item: dict, author: dict) -> bool:
    """Local re-check of a name-query hit. Crossref ranks by relevance, not identity."""
    families = {fold(f) for f in author.get("family", [])}
    given_key = fold(author.get("given", ""))
    for a in item.get("author") or []:
        fam = fold(a.get("family", ""))
        if not fam:
            # Some deposits put the whole name in one field.
            whole = fold(a.get("name", ""))
            if any(f in whole for f in families):
                return True
            continue
        if fam not in families:
            # A compound surname may arrive split, e.g. family="Sierra".
            if not any(fam in f or f in fam for f in families if len(f) > 6):
                continue
        if not given_key:
            return True
        giv = fold(a.get("given", ""))
        # Initial-only bylines ("J. Robinson") still count.
        if not giv or giv[0] == given_key[0]:
            return True
    return False


def fetch_author_works(authors: list, since: str, types: list,
                       verbose: bool = True, show_urls: bool = False) -> tuple:
    """Fetch each tracked author's output. One query per author, paged out."""
    found, failures = {}, []
    for author in authors:
        if not author.get("orcid"):
            failures.append("{}: no ORCID, skipped (name matching is not used)"
                            .format(author["name"]))
            continue
        items, used_form = [], "bare"
        for form in ("bare", "uri"):
            items, cursor, pages, got = [], "*", 0, 0
            broke = False
            while True:
                url = author_url(author, since, cursor, form)
                if show_urls:
                    print("    {}".format(urllib.parse.unquote(url)), file=sys.stderr)
                try:
                    payload = get_json(url)
                except NetworkBlocked:
                    raise
                except RuntimeError as e:
                    failures.append("{} ({} orcid): {}".format(
                        author["name"], form, e))
                    broke = True
                    break
                msg = payload.get("message", {})
                page = msg.get("items", [])
                items.extend(page)
                got += len(page)
                pages += 1
                cursor = msg.get("next-cursor")
                total = msg.get("total-results", 0)
                if not page or not cursor or got >= total or pages > 20:
                    break
                pause()
            used_form = form
            if items or broke:
                break
            if verbose:
                print("    (bare ORCID returned nothing; retrying as a URI)",
                      file=sys.stderr)
            pause()

        # Work types are filtered here, not in the query.
        wanted = set(types)
        items = [i for i in items if i.get("type") in wanted]

        found[author["name"]] = (author, items)
        if verbose:
            print("  {}: {} records ({} orcid)".format(
                author["name"], len(items), used_form), file=sys.stderr)
        pause()
    return found, failures


# --------------------------------------------------------------------------
# Filtering and shaping
# --------------------------------------------------------------------------

def first(x, default=""):
    if isinstance(x, list):
        return x[0] if x else default
    return x or default


def _fmt_date(d, precision: int) -> str:
    if not d:
        return ""
    if precision <= 1:
        return "{:04d}".format(d.year)
    if precision == 2:
        return "{:04d}-{:02d}".format(d.year, d.month)
    return d.isoformat()


def date_precision(item: dict, key: str) -> int:
    """How many date components the publisher actually deposited (0 if none)."""
    dp = (item.get(key) or {}).get("date-parts") or [[]]
    parts = [x for x in (dp[0] if dp else []) if x is not None]
    return len(parts)


def date_parts(item: dict, key: str):
    dp = (item.get(key) or {}).get("date-parts") or [[]]
    parts = dp[0] if dp else []
    if not parts or parts[0] is None:
        return None
    y = parts[0]
    m = parts[1] if len(parts) > 1 else 1
    d = parts[2] if len(parts) > 2 else 1
    try:
        return date(y, m, d)
    except (ValueError, TypeError):
        return None


def format_authors(item: dict) -> str:
    authors = item.get("author") or []
    names = []
    for a in authors:
        fam = a.get("family")
        given = a.get("given", "")
        if fam:
            initial = (given[:1] + ".") if given else ""
            names.append("{} {}".format(initial, fam).strip())
        elif a.get("name"):
            names.append(a["name"])
    if not names:
        return ""
    if len(names) > 3:
        return ", ".join(names[:3]) + " et al."
    return ", ".join(names)


def shape(item: dict) -> dict:
    title = first(item.get("title"), "").strip()
    online = date_parts(item, "published-online")
    print_d = date_parts(item, "published-print")
    created = date_parts(item, "created")
    indexed = date_parts(item, "indexed")
    journal = first(item.get("container-title"), "").strip()
    if not journal:
        # Institutional sources (NBER working papers) have no container-title
        # at all. Crossref names the depositing organization in "institution"
        # — which requires asking for that field explicitly in SELECT, or it
        # comes back empty even when the underlying record has it. Fall back
        # to "publisher" too: it's requested unconditionally and for these
        # records is the same organization name, so it survives even if a
        # future SELECT edit drops "institution" again.
        inst = item.get("institution") or []
        if inst:
            journal = (inst[0].get("name") or "").strip()
        if not journal:
            journal = (item.get("publisher") or "").strip()
    return {
        "doi": item.get("DOI", ""),
        "title": title,
        "authors": format_authors(item),
        "journal": journal,
        "volume": item.get("volume"),
        "issue": item.get("issue"),
        "page": item.get("page"),
        "url": item.get("URL") or ("https://doi.org/" + item.get("DOI", "")),
        "type": item.get("type", ""),
        "precision": max(date_precision(item, "published-online"),
                         date_precision(item, "published-print")),
        "isbn": first(item.get("ISBN"), ""),
        "publisher": item.get("publisher", ""),
        # Publication date only: online first (advance access is the version of
        # record), then the print issue. Never `created` or `indexed` — those are
        # Crossref registration events, not publication.
        # Show only as much of the date as the publisher actually deposited:
        # a year-only deposit is not a 1 January publication.
        "published": _fmt_date(online or print_d,
                               max(date_precision(item, "published-online"),
                                   date_precision(item, "published-print"))),
        "pub_date": (online or print_d),
        "online_date": online,
        "print_date": print_d,
        "indexed": indexed.isoformat() if indexed else "",
        # "advance access" describes a journal article ahead of its issue.
        # Reports (NBER working papers) never have an issue at all, so the
        # label would be true of every single one and mean nothing — only
        # apply it to actual journal articles.
        "advance": (item.get("type") == "journal-article"
                   and not item.get("issue") and not item.get("page")),
        "is_correction": bool(CORRECTION_RE.match(title)),
    }


def is_junk(rec: dict) -> bool:
    t = rec["title"]
    if not t:
        return True
    if JUNK_RE.match(t.strip()):
        return True
    if not rec["authors"] and len(t.split()) < 5:
        return True
    return False


# --------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------

def load_state(path: str) -> set:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return set(json.load(f).get("seen", []))
    except (FileNotFoundError, json.JSONDecodeError):
        return set()


def save_state(seen: set, path: str) -> None:
    trimmed = sorted(seen)[-20000:]
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"updated": datetime.now(timezone.utc).isoformat(), "seen": trimmed}, f)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------

CSS = """
:root { --ink:#1a1a1a; --mute:#6b6b6b; --rule:#e0ddd7; --accent:#7a5c3e; --bg:#fbfaf8; }
* { box-sizing:border-box; }
body { margin:0; padding:2.5rem 1.25rem 4rem; background:var(--bg); color:var(--ink);
  font:16px/1.55 Georgia,'Iowan Old Style',serif; }
.wrap { max-width:44rem; margin:0 auto; }
header { border-bottom:2px solid var(--ink); padding-bottom:.75rem; margin-bottom:1rem; }
h1 { font-size:1.5rem; margin:0 0 .3rem; letter-spacing:-.01em; }
.sub { color:var(--mute); font-size:.85rem; font-family:ui-sans-serif,system-ui,sans-serif; }
.bar { display:flex; gap:.5rem; margin:0 0 1.5rem; }
.bar button { font:inherit; font-family:ui-sans-serif,system-ui,sans-serif; font-size:.75rem;
  background:none; border:1px solid var(--rule); color:var(--mute); padding:.25rem .6rem;
  border-radius:3px; cursor:pointer; }
.bar button:hover { border-color:var(--accent); color:var(--accent); }
details.j { border-bottom:1px solid var(--rule); }
details.j > summary { cursor:pointer; padding:.7rem .2rem; list-style:none;
  display:flex; align-items:baseline; gap:.55rem; }
details.j > summary::-webkit-details-marker { display:none; }
details.j > summary:hover { color:var(--accent); }
.arrow { flex:0 0 .8rem; display:inline-block; color:var(--mute); font-size:.8rem;
  transition:transform .12s; transform-origin:50% 50%; }
details.j[open] > summary .arrow { transform:rotate(90deg); }
.jname { font-size:1rem; flex:1 1 auto; }
.jcount { font-size:.75rem; color:var(--mute); font-family:ui-sans-serif,system-ui,sans-serif;
  white-space:nowrap; }
.body { padding:.2rem 0 1rem 1rem; }
article { margin:0 0 1rem; padding-left:.9rem; border-left:2px solid var(--rule); }
article a { color:var(--ink); text-decoration:none; border-bottom:1px solid #c9c4bb; }
article a:hover { border-bottom-color:var(--accent); color:var(--accent); }
.t { font-size:.98rem; }
.m { font-size:.79rem; color:var(--mute); margin-top:.2rem;
  font-family:ui-sans-serif,system-ui,sans-serif; }
.tag { display:inline-block; font-size:.62rem; text-transform:uppercase; letter-spacing:.08em;
  background:#efe9e0; color:var(--accent); padding:.1rem .4rem; border-radius:2px;
  margin-left:.4rem; vertical-align:.08em; }
h2.sec { font-size:.72rem; text-transform:uppercase; letter-spacing:.14em;
  font-family:ui-sans-serif,system-ui,sans-serif; color:var(--accent);
  margin:2.6rem 0 .2rem; padding-bottom:.35rem; border-bottom:2px solid var(--ink); }
.secnote { font-size:.78rem; color:var(--mute); margin:.5rem 0 .8rem;
  font-family:ui-sans-serif,system-ui,sans-serif; }
.empty { font-size:.9rem; color:var(--mute); }
.note { font-size:.8rem; color:var(--mute); font-family:ui-sans-serif,system-ui,sans-serif;
  margin-top:2.5rem; padding-top:1rem; border-top:1px solid var(--rule); }
.warn { background:#fdf3ec; border-left:3px solid #c47a3d; padding:.7rem .9rem;
  font-size:.82rem; font-family:ui-sans-serif,system-ui,sans-serif; margin-bottom:1.5rem; }
"""

JS = """
document.querySelectorAll('[data-all]').forEach(function (b) {
  b.addEventListener('click', function () {
    var open = b.dataset.all === 'open';
    document.querySelectorAll('details.j').forEach(function (d) { d.open = open; });
  });
});
"""


def sort_key(title: str) -> str:
    return norm_title(title)


def section(out: list, heading: str, blurb: str) -> None:
    out.append("<h2 class=sec>{}</h2>".format(html.escape(heading)))
    if blurb:
        out.append("<div class=secnote>{}</div>".format(html.escape(blurb)))


def article_html(r: dict) -> str:
    e = html.escape
    tags = ""
    wp = r.get("wp_label")
    if wp:
        tags += "<span class=tag title='working paper, not a journal version'>{}</span>".format(
            html.escape(wp))
    if r.get("new_issue"):
        tags += "<span class=tag title='went online earlier; assigned to an issue in this window'>new issue</span>"
    if r.get("forthcoming"):
        tags += "<span class=tag title='accepted and posted; no issue or date yet'>forthcoming</span>"
    if r.get("undated"):
        tags += "<span class=tag>no date</span>"
    if r.get("isbn"):
        tags += "<span class=tag>book</span>"
    if r.get("advance") and not r.get("isbn"):
        tags += "<span class=tag>advance</span>"
    bits = [b for b in [
        r["authors"],
        r["journal"] or r.get("publisher", ""),
        "ISBN {}".format(r["isbn"]) if r.get("isbn") else "",
        "vol. {}".format(r["volume"]) if r["volume"] else "",
        r["published"],
    ] if b]
    return ("<article><div class=t><a href='{}'>{}</a>{}</div>"
            "<div class=m>{}</div></article>".format(
                e(r["url"]), e(r["title"]), tags,
                " &middot; ".join(e(b) for b in bits)))


def collapsible(out: list, label: str, count_label: str, recs: list) -> None:
    e = html.escape
    out.append("<details class=j><summary>"
               "<span class=arrow>\u25b8</span>"
               "<span class=jname>{}</span>"
               "<span class=jcount>{}</span></summary><div class=body>".format(
                   e(label), e(count_label)))
    for r in recs:
        out.append(article_html(r))
    out.append("</div></details>")


def render(groups: dict, authors: dict, meta: dict, failures: list,
           silent: list, corrections: list, series: dict = None,
           series_silent: list = None) -> str:
    """Journals, Working paper series and Authors as separate top sections."""
    series = series or {}
    series_silent = series_silent or []
    e = html.escape
    out = ["<!doctype html><html lang=en><meta charset=utf-8>",
           "<meta name=viewport content='width=device-width,initial-scale=1'>",
           "<title>Publication Checkup \u2014 {}</title>".format(e(meta["today"])),
           "<style>{}</style>".format(CSS),
           "<div class=wrap><header>",
           "<h1>Publication Checkup</h1>",
           "<div class=sub>{} article{} across {} journals &middot; {} item{} "
           "from {} tracked author{} &middot; published since {}</div>".format(
               meta["count"], "" if meta["count"] == 1 else "s",
               meta["journals_with_output"],
               meta.get("author_count", 0),
               "" if meta.get("author_count", 0) == 1 else "s",
               meta.get("authors_with_output", 0),
               "" if meta.get("authors_with_output", 0) == 1 else "s",
               e(meta["cutoff"])),
           "</header>"]

    if failures:
        out.append("<div class=warn><strong>Incomplete run.</strong><ul>")
        for f in failures:
            out.append("<li>{}</li>".format(e(f)))
        out.append("</ul></div>")

    if groups or authors or series:
        out.append("<div class=bar><button data-all=open>Expand all</button>"
                   "<button data-all=closed>Collapse all</button></div>")

    # ---------------- Journals ----------------
    section(out, "Journals", "")
    if meta.get("authors_only"):
        out.append("<p class=empty>Skipped \u2014 this run used "
                   "<code>--authors-only</code>.</p>")
    elif not groups:
        if meta.get("new_only"):
            out.append("<p class=empty>Nothing new since the last run.</p>")
        else:
            out.append("<p class=empty>Nothing published in this window across the "
                       "tracked journals.</p>")
    for journal in sorted(groups, key=sort_key):
        recs = groups[journal]
        collapsible(out, journal, "{} article{}".format(
            len(recs), "" if len(recs) == 1 else "s"), recs)

    if corrections:
        collapsible(out, "Corrections & retractions",
                    str(len(corrections)), corrections)

    if silent:
        out.append("<div class=secnote>Nothing from: {}.</div>".format(
            e(", ".join(sorted(silent)))))

    # Excluded journals were never queried, so they cannot be reported as
    # "nothing from" — that would claim a negative result the run never
    # established. State plainly that they were out of scope instead.
    if meta.get("not_searched_secondary"):
        n = meta["not_searched_secondary"]
        out.append("<div class=secnote>Not searched: {} secondary journal{}."
                   "</div>".format(n, "" if n == 1 else "s"))

    # ---------------- Working paper series ----------------
    if meta.get("series_enabled"):
        section(out, "Working paper series",
                "Unrefereed drafts, tracked by depositing organization rather "
                "than by ISSN. Not peer reviewed \u2014 these are working "
                "papers, not published articles.")
        if not series:
            out.append("<p class=empty>Nothing from the tracked series in this "
                       "window.</p>")
        for name in sorted(series, key=sort_key):
            recs = series[name]
            collapsible(out, name, "{} paper{}".format(
                len(recs), "" if len(recs) == 1 else "s"), recs)
        if series_silent:
            out.append("<div class=secnote>Nothing from: {}.</div>".format(
                e(", ".join(sorted(series_silent)))))

    # ---------------- Authors ----------------
    if meta.get("no_authors"):
        section(out, "Authors", "")
        out.append("<p class=empty>Skipped \u2014 this run used "
                   "<code>--no-authors</code>.</p>")
    elif meta.get("authors_enabled"):
        section(out, "Authors",
                "Tracked wherever they publish, including journals outside the "
                "list above, and books and chapters that carry a DOI.")
        if not any(recs for _, recs in authors.values()):
            out.append("<p class=empty>Nothing from the tracked authors in this "
                       "window.</p>")
        def by_surname(n):
            a = authors[n][0]
            fam = a.get("family") or []
            return (fold(fam[0]) if fam else fold(n).split()[-1], fold(n))

        for name in sorted(authors, key=by_surname):
            meta_a, recs = authors[name]
            if not recs:
                continue
            collapsible(out, name, "{} item{}".format(
                len(recs), "" if len(recs) == 1 else "s"), recs)
        quiet = [n for n, (_, r) in authors.items() if not r]
        if quiet:
            out.append("<div class=secnote>Nothing from: {}.</div>".format(
                e(", ".join(sorted(quiet, key=by_surname)))))

    src = "OpenAlex" if meta.get("author_source") == "openalex" else "Crossref"
    note = (
        "Journals: Crossref, filtered on publication date since {cutoff} \u2014 "
        "online publication where available, otherwise the print issue date. "
        "Items marked \u201cforthcoming\u201d are accepted and posted but carry "
        "no issue or publication date yet. "
        "Authors: {src}. Made with Publication Checkup {version}."
    ).format(cutoff=meta["cutoff"], src=src, version=VERSION)
    if meta.get("undated"):
        note += (" {} item(s) carry no publication date and are marked "
                 "\u201cno date\u201d.".format(meta["undated"]))
    out.append("<div class=note>{}</div>".format(e(note)))
    out.append("<script>{}</script>".format(JS))
    out.append("</div></html>")
    return "\n".join(out)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def apply_filters(journals: list, args) -> list:
    """Narrow the tracked list by discipline and/or title substring."""
    out = journals
    if args.discipline:
        out = [j for j in out if j["discipline"] == args.discipline]
    if args.only:
        needles = [n.strip().lower() for n in args.only.split(",") if n.strip()]

        def hits(j):
            names = [j["title"]] + list(j.get("match", []))
            return any(n in nm.lower() for n in needles for nm in names)

        out = [j for j in out if hits(j)]
    return out


def main() -> int:
    global BATCH_SIZE, MAILTO, OPENALEX_KEY
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("days_pos", nargs="?", type=int, default=None, metavar="DAYS",
                   help="lookback window as a bare number, e.g. "
                        "`py publication_checkup.py 90`")
    p.add_argument("--days", type=int, default=None,
                   help="lookback window (default 30)")
    p.add_argument("--outdir", default="", metavar="DIR",
                   help="folder for the report (default: your Downloads folder)")
    p.add_argument("--out", default=None,
                   help="HTML output path (default: publication-checkup-YYYY-MM-DD.html)")
    p.add_argument("--json", dest="json_out", help="also dump shaped records as JSON")
    p.add_argument("--from-json", dest="from_json",
                   help="skip fetching; read raw Crossref JSON from this file "
                        "(a single response, or a list of them)")
    p.add_argument("--discipline", choices=sorted(DISCIPLINE_LABELS),
                   help="restrict to one discipline")
    p.add_argument("--only", help="comma-separated substrings; keep only journals whose "
                                  "title contains one of them (case-insensitive). "
                                  "e.g. --only \"political science,politics\"")
    p.add_argument("--new-only", action="store_true", dest="new_only",
                   help="suppress articles reported by a previous run, using the "
                        "seen-DOI cache. Useful on a fixed schedule where you only "
                        "want the delta. Off by default: without it, every run "
                        "reports everything published in the window, so two runs "
                        "on the same day give the same answer.")

    p.add_argument("--no-authors", action="store_true", dest="no_authors",
                   help="skip the tracked-author section")
    p.add_argument("--authors-only", action="store_true", dest="authors_only",
                   help="skip the journals section")
    p.add_argument("--author-source", choices=("openalex", "crossref"),
                   default="openalex", dest="author_source",
                   help="where to look authors up (default openalex; crossref's "
                        "orcid filter only sees publisher-deposited iDs and "
                        "misses most work)")
    p.add_argument("--show-urls", action="store_true", dest="show_urls",
                   help="print each author query URL, so you can paste one into "
                        "a browser and see what Crossref actually returns")
    p.add_argument("--no-issue-dates", action="store_false", dest="issue_dates",
                   default=True,
                   help="don't include articles that went online before the "
                        "window but were assigned to an issue inside it "
                        "(saves one query pass per batch)")
    p.add_argument("--no-forthcoming", action="store_true", dest="no_forthcoming",
                   help="skip the second query that finds accepted-but-unissued "
                        "articles (halves the number of requests)")
    p.add_argument("--preprints", action="store_true",
                   help="include preprints in the JOURNALS section (Crossref "
                        "type posted-content); excluded there by default")
    p.add_argument("--series", action="store_true",
                   help="include the tracked working paper series (NBER and "
                        "similar). Off by default: these are unrefereed drafts, "
                        "so they are opt-in rather than mixed into the journals.")
    p.add_argument("--secondary", action="store_true",
                   help="also search the second-tier journal list. Off by "
                        "default. Results merge into the same Journals section, "
                        "with nothing marking which tier they came from.")
    p.add_argument("--no-working-papers", action="store_true",
                   dest="no_working_papers",
                   help="exclude SSRN, NBER and other working papers from the "
                        "AUTHORS section, where they are included by default")
    p.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    p.add_argument("--journals", default="", metavar="FILE",
                   help="read the tracked list from a JSON file instead of the "
                        "built-in one")
    p.add_argument("--seen", default=DEFAULT_SEEN, metavar="FILE",
                   help="seen-DOI file used by --new-only (default: {} in the "
                        "current directory)".format(DEFAULT_SEEN))
    p.add_argument("--openalex-key", default=OPENALEX_KEY, dest="openalex_key",
                   metavar="KEY",
                   help="OpenAlex API key (free from openalex.org/settings/api-key). "
                        "Without one the daily allowance is much smaller. "
                        "Can also be set as OPENALEX_API_KEY.")
    p.add_argument("--mailto", default=MAILTO,
                   help="contact address sent to Crossref; gets you the polite pool "
                        "and better rate limits. Optional.")
    p.add_argument("--setup-keys", action="store_true", dest="setup_keys",
                   help="open a window to enter your OpenAlex key and email")
    p.add_argument("--setup-lists", action="store_true", dest="setup_lists",
                   help="open a window to edit the tracked journals and authors")
    p.add_argument("--gui", action="store_true",
                   help="show a small progress window instead of console output")
    p.add_argument("--open", dest="open_browser", action="store_true",
                   help="open the finished report in your browser")
    p.add_argument("--audit-authors", action="store_true", dest="audit_authors",
                   help="list OpenAlex clusters that match a tracked author but "
                        "are not in their \"openalex\" field, then exit")
    p.add_argument("--check-doi", default="", metavar="DOI", dest="check_doi",
                   help="ask Crossref and OpenAlex what they hold for one DOI "
                        "and explain why it would or wouldn't appear, then exit")
    p.add_argument("--desktop-shortcut", action="store_true",
                   dest="desktop_shortcut",
                   help="create a desktop/menu launcher and exit. Same as the "
                        "Settings menu item, but works without a GUI, so an "
                        "install script can call it.")
    p.add_argument("--version", action="version",
                   version="Publication Checkup " + VERSION)
    p.add_argument("--find-author", default="", metavar="NAME",
                   help="search OpenAlex for an author and print candidate IDs, "
                        "then exit. Use when an ORCID resolves to nothing.")
    p.add_argument("--list-journals", action="store_true",
                   help="print the tracked list with resolved ISSNs and exit")
    args = p.parse_args()
    BATCH_SIZE = args.batch_size
    MAILTO = args.mailto
    OPENALEX_KEY = args.openalex_key

    # Precedence: command line, then environment, then the setup file.
    cfg = load_json_file(CONFIG_PATH)
    if not OPENALEX_KEY:
        OPENALEX_KEY = cfg.get("openalex_key", "")
    if not MAILTO:
        MAILTO = cfg.get("mailto", "")

    lists = load_json_file(LISTS_PATH)
    if lists.get("authors") is not None:
        global AUTHORS
        AUTHORS = lists["authors"]
    # Positional wins if both are given; --days stays for scripts already using it.
    args.days = args.days if args.days is not None else (args.days_pos or 30)

    if args.audit_authors:
        return audit_authors()

    if args.check_doi:
        return check_doi(args.check_doi)

    if args.desktop_shortcut:
        ok, message = create_desktop_shortcut()
        print(message)
        return 0 if ok else 1

    if args.find_author:
        return print_author_candidates(args.find_author)

    if args.list_journals:
        data = load_journals(args.journals)
        for j in data["journals"]:
            if is_institutional(j):
                key = "member:" + ",".join(member_list(j))
            else:
                key = ", ".join(issn_list(j)) or "(unresolved)"
            print("{:<22} {:<18} {}".format(key, j["discipline"], j["title"]))
        return 0

    if not MAILTO:
        print("Note: no contact address set for Crossref. Pass --mailto "
              "you@example.com for better limits.", file=sys.stderr)
    if not OPENALEX_KEY and not args.no_authors:
        print("Note: no OpenAlex API key, so some author lookups may fail with "
              "HTTP 429.\n"
              "      Get a free key at openalex.org/settings/api-key and add it "
              "under\n"
              "      Settings, My details, or pass --openalex-key KEY.",
              file=sys.stderr)

    today = date.today()
    # Ask Crossref for the widest window we'd be willing to show, so an article
    # published 90 days ago but only deposited yesterday still reaches you. The
    # seen-DOI cache is what stops that turning into repeats.
    since = (today - timedelta(days=args.days)).isoformat()
    if not args.out:
        scope = ("-authors" if args.authors_only else
                 "-journals" if args.no_authors else "")
        args.out = os.path.join(
            os.path.expanduser(args.outdir) if args.outdir else default_outdir(),
            "publication-checkup-{}-{}d{}.html".format(
                today.isoformat(), args.days, scope))

    data = load_journals(args.journals)
    journals = data["journals"]
    # Second tier is appended to the same list rather than fetched separately:
    # once included they are ordinary journals in every respect — same ISSN
    # queries, same date rules, same section — so the only thing the flag
    # governs is whether they join the list at all.
    secondary = [] if (args.authors_only or not args.secondary) else load_secondary()
    not_searched_secondary = 0
    if not args.authors_only and not args.secondary:
        not_searched_secondary = len(load_secondary())
    journals = apply_filters(journals + secondary, args)

    raw = []
    series_raw = []
    series = []
    failures = []

    if args.from_json:
        with open(args.from_json, "r", encoding="utf-8") as f:
            blob = json.load(f)
        payloads = blob if isinstance(blob, list) else [blob]
        for pl in payloads:
            raw.extend(pl.get("message", {}).get("items", []) if "message" in pl else pl)
    else:
        try:
            resolve_issns(data, path=args.journals)
            # Secondary entries need resolving too, or a user-added one with
            # no ISSN would be silently unqueryable. Wrapped in the same dict
            # shape resolve_issns expects; it writes back into these objects.
            if secondary:
                resolve_issns({"journals": secondary})
        except NetworkBlocked as e:
            print(str(e), file=sys.stderr)
            return 2
        # Uses the same objects, which now carry any ISSNs just looked up.
        journals = apply_filters(data["journals"] + secondary, args)

        issns = [] if args.authors_only else [i for j in journals for i in issn_list(j)]
        series = [] if (args.authors_only or not args.series) else load_series()
        missing = [j["title"] for j in journals if not j.get("issn")]
        if missing:
            failures.append("No ISSN resolved for: " + ", ".join(missing))
        if (not issns and not series and not args.authors_only
                and (args.no_authors or not AUTHORS)):
            print("No ISSNs for the selected journals — nothing to query.\n"
                  "Every entry may have \"issn\": null, or --only/--discipline "
                  "matched nothing. Run --list-journals to see the list.",
                  file=sys.stderr)
            return 2
        try:
            raw, fetch_failures = ([], []) if not issns else fetch_works(
                issns, since, forthcoming=not args.no_forthcoming,
                issues=args.issue_dates)
            failures.extend(fetch_failures)
            if series:
                # Split by how each series is tracked. Most (NBER) have no
                # ISSN and go through the member-id path. Some (SSRN) deposit
                # part of their output as an ordinary journal-article with a
                # real ISSN, alongside member-based preprints for the rest —
                # both are fetched and merged into the same series_raw list.
                series_members = [s for s in series if member_list(s)]
                series_issns = [i for s in series for i in issn_list(s)]
                if series_members:
                    m_raw, m_fail = fetch_institutional(
                        series_members, since,
                        forthcoming=not args.no_forthcoming)
                    series_raw.extend(m_raw)
                    failures.extend(m_fail)
                if series_issns:
                    i_raw, i_fail = fetch_works(
                        series_issns, since,
                        forthcoming=not args.no_forthcoming, issues=False)
                    series_raw.extend(i_raw)
                    failures.extend(i_fail)
        except NetworkBlocked as e:
            print(str(e), file=sys.stderr)
            return 2

    author_raw, authors_enabled = {}, not args.no_authors and bool(AUTHORS)
    author_source = args.author_source
    if authors_enabled and not args.from_json:
        try:
            if author_source == "openalex":
                # Working papers are included for authors by default: for these
                # people an NBER or SSRN paper is often the thing you want to see
                # first, months before any journal version exists.
                oa_types = set(OA_TYPES)
                if not args.no_working_papers:
                    oa_types |= OA_PREPRINT_TYPES
                author_raw, afails = fetch_openalex_authors(
                    AUTHORS, since, oa_types, show_urls=args.show_urls)
            else:
                types = list(WORK_TYPES) + (
                    ["posted-content"] if args.preprints else [])
                author_raw, afails = fetch_author_works(
                    AUTHORS, since, types, show_urls=args.show_urls)
            failures.extend(afails)
        except NetworkBlocked as e:
            print(str(e), file=sys.stderr)
            return 2

    # ISSN -> discipline map, for grouping. Title map is the fallback for
    # --from-json runs made before ISSNs were ever resolved.
    issn_disc, title_disc = {}, {}
    for j in journals:
        for i in issn_list(j):
            issn_disc[i.upper()] = j["discipline"]
        title_disc[norm_title(j["title"])] = j["discipline"]
        # Institutional sources may register under a name that differs
        # slightly from what Crossref prints (title vs acronym vs a "Working
        # Papers" suffix). "match" lists the alternates that should also count.
        for alt in j.get("match", []):
            title_disc[norm_title(alt)] = j["discipline"]

    seen = load_state(args.seen) if args.new_only else set()
    fresh, corrections = [], []

    # Publication date, full stop. An article counts if it was published inside
    # the window; when it reached Crossref is irrelevant.
    cutoff = today - timedelta(days=args.days)
    stale = undated = forthcoming_n = new_issue_n = 0
    batch_seen = set()
    unmatched = 0

    for item in raw:
        rec = shape(item)
        if not rec["doi"] or is_junk(rec):
            continue
        if rec["doi"].lower() in seen:
            continue
        if rec["doi"].lower() in batch_seen:
            continue
        batch_seen.add(rec["doi"].lower())
        if rec["pub_date"] and rec["precision"] >= 2:
            online_ok = rec["online_date"] and rec["online_date"] >= cutoff
            issue_ok = (args.issue_dates and rec["print_date"]
                        and rec["print_date"] >= cutoff)
            if not (online_ok or issue_ok):
                stale += 1
                continue
            if issue_ok and not online_ok:
                # Went online before the window, but joined an issue inside it.
                rec["new_issue"] = True
                rec["published"] = rec["print_date"].isoformat()
                new_issue_n += 1
        elif rec["precision"] == 1:
            # Year only. Crossref cannot place this in time and neither can we;
            # it is how several publishers deposit accepted-but-unissued work.
            rec["forthcoming"] = True
            forthcoming_n += 1
        else:
            # No publication date at all — newly registered, awaiting an issue.
            rec["forthcoming"] = True
            rec["undated"] = True
            undated += 1
            forthcoming_n += 1
        disc = None
        for s in (item.get("ISSN") or []):
            if s.upper() in issn_disc:
                disc = issn_disc[s.upper()]
                break
        if not disc:
            disc = title_disc.get(norm_title(rec["journal"]))
        if not disc:
            # Not one of the selected journals. Happens when --only or
            # --discipline narrows the list, and when a batched query returns
            # a neighbouring title. Silently filing these under economics was
            # the old behaviour and it was wrong.
            unmatched += 1
            continue
        rec["discipline"] = disc
        # Labels a report as NBER/SSRN/etc. Harmless for an actual journal:
        # none of their names match WORKING_PAPER_SOURCES, so this is a no-op
        # for the other 31 tracked titles and only fires for report sources.
        rec["wp_label"] = working_paper_label(rec)
        if rec["is_correction"]:
            corrections.append(rec)
        else:
            fresh.append(rec)
        seen.add(rec["doi"].lower())

    groups = {}
    for r in fresh:
        groups.setdefault(r["journal"] or "Unknown", []).append(r)
    for jn in groups:
        groups[jn].sort(key=lambda r: r["published"], reverse=True)

    active = {norm_title(r["journal"]) for r in fresh}

    def covered(j):
        keys = {norm_title(j["title"])} | {norm_title(a) for a in j.get("match", [])}
        return bool(keys & active)

    silent = [j["title"] for j in journals if not covered(j)]

    # ---- Working paper series ----
    # Deliberately a separate pass rather than folding into the journals loop:
    # series records are matched by member id, not ISSN, so the discipline
    # lookup above cannot classify them and would discard every one as
    # unmatched.
    #
    # Attribution is identifier-first, not name-first. A record's member id
    # or ISSN is exact and came straight from the query that fetched it; the
    # institution/container-title string Crossref prints is not guaranteed to
    # match however the entry happens to be titled. Name matching is only a
    # last resort for records an id lookup can't place — e.g. if a member
    # covers more than the series being tracked.
    series_groups, series_total = {}, 0
    series_seen = set()
    series_by_member, series_by_issn, series_by_key = {}, {}, {}
    for s in series:
        for m in member_list(s):
            series_by_member[m] = s["title"]
        for i in issn_list(s):
            series_by_issn[i.upper()] = s["title"]
        for key in [norm_title(s["title"])] + [norm_title(a)
                                               for a in s.get("match", [])]:
            series_by_key[key] = s["title"]

    for item in series_raw:
        rec = shape(item)
        if not rec["doi"] or is_junk(rec):
            continue
        if rec["doi"].lower() in seen or rec["doi"].lower() in batch_seen:
            continue
        batch_seen.add(rec["doi"].lower())
        # "Advance access" means "not yet assigned to an issue of a journal".
        # SSRN deposits part of its output as type journal-article (with a
        # real ISSN), so shape() would otherwise tag every one "advance" —
        # true of all of them and therefore meaningless. Nothing tracked here
        # is a journal article regardless of what Crossref calls its type.
        rec["advance"] = False

        if rec["pub_date"] and rec["precision"] >= 2:
            if rec["pub_date"] < cutoff:
                stale += 1
                continue
        else:
            # A working paper with no usable date is newly posted, not
            # "forthcoming" in the journal sense — there is no issue coming.
            rec["forthcoming"] = True
            if not rec["pub_date"]:
                rec["undated"] = True
                undated += 1
            forthcoming_n += 1

        label = series_by_member.get(str(item.get("member", "")))
        if not label:
            for i in (item.get("ISSN") or []):
                label = series_by_issn.get(i.upper())
                if label:
                    break
        if not label:
            label = series_by_key.get(norm_title(rec["journal"]))
        if label:
            series_seen.add(label)
        else:
            # Genuinely unattributable — keep whatever the record itself
            # says rather than guessing which tracked entry it belongs to.
            label = rec["journal"] or "Working papers"

        rec["wp_label"] = working_paper_label(rec) or "working paper"
        series_groups.setdefault(label, []).append(rec)
        series_total += 1
        seen.add(rec["doi"].lower())

    for k in series_groups:
        series_groups[k].sort(key=lambda r: r["published"], reverse=True)

    series_silent = [s["title"] for s in series if s["title"] not in series_seen]

    author_groups, author_total = {}, 0
    for name, (a_meta, items) in author_raw.items():
        recs = []
        a_seen = set()
        shaper = shape_openalex if author_source == "openalex" else shape
        for item in items:
            rec = shaper(item)
            if not rec["doi"] or rec["doi"].lower() in a_seen:
                continue
            if is_junk(rec) and not rec.get("isbn"):
                continue
            if rec["pub_date"] and rec["precision"] >= 2:
                if rec["pub_date"] < cutoff:
                    continue
            else:
                # No date, or year only: accepted but not yet issued.
                rec["forthcoming"] = True
                if not rec["pub_date"]:
                    rec["undated"] = True
            rec["wp_label"] = working_paper_label(rec)
            recs.append(rec)
            a_seen.add(rec["doi"].lower())
        recs.sort(key=lambda r: r["published"], reverse=True)
        author_groups[name] = (a_meta, recs)
        author_total += len(recs)

    meta = {
        "count": len(fresh),
        "journals_with_output": len(active),
        "since": since,
        "today": today.isoformat(),
        "cutoff": cutoff.isoformat(),
        "undated": undated,
        "forthcoming": forthcoming_n,
        "new_issue": new_issue_n,
        "stale": stale,
        "new_only": args.new_only,
        "authors_enabled": authors_enabled,
        "series_enabled": bool(args.series) and not args.authors_only,
        "series_count": series_total,
        "not_searched_secondary": not_searched_secondary,
        "author_source": author_source,
        "authors_with_output": sum(1 for _, r in author_groups.values() if r),
        "authors_only": args.authors_only,
        "no_authors": args.no_authors,
        "author_count": author_total,
    }

    step("Writing the report")
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(render(groups, author_groups, meta, failures, silent,
                       corrections, series_groups, series_silent))
    global LAST_OUTPUT
    LAST_OUTPUT = args.out

    # --open was declared for a long time without ever being acted on. The GUI
    # has its own "Open report" button, so this matters for command-line runs —
    # including the Linux launcher's no-tkinter fallback, where there is no
    # window and the report would otherwise land in Downloads unannounced.
    if args.open_browser:
        open_report(args.out)

    if args.json_out:
        def serialisable(recs):
            drop = {"pub_date", "online_date", "print_date"}
            return [{k: v for k, v in r.items() if k not in drop} for r in recs]
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump({"meta": meta,
                       "articles": serialisable(fresh),
                       "corrections": serialisable(corrections)},
                      f, indent=2, ensure_ascii=False)

    if args.new_only:
        save_state(seen, args.seen)

    print("{} article{} from {} journals ({} forthcoming), {}{} from tracked "
          "authors -> {}".format(
              len(fresh), "" if len(fresh) == 1 else "s", len(active),
              forthcoming_n,
              "{} working paper{}, ".format(
                  series_total, "" if series_total == 1 else "s")
              if (args.series and not args.authors_only) else "",
              author_total, args.out), file=sys.stderr)
    if stale:
        print("({} records ignored: published before {})".format(
            stale, cutoff.isoformat()), file=sys.stderr)
    if unmatched:
        print("({} records skipped: not in the selected journal list)".format(unmatched),
              file=sys.stderr)
    for f_ in failures:
        print("warning: " + f_, file=sys.stderr)
    return 0


def setup_credentials(parent=None) -> int:
    """Window: enter and test the OpenAlex key and contact address.

    Standalone when parent is None; otherwise a modal child of the main window,
    so the same code serves both the launcher and the Settings menu.
    """
    import tkinter as tk
    from tkinter import ttk
    import threading

    cfg = load_json_file(CONFIG_PATH)
    standalone = parent is None
    root = tk.Tk() if standalone else tk.Toplevel(parent)
    root.title("Publication Checkup \u2014 Setup")
    apply_icon(root)
    root.resizable(False, False)
    root.configure(padx=24, pady=20)

    tk.Label(root, text="Your details", font=("Segoe UI", 12, "bold"),
             anchor="w").pack(fill="x")
    tk.Label(root, text="Saved next to the program, in "
                        "publication-checkup-config.json.",
             font=("Segoe UI", 9), fg="#555", anchor="w",
             wraplength=430, justify="left").pack(fill="x", pady=(3, 14))

    tk.Label(root, text="OpenAlex API key", font=("Segoe UI", 10, "bold"),
             anchor="w").pack(fill="x")
    tk.Label(root, text="Free from openalex.org/settings/api-key. Used only for "
                        "the author section \u2014 the journal section works "
                        "without one.",
             font=("Segoe UI", 9), fg="#555", anchor="w",
             wraplength=430, justify="left").pack(fill="x", pady=(0, 4))
    key_var = tk.StringVar(value=cfg.get("openalex_key", ""))
    tk.Entry(root, textvariable=key_var, width=52,
             font=("Consolas", 10)).pack(fill="x")

    tk.Label(root, text="Email address", font=("Segoe UI", 10, "bold"),
             anchor="w").pack(fill="x", pady=(14, 0))
    tk.Label(root, text="Sent to Crossref so they can contact you about heavy "
                        "use. Optional, but it earns better rate limits.",
             font=("Segoe UI", 9), fg="#555", anchor="w",
             wraplength=430, justify="left").pack(fill="x", pady=(0, 4))
    mail_var = tk.StringVar(value=cfg.get("mailto", ""))
    tk.Entry(root, textvariable=mail_var, width=52,
             font=("Segoe UI", 10)).pack(fill="x")

    msg = tk.Label(root, text="", font=("Segoe UI", 9), fg="#555", anchor="w",
                   wraplength=430, justify="left")
    msg.pack(fill="x", pady=(12, 0))

    def do_test():
        global OPENALEX_KEY
        key = key_var.get().strip()
        if not key:
            msg.config(text="No key entered. The author section will be "
                            "skipped; journals will still work.", fg="#b60")
            return
        msg.config(text="Checking\u2026", fg="#555")
        root.update_idletasks()

        def work():
            global OPENALEX_KEY
            saved, OPENALEX_KEY = OPENALEX_KEY, key
            try:
                get_json("{}/works?per_page=1&select=id&api_key={}".format(
                    OPENALEX, urllib.parse.quote(key)))
                root.after(0, lambda: msg.config(
                    text="Key works.", fg="#2a7"))
            except BadCredentials:
                root.after(0, lambda: msg.config(
                    text="OpenAlex rejected that key. Check for a stray space "
                         "or a missing character.", fg="#b00"))
            except BudgetExhausted:
                root.after(0, lambda: msg.config(
                    text="Key accepted, but today's allowance is already spent. "
                         "It resets at midnight UTC.", fg="#b60"))
            except Exception as e:                    # noqa: BLE001
                problem = "Could not check it: {}".format(str(e)[:70])
                root.after(0, lambda: msg.config(text=problem, fg="#b60"))
            finally:
                OPENALEX_KEY = saved

        threading.Thread(target=work, daemon=True).start()

    def do_save():
        cfg["openalex_key"] = key_var.get().strip()
        cfg["mailto"] = mail_var.get().strip()
        try:
            save_json_file(CONFIG_PATH, cfg)
            msg.config(text="Saved to {}".format(
                os.path.basename(CONFIG_PATH)), fg="#2a7")
            root.after(900, root.destroy)
        except OSError as e:
            msg.config(text="Could not save: {}".format(e), fg="#b00")

    row = tk.Frame(root)
    row.pack(pady=(16, 0))
    tk.Button(row, text="Test key", width=12, command=do_test).pack(side="left",
                                                                    padx=4)
    tk.Button(row, text="Save", width=12, default="active",
              command=do_save).pack(side="left", padx=4)
    tk.Button(row, text="Cancel", width=12,
              command=root.destroy).pack(side="left", padx=4)
    root.bind("<Escape>", lambda e: root.destroy())
    try:
        root.tk.eval("tk::PlaceWindow {} center".format(root))
    except Exception:                                # noqa: BLE001
        pass                                          # centring is cosmetic
    if standalone:
        root.mainloop()
    else:
        root.transient(parent)
        root.grab_set()
        parent.wait_window(root)
    return 0


def setup_lists(parent=None) -> int:
    """Window: edit the tracked journals and authors, with search so nobody has
    to type an ISSN or an OpenAlex ID by hand.

    Standalone when parent is None; otherwise a modal child of the main window.
    """
    import tkinter as tk
    from tkinter import ttk
    import threading

    standalone = parent is None
    saved = load_json_file(LISTS_PATH)
    journals = load_journals()["journals"]
    authors = saved.get("authors")
    if authors is None:
        authors = [dict(a) for a in AUTHORS]
    series = saved.get("series")
    if series is None:
        series = [dict(s) for s in SEED_SERIES]
    secondary = load_secondary()

    root = tk.Tk() if standalone else tk.Toplevel(parent)
    root.title("Publication Checkup \u2014 Journals, authors and working papers")
    apply_icon(root)
    root.resizable(False, False)
    root.configure(padx=18, pady=16)
    nb = ttk.Notebook(root)
    nb.pack()

    status = tk.Label(root, text="", font=("Segoe UI", 9), fg="#555",
                      anchor="w", wraplength=560, justify="left")
    status.pack(fill="x", pady=(10, 0))

    def say(text, colour="#555"):
        status.config(text=text, fg=colour)

    refreshers = []          # one per tab, so Reset can redraw them all

    # ---------------- shared list-pane builder ----------------
    def build_pane(parent, items, label_fn, searcher, adder, blurb,
                   searcher2=None, adder2=None, label2="Search by ISSN"):
        pane = tk.Frame(parent, padx=12, pady=12)
        tk.Label(pane, text=blurb, font=("Segoe UI", 9), fg="#555", anchor="w",
                 wraplength=560, justify="left").pack(fill="x", pady=(0, 8))

        listbox = tk.Listbox(pane, width=78, height=13, font=("Segoe UI", 9),
                             activestyle="none")
        listbox.pack()

        def refresh():
            listbox.delete(0, tk.END)
            for it in items:
                listbox.insert(tk.END, label_fn(it))

        refreshers.append(refresh)

        def remove():
            sel = list(listbox.curselection())
            if not sel:
                say("Select a row to remove.", "#b60")
                return
            for i in reversed(sel):
                gone = items.pop(i)
                say("Removed {}.".format(label_fn(gone).strip()))
            refresh()

        row = tk.Frame(pane)
        row.pack(fill="x", pady=(8, 0))
        query = tk.StringVar()
        tk.Entry(row, textvariable=query, width=44,
                 font=("Segoe UI", 10)).pack(side="left")

        def search(which_searcher=None, which_adder=None):
            which_searcher = which_searcher or searcher
            which_adder = which_adder or adder
            q = query.get().strip()
            if not q:
                say("Type something to search for.", "#b60")
                return
            say("Searching\u2026")
            root.update_idletasks()

            def work():
                try:
                    results = which_searcher(q)
                except Exception as e:                # noqa: BLE001
                    problem = "Search failed: {}".format(str(e)[:70])
                    root.after(0, lambda: say(problem, "#b00"))
                    return
                root.after(0, lambda: show(results, which_adder))

            threading.Thread(target=work, daemon=True).start()

        def show(results, which_adder):
            if not results:
                say("Nothing found. Try fewer words, or paste the journal's "
                    "ISSN (like 0033-5533) instead of its name.", "#b60")
                return
            win = tk.Toplevel(root)
            win.title("Choose one")
            win.configure(padx=16, pady=14)
            tk.Label(win, text="Pick the right one:", font=("Segoe UI", 10, "bold"),
                     anchor="w").pack(fill="x", pady=(0, 8))
            box = tk.Listbox(win, width=86, height=min(10, len(results)),
                             font=("Consolas", 9), activestyle="none")
            for r in results:
                box.insert(tk.END, r["label"])
            box.pack()
            box.selection_set(0)

            def choose():
                sel = box.curselection()
                if not sel:
                    return
                entry = which_adder(results[sel[0]])
                if any(label_fn(x) == label_fn(entry) for x in items):
                    say("That one is already on the list.", "#b60")
                else:
                    items.append(entry)
                    refresh()
                    say("Added {}.".format(label_fn(entry).strip()), "#2a7")
                win.destroy()

            brow = tk.Frame(win)
            brow.pack(pady=(10, 0))
            tk.Button(brow, text="Add", width=10, default="active",
                      command=choose).pack(side="left", padx=4)
            tk.Button(brow, text="Cancel", width=10,
                      command=win.destroy).pack(side="left", padx=4)
            win.bind("<Return>", lambda e: choose())
            win.bind("<Escape>", lambda e: win.destroy())

        tk.Button(row, text="Search and add", width=15,
                  command=search).pack(side="left", padx=(6, 0))
        tk.Button(row, text="Remove selected", width=15,
                  command=remove).pack(side="left", padx=(6, 0))

        if searcher2:
            row2 = tk.Frame(pane)
            row2.pack(fill="x", pady=(6, 0))
            issn_query = tk.StringVar()
            tk.Label(row2, text="or ISSN:", font=("Segoe UI", 9),
                     fg="#555").pack(side="left")
            tk.Entry(row2, textvariable=issn_query, width=14,
                     font=("Consolas", 10)).pack(side="left", padx=(4, 0))

            def search_issn():
                q = issn_query.get().strip()
                if not q:
                    say("Enter an ISSN, like 1556-5068.", "#b60")
                    return
                query.set(q)
                search(searcher2, adder2)

            tk.Button(row2, text=label2, width=15,
                      command=search_issn).pack(side="left", padx=(6, 0))

        refresh()
        return pane

    # ---------------- journals ----------------
    def journal_label(j):
        if is_institutional(j):
            tag = "member:" + ",".join(member_list(j))
        else:
            issn = j.get("issn")
            tag = ", ".join(issn) if isinstance(issn, list) else (issn or "no ISSN")
        return "  {:<52} {}".format(j["title"][:52], tag)

    def journal_search(q):
        out = []
        for it in crossref_journal_search(q):
            issns = it.get("ISSN") or []
            out.append({"label": "{:<50} {:<22} {}".format(
                            (it.get("title") or "")[:50],
                            ", ".join(issns[:2]),
                            (it.get("publisher") or "")[:24]),
                        "title": it.get("title") or q,
                        "issns": issns[:2]})
        return out

    def journal_add(r):
        return {"title": r["title"], "issn": r["issns"] or None,
                "discipline": "economics"}

    nb.add(build_pane(nb, journals, journal_label, journal_search, journal_add,
                      "Journals are matched by ISSN, so search rather than "
                      "typing \u2014 a wrong ISSN silently returns another "
                      "journal's articles."),
           text="  Journals  ")

    # ---------------- secondary journals ----------------
    # Same structure, same search, same add: the only difference is which list
    # an entry lands in, and therefore whether it is searched by default.
    nb.add(build_pane(nb, secondary, journal_label, journal_search, journal_add,
                      "Searched only when \u201cInclude secondary journals\u201d "
                      "is ticked on the front page. Results merge into the same "
                      "Journals section, with nothing marking which tier they "
                      "came from."),
           text="  Secondary journals  ")

    # ---------------- authors ----------------
    def author_label(a):
        oa = a.get("openalex")
        oa = "{} clusters".format(len(oa)) if isinstance(oa, list) else (
            oa or "no OpenAlex ID")
        return "  {:<40} {}".format(a["name"][:40], oa)

    def author_search(q):
        out = []
        for r in openalex_author_search(q, rows=10):
            inst = (r.get("last_known_institutions") or [{}])
            inst = inst[0].get("display_name", "") if inst else ""
            out.append({"label": "{:<34} {:>6} works  {}".format(
                            (r.get("display_name") or "")[:34],
                            r.get("works_count", 0), inst[:30]),
                        "name": r.get("display_name") or q,
                        "id": (r.get("id") or "").rsplit("/", 1)[-1],
                        "orcid": (r.get("orcid") or "").rsplit("/", 1)[-1]})
        return out

    def author_add(r):
        surname = r["name"].split()[-1] if r["name"] else ""
        return {"name": r["name"], "orcid": r["orcid"] or None,
                "openalex": r["id"], "family": [surname],
                "given": r["name"].split()[0] if r["name"] else ""}

    nb.add(build_pane(nb, authors, author_label, author_search, author_add,
                      "Search by name and pick the right person \u2014 check "
                      "the institution and the number of works, since common "
                      "names return several academics."),
           text="  Authors  ")

    # ---------------- working paper series ----------------
    def series_label(s):
        if member_list(s):
            tag = "member:" + ",".join(member_list(s))
        else:
            tag = "issn:" + ",".join(issn_list(s)) if issn_list(s) else "?"
        return "  {:<52} {}".format(s["title"][:52], tag)

    def series_search(q):
        out = []
        for m in crossref_member_search(q):
            mid = str(m.get("id", ""))
            name = m.get("primary-name") or m.get("display-name") or q
            counts = (m.get("counts") or {}).get("total-dois", "")
            out.append({"label": "{:<44} member:{:<8} {} DOIs".format(
                            name[:44], mid, counts),
                        "name": name, "id": mid})
        return out

    def series_add(r):
        # work_type defaults to "report": that is what NBER deposits and what
        # most working paper series use. Editable in the saved JSON if a
        # series turns out to use something else.
        return {"title": r["name"], "discipline": "economics",
                "member": r["id"], "work_type": "report",
                "match": [r["name"]]}

    def series_search_issn(q):
        # Some series carry a real ISSN despite being unrefereed drafts — SSRN
        # deposits part of its output as type "journal-article" under "SSRN
        # Electronic Journal" (ISSN 1556-5068), alongside member-based
        # preprints. Same lookup as the Journals tab: exact ISSN first, then a
        # title search, then a search through article metadata as a last
        # resort.
        out = []
        for it in crossref_journal_search(q):
            issns = it.get("ISSN") or []
            out.append({"label": "{:<50} {:<22} {}".format(
                            (it.get("title") or "")[:50],
                            ", ".join(issns[:2]),
                            (it.get("publisher") or "")[:24]),
                        "title": it.get("title") or q,
                        "issns": issns[:2]})
        return out

    def series_add_issn(r):
        return {"title": r["title"], "discipline": "economics",
                "issn": r["issns"] or None, "match": [r["title"]]}

    nb.add(build_pane(nb, series, series_label, series_search, series_add,
                      "Working paper series are unrefereed drafts, kept apart "
                      "from the Journals list. Most are tracked by Crossref "
                      "member id \u2014 NBER papers carry no ISSN at all \u2014 "
                      "but some, like SSRN, also deposit part of their output "
                      "under a real ISSN. Use whichever search finds it.",
                      searcher2=series_search_issn, adder2=series_add_issn,
                      label2="Search by ISSN"),
           text="  Working papers  ")

    # ---------------- save ----------------
    def do_save():
        try:
            save_json_file(LISTS_PATH, {"journals": journals,
                                        "secondary": secondary,
                                        "authors": authors,
                                        "series": series})
            say("Saved {} journals ({} secondary), {} authors and {} series "
                "to {}.".format(len(journals), len(secondary), len(authors),
                                len(series), os.path.basename(LISTS_PATH)),
                "#2a7")
            root.after(1200, root.destroy)
        except OSError as e:
            say("Could not save: {}".format(e), "#b00")

    def do_reset():
        del journals[:]
        journals.extend({"title": e[0], "discipline": e[1],
                         "issn": (e[2] if len(e) > 2 else None)}
                        for e in SEED_JOURNALS)
        del secondary[:]
        secondary.extend({"title": e[0], "discipline": e[1],
                          "issn": (e[2] if len(e) > 2 else None)}
                         for e in SEED_SECONDARY)
        del authors[:]
        authors.extend(dict(a) for a in AUTHORS)
        del series[:]
        series.extend(dict(s) for s in SEED_SERIES)
        for refresh in refreshers:
            refresh()
        say("Reset to the built-in lists. Press Save to keep this.", "#b60")

    brow = tk.Frame(root)
    brow.pack(pady=(12, 0))
    tk.Button(brow, text="Save", width=14, default="active",
              command=do_save).pack(side="left", padx=4)
    tk.Button(brow, text="Reset to defaults", width=16,
              command=do_reset).pack(side="left", padx=4)
    tk.Button(brow, text="Cancel", width=14,
              command=root.destroy).pack(side="left", padx=4)
    root.bind("<Escape>", lambda e: root.destroy())
    try:
        root.tk.eval("tk::PlaceWindow {} center".format(root))
    except Exception:                                # noqa: BLE001
        pass                                          # centring is cosmetic
    if standalone:
        root.mainloop()
    else:
        root.transient(parent)
        root.grab_set()
        parent.wait_window(root)
    return 0


def run_gui(argv: list) -> int:
    """A small window with a progress bar, for people who'd rather not see a
    terminal. Uses tkinter, which ships with Python on Windows — no install."""
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk

    q = queue.Queue()

    preset = 30
    for a in argv:
        if a.isdigit():
            preset = int(a)
            break
        if a.startswith("--days="):
            preset = int(a.split("=", 1)[1])
            break

    chosen = {"days": None, "series": False, "secondary": False}

    def ask_days(root) -> None:
        """Window one: how far back to look."""
        frame = tk.Frame(root)
        frame.pack(fill="both", expand=True)
        tk.Label(frame, text="How far back?", font=("Segoe UI", 12, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(frame, text="Articles published \u2014 or newly issued \u2014 "
                             "in this window.",
                 font=("Segoe UI", 9), fg="#555", anchor="w",
                 wraplength=320, justify="left").pack(fill="x", pady=(3, 12))

        presets = [7, 30, 60, 90, 180]
        choice = tk.StringVar(value=str(preset) if preset in presets else "other")
        other_var = tk.StringVar(value="" if preset in presets else str(preset))

        def on_pick():
            entry.config(state="normal" if choice.get() == "other" else "disabled")
            if choice.get() == "other":
                entry.focus_set()
            warn.config(text="")

        for d in presets:
            tk.Radiobutton(frame, text="{} days".format(d), value=str(d),
                           variable=choice, command=on_pick,
                           font=("Segoe UI", 10), anchor="w").pack(fill="x")

        row = tk.Frame(frame)
        row.pack(fill="x", pady=(2, 0))
        tk.Radiobutton(row, text="Other:", value="other", variable=choice,
                       command=on_pick, font=("Segoe UI", 10)).pack(side="left")
        entry = tk.Entry(row, width=6, font=("Segoe UI", 10),
                         textvariable=other_var)
        entry.pack(side="left")
        tk.Label(row, text="days", font=("Segoe UI", 10), fg="#555").pack(
            side="left", padx=(4, 0))

        warn = tk.Label(frame, text="", font=("Segoe UI", 9), fg="#b00",
                        anchor="w")
        warn.pack(fill="x", pady=(6, 0))

        series_var = tk.BooleanVar(value=False)
        tk.Checkbutton(frame, variable=series_var, anchor="w",
                       font=("Segoe UI", 10),
                       text="Include working paper series").pack(
                           fill="x", pady=(10, 0))

        secondary_var = tk.BooleanVar(value=False)
        tk.Checkbutton(frame, variable=secondary_var, anchor="w",
                       font=("Segoe UI", 10),
                       text="Include secondary journals").pack(
                           fill="x", pady=(2, 0))

        def go(_event=None):
            if choice.get() == "other":
                raw = other_var.get().strip()
                if not raw.isdigit() or not (1 <= int(raw) <= 3650):
                    warn.config(text="Enter a whole number of days between 1 "
                                     "and 3650.")
                    return
                chosen["days"] = int(raw)
            else:
                chosen["days"] = int(choice.get())
            chosen["series"] = bool(series_var.get())
            chosen["secondary"] = bool(secondary_var.get())
            frame.destroy()
            root.quit()

        buttons = tk.Frame(frame)
        buttons.pack(pady=(14, 0))
        tk.Button(buttons, text="Run", width=12, default="active",
                  command=go).pack(side="left", padx=4)
        tk.Button(buttons, text="Cancel", width=12,
                  command=root.destroy).pack(side="left", padx=4)

        root.bind("<Return>", go)
        root.bind("<Escape>", lambda e: root.destroy())
        on_pick()

    root = tk.Tk()
    root.title("Publication Checkup {}".format(VERSION))
    apply_icon(root)
    root.resizable(False, False)
    root.configure(padx=24, pady=20)
    try:
        root.tk.eval("tk::PlaceWindow {} center".format(root))
    except Exception:                                # noqa: BLE001
        pass                                          # centring is cosmetic

    menubar = tk.Menu(root)
    settings_menu = tk.Menu(menubar, tearoff=0)
    def guarded(fn):
        """Menu callbacks fail silently under pythonw, where stderr goes nowhere.
        Show the error instead of doing nothing."""
        def wrapped():
            try:
                fn(root)
            except Exception as e:                   # noqa: BLE001
                try:
                    from tkinter import messagebox
                    messagebox.showerror(
                        "Publication Checkup",
                        "That window could not open.\n\n{}: {}".format(
                            type(e).__name__, e), parent=root)
                except Exception:                    # noqa: BLE001
                    pass
        return wrapped

    settings_menu.add_command(
        label="My details\u2026", command=guarded(setup_credentials))
    settings_menu.add_command(
        label="Journals and authors\u2026", command=guarded(setup_lists))
    settings_menu.add_separator()

    def make_shortcut():
        ok, message = create_desktop_shortcut()
        try:
            from tkinter import messagebox
            if ok:
                messagebox.showinfo("Publication Checkup", message, parent=root)
            else:
                messagebox.showwarning("Publication Checkup", message, parent=root)
        except Exception:                            # noqa: BLE001
            pass

    settings_menu.add_command(label="Create a desktop shortcut",
                              command=make_shortcut)
    settings_menu.add_command(
        label="Open the reports folder",
        command=lambda: open_report(default_outdir()))
    menubar.add_cascade(label="Settings", menu=settings_menu)
    root.config(menu=menubar)

    ask_days(root)
    root.mainloop()
    if chosen["days"] is None:
        return 0                      # cancelled or closed
    root.unbind("<Return>")
    root.unbind("<Escape>")

    # Replace the day count in argv with what was picked.
    argv = [a for a in argv if not a.isdigit() and not a.startswith("--days")]
    argv = [str(chosen["days"])] + argv
    # The checkboxes are the authority: they start unticked every run, so an
    # earlier --series or --secondary on the command line must not silently
    # re-enable them.
    argv = [a for a in argv if a not in ("--series", "--secondary")]
    if chosen["series"]:
        argv.append("--series")
    if chosen["secondary"]:
        argv.append("--secondary")

    passes = 1
    if "--no-issue-dates" not in argv:
        passes += 1
    if "--no-forthcoming" not in argv:
        passes += 1
    # Read the lists fresh: the Settings menu may have changed them since start.
    # Secondary journals join the same ISSN pool when included, so they change
    # the batch count rather than adding passes of their own.
    issns = sum(len(issn_list(j)) for j in load_journals()["journals"])
    if "--secondary" in argv and "--authors-only" not in argv:
        issns += sum(len(issn_list(j)) for j in load_secondary())
    saved_authors = load_json_file(LISTS_PATH).get("authors")
    n_authors = len(AUTHORS if saved_authors is None else saved_authors)
    batches = max(1, -(-issns // BATCH_SIZE))

    # Series batches run their own passes: a publication-date one, plus a
    # created-date one unless forthcoming is off. No issue-date pass — reports
    # are never assigned to an issue — so this is not `passes`.
    series_steps = 0
    if "--series" in argv and "--authors-only" not in argv:
        n_members = sum(len(member_list(s)) for s in load_series())
        series_batches = max(1, -(-n_members // BATCH_SIZE)) if n_members else 0
        series_passes = 1 if "--no-forthcoming" in argv else 2
        series_steps = series_batches * series_passes

    total = batches * passes + series_steps + n_authors + 1
    if "--authors-only" in argv:
        total = n_authors + 1
    if "--no-authors" in argv:
        total = batches * passes + series_steps + 1

    heading = tk.Label(root, text="Fetching new articles",
                       font=("Segoe UI", 12, "bold"), anchor="w")
    heading.pack(fill="x")
    status = tk.Label(root, text="Last {} days\u2026".format(chosen["days"]),
                      font=("Segoe UI", 9), fg="#555", anchor="w", width=46)
    status.pack(fill="x", pady=(4, 10))
    bar = ttk.Progressbar(root, length=340, mode="determinate", maximum=total)
    bar.pack()
    button = tk.Button(root, text="Cancel", width=14, command=root.destroy)
    button.pack(pady=(14, 0))

    result = {"code": None, "path": ""}

    def worker():
        global PROGRESS
        PROGRESS = lambda label: q.put(("step", label))
        try:
            sys.argv = ["publication_checkup.py"] + argv
            code = main()
            q.put(("done", code))
        except SystemExit as e:
            q.put(("done", int(e.code or 0)))
        except Exception as e:                      # noqa: BLE001
            q.put(("error", "{}: {}".format(type(e).__name__, e)))

    def poll():
        try:
            while True:
                kind, payload = q.get_nowait()
                if kind == "step":
                    bar["value"] = min(bar["value"] + 1, total)
                    status.config(text=payload)
                elif kind == "done":
                    bar["value"] = total
                    result["code"] = payload
                    result["path"] = LAST_OUTPUT
                    if payload == 0 and LAST_OUTPUT:
                        heading.config(text="Done")
                        status.config(
                            text=os.path.basename(LAST_OUTPUT), fg="#2a7")
                        button.config(text="Open report",
                                      command=lambda: (open_report(LAST_OUTPUT),
                                                       root.destroy()))
                    else:
                        heading.config(text="Finished with problems")
                        # Exit code 2 means nothing was fetched, so there is no
                        # report to point at.
                        status.config(
                            text="No report was made. Check your internet "
                                 "connection.", fg="#b60")
                        button.config(text="Close", command=root.destroy)
                    return
                elif kind == "error":
                    heading.config(text="Something went wrong")
                    status.config(text=payload[:60], fg="#b00")
                    button.config(text="Close", command=root.destroy)
                    result["code"] = 1
                    return
        except queue.Empty:
            pass
        root.after(120, poll)

    menubar.entryconfig("Settings", state="disabled")
    threading.Thread(target=worker, daemon=True).start()
    root.after(120, poll)
    root.mainloop()
    return result["code"] or 0


def open_report(path: str) -> None:
    """Open a report, or a folder, in whatever the system uses for it."""
    try:
        target = os.path.abspath(path)
        if os.name == "nt":
            os.startfile(target)                     # noqa: S606
            return
        import webbrowser
        webbrowser.open("file://" + target)
    except Exception:                                # noqa: BLE001
        pass


if __name__ == "__main__":
    if "--setup-keys" in sys.argv:
        sys.exit(setup_credentials())
    if "--setup-lists" in sys.argv:
        sys.exit(setup_lists())
    if "--gui" in sys.argv:
        rest = [a for a in sys.argv[1:] if a != "--gui"]
        sys.exit(run_gui(rest))
    code = main()
    # When launched by double-click the console closes instantly on exit, taking
    # the summary and any warnings with it. Hold it open in that case only.
    if os.environ.get("PUBLICATION_CHECKUP_PAUSE") == "1":
        try:
            input("\nDone. Press Enter to close.")
        except EOFError:
            pass
    sys.exit(code)
