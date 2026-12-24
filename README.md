<div align="center">

<img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/assets/logo.png" width="96" alt="SameSamePDF logo">

# SameSamePDF: free, open-source PDF editor for Windows

**Edit the text and metadata of a PDF and keep everything else the same**

[![Latest release](https://img.shields.io/github/v/release/akhil-dara/SameSamePDF?label=release&color=0B6655)](https://github.com/akhil-dara/SameSamePDF/releases/latest)
[![CI](https://github.com/akhil-dara/SameSamePDF/actions/workflows/ci.yml/badge.svg)](https://github.com/akhil-dara/SameSamePDF/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6.svg)](#download-and-install)
[![Offline](https://img.shields.io/badge/network-fully%20offline-555.svg)](#privacy-and-security)

**[Download for Windows](https://github.com/akhil-dara/SameSamePDF/releases/latest)** · [Features](#features) ·
[What a save changes](#what-a-save-changes) · [Limitations](#limitations) ·
[Questions and answers](#questions-and-answers) · [Command line](#command-line-edit-pdf-metadata-in-batches) ·
[Security](SECURITY.md)

</div>

SameSamePDF is a free, open-source PDF editor for Windows 10 and 11. It edits the existing text and the metadata of a
PDF in place, in the original font, and leaves the rest of the file as it was. It can also add table rows, move lines
and replace pictures. Before you save, the Check screen compares your version with the original. It works offline,
with no account and no uploads.

<p align="center">
  <img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/demo.gif" alt="Editing a PDF in SameSamePDF: a number and a sentence are changed on the page, extra words move to the next line, and the Check screen lists what is different" width="100%">
</p>

| | |
|---|---|
| **What it is** | A desktop PDF editor and PDF metadata editor |
| **Platform** | 64-bit Windows 10 and 11 |
| **Price and licence** | Free. Open source under the AGPL-3.0 licence |
| **Download** | [Installer or portable copy](https://github.com/akhil-dara/SameSamePDF/releases/latest). Python is not needed |
| **Works offline** | Yes. No account, no telemetry and no uploads |
| **Language** | English |
| **Built with** | Python, Qt for Python (PySide6), pikepdf and PDFium |

## Download and install

Get the latest version from the [Releases](https://github.com/akhil-dara/SameSamePDF/releases/latest) page.
SameSamePDF runs on 64-bit Windows 10 and 11. Python is not needed.

| File | What it is |
|---|---|
| `SameSamePDF-<version>-setup.exe` | Installer. Needs no administrator rights and offers an "Open with" entry for PDF files. |
| `SameSamePDF-<version>-windows-x64.zip` | Portable copy. Unpack it and run `SameSamePDF.exe`. Its settings stay in the same folder. |
| `SHA256SUMS.txt` | Checksums of both files. |

**Verify the download.** The files are not code-signed, so Windows SmartScreen can show a warning the first time.
Compare the checksum of the file with `SHA256SUMS.txt`. If they match, choose **More info** and **Run anyway**. If they
do not, delete the file and download it again. To show the checksum:

```powershell
Get-FileHash .\SameSamePDF-1.1.0-setup.exe
```

**Install without questions.** For an unattended installation:

```powershell
.\SameSamePDF-1.1.0-setup.exe /VERYSILENT /CURRENTUSER
```

**Uninstall.** Remove SameSamePDF like any other app, under *Apps* in the Windows settings. To remove the portable
copy, delete its folder.

## Features

All pictures on this page show the invented documents in [`samples/`](samples). Open them in the app to try
everything below.

| | |
|---|---|
| **Edit existing text** | Click a line and type. The page shows the real edited PDF after every key. |
| **Same font, or no edit** | New text uses the font, size, colour, kerning and spacing of the line. A letter that the file's font lacks is taken from the same font on your computer or from the fonts that come with the app, after comparing it with the letters in the file. A lookalike is never used. |
| **Bold, italic and alignment** | Bold and italic for a selection or a whole line, when the file contains that style of the font. Left, centred, right-aligned and justified lines keep their alignment. |
| **Words that move together** | *Move extra words down* carries extra words into the paragraph's next lines. Underlines, highlights and links stay on their words. |
| **Find and replace** | Across the whole document, with a preview, as one undo step. |
| **Table rows, lines and pictures** | Add or delete a table row with its text, lines and shading. Move, copy, resize or delete lines, boxes and pictures. Replace a picture with another image in the same place. *Options* offers other ways to make the last change, and *Settings* sets what happens by default. |
| **PDF metadata editor** | Document information, which PDF readers show as the document properties, and XMP side by side: title, author, subject, keywords, creation and modified dates with time zones, software, identifiers and custom fields. Only what the file has is shown, and nothing is added or changed unless you do it. |
| **File details** | Change the PDF version, text language and tagged mark. See the pages, page sizes, file size, fonts, encryption, forms, signatures, attachments and earlier versions that are still in the file. |
| **Copy metadata from another PDF** | Compare with another PDF, pick the fields, and copy the values exactly as they are stored. |
| **Templates and batches** | Save a set of fields and apply it to many files in one command. |
| **Remove all metadata** | Saves a copy without metadata, checks it, and lists anything that is still in it. |
| **Compare with the original** | Before you save, the Check screen compares pixels, text, structure and metadata with the original. |
| **Structure kept** | Text order, tags, fonts, object numbers and unedited content stay as they were. |
| **Long documents** | Search and Replace all use several processor cores, so the window stays responsive in documents with 1,000 pages. |
| **Crash recovery** | After a crash or a power cut, the app offers your unsaved changes when it starts again. |

## Edit existing text in a PDF in its original font

Open a PDF in SameSamePDF, click any text and type. New text takes the font, size, colour and spacing of the line it
is in, so a corrected word, number or date looks like the text around it. A small bar shows the font and what can be
done with the line. Every change is listed beside the page and can be taken back on its own, or several at once,
unless a later change builds on it. After every change, the app compares the page with how it looked before that
change.

<p align="center"><img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/edit.png" alt="Editing a line of text in a PDF: the bar shows the font and size of the line, and a list beside the page shows three changes" width="100%"></p>

## Add table rows, move lines and replace pictures

SameSamePDF also changes what is drawn on a page: table rows, lines, boxes and pictures. Click a line, a box or a
picture to select it. Drag it or press the arrow keys to move it, hold `Ctrl` while you drag to copy it, and pull a
corner to resize it. It lines up with what is around it. To select several things, draw a frame around them from an
empty place. In a table, *Add row below* puts a copy of the row under it, ready to be typed over, and moves down what
follows. Where a table has no lines between its rows, the app takes only the text that is surely one row. If the
spacing of the text suggests a larger row, *Options* offers *The whole row*. To replace a picture in a PDF, drop the
new image on it or paste it. It keeps the place of the old one.

<p align="center"><img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/objects.png" alt="A selected picture in a PDF with Replace and Duplicate buttons, above a table to which a row was added" width="100%"></p>

## Edit PDF metadata: document properties and XMP

SameSamePDF is also a PDF metadata editor. A PDF can store the same facts in two places: the document information,
which PDF readers show as the document properties, and XMP. SameSamePDF shows both, marks where they disagree, and
changes them together or one at a time: the title, author, subject and keywords, the creation date and the modified
date, the programs that made the file, identifiers and custom fields. The XMP column appears only if the file has XMP,
and a field that the file does not have is not listed.

Dates can be typed in ordinary words or numbers, such as `12 March 2026 14:30`. They are stored the way the file
writes its dates, in the file's time zone. The PDF version, the text language and the mark that says a file is tagged
can be changed too. Facts that follow from the contents, such as the pages, page size and fonts, are listed below
them.

<p align="center"><img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/metadata.png" alt="The PDF metadata editor: document information and XMP side by side, with title, dates, PDF version and language" width="100%"></p>

### Copy metadata from one PDF to another

On the Metadata screen, choose *Import from another PDF*. You see the current value and the value after the import for
every field, then tick what you want. The values are copied exactly as they are stored. *Match exactly* also removes
the fields that the other file does not have.

<p align="center"><img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/import.png" alt="Copying metadata from another PDF: each field shows its current value and the value after the import, with boxes to tick" width="100%"></p>

### Remove all metadata from a PDF

In the menu with the three dots on the Metadata screen, *Save a copy without any metadata* writes a cleaned copy,
checks it and lists anything that is still in it, such as the names of people who wrote comments. On the command line,
`samesamepdf-cli scrub` does the same.

## Compare the edited PDF with the original

Before you save, the Check screen compares the edited PDF with the original and shows what is different: changed lines
and fields, pixels outside your edits, text that reads differently, and changed or added parts of the file. It can
also compare with another PDF, and it saves the result as an HTML report with the SHA-256 checksums of both files.
For a checksum that matches the saved file, save the PDF first and then the report.

<p align="center"><img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/check.png" alt="The Check screen compares the edited PDF with the original: a list of changes, with before and after pictures of a changed number" width="100%"></p>

## Dark mode and settings

The app follows the light or dark setting of Windows, or the one you choose. *Settings* also holds the unit of length,
the zoom a file opens with, how far an arrow key moves something, and how files are saved. Every setting takes effect
immediately, and one button restores the defaults.

<p align="center"><img src="https://raw.githubusercontent.com/akhil-dara/SameSamePDF/main/docs/images/dark.png" alt="SameSamePDF in dark mode with a PDF open for editing" width="100%"></p>

## What a save changes

Apart from your edits, a saved file can differ from the original in these ways:

- The second half of the file's `/ID`, which the PDF standard reserves for telling versions apart.
- The lengths and positions that point at the changed parts.
- Fast web view data goes out of date in files that have it. PDF readers then ignore it.
- A damaged file is rebuilt when it is opened, and the app says so.

Metadata that you do not change stays as it is, the modified date included. If you want a save to set the
modified date to the current time, turn that on in the Save menu, or use `--update-date` on the command line. It
never adds a date to a file that has none.

SameSamePDF never writes its own name into your file.

## Limitations

- New text goes into existing lines, copies of them, or new table rows. SameSamePDF does not fill in forms or add
  empty text boxes, pages or comments. A new picture can only replace one that is already there.
- Words move within the existing lines of a paragraph. It does not add lines to a paragraph or push content to another
  page. A new table row needs room on the page.
- Some things cannot be moved or copied, for example text and boxes that are filled with a gradient. Content that a
  page draws several times from one shared block cannot be changed. The app says why.
- A table row cannot be added or deleted if text that runs from top to bottom stands in or below it. If the row colours
  of a table cannot keep alternating, a new row gets the colour of the row it was copied from, and the app says so.
- A table without lines between its rows shows them only by how its text is spaced. There the app takes the text that
  is surely one row, which can be a single line. The button then reads *Line* and not *Row*. The larger row that
  *Options* offers is a guess from the spacing, and on a page that is no table it can take too much.
- Short blocks of text in several columns, as in a leaflet, can look like a table if their lines stand at the same
  heights. The app then takes the lines at one height as a row. The list of changes names what was added or deleted,
  and *Undo* puts it back.
- The last row of a table is the hardest to tell from a note below it. If some of its cells are empty, its colour can
  stay as it was when a row comes or goes above it, and a new last row can come without the line that separates it.
- If a new picture fills its space, the parts that are cut off are hidden, but they are still stored in the file.
- Typing in scripts that need shaping, such as Hindi, Arabic and Hebrew, is not supported.
- Missing letters can be added to embedded TrueType fonts only, and only when the same font is on your computer or
  among the [fonts that come with the app](src/samesamepdf/typefaces/README.md). Otherwise, you can type the
  letters that the file already contains. If only another version of the font is available, the app says so.
- Text on scanned pages is part of a picture and cannot be edited. Very large scans can take several seconds to draw.
- Encrypted files open for viewing only.
- Editing a signed file makes its signature show as changed.

## Privacy and security

SameSamePDF works offline. It has no network code, no telemetry and no accounts, and your files stay on your computer.
It writes only the files you save, its own settings and, after a fault in the program, a file named `errors.txt`
beside them. While you have unsaved changes, it also keeps a note of them beside the settings, so that a crash does
not lose them. The note can include a copy of the PDF as you opened it. Saving, discarding or undoing the changes
deletes the note.

The links in the Help window open in your web browser, and only when you click them.

The tests run on every change to the code. [SECURITY.md](SECURITY.md) describes the security reviews, what they found,
and how to report a security problem.

## Questions and answers

### How do I edit existing text in a PDF without changing the font?

Open the PDF in SameSamePDF, click the line and type. The new text uses the font, size, colour and spacing of that
line. If the file's font lacks a letter, SameSamePDF takes it only from the same font, on your computer or among the
fonts that come with the app. It never uses a lookalike font. [Limitations](#limitations) says which fonts this works
with.

### Does editing change the formatting or layout of the rest of the PDF?

No. SameSamePDF rewrites only the instructions that draw what you edit. It does not convert the PDF or lay the page out
again. If a line gets too long, *Move extra words down* (`Ctrl+Enter`) carries the extra words into the next lines of
the same paragraph, and everything else on the page stays where it is. Adding a table row moves down what follows it.
[What a save changes](#what-a-save-changes) lists the few values in the file that can still differ.

### How do I change the title, author or keywords of a PDF?

Open the PDF and go to the Metadata screen (`Ctrl+2`). It lists the title, author, subject, keywords and the other
document properties, together with the XMP metadata. Type the new value and save. A field that the file does not have
yet is added with *Add field*.

### How do I change the creation date or modified date of a PDF?

On the Metadata screen, type a new date for *Created* or *Modified*, in ordinary words or numbers. SameSamePDF stores
it the way the file writes its dates, in the file's time zone.

### Does saving change the modified date of a PDF?

Not by itself. Metadata that you do not change stays as it is, the modified date included. To have a save set the
modified date to the current time, turn that on in the Save menu. The date that Windows shows for the file itself
changes, as it does for every file that is saved.

### How do I copy metadata from one PDF to another?

Open the PDF that should receive the metadata, choose *Import from another PDF* on the Metadata screen, tick the fields
and save. On the command line, use `samesamepdf-cli import`.

### How do I edit the metadata of many PDF files at once?

Save the fields of one PDF as a template with `samesamepdf-cli export`, then apply it to many files with
`samesamepdf-cli apply company.json *.pdf --out-dir done`. The results go into the folder `done`. Without `--out-dir`,
the files themselves are changed. `--dry-run` shows what would change and writes nothing.

### How do I remove all metadata from a PDF?

On the Metadata screen, open the menu with the three dots and choose *Save a copy without any metadata*. The app checks
the copy and lists anything that is still in it. `samesamepdf-cli scrub` does the same on the command line.

### How do I check that nothing else changed in a PDF?

Open the Check screen (`Ctrl+3`) before you save. SameSamePDF draws both versions and compares pixels, text, structure
and metadata with the original. It lists the changed lines and fields, names the pages that look different elsewhere,
and can save the result as an HTML report with the SHA-256 checksums of both files. For a checksum that matches the
saved file, save the PDF first and then the report.

### Does SameSamePDF work offline? Are my files uploaded?

SameSamePDF works offline, and nothing is uploaded. It has no network code, no telemetry and no accounts.

### Is SameSamePDF really free?

Yes. SameSamePDF is free and open source under the AGPL-3.0 licence. It has no paid version, puts no watermark on a
page and never writes its own name into your file.

### Can it edit scanned PDFs, forms, or encrypted or signed files?

Text on a scanned page is part of a picture and cannot be edited. SameSamePDF does not fill in forms. Encrypted files
open for viewing only. A signed file can be edited and is then saved as an added revision, but its signature shows as
changed.

### Why does Windows show a warning when I start the installer?

The download files are not code-signed, so Windows SmartScreen can warn the first time. Compare the checksum of the
file with `SHA256SUMS.txt` from the same release. If they match, choose **More info** and **Run anyway**.
[Download and install](#download-and-install) shows the command.

## Command line: edit PDF metadata in batches

`samesamepdf-cli` copies PDF metadata, applies templates and replaces text in one file or many. It also shows the
metadata of a file and saves a copy without it. The Windows downloads include it as `samesamepdf-cli.exe`.

```powershell
# Print all metadata
samesamepdf-cli show report.pdf

# See what an import would change, then copy three fields into a new file
samesamepdf-cli import report.pdf --from original.pdf --all --dry-run
samesamepdf-cli import report.pdf --from original.pdf --fields Title Author Producer -o out.pdf

# Save metadata as a template and apply it to many files
samesamepdf-cli export original.pdf company.json
samesamepdf-cli apply company.json *.pdf --out-dir done

# Replace text, or save a copy without metadata
samesamepdf-cli replace "2025" "2026" report.pdf -o out.pdf
samesamepdf-cli scrub report.pdf -o clean.pdf
```

Without `-o` or `--out-dir`, `import`, `apply` and `replace` change the file itself. `--dry-run` shows the
changes and writes nothing. Templates can use `{filename}`, `{today}` and `{page_count}`.

## Keyboard shortcuts

<details>
<summary>Show the shortcuts</summary>

| Keys | Action |
|---|---|
| `Enter` / `Esc` | Keep the change / put the line back |
| `Tab` / `Shift+Tab` | Keep it and go to the next / previous piece of text |
| `Ctrl+B` / `Ctrl+I` | Bold / italic |
| `Ctrl+Enter` | Move extra words down |
| `F7`, then `Tab` | Select a line, box or picture, then the next one |
| `Ctrl+A` | Select everything on the page |
| Arrow keys / `Shift`+arrow keys | Move what is selected a little / ten times as far |
| `Ctrl+D` | Duplicate what is selected, or add a table row below the text you edit |
| `Alt+O` | Do the last change in another way |
| `Del` | Delete what is selected |
| `Ctrl+V` | Replace the selected picture with a copied one |
| `Ctrl+F` / `Ctrl+H` | Find / replace |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Edit / Metadata / Check |
| `Ctrl+,` | Settings |
| Hold `F8` | See the original page |

</details>

Press `F1` or the Help button in the app for first steps and the full list.

## How it works

A page of a PDF is a list of drawing instructions. SameSamePDF finds the few instructions that draw the line you
edit, rewrites only those, and leaves the rest of the file alone. It does not convert the PDF to another format or lay
the page out again.

| Part | Job |
|---|---|
| Page reader | Traces every letter on the page to the instruction, font and paragraph it comes from |
| Line editor | Writes new text with the line's own font, widths, kerning and position |
| Object editor | Moves, copies and removes the instructions of lines, boxes, pictures and table rows, together with their tags |
| File writer | Puts changed objects back in their place, so the order and numbering stay the same |
| Metadata engine | Edits document information and XMP without rewriting unknown fields |
| Checker | Draws both versions and compares pixels, text, structure and metadata |

There are two ways to save:

- **Same structure** (default) puts the changed parts back where they were and adds no revision.
- **Added revision** keeps every original byte and appends the change. Signed files are always saved this way.

Built with [pikepdf](https://github.com/pikepdf/pikepdf), [pypdfium2](https://github.com/pypdfium2-team/pypdfium2),
[fontTools](https://github.com/fonttools/fonttools) and [Qt for Python](https://doc.qt.io/qtforpython-6/).

## For developers

SameSamePDF needs Python 3.11 or newer to run from source:

```powershell
git clone https://github.com/akhil-dara/SameSamePDF.git
cd SameSamePDF
pip install .
samesamepdf samples\annual-review-2025.pdf
```

To work on the code:

```powershell
pip install -e .[dev]
pytest
ruff check .
```

The tests make nearly all of their PDF files and read the results back with independent PDF readers. Please do not add
real documents to the repository. [CONTRIBUTING.md](CONTRIBUTING.md) says how to report a bug and send a change.

To build the Windows downloads, install [Inno Setup 6](https://jrsoftware.org/isinfo.php) and run:

```powershell
pip install pyinstaller
python tools/build_windows.py
```

Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Support the project

If SameSamePDF is useful to you, you can support its development through
[GitHub Sponsors](https://github.com/sponsors/akhil-dara) or
[Buy Me a Coffee](https://buymeacoffee.com/akhildara1l). Bug reports and stars help too.

## License

Copyright © 2026 Akhil Dara. SameSamePDF is licensed under the
[GNU Affero General Public License v3.0](LICENSE). [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) lists the
components that the Windows downloads contain.
