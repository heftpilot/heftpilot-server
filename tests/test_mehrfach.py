"""Format 10 (entwurf-app-gliederung.md, S4): cards with several right
answers – `R:` instead of `A:`, `X:` with the wrong ones."""
import json
import zipfile

import heftpilot_format as fmt
from sqlalchemy import select

from heftpilot_server.importer import importieren
from heftpilot_server.models import Karte
from heftpilot_server.pakete import bauen

KOPF = ("---\nfach: biologie\nart: eintrag\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5c\n"
        "datum: 2026-10-06\ntitel: Verdauung\n---\n\n# Verdauung\n\nText.\n\n## Karten\n\n")
GUT = ("- F: Welche Organe gehören zum Verdauungssystem?\n  id: verdauung-organe\n"
       "  R: Mund | Magen | Dünndarm\n  X: Lunge | Herz\n")


def _pruefen(inhalte, karten):
    d = inhalte / "2026-27" / "5" / "5c" / "biologie"
    d.mkdir(exist_ok=True)
    (d / "2026-10-06-verdauung.md").write_text(KOPF + karten, encoding="utf-8")
    b = fmt.Bericht(inhalte)
    return fmt.repo_lesen(inhalte, b), b


def test_mehrere_richtige(inhalte, tmp_path):
    eintraege, b = _pruefen(inhalte, GUT)
    assert b.fehler == []
    e = next(x for x in eintraege if x["kopf"].get("titel") == "Verdauung")
    frage, antwort, _, kid, pruefung = e["karten"][0]
    assert antwort == "Mund, Magen, Dünndarm" and kid == "verdauung-organe"
    assert pruefung == {"falsch": ["Lunge", "Herz"], "richtig": ["Mund", "Magen", "Dünndarm"]}
    fmt.pakete_bauen(inhalte, eintraege, tmp_path, b)
    with zipfile.ZipFile(tmp_path / "2026-27" / "5c" / "heftpilot-import.zip") as z:
        liste = json.loads(z.read("biologie-2026-10-06.json"))
    w = liste["words"][0]
    # older apps show a normal card (the right ones joined)
    assert w["definition"] == "Mund, Magen, Dünndarm"
    assert w["richtig"] == ["Mund", "Magen", "Dünndarm"] and w["falsch"] == ["Lunge", "Herz"]


def test_fehler(inhalte):
    faelle = {
        "  R: Mund\n  X: Herz\n": "mindestens zwei richtige",
        "  R: Mund | Magen\n": "braucht X:",
        "  R: Mund | Magen\n  X: Magen\n": "X: enthält eine richtige",
        "  R: [Mund] | Magen\n  X: Herz\n": "ohne Lücken",
        "  A: Mund\n  R: Mund | Magen\n": "entweder A: oder R:",
    }
    for zeilen, meldung in faelle.items():
        _, b = _pruefen(inhalte, "- F: Welche?\n  id: welche\n" + zeilen)
        assert any(meldung in f for f in b.fehler), (zeilen, b.fehler)


def test_aus_der_datenbank_gleich(s, inhalte, tmp_path):
    _pruefen(inhalte, GUT)
    importieren(s, inhalte)
    c = s.scalar(select(Karte).where(Karte.schluessel == "verdauung-organe"))
    assert c.typ == "mehrfach" and c.extra["richtig"] == ["Mund", "Magen", "Dünndarm"]
    ordner = bauen(s, "gap-2026-27-5c", inhalte, tmp_path)
    with zipfile.ZipFile(ordner / "heftpilot-import.zip") as z:
        w = json.loads(z.read("biologie-2026-10-06.json"))["words"][0]
    assert w["richtig"] == ["Mund", "Magen", "Dünndarm"]
