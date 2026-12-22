# Third-party software

SameSamePDF is licensed under the GNU AGPL v3.0. It uses these projects, each under its own licence.

| Project | Used for | Licence |
| --- | --- | --- |
| [pikepdf](https://github.com/pikepdf/pikepdf) and [QPDF](https://github.com/qpdf/qpdf) | Reading PDF objects, repairing damaged files, checking syntax | MPL-2.0, Apache-2.0 |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) and [PDFium](https://pdfium.googlesource.com/pdfium/) | Drawing pages, reading text for the check | BSD-3-Clause, Apache-2.0 |
| [Qt for Python](https://doc.qt.io/qtforpython-6/) (PySide6) | The window | LGPL-3.0 |
| [fontTools](https://github.com/fonttools/fonttools) | Reading and extending embedded fonts | MIT |
| [lxml](https://lxml.de) | Reading and writing XMP | BSD-3-Clause |
| [NumPy](https://numpy.org) | Comparing pages | BSD-3-Clause |
| [Open Sans, Roboto and Roboto Mono](src/samesamepdf/typefaces/README.md) | Letters that a PDF's own copy of the font lacks | Apache-2.0, Roboto 3 under OFL-1.1 |
| [DejaVu](https://dejavu-fonts.github.io) 2.37 | The same | [Bitstream Vera and Arev](https://dejavu-fonts.github.io/License.html) |
| [IBM Plex Mono, Inter, Lato, Liberation, Montserrat, Noto Serif, Poppins, Source Sans Pro, Work Sans](src/samesamepdf/typefaces/README.md) | The same | OFL-1.1 |

The Windows build is made with [PyInstaller](https://pyinstaller.org), whose licence has an
exception that lets it package programs under any licence. Qt is included as separate library files
in the app folder, so you can replace them with your own build, as the LGPL requires.

No code was copied from other PDF editors. When an edit needs a letter that the PDF's font lacks,
the letter is taken from the same font: one that is installed on your computer, or one of the fonts
above. It is taken only if that font's licence flags allow embedding for editing.
