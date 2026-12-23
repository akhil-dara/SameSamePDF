# Changelog

Each release's notes are its section below, word for word.

## Unreleased

**Fixed**

- Bold text that a program made up from the regular font can be edited. Chromium up to version 124 and other programs
  draw such letters as shapes with invisible text on top, so an edit used to change the text and not the page.
- Invisible text on scanned pages is no longer edited without a visible effect. The app says why instead.
- The Check screen says so when edited text is hidden or covered and the page looks the same as before.
- Text is no longer passed over where a page is stored in parts and one of them ends in the middle of the text. This
  is common on the first page of files saved for fast web view. Such text can now be found and edited like any other.
- A space that a file draws twice no longer stops an edit beside it, or keeps extra words from moving down.
- Text that was made too long and lies on its neighbour stays a line of its own, so both can still be edited.
- Text after an edited word keeps its exact place. It could move by a few thousandths of a point.
- Letters such as "j" or "R" are no longer refused in files that list one font more than once, as Word files often do.
- The window no longer freezes when a line that cannot be kept has nothing left but a space.
- Adding a metadata field can no longer replace one that the file has already. Typing in the XMP column of a file
  without XMP adds the value there.
- With the automatic modified date turned off, a date that an earlier save has set stays as it was saved.
- Templates leave out what identifies one document, and *Remove all metadata* also removes the file ID.
- The preview of a metadata import follows an undo.
- A file whose changes were all taken back no longer counts as unsaved.

**New**

- After a crash or a power cut, the app offers the changes that you had not saved.
- If another program changed the file after you opened it, saving asks before it replaces that version.
- Several changes can be selected in the list and taken back at once.
- A note tells you when edited text crosses the border of its table cell. The list marks changes that run into other
  text.
- Undo and Redo say what they changed and show the place. They also work from the search and page number boxes.
- The list of matches follows the current one, however many there are.
- Dates can be typed in numbers, such as 14/03/2024. The Modified date says what saving will do to it.
- The metadata table can be used with the keyboard alone, and a date that cannot be read is marked in its cell.
- A menu of recent files is available while a file is open.
- The zoom has a menu, which can also fit the whole page into the window.
- `Ctrl+H` goes to Replace.
- A letter that cannot be added comes with a suggestion of what to do instead.
- Messages are announced to screen readers. Buttons, thumbnails, recent files and metadata values show the keyboard focus.
- The Help window fits on small screens, and the list of changes stays in sight in a small window.
- On a small screen the page list gives way earlier, which leaves more room for the page.
- The Check screen draws one frame around changed lines that belong together, clear of their text.
- Choosing a file for metadata starts in the folder of the open PDF.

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
