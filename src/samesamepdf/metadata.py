"""Reads and changes a PDF's two metadata stores: the Info dictionary and XMP."""
from __future__ import annotations

import copy
import io
import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from functools import partial
from pathlib import Path

import pikepdf
from lxml import etree

from .content import MOST_CONTENT
from .diffing import opcodes
from .rawpdf import (
    DamagedPdf,
    RawFile,
    decode_string,
    encode_string,
    inflate,
    parse_value,
    patch_dict,
    replace_stream,
    take,
)

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
NAMESPACES = {
    "dc": "http://purl.org/dc/elements/1.1/",
    "pdf": "http://ns.adobe.com/pdf/1.3/",
    "xmp": "http://ns.adobe.com/xap/1.0/",
    "xmpMM": "http://ns.adobe.com/xap/1.0/mm/",
    "xmpRights": "http://ns.adobe.com/xap/1.0/rights/",
    "pdfaid": "http://www.aiim.org/pdfa/ns/id/",
    "pdfuaid": "http://www.aiim.org/pdfua/ns/id/",
    "pdfx": "http://ns.adobe.com/pdfx/1.3/",
    "pdfxid": "http://www.npes.org/pdfx/ns/id/",
    "photoshop": "http://ns.adobe.com/photoshop/1.0/",
    "prism": "http://prismstandard.org/namespaces/basic/2.0/",
}
PREFIXES = {v: k for k, v in NAMESPACES.items()}
PAIRS = {   # Info key -> XMP property holding the same fact
    "Title": "dc:title", "Author": "dc:creator", "Subject": "dc:description",
    "Keywords": "pdf:Keywords", "Creator": "xmp:CreatorTool", "Producer": "pdf:Producer",
    "CreationDate": "xmp:CreateDate", "ModDate": "xmp:ModifyDate", "Trapped": "pdf:Trapped",
}
DATES = {"CreationDate", "ModDate"}
CONTAINERS = {"dc:title": "Alt", "dc:description": "Alt", "dc:rights": "Alt",
              "dc:creator": "Seq", "dc:date": "Seq", "dc:subject": "Bag", "dc:language": "Bag",
              "dc:publisher": "Bag", "dc:contributor": "Bag"}


MOST_XMP = 16 << 20     # bytes; the longest edit histories take a tenth of that
MOST_FIELDS = 5000      # in one packet; hundreds are many
MOST_SOUGHT = 20_000_000    # letters that old values are looked for in


class MetadataError(Exception):
    pass


# ----------------------------------------------------------------------- dates

_PDF_DATE = re.compile(r"D?:?(\d{4})(\d\d)?(\d\d)?(\d\d)?(\d\d)?(\d\d)?"
                       r"(?:(Z)|([+-])(\d\d)'?(\d\d)?'?)?")


def parse_date(text: str) -> datetime | None:
    text = text.strip()
    if "T" in text or re.match(r"\d{4}-", text):
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    m = _PDF_DATE.match(text)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(m[i]) if m[i] else dflt for i, dflt in
                          zip(range(1, 7), (0, 1, 1, 0, 0, 0)))
    tz = UTC if m[7] else None
    try:
        if m[8]:
            off = timedelta(hours=int(m[9]), minutes=int(m[10] or 0))
            tz = timezone(off if m[8] == "+" else -off)
        return datetime(y, mo, d, h, mi, s, tzinfo=tz)
    except ValueError:
        return None


def pdf_date(d: datetime) -> str:
    out = d.strftime("D:%Y%m%d%H%M%S")
    if d.tzinfo:
        z = d.strftime("%z")
        out += f"{z[:3]}'{z[3:5]}'"
    return out


def iso_date(d: datetime) -> str:
    return d.isoformat(timespec="seconds")


def same_value(key: str, info: str, xmp: str) -> bool:
    if key in DATES:
        a, b = parse_date(info), parse_date(xmp)
        if a and b:
            if bool(a.tzinfo) != bool(b.tzinfo):
                a, b = a.replace(tzinfo=None), b.replace(tzinfo=None)
            return a.replace(microsecond=0) == b.replace(microsecond=0)
    return info.strip() == xmp.strip()


# -------------------------------------------------------------- Info dictionary

def _pdfdoc_ok(text: str) -> bool:
    return all(32 <= ord(c) < 127 or c in "\n\r\t" for c in text)


def encode_info(key: str, text: str) -> bytes:
    if key == "Trapped" and text in ("True", "False", "Unknown"):
        return b"/" + text.encode()
    if _pdfdoc_ok(text):
        return encode_string(text.encode("ascii"))
    return encode_string(b"\xfe\xff" + text.encode("utf-16-be"), True)


def decode_info(raw: bytes) -> str:
    if raw[:1] == b"/":
        return raw[1:].decode("latin-1")
    if raw[:1] not in (b"(", b"<") or raw[:2] == b"<<":
        return raw.decode("latin-1")
    try:
        return str(pikepdf.String(decode_string(raw)))
    except ValueError:
        return raw.decode("latin-1")


def _name(raw: bytes) -> str:
    return re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m[1], 16)]),
                  raw[1:]).decode("utf-8", "replace")


def _raw_name(name: str) -> bytes:
    return b"/" + b"".join(bytes([c]) if 33 <= c < 127 and c not in b"#/()<>[]{}%"
                           else b"#%02X" % c for c in name.encode())


# ------------------------------------------------------------------------- XMP

@dataclass
class Property:
    name: str               # prefix:local
    text: str
    kind: str               # simple, Alt, Seq, Bag, struct
    element: object = None  # None when stored as an attribute
    address: str = ""       # the namespace its prefix stands for


_TAG = re.compile(r"""<[\w:.-]+(?:\s+[\w:.-]+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*/?>""")
_ATTR = re.compile(r"""(?<![\w:.-])([\w:.-]++)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def _parser():
    return etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)


def element_text(element) -> str | None:
    """A property as XML text, for keeping it outside the program."""
    return None if element is None else etree.tostring(element, encoding="unicode", with_tail=False)


def element_of(text: str | None):
    return None if text is None else etree.fromstring(text.encode(), _parser())


def _canonical(root) -> bytes:
    return etree.tostring(root, method="c14n")


def _pieces(xml: str) -> list[str]:
    """Every tag together with the text after it."""
    return re.split(r"(?=<)", xml)


def _aligned(source: str, plain: str) -> list[str] | None:
    """The source cut so that its pieces match those of the same XML written by the library."""
    src, out, i = _pieces(source), [], 0
    for p in _pieces(plain):
        if i >= len(src) or not src[i].startswith(re.match(r"<?[^\s<>]*[^\s<>/]|", p)[0]):
            return None
        piece, i = src[i], i + 1
        if "/>" in p and "/>" not in piece and i < len(src) and src[i].startswith("</"):
            piece, i = piece + src[i], i + 1        # <a></a>, which the library writes as <a/>
        out.append(piece)
    return out if i == len(src) else None


def _patch_piece(source: str, plain: str, new: str) -> str:
    """Make in the source the change that turned plain into new."""
    s, p, n = (_TAG.match(x) for x in (source, plain, new))
    if not (s and p and n) or p[0].endswith("/>") != n[0].endswith("/>"):
        return new
    tag, text = s[0], source[s.end():] if plain[p.end():] == new[n.end():] else new[n.end():]
    if p[0] != n[0]:
        old, now = ({m[1]: m[0].partition("=")[2] for m in _ATTR.finditer(x[0])} for x in (p, n))
        for name in old.keys() | now.keys():
            here = re.compile(rf"""((?<!\s)\s+{re.escape(name)}\s*=\s*)(?:"[^"]*"|'[^']*')""")
            if name not in now:
                tag = here.sub("", tag)
            elif name not in old:
                tag = re.sub(r"(?<!\s)\s*+/?>$", lambda m, k=name: f" {k}={now[k]}{m[0]}", tag)
            elif old[name] != now[name]:
                tag = here.sub(lambda m, k=name: m[1] + now[k], tag)
    return tag + text


def _patch(source: str, plain: str, new: str) -> str:
    """The source with only the pieces changed that differ between plain and new."""
    src, a, b = _aligned(source, plain), _pieces(plain), _pieces(new)
    if src is None:
        return new
    i = next((k for k, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    j = next((k for k, (x, y) in enumerate(zip(a[i:][::-1], b[i:][::-1])) if x != y),
             min(len(a), len(b)) - i)
    old, now, out = a[i:len(a) - j], b[i:len(b) - j], src[:i]
    for tag, p, q, r, t in opcodes(old, now):
        if tag == "equal":
            out += src[i + p:i + q]
        elif q - p == t - r:
            out += map(_patch_piece, src[i + p:i + q], old[p:q], now[r:t])
        else:
            out += now[r:t]
    return "".join(out + src[len(src) - j:])


class Xmp:
    """An XMP packet. Everything around the changed property is preserved."""

    def __init__(self, data: bytes | None = None):
        if data is None:
            data = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
                    f'<x:xmpmeta xmlns:x="adobe:ns:meta/">\n <rdf:RDF xmlns:rdf="{RDF}">\n'
                    '  <rdf:Description rdf:about="">\n  </rdf:Description>\n </rdf:RDF>\n'
                    '</x:xmpmeta>\n' + (" " * 99 + "\n") * 10 + '<?xpacket end="w"?>').encode()
        self.size = len(data)
        if self.size > MOST_XMP:
            raise MetadataError("The XMP metadata in this file is too large to read.")
        m = re.search(rb"<([\w.-]+:xmpmeta|[\w.-]+:RDF)[\s>]", data)
        end = data.rfind(b"</" + m[1] + b">") if m else -1
        if end < 0:
            raise MetadataError("The XMP metadata in this file is not readable.")
        end += len(m[1]) + 3
        self.head, self.tail = data[:m.start()], data[end:]
        self.source = data[m.start():end]
        try:
            self.root = etree.fromstring(data[m.start():end], _parser())
        except etree.XMLSyntaxError as exc:
            raise MetadataError("The XMP metadata in this file is not readable.") from exc
        self.rdf = self.root if self.root.tag == f"{{{RDF}}}RDF" else self.root.find(
            f"{{{RDF}}}RDF")
        if self.rdf is None:
            raise MetadataError("The XMP metadata in this file has no property list.")

        fields = sum(len(d) + len(d.attrib) for d in self._descriptions())
        if fields > MOST_FIELDS or max(data.count(b"xmlns"), data.count(b"x\0m\0l\0n\0s")) \
                > MOST_FIELDS:
            raise MetadataError("The XMP metadata in this file has too many fields to show.")

        self._prefixes: dict = {}
        self.plain = etree.tostring(self.root, encoding="unicode")

    def to_bytes(self) -> bytes:
        # The XML library has its own way of writing the same thing, so change only the bytes
        # that have to change, and check that the result still says what it should.
        new = etree.tostring(self.root, encoding="unicode")
        body = _patch(self.source.decode("utf-8", "surrogateescape"), self.plain, new).encode(
            "utf-8", "surrogateescape")
        try:
            same = _canonical(etree.fromstring(body, _parser())) == _canonical(self.root)
        except etree.XMLSyntaxError:
            same = False
        body = body if same else new.encode()
        out, tail = self.head + body, self.tail
        # XMP packets carry blank padding so that edits can keep the same length.
        m = re.match(rb"\s*", tail)
        spare, diff = m.end(), len(out) + len(tail) - self.size
        if 0 < diff < spare - 2:
            tail = tail[:1] + tail[1 + diff:]
        elif diff < 0 and spare > 100:
            tail = tail[:1] + b" " * -diff + tail[1:]
        return out + tail

    def _descriptions(self):
        return self.rdf.findall(f"{{{RDF}}}Description")

    def _display(self, ns, local, el) -> str:
        """Its name as people write it. el: an element where the namespace has a prefix."""
        p = PREFIXES.get(ns) or self._prefixes.get(ns)
        if not p:       # looking through all of them takes long, so once for each is enough
            here = el.prefix if etree.QName(el).namespace == ns else None
            p = here or next((k for k, v in el.nsmap.items() if v == ns and k), None) or ns
            self._prefixes[ns] = p
        return f"{p}:{local}"

    def _find(self):
        """Yield (name, description, clark tag, element or None)."""
        for d in self._descriptions():
            for tag in d.attrib:
                q = etree.QName(tag)
                if q.namespace and q.namespace != RDF and tag != XML_LANG:
                    yield self._display(q.namespace, q.localname, d), d, tag, None
            for el in d:
                if isinstance(el.tag, str):
                    q = etree.QName(el)
                    yield self._display(q.namespace, q.localname, el), d, el.tag, el

    def properties(self) -> dict[str, Property]:
        out = {}
        for name, d, tag, el in self._find():
            if name in out:
                continue
            out[name] = self._property(name, d, tag, el)
            out[name].address = etree.QName(tag).namespace or ""
        return out

    @staticmethod
    def _property(name, d, tag, el) -> Property:
        if el is None:
            return Property(name, d.attrib[tag], "simple")
        box = next((c for c in el if c.tag in
                    [f"{{{RDF}}}{k}" for k in ("Alt", "Seq", "Bag")]), None)
        if box is not None:
            items = box.findall(f"{{{RDF}}}li")
            kind = etree.QName(box).localname
            if any(len(i) or f"{{{RDF}}}parseType" in i.attrib for i in items):
                return Property(name, f"{len(items)} structured entries", "struct", el)
            if kind == "Alt":
                best = next((i for i in items if i.get(XML_LANG) == "x-default"),
                            items[0] if items else None)
                return Property(name, (best.text or "") if best is not None else "", kind, el)
            return Property(name, "; ".join(i.text or "" for i in items), kind, el)
        if len(el) or f"{{{RDF}}}parseType" in el.attrib:
            return Property(name, "Structured value", "struct", el)
        return Property(name, el.text or "", "simple", el)

    def named(self, name: str, address: str) -> str:
        """What this packet calls a property that is name elsewhere: prefixes are free to differ."""
        local = name.rpartition(":")[2]
        return next((n for n, _, tag, _ in self._find() if etree.QName(tag).namespace == address
                     and etree.QName(tag).localname == local), name)

    def remove(self, name: str):
        for n, d, tag, el in list(self._find()):
            if n != name:
                continue
            if el is None:
                del d.attrib[tag]
                continue
            prev = el.getprevious()
            if prev is not None:
                prev.tail = el.tail
            elif el.getnext() is None:
                d.text = el.tail
            d.remove(el)

    def _namespace(self, prefix: str) -> str:
        for d in [self.rdf, *self._descriptions()]:
            if prefix in d.nsmap:
                return d.nsmap[prefix]
        if prefix in NAMESPACES:
            return NAMESPACES[prefix]
        raise MetadataError(f"“{prefix}” is not a known XMP prefix. Use one of: "
                            + ", ".join(sorted(NAMESPACES)) + ".")

    def _append(self, el, ns):
        hosts = self._descriptions()
        host = next((d for d in hosts if ns in d.nsmap.values()), hosts[0] if hosts else None)
        if host is None:
            host = etree.SubElement(self.rdf, f"{{{RDF}}}Description")
            host.set(f"{{{RDF}}}about", "")
        if len(host):
            el.tail = host[-1].tail
            host[-1].tail = host.text
        else:
            el.tail = host.text
        host.append(el)

    def set(self, name: str, value: str, address: str = ""):
        """Set a property, keeping the way it is stored now.

        address: the namespace, for a prefix that neither this program nor the packet knows.
        """
        for n, d, tag, el in self._find():
            if n != name:
                continue
            if el is None:
                d.attrib[tag] = value
                return
            box = el[0] if len(el) else None
            if box is None or not isinstance(box.tag, str):
                el.text = value
                return
            kind = etree.QName(box).localname
            items = box.findall(f"{{{RDF}}}li")
            if kind == "Alt":
                best = next((i for i in items if i.get(XML_LANG) == "x-default"),
                            items[0] if items else None)
                if best is None:
                    best = etree.SubElement(box, f"{{{RDF}}}li")
                    best.set(XML_LANG, "x-default")
                best.text = value
                return
            if kind in ("Seq", "Bag"):
                parts = [p.strip() for p in value.split(";") if p.strip()] or [value]
                for i in items[len(parts):]:
                    box.remove(i)
                for k, p in enumerate(parts):
                    li = items[k] if k < len(items) else etree.SubElement(box, f"{{{RDF}}}li")
                    if k >= len(items) and items:
                        li.tail = items[-1].tail
                        items[-1].tail = items[0].tail if len(items) > 1 else box.text
                    li.text = p
                return
            raise MetadataError(f"{name} has a structured value, which can be copied or removed "
                                "but not typed over.")
        prefix, _, local = name.partition(":")
        if not local or not re.fullmatch(r"[A-Za-z_][\w.-]*", local):
            raise MetadataError(f"“{name}” is not a valid XMP name. Write it as prefix:Name.")
        ns = address or self._namespace(prefix)
        el = etree.Element(f"{{{ns}}}{local}", nsmap={prefix: ns})
        kind = CONTAINERS.get(name)
        if kind:
            box = etree.SubElement(el, f"{{{RDF}}}{kind}")
            parts = [value] if kind == "Alt" else [p.strip() for p in value.split(";")
                                                   if p.strip()] or [value]
            for p in parts:
                li = etree.SubElement(box, f"{{{RDF}}}li")
                if kind == "Alt":
                    li.set(XML_LANG, "x-default")
                li.text = p
        else:
            el.text = value
        self._append(el, ns)

    def copy_from(self, prop: Property):
        """Take over a property exactly as another file stores it."""
        if prop.element is None:
            self.set(prop.name, prop.text, prop.address)
            return
        new = copy.deepcopy(prop.element)
        for n, d, _, el in list(self._find()):
            if n == prop.name and el is not None:
                new.tail = el.tail
                d.replace(el, new)
                return
        self.remove(prop.name)
        self._append(new, etree.QName(new).namespace)


# ------------------------------------------------------------------- both stores

@dataclass
class Metadata:
    info: dict = field(default_factory=dict)    # key -> raw token
    xmp: Xmp | None = None
    xmp_raw: bytes | None = None
    problem: str = ""

    def info_text(self) -> dict[str, str]:
        return {k: decode_info(v) for k, v in self.info.items()}


@dataclass
class Row:
    key: str                # Info key and/or XMP name, unique
    label: str
    info_key: str | None
    xmp_name: str | None
    info: str | None = None
    xmp: str | None = None
    group: str = "Description"
    editable_xmp: bool = True

    @property
    def conflict(self) -> bool:
        return (self.info is not None and self.xmp is not None and self.info_key is not None
                and not same_value(self.info_key, self.info, self.xmp))


LABELS = {"CreationDate": "Created", "ModDate": "Modified", "Creator": "Creator program",
          "Producer": "PDF producer"}
GROUPS = ("Description", "Dates and software", "Custom", "Identity and history",
          "Standards claims")
GROUP_NOTES = {
    "Identity and history": "These say which document this is and how it was made. Copy them only "
                            "if this file is a version of the same document.",
    "Standards claims": "These claim the file passes a standard such as PDF/A. Copying the claim "
                        "does not make it true.",
}


# These describe the bytes or pages of one file and are wrong in any other.
FILE_FACTS = {"dam:sha1", "dam:size", "dam:extracted", "xmpTPg:NPages", "pdf:PDFVersion"}


def _group(info_key, name) -> str:
    if name:
        p = name.split(":")[0]
        if name in FILE_FACTS:
            return "Identity and history"
        if p in ("pdfaid", "pdfuaid", "pdfxid", "pdfaExtension"):
            return "Standards claims"
        if p in ("xmpMM", "stEvt", "stRef"):
            return "Identity and history"
    if info_key in ("Creator", "Producer", "CreationDate", "ModDate", "Trapped") or \
            name == "xmp:MetadataDate":
        return "Dates and software"
    if info_key in PAIRS or (name or "").startswith("dc:"):
        return "Description"
    return "Custom"


def rows(meta: Metadata, standard: bool = True) -> list[Row]:
    info = meta.info_text()
    props = meta.xmp.properties() if meta.xmp else {}
    out = []
    for key, name in PAIRS.items():
        if standard and key != "Trapped" or key in info or name in props:
            p = props.get(name)
            out.append(Row(key, LABELS.get(key, key), key, name, info.get(key),
                           p.text if p else None, _group(key, name),
                           not p or p.kind != "struct"))
    for key, v in info.items():
        if key not in PAIRS:
            out.append(Row(key, key, key, None, v, None, "Custom"))
    paired = set(PAIRS.values())
    for name, p in props.items():
        if name not in paired:
            out.append(Row(name, name, None, name, None, p.text, _group(None, name),
                           p.kind != "struct"))
    out.sort(key=lambda r: GROUPS.index(r.group))
    return out


def read_pdf(data: bytes) -> Metadata:
    """Metadata of any PDF, including ones this program can only read."""
    try:
        pdf = pikepdf.open(io.BytesIO(data))
    except pikepdf.PasswordError as exc:
        raise MetadataError("That PDF needs a password to open.") from exc
    except pikepdf.PdfError as exc:
        raise MetadataError("That file is not a readable PDF.") from exc
    meta = Metadata()
    info = pdf.trailer.get("/Info")
    if isinstance(info, pikepdf.Dictionary) and _informs(k.encode() for k in info.keys()):
        try:
            if pdf.is_encrypted:
                raise DamagedPdf
            raw = RawFile(data)
            v = raw.newest.trailer.get(b"/Info")
            obj = raw.object(v.value)
            meta.info = _info_tokens(obj.body, lambda n: raw.object(n).body)
        except (DamagedPdf, AttributeError, KeyError, ValueError, TypeError, RecursionError):
            meta.info = {k[1:]: encode_info(k[1:], str(v)) for k, v in info.items()}
    stream = pdf.Root.get("/Metadata")
    if isinstance(stream, pikepdf.Stream):
        meta.xmp_raw = _packet(stream)
        try:
            meta.xmp = Xmp(meta.xmp_raw)
        except MetadataError as exc:
            meta.problem = str(exc)
    return meta


def _packet(stream) -> bytes:
    try:
        return take(stream, MOST_XMP)
    except (pikepdf.PdfError, DamagedPdf):      # what is there still counts as metadata
        return stream.read_raw_bytes()


def _info_tokens(body: bytes, fetch) -> dict[str, bytes]:
    out = {}
    for k, v in parse_value(body, 0).value:
        token = body[v.start:v.end]
        if v.kind == "ref":     # only the value itself; a damaged object can hold more
            held = fetch(v.value)
            v = parse_value(held, 0)
            token = held[v.start:v.end]
        out[_name(k.value)] = token
    return out


def _portable(key: str, token: bytes | None) -> bytes | None:
    """A value for another file. What points into its own file or is no plain value turns to text."""
    if token is None:
        return None
    try:
        node = parse_value(token, 0)
    except DamagedPdf:
        node = None
    if node and node.end == len(token) and (node.kind in ("str", "hex", "name", "num")
                                            or token in (b"true", b"false", b"null")):
        return token
    return encode_info(key, decode_info(token))


def read(doc) -> Metadata:
    if doc.raw is None or doc.locked:       # the raw text of an encrypted file is scrambled
        return read_pdf(doc.data)
    meta = Metadata()
    try:
        num = _info_number(doc)
        if num is not None:
            meta.info = _info_tokens(doc.body(num), doc.body)
    except DamagedPdf:          # it can still be shown, as far as QPDF can make it out
        meta.info = read_pdf(doc.data).info
    stream = doc.pdf.Root.get("/Metadata")
    if isinstance(stream, pikepdf.Stream):
        meta.xmp_raw = _packet(stream)
        try:
            meta.xmp = Xmp(meta.xmp_raw)
        except MetadataError as exc:
            meta.problem = str(exc)
    return meta


def _info_number(doc) -> int | None:
    v = doc.trailer_value(b"/Info")
    node = parse_value(v, 0) if v else None
    if node is None or node.kind != "ref":
        return None
    if node.value not in doc.raw.entries and node.value not in doc.state.changes.objects:
        return None
    found = parse_value(doc.body(node.value), 0)
    return node.value if found.kind == "dict" and _informs(k.value for k, _ in found.value) else None


def _informs(keys) -> bool:
    """Whether a dictionary can be document information. Some files name another part of theirs."""
    return not {b"/Kids", b"/Pages", b"/Contents"}.intersection(keys)


# --------------------------------------------------------------------- changing

def build(doc, info: dict | None = None, xmp: dict | None = None,
          namespaces: dict | None = None):
    """Objects and trailer keys for a change.

    info: key -> text, raw bytes token, or None to remove
    xmp:  name -> text, Property to copy, or None to remove
    namespaces: prefix -> address, for names in xmp with prefixes of their own
    """
    objects, trailer, new = {}, {}, doc.next_number()
    if info:
        num = _info_number(doc)
        patch = {_raw_name(k): (None if v is None else v if isinstance(v, bytes)
                                else encode_info(k, v)) for k, v in info.items()}
        if num is None:
            if any(v is not None for v in patch.values()):
                objects[new] = patch_dict(b"<<>>", patch)
                trailer[b"/Info"] = b"%d 0 R" % new
                new += 1
        else:
            body = doc.body(num)
            # Keys can be spelled with escapes; reuse the file's own spelling.
            spelled = {_name(k.value): k.value for k, _ in parse_value(body, 0).value}
            patch = {spelled.get(_name(k), k): v for k, v in patch.items()}
            objects[num] = patch_dict(body, patch)
    if xmp:
        meta = read(doc)
        if meta.problem:
            raise MetadataError(meta.problem)
        packet = meta.xmp or Xmp()
        if meta.xmp or any(v is not None for v in xmp.values()):
            for name, v in xmp.items():
                address = (namespaces or {}).get(name.partition(":")[0], "")
                if address:
                    name = packet.named(name, address)
                if v is None:
                    packet.remove(name)
                elif isinstance(v, Property):
                    packet.copy_from(v)
                else:
                    packet.set(name, v, address)
            _store_xmp(doc, packet.to_bytes(), objects, new)
    return objects, trailer


def _store_xmp(doc, data: bytes, objects: dict, new: int):
    stream = doc.pdf.Root.get("/Metadata")
    if isinstance(stream, pikepdf.Stream):
        num = stream.objgen[0]
        body, length = replace_stream(doc.obj(num), data)
        objects[num] = body
        objects.update(length)
        return
    objects[new] = (b"<</Type/Metadata/Subtype/XML/Length %d>>\nstream\n" % len(data) + data
                    + b"\nendstream")
    root = doc.pdf.Root.objgen[0]
    objects[root] = patch_dict(doc.body(root), {b"/Metadata": b"%d 0 R" % new})


def differences(before: Metadata, after: Metadata) -> list[tuple]:
    """(field, before, after, place) for every field that changed; None is a field not set.

    place is "info" or "xmp" if only that one changed, or if the two changed differently.
    """
    a, b = ({r.key: r for r in rows(m)} for m in (before, after))
    out = []
    for key in dict.fromkeys([*a, *b]):
        x, y = a.get(key), b.get(key)
        was, now = ((r.info, r.xmp) if r else (None, None) for r in (x, y))
        if was == now:
            continue
        label, k = (y or x).label, 0 if was[0] != now[0] else 1
        apart = [None not in pair and not same_value((y or x).info_key or "", *pair)
                 for pair in (was, now)]
        if was[0] != now[0] and was[1] != now[1]:
            if any(apart):
                out += [(label, was[i], now[i], ("info", "xmp")[i]) for i in (0, 1)]
            else:
                old = was[0] if was[0] is not None else was[1]
                new = now[0] if now[0] is not None else now[1]
                out.append((label, old, new, ""))
            continue
        alone = was[1 - k] is None and now[1 - k] is None       # the field has no other place
        out.append((label, was[k], now[k], "" if alone else ("info", "xmp")[k]))
    return out


def change(doc, info=None, xmp=None, label="Edit metadata", namespaces=None):
    info, xmp = info or {}, xmp or {}
    objects, trailer = build(doc, info, xmp, namespaces)
    objects = {n: b for n, b in objects.items()
               if n >= doc.next_number() or b.strip() != doc.body(n).strip()}
    if objects or trailer:
        from .document import Step  # it imports this module
        old, state = read(doc), doc.state
        doc.commit(label, objects, trailer,
                   dates_set="ModDate" in info or "xmp:ModifyDate" in xmp)
        diff = differences(old, read(doc))
        one = [v or "" for v in diff[0][1:3]] if len({d[0] for d in diff}) == 1 else (
            "", f"{len({d[0] for d in diff})} fields")
        doc.one_step(state, Step(
            "metadata", label, partial(change, info=info, xmp=xmp, label=label,
                                       namespaces=namespaces), before=one[0], after=one[1]))
    return bool(objects or trailer)


KEYWORD_LIST = "dc:subject"     # many programs store the keywords a third time, as a list


def _words(text: str | None) -> list[str]:
    return [w.strip() for w in re.split(";" if ";" in (text or "") else ",", text or "")
            if w.strip()]


def _same_words(a, b) -> bool:
    return sorted(map(str.casefold, _words(a))) == sorted(map(str.casefold, _words(b)))


def _follow(meta: Metadata, old, new: str | None) -> dict:
    """The change that keeps the list of keywords in step, if it says the same as old does."""
    p = meta.xmp.properties().get(KEYWORD_LIST) if meta.xmp else None
    if p is None or p.kind == "struct" or not p.text \
            or not any(o and _same_words(p.text, o) for o in old):
        return {}
    return {KEYWORD_LIST: "; ".join(_words(new)) or None}


def keywords_disagree(doc) -> bool:
    """Whether the list of keywords says something else than the keywords do."""
    meta = read(doc)
    p = meta.xmp.properties().get(KEYWORD_LIST) if meta.xmp else None
    row = next(r for r in rows(meta) if r.key == "Keywords")
    said = row.info if row.info is not None else row.xmp
    return bool(p and p.text and said) and not _same_words(p.text, said)


def remove_field(doc, row: Row):
    """Remove a row from both places."""
    xmp = {row.xmp_name: None} if row.xmp is not None else {}
    if row.key == "Keywords":
        xmp |= _follow(read(doc), (row.info, row.xmp), None)
    return change(doc, {row.info_key: None} if row.info is not None else {}, xmp,
                  f"Remove {row.label}")


def rename_field(doc, old: str, new: str):
    """Give a custom field of the document information another name, keeping its value as stored."""
    meta, new = read(doc), new.strip()
    if not new:
        raise MetadataError("A field needs a name.")
    if ":" in new:
        raise MetadataError("Names with a prefix, such as dc:rights, belong to XMP. Add the field "
                            "with that name, then remove this one.")
    if new in meta.info:
        raise MetadataError(f"There is already a field called {new}.")
    return change(doc, {old: None, new: meta.info[old]}, {}, f"Rename {old} to {new}")


def named(doc, name: str) -> Row | None:
    """The field that a typed name stands for: one the file has, or one of the usual ones."""
    want = name.strip().casefold()
    return next((r for r in rows(read(doc)) if want in (
        n.casefold() for n in (r.info_key, r.xmp_name, r.label) if n)), None)


def add_field(doc, name: str, value: str):
    """Add a field that the file does not have yet."""
    name = name.strip()
    if not name:
        raise MetadataError("A field needs a name.")
    r = named(doc, name)
    if r and (r.info is not None or r.xmp is not None):
        raise MetadataError(f"This file already has the field {r.label}. Change its value in the "
                            "list.")
    if r:
        return set_field(doc, r, value, "xmp" if ":" in name else "both", f"Add {r.label}")
    return change(doc, *(({}, {name: value}) if ":" in name else ({name: value}, {})),
                  f"Add {name}")


def set_field(doc, row: Row, text: str | None, store: str = "both", label: str = "",
              typed: str = ""):
    """Edit one row. "both" writes to every store the file already uses, and to the one typed in."""
    meta, info, xmp = read(doc), {}, {}
    if row.info_key and ("info" in (store, typed) or store == "both" and (
            row.info is not None or meta.info or not meta.xmp)):
        info[row.info_key] = text
    if row.xmp_name and ("xmp" in (store, typed) or store == "both" and (
            meta.xmp or not row.info_key)):
        xmp[row.xmp_name] = text
    if text is not None and row.info_key in DATES:
        d = parse_date(text)
        if d is None:
            raise MetadataError("Write the date like 2024-05-31T14:30:00+05:30 or "
                                "D:20240531143000+05'30'.")
        info = {k: text if text.startswith("D:") else pdf_date(d) for k in info}
        xmp = {k: text if "T" in text else iso_date(d) for k in xmp}
    if row.key == "Keywords" and store == "both":
        xmp |= _follow(meta, (row.info, row.xmp), text)
    return change(doc, info, xmp, label or f"Edit {row.label}")


def sync(doc, prefer: str = "xmp", key: str | None = None):
    """Make both stores agree, for one field or for every field where they differ."""
    info, xmp, meta = {}, {}, read(doc)
    for r in rows(meta):
        if not (r.info_key and r.xmp_name) or not r.conflict or key not in (None, r.key):
            continue
        if r.key == "Keywords":
            xmp |= _follow(meta, (r.info, r.xmp), r.xmp if prefer == "xmp" else r.info)
        date = r.info_key in DATES
        if prefer == "xmp":
            info[r.info_key] = pdf_date(parse_date(r.xmp)) if date and parse_date(r.xmp) else r.xmp
        else:
            xmp[r.xmp_name] = iso_date(parse_date(r.info)) if date and parse_date(r.info) \
                else r.info
    return change(doc, info, xmp, "Match metadata")


# --------------------------------------------------------------------- importing

@dataclass
class ImportRow:
    row: Row                # as in the source
    old_info: str | None
    old_xmp: str | None
    default: bool

    @property
    def differs(self) -> bool:
        return self.row.info != self.old_info or self.row.xmp != self.old_xmp

    @property
    def removes(self) -> bool:
        return self.row.info is None and self.row.xmp is None


def import_plan(target: Metadata, source: Metadata) -> list[ImportRow]:
    here = {r.key: r for r in rows(target, standard=False)}
    there = {r.key: r for r in rows(source, standard=False)}
    out = []
    for key in [*there, *(k for k in here if k not in there)]:
        r = there.get(key)
        mine = here.get(key)
        if r is None:
            r = Row(mine.key, mine.label, mine.info_key, mine.xmp_name, None, None, mine.group)
        item = ImportRow(r, mine.info if mine else None, mine.xmp if mine else None, False)
        item.default = item.differs and not item.removes and r.group not in GROUP_NOTES
        out.append(item)
    out.sort(key=lambda i: GROUPS.index(i.row.group))
    return out


def import_fields(doc, source: Metadata, keys) -> bool:
    """Copy the chosen rows exactly, including how each value is stored."""
    keys, info, xmp = set(keys), {}, {}
    props = source.xmp.properties() if source.xmp else {}
    for item in import_plan(read(doc), source):
        r = item.row
        if r.key not in keys:
            continue
        if r.info_key and (r.info is not None or item.old_info is not None):
            info[r.info_key] = _portable(r.info_key, source.info.get(r.info_key))
        if r.xmp_name and (r.xmp is not None or item.old_xmp is not None):
            xmp[r.xmp_name] = props.get(r.xmp_name)
    return change(doc, info, xmp, "Import metadata")


# --------------------------------------------------------------------- templates

def export_template(meta: Metadata) -> dict:
    """The fields that can be used in another document: not what identifies this one."""
    out: dict = {"info": meta.info_text(), "xmp": {}}
    for name, p in meta.xmp.properties().items() if meta.xmp else ():
        prefix = name.partition(":")[0]
        if p.kind == "struct" or name.startswith(p.address):    # it has no prefix to call it by
            continue
        if _group(None, name) == "Identity and history":
            continue
        out["xmp"][name] = p.text
        if NAMESPACES.get(prefix) != p.address:     # another file cannot know what it stands for
            out.setdefault("namespaces", {})[prefix] = p.address
    return out


def load_template(path) -> dict:
    try:
        t = json.loads(Path(path).read_text("utf-8"))
        assert isinstance(t, dict) and set(t) <= {"info", "xmp", "namespaces"}
        for name, part in t.items():
            assert isinstance(part, dict)
            assert all(isinstance(v, str) or v is None and name != "namespaces"
                       for v in part.values())
    except (ValueError, AssertionError, OSError) as exc:
        raise MetadataError("That file is not a metadata template. A template is JSON with "
                            "“info” and “xmp” sections holding text values.") from exc
    return t


def fill_template(t: dict, doc) -> tuple[dict, dict]:
    now = datetime.now().astimezone()
    values = {"filename": doc.path.stem if doc.path else "", "today": now.date().isoformat(),
              "page_count": str(doc.page_count)}

    def fill(v):
        return v if v is None else re.sub(r"\{(filename|today|page_count)\}",
                                          lambda m: values[m[1]], v)
    return ({k: fill(v) for k, v in t.get("info", {}).items()},
            {k: fill(v) for k, v in t.get("xmp", {}).items()})


def apply_template(doc, t: dict) -> bool:
    info, xmp = fill_template(t, doc)
    known = t.get("namespaces", {})
    packet = read(doc).xmp or Xmp()
    for name, value in xmp.items():
        try:
            if value is not None and not known.get(name.partition(":")[0]):
                packet._namespace(name.partition(":")[0])
        except MetadataError as exc:
            raise MetadataError(f"This template sets “{name}” but does not hold the address its "
                                "prefix stands for. Save the template again from a PDF that has "
                                "this field.") from exc
    return change(doc, info, xmp, "Apply template", known)


# ------------------------------------------------------------------- saving dates

def touch_dates(doc, now: datetime) -> dict:
    """Set the modified dates the file already has. Never adds a field."""
    meta = read(doc)
    info = {"ModDate": pdf_date(now)} if "ModDate" in meta.info else {}
    xmp = {}
    if meta.xmp:
        have = meta.xmp.properties()
        xmp = {n: iso_date(now) for n in ("xmp:ModifyDate", "xmp:MetadataDate") if n in have}
    return build(doc, info, xmp)[0]


# ------------------------------------------------------------------------- scrub

@dataclass
class ScrubReport:
    removed: list = field(default_factory=list)
    remaining: list = field(default_factory=list)   # what should be gone, but is not
    kept: list = field(default_factory=list)        # what belongs to the document itself


_MARKER = re.compile(rb"\xff++([^\x00\xd0-\xd7])", re.S)


def strip_jpeg(data: bytes) -> tuple[bytes, bool]:
    """Remove camera data and comments; keep colour information and pixels.

    Returns the picture and whether all of it could be read, so that nothing was missed.
    """
    if data[:2] != b"\xff\xd8":
        return data, False
    out, i = bytearray(data[:2]), 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if marker == 0xFF:              # a marker can have any number of these before it
            i += 1
            continue
        n = 2 + int.from_bytes(data[i + 2:i + 4], "big")
        if marker == 0xDA:              # pixels, up to the next marker that is not part of them
            m = _MARKER.search(data, i + n)
            if m is None or m[1] == b"\xd9":     # a second picture can follow the end of this one
                return bytes(out + data[i:m.end() if m else len(data)]), True
            n = m.start() - i
        if not (marker == 0xFE or 0xE1 <= marker <= 0xEF and marker not in (0xE2, 0xEE)
                or marker == 0xE2 and data[i + 4:i + 8] == b"MPF\0"):
            out += data[i:i + n]
        i += n
    return data, False


def _containers(obj):
    """An object and every dictionary and list written inside it."""
    todo = [obj]
    while todo:
        d = todo.pop()
        yield d
        items = d if isinstance(d, pikepdf.Array) else (d[k] for k in d.keys())
        todo += [v for v in items if isinstance(v, (pikepdf.Array, pikepdf.Dictionary))
                 and not v.is_indirect]


def _is_script(v) -> bool:
    return isinstance(v, pikepdf.Dictionary) and v.get("/S") == "/JavaScript"


_INLINE = re.compile(rb"/DCT(?:Decode)?(?![^\x00\t\n\x0c\r ()<>\[\]{}/%])[^\xff]{0,2000}?"
                     rb"[\x00\t\n\x0c\r ]ID[\x00\t\n\x0c\r ]")


def _inline_photos(stream) -> int:
    """How many pictures written right into the content of a page may hold camera data."""
    if any(k in stream for k in ("/Length1", "/Length2", "/Width")) or stream.get("/Type") in (
            "/Metadata", "/EmbeddedFile", "/ObjStm", "/XRef", "/CMap"):
        return 0
    try:
        data = take(stream, MOST_CONTENT)
    except (pikepdf.PdfError, DamagedPdf):
        return 0        # no viewer can draw it either
    found = 0
    for m in _INLINE.finditer(data):
        new, whole = strip_jpeg(data[m.end():])
        found += not whole or not data.startswith(new, m.end())
    return found


_STRING = re.compile(rb"\((?:[^()\\]++|\\.)*+\)|<[0-9A-Fa-f\s]++>", re.S)
_COMMENTS = frozenset(("/Text /FreeText /Highlight /Underline /StrikeOut /Squiggly /Stamp /Caret /Ink "
                       "/Line /Square /Circle /Polygon /PolyLine /Popup /Sound").split())


# What these say is true of the document itself, and says nothing about who made it.
_PLAIN_FACTS = frozenset(("dc:format", "dc:language", "pdf:PDFVersion", "pdf:Trapped", "xmpTPg:NPages"))


def scrub(data: bytes) -> tuple[bytes, ScrubReport]:
    """Remove metadata everywhere and rewrite the file without old revisions."""
    before, rep = read_pdf(data), ScrubReport()
    pdf = pikepdf.open(io.BytesIO(data))
    if pdf.is_encrypted:
        raise MetadataError("Encrypted files cannot be scrubbed yet.")
    old = set(before.info_text().values())
    info = pdf.trailer.get("/Info")
    if "/Info" in pdf.trailer:
        rep.removed.append("Document information")
        if isinstance(info, pikepdf.Dictionary):
            old |= {str(v) for v in (info[k] for k in info.keys()) if isinstance(v, pikepdf.String)}
        del pdf.trailer["/Info"]
    if "/ID" in pdf.trailer:
        del pdf.trailer["/ID"]      # its first half stays the same through all versions of a file
    if before.xmp_raw:
        rep.removed.append("XMP metadata")
    counts: dict[str, int] = {}

    def count(what, n=1):
        counts[what] = counts.get(what, 0) + n

    def drop(d, key, what):
        if key in d:
            del d[key]
            count(what)

    root = pdf.Root
    names = root.get("/Names")
    if isinstance(names, pikepdf.Dictionary):
        drop(names, "/EmbeddedFiles", "Attachments")
        drop(names, "/JavaScript", "Scripts")
    drop(root, "/Metadata", "Main XMP")
    comments = unread = 0
    form = root.get("/AcroForm")
    if isinstance(form, pikepdf.Dictionary) and "/XFA" in form:
        rep.remaining.append("The form in this file comes with a second description of itself "
                             "(XFA), which can hold scripts and names. It could not be cleaned.")
    for page in pdf.pages:
        drop(page.obj, "/Thumb", "Page thumbnails")
        notes = page.obj.get("/Annots")
        if not isinstance(notes, pikepdf.Array):
            continue
        for i in reversed(range(len(notes))):
            kind = notes[i].get("/Subtype") if isinstance(notes[i], pikepdf.Dictionary) else None
            if kind == "/FileAttachment":
                del notes[i]
                count("Attachments")
            elif kind is not None and str(kind) in _COMMENTS - {"/Popup"}:
                comments += 1
    for obj in pdf.objects:
        if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream, pikepdf.Array)):
            continue
        if isinstance(obj, pikepdf.Stream) and obj.get("/Subtype") == "/Image":
            unread += _clean_image(obj, count)
        elif isinstance(obj, pikepdf.Stream):
            unread += _inline_photos(obj)
        for d in _containers(obj):
            if isinstance(d, pikepdf.Array):
                for i in reversed(range(len(d))):
                    if _is_script(d[i]):
                        del d[i]
                        count("Scripts")
                continue
            keys = set(d.keys())
            if "/Metadata" in keys:
                drop(d, "/Metadata", "XMP on pages, images or fonts")
            if "/PieceInfo" in keys:
                drop(d, "/PieceInfo", "Private application data")
            for key in keys & {"/EF", "/AF", "/RF"}:
                drop(d, key, "Attachments")
            if "/JS" in keys and d.get("/S") == "/Rendition":
                drop(d, "/JS", "Scripts")
            if "/AA" in keys:
                drop(d, "/AA", "Scripts")
            for key in keys & {"/A", "/OpenAction", "/Next", "/PA"}:
                if _is_script(d[key]):
                    drop(d, key, "Scripts")
    counts.pop("Main XMP", None)
    rep.removed += [f"{k} ({n})" for k, n in counts.items()]
    if unread:
        rep.remaining.append(f"{unread} picture{'s are' if unread > 1 else ' is'} stored in a way "
                             "that could not be checked for camera data.")
    if comments:
        rep.kept.append(f"{comments} comment{'s' * (comments > 1)}, with the names of the people "
                        "who wrote them")
    buf = io.BytesIO()
    pdf.save(buf, fix_metadata_version=False)
    out = buf.getvalue()

    if before.xmp:
        old |= {p.text for name, p in before.xmp.properties().items()
                if p.kind != "struct" and name not in _PLAIN_FACTS}
    elif before.problem:
        rep.remaining.append("The XMP metadata could not be read before it was removed, so its "
                             "values were not looked for in the rest of the file.")
    _look_again(out, {v.strip() for v in old if v.strip()}, rep)
    return out, rep


def _clean_image(obj, count) -> bool:
    """Take camera data out of a picture. Returns whether it may still hold some."""
    filters = obj.get("/Filter")
    if filters is None:
        return False
    chain = [str(f) for f in filters] if isinstance(filters, pikepdf.Array) else [str(filters)]
    if "/JPXDecode" in chain:
        return True
    if not chain or chain[-1] not in ("/DCTDecode", "/DCT"):
        return False
    picture = obj.read_raw_bytes()
    parms = obj.get("/DecodeParms")
    if len(chain) > 1:
        if any(f not in ("/FlateDecode", "/Fl") for f in chain[:-1]):
            return True
        try:
            for _ in chain[:-1]:
                picture = inflate(picture)
        except DamagedPdf:
            return True
        parms = parms[len(chain) - 1] if isinstance(parms, pikepdf.Array) else None
    new, whole = strip_jpeg(picture)
    if whole and new != picture:
        obj.write(new, filter=pikepdf.Name.DCTDecode,
                  decode_parms=parms if isinstance(parms, pikepdf.Dictionary) else None)
        count("Camera data in images")
    return not whole


def _look_again(out: bytes, old: set, rep: ScrubReport):
    """Read the finished file from the start and report anything that should be gone."""
    after = read_pdf(out)
    left = {}
    said: set = set()
    with pikepdf.open(io.BytesIO(out)) as pdf:
        if after.xmp_raw or "/Info" in pdf.trailer:
            rep.remaining.append("Some metadata could not be removed.")
        for obj in pdf.objects:
            if isinstance(obj, pikepdf.Stream):
                if obj.get("/Type") == "/Metadata":
                    left["XMP metadata"] = True
                obj = obj.stream_dict
            text = obj.unparse(resolved=True) if isinstance(
                obj, (pikepdf.Dictionary, pikepdf.Array, pikepdf.String)) else b""
            for key, what in ((b"/PieceInfo", "Private application data"), (b"/EF", "An attachment"),
                              (b"/JavaScript", "A script")):
                if key in text and re.search(re.escape(key) + rb"(?![^\s()<>\[\]{}/%])", text):
                    left[what] = True
            said.update(m[0] for m in _STRING.finditer(text))
    if len(RawFile(out).sections) != 1:
        rep.remaining.append("An earlier revision is still in the file.")
    rep.remaining += [f"{what} is still in the file." for what in left]
    found, starts, room = set(), {}, MOST_SOUGHT
    for v in old:
        if len(v) >= 6:
            starts.setdefault(v[:6], []).append(v)
    for raw in said:
        text = decode_info(raw).strip()
        found |= {text} & old
        for i in range(len(text) - 5):
            here = starts.get(text[i:i + 6], ())
            room -= 1 + len(here)
            if room < 0:
                break
            found.update(v for v in here if text.startswith(v, i))
        if room < 0:
            rep.remaining.append("There is too much text in this file to look through all of it "
                                 "for the old values.")
            break
    rep.remaining += [f"“{v[:60]}” still appears elsewhere in the document, for example in a "
                      "bookmark or description." for v in sorted(found)[:20]]
