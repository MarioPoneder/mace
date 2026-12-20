"""Readable Markdown from XML documents: XBRL filings as tables of reported values, anything
else as an outline of its elements. Parsing goes through defusedxml, so entity declarations
and external references are refused rather than expanded."""

import re
from collections import OrderedDict

XBRLI = "{http://www.xbrl.org/2003/instance}"
XBRLDI = "{http://www.xbrl.org/2006/xbrldi}"
LINK = "{http://www.xbrl.org/2003/linkbase}"
XLINK = "{http://www.w3.org/1999/xlink}"
XSI_NIL = "{http://www.w3.org/2001/XMLSchema-instance}nil"

# Files whose suffix names an XML vocabulary. Content that starts like XML is read as XML
# whatever its suffix, so this list only has to cover names that would not be sniffed.
XML_SUFFIXES = {
    ".xml",
    ".xbrl",
    ".xsd",
    ".xsl",
    ".xslt",
    ".rss",
    ".atom",
    ".rdf",
    ".owl",
    ".opml",
    ".gpx",
    ".kml",
    ".svg",
    ".plist",
    ".xlf",
    ".xliff",
    ".wsdl",
    ".resx",
    ".dita",
    ".ditamap",
    ".tei",
    ".musicxml",
    ".fo",
    ".xaml",
    ".sitemap",
}
XML_MIMES = {"text/xml", "application/xml"}


def is_xml_mime(mime):
    mime = (mime or "").split(";")[0].strip().lower()
    return mime in XML_MIMES or mime.endswith("+xml")


def looks_like_xml(data):
    """True when the bytes open like an XML document rather than HTML."""
    head = data[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(b"<?xml"):
        return True
    if head.startswith((b"<!doctype html", b"<html")):
        return False
    return bool(re.match(rb"<[a-z_][\w.\-]*(:[\w.\-]+)?[\s/>]", head))


def local(name):
    return name.rsplit("}", 1)[-1].split(":")[-1]


def words(name):
    """`TotaleAttivoCircolante` reads as `Totale attivo circolante`."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local(name))
    text = re.sub(r"[_\-.]+", " ", text).strip()
    return text[:1].upper() + text[1:].lower() if text else name


def squash(text):
    return " ".join((text or "").split())


def cell(text):
    return squash(text).replace("|", "\\|")


def xml_text(data):
    from xml.etree.ElementTree import ParseError

    from defusedxml import DefusedXmlException, ElementTree

    from .errors import MaceError

    try:
        root = ElementTree.fromstring(data)
    except DefusedXmlException:
        raise MaceError(
            "UNSUPPORTED_FORMAT",
            "This XML declares entities or external references, which MACE refuses to expand.",
        ) from None
    except ParseError as exc:
        raise MaceError("EXTRACTION_FAILED", f"This XML is not well-formed ({exc}).") from None
    if root.tag == XBRLI + "xbrl":
        # ElementTree keeps namespaces but not their prefixes; concept IDs read as prefix:name.
        prefixes = {
            uri.decode("utf-8", "replace"): prefix.decode("utf-8", "replace")
            for prefix, uri in re.findall(rb'xmlns:([\w.\-]+)\s*=\s*["\']([^"\']+)["\']', data[:65536])
        }
        return xbrl_text(root, prefixes)
    return outline(root)


def outline(root):
    lines = []

    def walk(el, depth):
        attrs = ", ".join(f"{local(k)}={squash(v)}" for k, v in el.attrib.items())
        line = "  " * depth + f"- **{local(el.tag)}**"
        if attrs:
            line += f" ({attrs})"
        if squash(el.text):
            line += ": " + squash(el.text)
        lines.append(line)
        for child in el:
            walk(child, depth + 1)
            if squash(child.tail):
                lines.append("  " * (depth + 1) + "- " + squash(child.tail))

    walk(root, 0)
    return "\n".join(lines)


def _period(ctx):
    period = ctx.find(XBRLI + "period")
    if period is None:
        return ""
    instant = period.findtext(XBRLI + "instant")
    if instant:
        return "at " + instant.strip()
    start, end = period.findtext(XBRLI + "startDate"), period.findtext(XBRLI + "endDate")
    if start and end:
        return f"{start.strip()} to {end.strip()}"
    return "no fixed period" if period.find(XBRLI + "forever") is not None else ""


def _dimensions(ctx):
    dims = []
    for holder in (XBRLI + "segment", XBRLI + "scenario"):
        for part in ctx.iter(holder):
            for member in part:
                if member.tag == XBRLDI + "explicitMember":
                    dims.append(f"{words(member.get('dimension', ''))}: {words(squash(member.text))}")
                elif member.tag == XBRLDI + "typedMember":
                    value = squash(" ".join(member.itertext()))
                    dims.append(f"{words(member.get('dimension', ''))}: {value}")
                else:
                    dims.append(f"{words(member.tag)}: {squash(' '.join(member.itertext()))}")
    return dims


def _unit(unit):
    def measures(node):
        return " × ".join(local(squash(m.text)) for m in node.iter(XBRLI + "measure"))

    divide = unit.find(XBRLI + "divide")
    if divide is not None:
        num = divide.find(XBRLI + "unitNumerator")
        den = divide.find(XBRLI + "unitDenominator")
        return f"{measures(num)} / {measures(den)}" if num is not None and den is not None else ""
    return measures(unit)


def _value(fact):
    if fact.get(XSI_NIL) in ("true", "1"):
        return "(not reported)"
    text = "".join(fact.itertext())
    if "<" in text and ">" in text:
        # Text blocks carry escaped HTML, such as the notes to the accounts.
        from .extract import html_text

        text = html_text(text.encode())
    return text.strip()


def xbrl_text(root, prefixes=None):
    prefixes = prefixes or {}
    contexts = {ctx.get("id"): ctx for ctx in root.iter(XBRLI + "context")}
    units = {u.get("id"): _unit(u) for u in root.iter(XBRLI + "unit")}
    out = ["# XBRL report", ""]
    entities = OrderedDict()
    for ctx in contexts.values():
        ident = ctx.find(f"{XBRLI}entity/{XBRLI}identifier")
        if ident is not None and squash(ident.text):
            entities[squash(ident.text)] = ident.get("scheme", "")
    for ident, scheme in entities.items():
        out.append(f"Entity: {ident}" + (f" ({scheme})" if scheme else ""))
    for ref in root.iter(LINK + "schemaRef"):
        out.append(f"Taxonomy: {ref.get(XLINK + 'href', '')}")
    out.append("")

    # Group the facts by period and dimensions, in the order they first appear.
    groups = OrderedDict()
    texts = []
    for fact in root.iter():
        ref = fact.get("contextRef")
        if ref is None:
            continue
        ctx = contexts.get(ref)
        key = (_period(ctx), tuple(_dimensions(ctx))) if ctx is not None else (f"context {ref}", ())
        value = _value(fact)
        if len(value) > 300 or "\n" in value:
            texts.append((key, fact.tag, value))
            continue
        unit = units.get(fact.get("unitRef"), fact.get("unitRef") or "")
        groups.setdefault(key, []).append((fact.tag, value, unit))

    for (period, dims), facts in groups.items():
        title = period or "Facts"
        out.append(f"## {title}" + (f" — {'; '.join(dims)}" if dims else ""))
        out.append("")
        out.append("| Item | Value | Unit | Concept |")
        out.append("| --- | --- | --- | --- |")
        for tag, value, unit in facts:
            uri, _, name = tag[1:].partition("}") if tag.startswith("{") else ("", "", tag)
            prefix_name = f"{prefixes[uri]}:{name}" if uri in prefixes else name
            out.append(f"| {cell(words(tag))} | {cell(value)} | {cell(unit)} | `{prefix_name}` |")
        out.append("")

    if texts:
        out.append("## Text")
        out.append("")
        for (period, dims), tag, value in texts:
            where = "; ".join([period, *dims]) if period else "; ".join(dims)
            label = words(tag) + (f" ({where})" if where else "")
            out.append(f"### {label}")
            out.append("")
            out.append(value)
            out.append("")

    if not groups and not texts:
        out.append("The filing reports no values.")
    return "\n".join(out).strip()
