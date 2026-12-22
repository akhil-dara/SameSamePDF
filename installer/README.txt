SameSamePDF
===========

Edit the text and metadata of a PDF and keep everything else the same.


First steps
-----------

1. Start SameSamePDF.exe and open a PDF (Ctrl+O), or drop one on the window.
2. Click a line of text and type. Press Enter to keep the change.
3. Open Metadata (Ctrl+2) to change the title, author, dates and other fields,
   or to import them from another PDF.
4. Open Check (Ctrl+3) to see everything that changed, then save (Ctrl+S).

Press F1 for help and every keyboard shortcut.


Command line
------------

samesamepdf-cli.exe is in the same folder:

  samesamepdf-cli show report.pdf
  samesamepdf-cli import report.pdf --from original.pdf --all --dry-run
  samesamepdf-cli replace "2025" "2026" report.pdf -o out.pdf
  samesamepdf-cli --help


Settings
--------

The copy from the zip keeps its settings in portable.ini, next to the program.
The installed copy keeps them in your user profile (AppData\Roaming\SameSamePDF).
SameSamePDF does not use the internet.


Source code, new versions and questions
---------------------------------------

https://github.com/akhil-dara/SameSamePDF


Licence
-------

SameSamePDF is free software under the GNU Affero General Public License,
version 3, and comes without any warranty. The full text is in LICENSE.txt.
The components it contains, with their licences, are in
THIRD-PARTY-LICENSES.txt.
