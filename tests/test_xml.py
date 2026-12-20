"""XML documents of any vocabulary are read, and XBRL filings come out as tables of values."""

import pytest

from mace.errors import MaceError
from mace.extract import extract

XBRL = """<?xml version="1.0" encoding="ISO-8859-1"?>
<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance"
  xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"
  xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:xbrldi="http://www.xbrl.org/2006/xbrldi"
  xmlns:itcc-ci="http://www.infocamere.it/itnn/fr/itcc/ci/2018-11-04"
  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <link:schemaRef xlink:type="simple" xlink:href="itcc-ci-2018-11-04.xsd"/>
  <xbrli:context id="i_2025">
    <xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier></xbrli:entity>
    <xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period>
  </xbrli:context>
  <xbrli:context id="d_2025">
    <xbrli:entity><xbrli:identifier scheme="http://www.infocamere.it">01234567890</xbrli:identifier>
      <xbrli:segment><xbrldi:explicitMember dimension="itcc-ci:TipoAzioniDimension">itcc-ci:AzioniOrdinarieMember</xbrldi:explicitMember></xbrli:segment>
    </xbrli:entity>
    <xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period>
  </xbrli:context>
  <xbrli:unit id="eur"><xbrli:measure>iso4217:EUR</xbrli:measure></xbrli:unit>
  <itcc-ci:TotaleAttivo contextRef="i_2025" unitRef="eur" decimals="0">1234567</itcc-ci:TotaleAttivo>
  <itcc-ci:UtilePerditaEsercizio contextRef="d_2025" unitRef="eur" decimals="0">-4200</itcc-ci:UtilePerditaEsercizio>
  <itcc-ci:DenominazioneSocieta contextRef="i_2025">Societ\xe0 Esempio S.r.l. | Milano</itcc-ci:DenominazioneSocieta>
  <itcc-ci:Debiti contextRef="i_2025" unitRef="eur" xsi:nil="true"/>
  <itcc-ci:NotaIntegrativa contextRef="d_2025">&lt;p&gt;I criteri di valutazione sono invariati rispetto all'esercizio precedente, come richiesto dall'articolo 2426 del codice civile, e si applicano a tutte le voci di bilancio senza eccezioni.&lt;/p&gt;&lt;p&gt;Seconda parte.&lt;/p&gt;</itcc-ci:NotaIntegrativa>
</xbrli:xbrl>
""".encode("latin-1")


async def test_xbrl_filing_reads_as_tables_of_values():
    text = (await extract(XBRL, "BilancioVARIXBRL.xbrl"))["text"]
    assert "Entity: 01234567890 (http://www.infocamere.it)" in text
    assert "Taxonomy: itcc-ci-2018-11-04.xsd" in text
    assert "## at 2025-12-31" in text
    assert "| Totale attivo | 1234567 | EUR | `itcc-ci:TotaleAttivo` |" in text
    assert "## 2025-01-01 to 2025-12-31 — Tipo azioni dimension: Azioni ordinarie member" in text
    assert "| Utile perdita esercizio | -4200 | EUR |" in text
    # The declared encoding is honoured, and a pipe inside a value cannot break the table.
    assert "Società Esempio S.r.l. \\| Milano" in text
    assert "| Debiti | (not reported) | EUR |" in text
    # The notes arrive as escaped HTML and read as prose under their own heading.
    assert (
        "### Nota integrativa (2025-01-01 to 2025-12-31; Tipo azioni dimension: Azioni ordinarie member)"
        in text
    )
    assert "I criteri di valutazione" in text and "<p>" not in text


@pytest.mark.parametrize(
    ("name", "mime", "data", "expected"),
    [
        (
            "feed.rss",
            "",
            b'<rss version="2.0"><channel><title>Release notes</title><item><title>MACE 0.3.1</title></item></channel></rss>',
            "- **title**: MACE 0.3.1",
        ),
        (
            "route.gpx",
            "",
            b'<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1"><wpt lat="45.46" lon="9.19"><name>Duomo</name></wpt></gpx>',
            "- **wpt** (lat=45.46, lon=9.19)",
        ),
        # An XML vocabulary MACE has no name for is recognised by its content or its type.
        (
            "export.unknownext",
            "",
            b"<?xml version='1.0'?><records><r id='7'>alpha</r></records>",
            "(id=7): alpha",
        ),
        ("data.bin", "application/vnd.custom+xml", b"<records><r>beta</r></records>", "- **r**: beta"),
    ],
)
async def test_any_xml_vocabulary_reads_as_an_outline(name, mime, data, expected):
    assert expected in (await extract(data, name, mime))["text"]


async def test_html_is_not_mistaken_for_xml_and_bad_xml_says_why():
    with pytest.raises(MaceError) as err:
        await extract(b"<!doctype html><html><p>hi</p></html>", "page.unknownext")
    assert err.value.code == "UNSUPPORTED_FORMAT"
    with pytest.raises(MaceError) as err:
        await extract(b"<a><b></a>", "broken.xml")
    assert "This XML is not well-formed: mismatched tag at line 1" in str(err.value)
    with pytest.raises(MaceError) as err:
        await extract(b'<!DOCTYPE x [<!ENTITY e "boom">]><x>&e;</x>', "entities.xbrl")
    assert "refuses to expand" in str(err.value)


async def test_filing_that_declares_utf8_but_uses_windows_1252_is_read_with_a_warning():
    # As Infocamere filings do: a UTF-8 declaration, then a curly apostrophe saved as one byte.
    data = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:itcc-ci="http://www.infocamere.it/itnn/fr/itcc/ci/2018-11-04">'
        b'<context id="c"><entity><identifier scheme="s">1</identifier></entity>'
        b"<period><instant>2024-12-31</instant></period>"
        b"<scenario><itcc-ci:scen>itcc-ci:depositato</itcc-ci:scen></scenario></context>"
        b'<itcc-ci:DichiarazioneConformita contextRef="c">dell\x92art. 2086 c.c.</itcc-ci:DichiarazioneConformita>'
        b"</xbrl>"
    )
    result = await extract(data, "Bilancio.xbrl")
    assert "dell\u2019art. 2086 c.c." in result["text"]
    assert "## at 2024-12-31 \u2014 Scen: Depositato" in result["text"]
    assert any("read as Windows-1252" in w for w in result["warnings"])
