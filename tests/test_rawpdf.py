import io

import pikepdf
import pytest
from conftest import operators, resave, standard, with_xmp

from samesamepdf.rawpdf import (
    Changes,
    DamagedPdf,
    RawFile,
    decode_string,
    encode_string,
    parse_value,
    patch_dict,
    write_in_place,
    write_incremental,
)


def body_with(raw, num, body):
    return Changes({num: body})


@pytest.mark.parametrize("raw,value", [
    (rb"(a\(b\)c)", b"a(b)c"), (rb"(\101\12\7)", b"A\n\x07"), (b"(a\\\nb)", b"ab"),
    (b"<48 65 6>", b"He\x60"), (rb"(x(y)z)", b"x(y)z"), (b"(a\r\nb)", b"a\nb")])
def test_strings(raw, value):
    assert decode_string(raw) == value
    assert decode_string(encode_string(value)) == value
    assert decode_string(encode_string(value, True)) == value


def test_patch_keeps_every_other_byte():
    raw = b"<< /B  (x) /A 1%note\n /C[1 0 R] >>"
    assert patch_dict(raw, {b"/A": b"22"}) == raw.replace(b"/A 1", b"/A 22")
    assert patch_dict(raw, {b"/B": None}) == raw.replace(b"/B  (x)", b"")
    assert patch_dict(raw, {b"/D": b"5"}).endswith(b"/D 5>>")


def test_unchanged_file_is_returned_byte_for_byte(variant):
    data = variant(standard())
    raw = RawFile(data)
    for write in (write_in_place, write_incremental):
        assert write(raw, Changes()) == data
    # Rewriting an object with its own contents must also change nothing.
    num = next(n for n, e in raw.entries.items() if e[0] == "n")
    assert write_in_place(raw, Changes({num: raw.object(num).body})) == data


def test_both_writers_read_back(variant):
    data = variant(with_xmp(standard()))
    raw = RawFile(data)
    num = raw.newest.trailer.get(b"/Info").value
    new = raw.size
    ch = Changes({num: patch_dict(raw.object(num).body, {b"/Title": b"(%s)" % (b"long " * 80)}),
                  new: b"<</Fresh true>>"})
    for write in (write_in_place, write_incremental):
        out = write(raw, ch)
        with pikepdf.open(io.BytesIO(out)) as pdf:
            assert str(pdf.docinfo.Title).startswith("long long")
            assert pdf.get_object(new, 0).Fresh
            assert len(pdf.pages) == 2
        again = RawFile(out)
        same = set(raw.entries) - {num}
        streams = {s.num for s in raw.sections} | {e[1] for e in raw.entries.values()
                                                   if e[0] == "c"}
        for n in same - streams:
            assert again.object(n).body.strip() == raw.object(n).body.strip()
    assert write_incremental(raw, ch).startswith(data)
    assert len(RawFile(write_in_place(raw, ch)).sections) == len(raw.sections)


def test_second_revision_can_be_edited_in_place():
    raw = RawFile(standard())
    num = raw.newest.trailer.get(b"/Info").value
    two = write_incremental(raw, Changes({num: patch_dict(raw.object(num).body,
                                                          {b"/Title": b"(two)"})}))
    r2 = RawFile(two)
    three = write_in_place(r2, Changes({num: patch_dict(r2.object(num).body,
                                                        {b"/Title": b"(three)"})}))
    assert len(RawFile(three).sections) == 2
    with pikepdf.open(io.BytesIO(three)) as pdf:
        assert str(pdf.docinfo.Title) == "three"


def test_stale_fast_web_view_data_is_never_trusted():
    data = resave(standard(), linearize=True)
    raw = RawFile(data)
    num = next(n for n, e in raw.entries.items()
               if e[0] == "n" and b"/Title" in raw.object(n).body)
    body = raw.object(num).body
    out = write_in_place(raw, Changes({num: body.replace(b"Sample", b"Simple")}))
    assert out[:-1] != data and len(out) != len(data)
    with pikepdf.open(io.BytesIO(out)) as pdf:
        assert str(pdf.docinfo.Title) == "Simple" and not pdf.is_linearized


@pytest.mark.parametrize("cut", [b"", b"%PDF-1.4\nnothing", standard()[:900],
                                 standard().replace(b"startxref", b"startxrxx")])
def test_damage_is_reported(cut):
    with pytest.raises(DamagedPdf):
        RawFile(cut)


def test_noise_never_escapes_as_another_error():
    """Flip bytes all over a file: it must load or raise DamagedPdf, nothing else."""
    import random
    rnd = random.Random(7)
    base = resave(operators())
    for _ in range(300):
        d = bytearray(base)
        for _ in range(4):
            d[rnd.randrange(len(d))] = rnd.randrange(256)
        try:
            RawFile(bytes(d))
        except DamagedPdf:
            pass


def test_deep_nesting_is_refused():
    with pytest.raises((DamagedPdf, RecursionError)):
        parse_value(b"[" * 100000, 0)
