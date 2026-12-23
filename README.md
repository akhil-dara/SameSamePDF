<div align="center">

<img src="assets/logo.png" width="96" alt="SameSamePDF logo">

# SameSamePDF

### Edit the text and metadata of a PDF and keep everything else the same

Type directly on the page · same font, size and colour · full metadata editing and import ·
every change checked against the original

[![CI](https://github.com/akhil-dara/SameSamePDF/actions/workflows/ci.yml/badge.svg)](https://github.com/akhil-dara/SameSamePDF/actions/workflows/ci.yml)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB.svg?logo=python&logoColor=white)](#quick-start-from-source)
[![Desktop: PySide6](https://img.shields.io/badge/desktop-PySide6-41CD52.svg?logo=qt&logoColor=white)](#how-it-works)
[![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6.svg)](#download)
[![Offline](https://img.shields.io/badge/network-fully%20offline-555.svg)](#privacy-and-security)

[Download](#download) · [Tour](#a-tour) · [Command line](#command-line) · [How it works](#how-it-works) ·
[Limitations](#limitations) · [Security](SECURITY.md)

</div>

<p align="center">
  <img src="docs/images/demo.gif" alt="A number and a sentence are changed on the page, extra words move to the next line, and the Check screen lists what is different" width="100%">
</p>

<p align="center"><sub>All pictures show the invented documents in <a href="samples"><code>samples/</code></a>. Open them in the app to try everything below.</sub></p>

---

## Contents

- [Features](#features)
- [A tour](#a-tour)
- [Download](#download)
- [Quick start (from source)](#quick-start-from-source)
- [Command line](#command-line)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [How it works](#how-it-works)
- [What a save changes](#what-a-save-changes)
- [Limitations](#limitations)
- [Privacy and security](#privacy-and-security)
- [For developers](#for-developers)
- [Support the project](#support-the-project)
- [License](#license)

## Features

| | |
|---|---|
| **Edit on the page** | Click a line and type. The page shows the real edited PDF after every key. |
| **Same font, or no edit** | New text uses the font, size, colour, kerning and spacing of the line. A letter that the file's font lacks is taken from the same font on your computer or from the fonts that come with the app, after comparing it with the letters in the file. A lookalike is never used. |
| **Bold and italic** | For a selection or a whole line, when the file contains that style of the font. |
| **Words that move together** | Extra words move into the paragraph's next lines. Underlines, highlights and links stay on their words. |
| **Alignment** | Left, centred, right-aligned and justified lines keep their alignment. |
| **Find and replace** | Across the whole document, with a preview, as one undo step. |
| **Full metadata editing** | Document information and XMP side by side: titles, authors, dates with time zones, software, identifiers and custom fields. |
| **Metadata import** | Compare with another PDF, pick the fields, and copy the values exactly as they are stored. |
| **Templates and batches** | Save a set of fields and apply it to many files in one command. |
| **Remove all metadata** | Saves a clean copy and checks that nothing is left. |
| **Long documents** | Search and Replace all use several processor cores, so the window stays responsive in documents with 1,000 pages. |
| **Change check** | Compares pixels, text, structure and metadata with the original before you save. |
| **Crash recovery** | After a crash or a power cut, the app offers your unsaved changes when it starts again. |
| **Structure kept** | Text order, tags, fonts, object numbers and unedited content stay as they were. |

## A tour

### Edit

Click any text and type. The bar shows the font and size, the change list shows every edit, and each one can
be taken back on its own, or several at once. The page you edit is compared with the original after every change.

<p align="center"><img src="docs/images/edit.png" alt="A line being edited on the page, with the list of changes beside it" width="100%"></p>

### Metadata

A PDF can store the same facts in two places. SameSamePDF shows both, marks where they disagree, and changes
them together or one at a time. Dates can be typed in ordinary words or numbers and keep their time zone.

<p align="center"><img src="docs/images/metadata.png" alt="Document information and XMP side by side" width="100%"></p>

### Import from another PDF

See the current value and the value after the import for every field, then tick what you want. *Match exactly*
also removes the fields that the other file does not have.

<p align="center"><img src="docs/images/import.png" alt="Choosing which metadata fields to import from another PDF" width="100%"></p>

### Check

Before you save, the Check screen shows what is different: changed lines and fields, pixels outside your edits,
text that reads differently, and changed or added parts of the file. It can also compare with another PDF, and
it saves the result as an HTML report with the SHA-256 checksums of both files.

<p align="center"><img src="docs/images/check.png" alt="The Check screen with before and after pictures of a changed number" width="100%"></p>

### Dark mode

The app follows the light or dark setting of Windows.

<p align="center"><img src="docs/images/dark.png" alt="The editor in dark mode" width="100%"></p>

## Download

Get the latest version from the [Releases](https://github.com/akhil-dara/SameSamePDF/releases) page. It runs on
64-bit Windows 10 and 11. Python is not needed.

| File | What it is |
|---|---|
| `SameSamePDF-<version>-setup.exe` | Installer. Needs no administrator rights and offers an "Open with" entry for PDF files. |
| `SameSamePDF-<version>-windows-x64.zip` | Portable copy. Unpack it and run `SameSamePDF.exe`. Its settings stay in the same folder. |
| `SHA256SUMS.txt` | Checksums of both files. |

The files are not code-signed, so Windows SmartScreen can show a warning the first time. Compare the checksum
with `SHA256SUMS.txt`, then choose **More info** and **Run anyway**:

```powershell
Get-FileHash .\SameSamePDF-1.0.1-setup.exe
```

For an unattended installation:

```powershell
.\SameSamePDF-1.0.1-setup.exe /VERYSILENT /CURRENTUSER
```

## Quick start (from source)

Python 3.11 or newer:

```powershell
git clone https://github.com/akhil-dara/SameSamePDF.git
cd SameSamePDF
pip install .
samesamepdf samples\annual-review-2025.pdf
```

## Command line

`samesamepdf-cli` works on one file or many. The Windows downloads include it as `samesamepdf-cli.exe`.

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

| Keys | Action |
|---|---|
| `Enter` / `Esc` | Keep the change / put the line back |
| `Tab` / `Shift+Tab` | Keep it and go to the next / previous piece of text |
| `Ctrl+B` / `Ctrl+I` | Bold / italic |
| `Ctrl+Enter` | Move extra words down |
| `Ctrl+F` / `Ctrl+H` | Find / replace |
| `Ctrl+Z` / `Ctrl+Y` | Undo / redo |
| `Ctrl+1` / `Ctrl+2` / `Ctrl+3` | Edit / Metadata / Check |
| Hold `F8` | See the original page |

Press `F1` or the Help button in the app for first steps and the full list.

## How it works

A page of a PDF is a list of drawing instructions. SameSamePDF finds the few instructions that draw the line you
edit, rewrites only those, and leaves the rest of the file alone.

| Part | Job |
|---|---|
| Page reader | Traces every letter on the page to the instruction, font and paragraph it comes from |
| Line editor | Writes new text with the line's own font, widths, kerning and position |
| File writer | Puts changed objects back in their place, so the order and numbering stay the same |
| Metadata engine | Edits document information and XMP without rewriting unknown fields |
| Checker | Draws both versions and compares pixels, text, structure and metadata |

There are two ways to save:

- **Same structure** (default) puts the changed parts back where they were and adds no revision.
- **Added revision** keeps every original byte and appends the change. Signed files are always saved this way.

Built with [pikepdf](https://github.com/pikepdf/pikepdf), [pypdfium2](https://github.com/pypdfium2-team/pypdfium2),
[fontTools](https://github.com/fonttools/fonttools) and [Qt for Python](https://doc.qt.io/qtforpython-6/).

## What a save changes

Apart from your edits, a saved file can differ from the original in these ways:

- The modified date, if the file has one. Set your own date under Metadata and it is kept, or turn the
  update off in the Save menu.
- The second half of the file's `/ID`, which the PDF standard reserves for telling versions apart.
- The lengths and positions that point at the changed parts.
- Fast web view data goes out of date in files that have it. PDF readers then ignore it.
- A damaged file is rebuilt when it is opened, and the app says so.

SameSamePDF never writes its own name into your file.

## Limitations

- It edits existing lines of text. It does not fill in forms or add text boxes, images, pages or comments.
- Words move within the existing lines of a paragraph. It does not add lines or push content to another page.
- Typing in scripts that need shaping, such as Hindi, Arabic and Hebrew, is not supported.
- Missing letters can be added to embedded TrueType fonts only, and only when the same font is on your computer or
  among the [fonts that come with the app](src/samesamepdf/typefaces/README.md). Otherwise, you can type the
  letters that the file already contains. If only another version of the font is available, the app says so.
- Scanned pages are pictures and have no text to edit. Very large scans can take several seconds to draw.
- Encrypted files open for viewing only.
- Editing a signed file makes its signature show as changed.

## Privacy and security

SameSamePDF has no network code, no telemetry and no accounts. Your files stay on your computer. It writes only
the files you save and its own settings. While you have unsaved changes, it also keeps a note of them beside the
settings, so that a crash does not lose them. Saving, discarding or undoing the changes deletes the note.

The links in the Help window open in your web browser, and only when you click them.

To report a security problem, see [SECURITY.md](SECURITY.md).

## For developers

```powershell
pip install -e .[dev]
pytest
ruff check .
```

The tests make their own PDF files and read the results back with independent PDF readers. Please do not add real
documents to the repository.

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
