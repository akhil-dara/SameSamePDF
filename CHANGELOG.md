# Changelog

Each release's notes are its section below, word for word.

## 1.1.0

SameSamePDF is a free, open-source PDF editor for Windows. Version 1.1.0 adds table rows, the moving, copying and
replacing of lines, boxes and pictures, a Settings window, and more details of a file on the Metadata screen. A save no
longer changes the modified date by itself.

**New**

- Lines, boxes and pictures can be selected with a click, then moved, copied, resized or deleted with the mouse or the
  keyboard. Guides show when something lines up. `F7` and `Tab` select without the mouse. A frame drawn from an empty
  place selects several things, and `Ctrl+A` selects everything on the page.
- *Add row below* and *Delete row* work on table rows, with their text, lines, shading and tags. What follows moves by
  the height of the row. Alternating row colours keep alternating. If there is no room, nothing changes and the app
  says how much is missing. Where no lines are drawn between the rows, only the text that is surely one row is taken.
- Text can be moved and copied as well: right-click a line and choose *Move or copy this text*.
- A picture can be replaced with a file, a dropped file or a copied picture. It keeps its place and can change on one
  page or on all pages that show it. Location and camera data of photos stay out of the PDF.
- A picture can be saved as a file.
- *Options* does the last change in another way: a new row with the same colour, the rest of the page left in its place,
  the whole row that the spacing of the text suggests where no lines are drawn, a new picture that is shown whole, fills
  the space or is stretched to it. It stays one step for Undo.
- *Settings* (`Ctrl+,`) holds the appearance, the unit of length, the zoom a file opens with, how far an arrow key moves
  something, the guides, how files are saved, and what a new row or picture does by itself. One button puts them all
  back.

**Screens**

- The screens show only what can be used at the moment. The bar for typing holds the style, the font, the alignment, the
  row and *Done*. Once a line is nearly full, it says how full. The page number and the zoom moved to the bottom edge.
- On the Metadata screen, the templates moved into the menu with the three dots.

**Tables**

- When the text of a table cell gets long, the bar shows how full the cell is. Words that do not fit are no longer
  offered to the row below.

**Metadata**

- Only fields that the file has are listed. An empty field is shown as empty, and an edit goes only to the places where
  the file has that field.
- Saving no longer changes the modified date. It stays as it is in the file unless you type another one. The Save
  menu can set it to the current time, and `--update-date` does the same on the command line.
- Dates are written the way the file writes them, in the file's time zone. The time zone of your computer is never
  added.
- A date without a day, a time or a time zone is shown without it, and can be typed that way. A broken date is shown as
  it is stored.
- The PDF version, the text language and the mark that says a file is tagged can be changed on the Metadata screen,
  and imported from another PDF. Only the value changes; the file is not converted.
- The Metadata screen also lists the number of pages, page sizes, file size, fonts, encryption, forms, signatures,
  attachments, scripts and how many earlier versions are still in the file. The command `show` and the exported table
  have them too.
- The XMP column appears only for files that have XMP. To add XMP to a file, choose “Show the XMP column” in the
  menu with the three dots.
- The fields Creator and Producer have the same names as in the PDF.
- Templates hold no dates and no claims such as PDF/A. Applying one leaves fields alone that say the same already.
- Matching both places keeps a date as exact as it is: a year stays a year. When you edit a date, each place keeps its
  own time zone, or its lack of one.
- XMP fields that are made of parts are shown as such, or with the address they hold. They used to be shown as empty, and
  could be typed over or copied as text.
- Document information that a file keeps in its trailer is shown, and stays when a field is added.
- A field that XMP holds twice is changed as one, so that no old value stays behind.

**Fixed**

- Text in two columns that stand close together, as in many scientific papers, is no longer read as one line across
  both.
- Many programs, Word among them, write a space of its own into each empty cell and empty line. Such a space no longer
  splits a word that stands on it, and it goes when text is typed or moved to its place, so that other programs read
  the words whole.
- After unsaved changes were restored, undoing them no longer counts as saved while the file on disk is different.
- A refused edit no longer clears what Redo would bring back.
- Taking back a change from the list works while another line is being typed back to its first text.
- A copy without metadata has no file ID at all. It used to get a new one.
- Text with characters that XMP cannot store, such as a zero at the end of a title, no longer stops an edit. They are
  left out there.
- The Delete key removes a metadata field or takes back a change only while that list is in use. It used to do so from
  anywhere in the window.
- The Check screen counts earlier versions correctly for files from Word and files made for fast web view.
- If a damaged file has lost the font of its text, the app says so. It used to say that the page has no text.
- One kind of damage inside a file no longer stops a copy without metadata from being made.
- When a change also shows on other pages, because they draw the same content, the app names them. Before, it only
  said so for some files.
- Some blocks of text are drawn more than once on a page. An edit in one that stands inside another block used to
  change every copy without a word. Such text now stays as it is, and the app says why.
- Bold and italic reach every page that shares its content with the edited one. If the font was new to one of them, the
  words were missing there.
- When words are changed in a centred or right-aligned line, the lines below keep their place to the last digit. A
  letter that falls on the next pixel only because of a rounding is no longer reported as a difference.
- Some PDFs, such as the US tax forms, store a page in several parts. When a line goes from one part into the next, new
  words no longer push the rest of the line too far.
- The Undo arrow also takes back what is being typed. Before the first change, it could not be pressed.
- Some headings are made of letters that a colour or a picture shows through. When all their letters were deleted, the
  colour covered the page around them. The app now keeps the last letter and says why.

## 1.0.1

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
