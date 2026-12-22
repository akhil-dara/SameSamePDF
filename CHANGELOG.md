# Changelog

Each release's notes are its section below, word for word.

## Unreleased

- Bold text that a program made up from the regular font can be edited. Chromium up to version 124 and other programs
  draw such letters as shapes with invisible text on top, so an edit used to change the text and not the page.
- Invisible text on scanned pages is no longer edited without a visible effect. The app says why instead.
- The Check screen says so when edited text is hidden or covered and the page looks the same as before.

## 1.0.0

First public release.

- Edit text directly on the page, in the font, size, colour and spacing of the line. The page shows the real edited
  PDF after every key.
- Bold and italic, when the file contains that style of the font.
- Extra words move into the next lines of the paragraph. Underlines, highlights and links stay on their words.
- Letters that an embedded font lacks are taken from the same font on the computer or from 18 included font releases,
  after comparing it with the letters in the file. A lookalike is never used.
- Find and replace across the whole document, with a preview, as one undo step.
- All metadata side by side: document information and XMP, with dates, time zones, identifiers and custom fields.
- Import metadata from another PDF, save it as a template, and apply it to many files.
- Save a copy without metadata, and check that nothing is left.
- A Check screen that compares pixels, text, structure and metadata with the original, and saves an HTML report.
- Two ways to save: the same file structure with the changed parts put back in place, or an added revision that keeps
  every original byte.
- Search and Replace all use several processor cores and stay responsive in documents with 1,000 pages.
- `samesamepdf-cli` for metadata and text replacement in one file or many.
- Light and dark mode, keyboard shortcuts for everything, and a Help window.
- Installer and portable zip for 64-bit Windows 10 and 11.
