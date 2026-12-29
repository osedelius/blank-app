"""Säker XML-läsning och schemakontroll."""
from functools import lru_cache
from pathlib import Path

from lxml import etree

from .regler import Fel

SCHEMA = Path(__file__).parent / "schema"
MAX_BYTE = 100_000_000


def las(xml: bytes) -> etree._Element:
    """Läser XML utan entiteter, DTD eller nätåtkomst."""
    if len(xml) > MAX_BYTE:
        raise Fel("Filen är för stor.")
    tolk = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False,
                           remove_comments=True, remove_pis=True)
    try:
        rot = etree.fromstring(xml, tolk)
    except (etree.XMLSyntaxError, ValueError):
        raise Fel("Filen är ingen giltig XML-fil.") from None
    if rot.getroottree().docinfo.internalDTD is not None:
        raise Fel("Filen innehåller en DTD, vilket inte är tillåtet.")
    return rot


@lru_cache
def _schema(namn: str) -> etree.XMLSchema:
    return etree.XMLSchema(etree.parse(str(SCHEMA / namn)))


def kontrollera(rot, namn: str, standard: str) -> None:
    s = _schema(namn)
    if not s.validate(rot):
        fel = [f"Rad {e.line}: {e.message}" for e in s.error_log][:5]
        raise Fel(f"Filen följer inte {standard}. " + " ".join(fel))
