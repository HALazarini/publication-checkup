PUBLICATION CHECKUP 1.3

Finds new articles in the journals you follow, and new work by the authors you
follow, and puts them in one page you can read in your browser.

Runs on Windows and Linux. It comes with a starting list in economics,
political science and game theory, which you can change to anything you like.


CONTENTS

  1. Quick install: Windows
  2. Quick install: Linux
  3. Using it
  4. Choosing what to follow
  5. Optional: your details
  6. Updating
  7. If something goes wrong
  8. From the terminal
  9. Files in this repository


-------------------------------------------------------------------------------
1. QUICK INSTALL: WINDOWS
-------------------------------------------------------------------------------

  1. Install Python, if you don't have it:
         https://www.python.org/downloads/
     The normal options are fine.

  2. Download the Windows .zip from the Releases page of this repository.

  3. Unblock the .zip so Windows doesn't warn you each time: right-click it,
     choose Properties, tick Unblock at the bottom, press OK.
     (No Unblock box? Skip this step.)

  4. Right-click the .zip, choose Extract All, and pick a folder you will keep,
     such as Documents. Don't run it from inside the .zip.

  5. Double-click  Publication Checkup.bat
     The first time can take a minute or two while Python sets itself up.

  6. Optional: in the program, Settings > Create a desktop shortcut.


-------------------------------------------------------------------------------
2. QUICK INSTALL: LINUX (Mint, Ubuntu, Debian)
-------------------------------------------------------------------------------

  1. Download the Linux .zip from the Releases page of this repository.

  2. Extract it into your home folder. This makes ~/Publication-Checkup.
     Keep the folder: your settings are saved inside it.

  3. Open a terminal and run:

         cd ~/Publication-Checkup
         bash install.sh

     It offers to install python3-tk if you don't have it (it asks for your
     password) and adds Publication Checkup to your applications menu.

  4. Open Publication Checkup from the menu. If the desktop icon won't start,
     right-click it and choose Allow Launching. You only do this once.


-------------------------------------------------------------------------------
3. USING IT
-------------------------------------------------------------------------------

Pick how far back to look and press Run. When the bar fills, press Open
report. Reports are saved to your Downloads folder.

  Include secondary journals      also searches the second journal list
  Include working paper series    adds NBER working papers, in their own section

Both start unticked every time.

Journals and working papers come from Crossref. Authors come from OpenAlex.


-------------------------------------------------------------------------------
4. CHOOSING WHAT TO FOLLOW
-------------------------------------------------------------------------------

It comes with 16 main journals, 15 secondary ones, 9 authors, and NBER working
papers. To make it yours, open Settings > Journals and authors. There is one
tab for each list.

  To add      type a name, press Search and add, pick the right result
  To remove   select a row, press Remove selected
  To keep it  press Save

Journals can also be found by ISSN, such as 0033-5533. For authors, check the
institution and number of works before adding: common names return several
people.


-------------------------------------------------------------------------------
5. OPTIONAL: YOUR DETAILS
-------------------------------------------------------------------------------

It works without an account. Two things in Settings > My details help:

  Email           sent to Crossref, which then allows faster searches
  OpenAlex key    a larger daily allowance for author searches. It is free:
                  sign up at      https://openalex.org/signup
                  copy it from    https://openalex.org/settings/api-key
                  paste it, press Test key, then Save

The key is yours. Don't share it. It is saved in publication-checkup-config.json
in the program's folder, so to give the program to someone, send them the
original .zip or a link to this page, not your own folder.


-------------------------------------------------------------------------------
6. UPDATING
-------------------------------------------------------------------------------

Extract the new version over the same folder and replace the files. Your lists
and key are in separate files that are not in the .zip, so they are kept.

  Windows   Extract All suggests a new folder named after the .zip. Change it
            to the place you chose the first time.
  Linux     Run bash install.sh again afterwards.

Changes you made inside the .bat or .sh file are replaced, so keep your key in
Settings > My details instead.

If you used "Journal Brief": Publication Checkup is its new name. To keep your
lists and key, copy these two files from the old folder into the new one before
you open the program:

    journals-brief-lists.json
    journals-brief-config.json

If one is missing, you never changed those settings. On Linux, install.sh does
this for you if the old folder is ~/journal-brief.


-------------------------------------------------------------------------------
7. IF SOMETHING GOES WRONG
-------------------------------------------------------------------------------

Windows: "Windows protected your PC" or "Unknown publisher"
    Expected for a small script like this. Press More info > Run anyway, or
    Run. Unblocking the .zip before extracting stops it from coming back.

Windows: "Publication Checkup needs Python"
    Install Python (step 1), then double-click Publication Checkup.bat again.

Windows: "publication_checkup.py is not in this folder"
    You are running it from inside the .zip. Extract it first.

Linux: no window opens
    Run: sudo apt install python3-tk

A warning says HTTP 429
    Too many searches in a short time. Wait a minute and try again. If it keeps
    happening for authors, add the free key described in section 5.

An article you expected isn't there
    The publisher may not have registered it yet. It often takes a few days.
    The --check-doi command below tells you what is on record.


-------------------------------------------------------------------------------
8. FROM THE TERMINAL
-------------------------------------------------------------------------------

On Windows, type py instead of python3.

    python3 publication_checkup.py 90               last 90 days
    python3 publication_checkup.py 30 --secondary   include secondary journals
    python3 publication_checkup.py 30 --series      include working papers
    python3 publication_checkup.py 30 --open        open the report when done
    python3 publication_checkup.py --check-doi DOI  why an article does or
                                                    doesn't show
    python3 publication_checkup.py --version        which version you have
    python3 publication_checkup.py --help           everything else


-------------------------------------------------------------------------------
9. FILES IN THIS REPOSITORY
-------------------------------------------------------------------------------

  publication_checkup.py     the program, the same on both systems
  Publication Checkup.bat    Windows: starts it
  publication-checkup.ico    Windows: icon
  publication-checkup.sh     Linux: starts it
  publication-checkup.png    Linux: icon
  install.sh                 Linux: one-time setup

It needs only Python, with nothing else to install, apart from python3-tk on
Linux.

Never commit these. The program creates them, and they hold your own settings:

  publication-checkup-config.json    your email and OpenAlex key
  publication-checkup-lists.json     your journals, authors and series
