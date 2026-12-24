# Contributing to SameSamePDF

Bug reports, ideas and pull requests are welcome.

## Report a bug

Open an [issue](https://github.com/akhil-dara/SameSamePDF/issues/new/choose) and say which version you use, what you
did and what happened. Issues are public, so please do not attach private documents. If the problem needs a file to
show it, try one of the files in [`samples/`](samples), or name the program that made your PDF.

For a security problem, do not open an issue. [SECURITY.md](SECURITY.md) says how to report it privately.

## Suggest a feature

Open an issue and describe what you want to do with a PDF. The [limitations](README.md#limitations) say what the app
does not do yet.

## Work on the code

SameSamePDF needs Python 3.11 or newer. It is developed and tested on Windows.

```powershell
git clone https://github.com/akhil-dara/SameSamePDF.git
cd SameSamePDF
pip install -e .[dev]
pytest
ruff check .
```

- Keep a pull request to one change, and add a test that fails without it.
- The tests make nearly all of their PDF files and read the results back with independent PDF readers. Please do not
  add real documents to the repository.
- An edit must leave the rest of the file as it was. A change to how files are read or written needs a test that
  compares the saved file with the original.
- Text that the app shows is short and plain. It says what happened and what the user can do next.

## License

SameSamePDF is licensed under the [GNU Affero General Public License v3.0](LICENSE). By contributing, you agree that
your contribution is published under the same licence.
