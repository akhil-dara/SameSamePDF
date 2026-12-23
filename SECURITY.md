# Security

SameSamePDF opens files that can come from anyone. It treats every byte of a PDF as untrusted input, and it is
built so that a file cannot reach the network, run code, or make a change that the user does not see.

## Reporting a vulnerability

Please report it privately through GitHub: **Security › Report a vulnerability** on
[akhil-dara/SameSamePDF](https://github.com/akhil-dara/SameSamePDF/security). Include the version
(`samesamepdf-cli --version`), what you did, and if you can a small PDF that shows the problem.
Please do not attach confidential documents.

| Version | Supported |
|---|---|
| 1.0.x | yes |

## What the design protects

| Boundary | Threat | Control |
|---|---|---|
| **PDF → app** | A crafted file meant to hang the app or fill the memory | Compressed data, packed objects, page instructions, fonts, character maps, XMP, page trees and pictures each have a limit on size or work. A page or stream that goes over a limit is refused with a message. Pages are read and drawn in steps, so the window can still be closed |
| **PDF → system** | Code or requests hidden in a document | The app has no network code. It does not run JavaScript, open attachments or follow links from a document. XML is read without external entities or network access |
| **PDF → screen, report and terminal** | Markup or control characters in text, metadata and file names | Text from files is escaped before it is shown or written to an HTML report. The command line does not pass control characters on to the terminal |
| **Edit → document** | A damaged file, or a change that nobody asked for | Each edit is read back and compared with the original. The Check screen compares pixels, text, structure and metadata, and reports what differs. Encrypted files cannot be changed. Signed files are saved as an added revision, so the signed bytes stay as they were |
| **Metadata import** | Values that bring other content along | An import copies the values of the chosen fields and nothing else. *Remove all metadata* checks the saved copy and lists anything that it could not remove |
| **Saving** | A lost or half-written file | The new file is written next to the old one, flushed to disk and then put in its place in one step |
| **Unsaved changes → disk** | Content of a document left behind, or a prepared note that runs code | Unsaved changes are kept in the settings folder only until they are saved, discarded or undone. The notes are JSON. A note can only repeat the app's own edits, and it is used only with the exact file it was made for |
| **Build and release** | A substituted dependency or action | Releases are built from exact versions with checksums (`pip --require-hashes`). Actions are pinned to commits and the default token is read-only. Only a separate job, which runs nothing from the repository, can create a release, and it stays a draft until it is published by hand |

## Security review

In December 2026 the code was reviewed in eight parts, with a second check of the findings. That found 66 issues:
none critical or high, 39 medium and 27 low, mostly crafted files that could take too much time or memory. A second
review, of the code that had changed since, found 12 more. Three of them were high: a crash while a font was being
prepared, and two bugs that could leave a wrong letter or a repeated word in an edited file. A third review, of those
fixes, found two ways in which a crafted file could hide a change from the Check screen, and four cases in which the
app did not say that something was left out. All of them are fixed, with regression tests in
`tests/test_hardening.py`, `tests/test_shared.py` and `tests/test_partly_shared.py`.

These reviews did not include a separate pass for problems that span several parts, or a check of the dependencies
against vulnerability databases.

## Limits

* SameSamePDF shows signatures but does not verify them. Use a signature validator for that.
* The Check screen compares two files. It cannot tell whether the original was genuine.
* Drawing uses PDFium, and reading uses QPDF. A flaw in one of these libraries can affect SameSamePDF, so please
  use the latest version.
* The Windows files are not code-signed. Compare them with `SHA256SUMS.txt` from the same release.
