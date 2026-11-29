"""Step 3: topics of a notebook – numbered like chapters (natural order),
Format 9 header, created on import, notebook page by topic, assign ticked
rows, prompt and approval page know them."""
from sqlalchemy import select

from heftpilot_server import entwuerfe, mcp_dienst, pakete, themen
from heftpilot_server.models import Klasse, Person, Thema

from test_entwuerfe import NEU
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, seiten_von, zuordnen  # noqa: F401


def test_natuerliche_reihenfolge():
    liste = [Thema(nummer=n, name=n or "ohne") for n in ("1.10", "IX", "1.2", None, "IV", "2")]
    assert [t.nummer for t in sorted(liste, key=themen.sortierung)] == \
        ["1.2", "1.10", "2", "IV", "IX", None]
    assert themen.anzeige(Thema(nummer="I.5", name="Römische Zahlzeichen")) == \
        "I.5 Römische Zahlzeichen"


def _klasse_db(s, tmp_path):
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"
    s.commit()
    leer = tmp_path / "kein-repo"
    leer.mkdir(exist_ok=True)
    return k, leer


def test_kopf_import_export_und_freigabeseite(moderator, app_mit_konto, tmp_path):
    s, c = app_mit_konto, moderator
    k, leer = _klasse_db(s, tmp_path)
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    falsch = NEU.replace("heftseite: 2", "heftseite: 2\nthemanummer: Unit eins")
    p = entwuerfe.pruefen(s, k, leer, "englisch/vokabeln-s02.md", falsch)
    assert any("themanummer:" in f for f in p["fehler"])
    text = NEU.replace("heftseite: 2", "heftseite: 2\nthemanummer: 1\nthema: Unit 1 – Hello")
    e, _ = entwuerfe.speichern(s, pid, k, leer, "englisch/vokabeln-s02.md", text)
    assert "Neues Thema „1 Unit 1 – Hello“" in c.get(f"/konto/entwuerfe/{e.id}").text
    entwuerfe.freigeben(s, pid, e, leer, ohne_scan_bestaetigt=True)
    s.commit()
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    assert themen.anzeige(d.thema) == "1 Unit 1 – Hello"
    kopf = pakete.kopf(d)
    assert (kopf["themanummer"], kopf["thema"]) == ("1", "Unit 1 – Hello")
    # same number in the same notebook: the same topic, its name from the newest file
    t2 = themen.finden_oder_anlegen(s, d.thema.heft, "1", "Unit 1 – Hello and welcome")
    assert t2.id == d.thema_id and t2.name == "Unit 1 – Hello and welcome"


def test_heftseite_nach_themen(moderator, app_mit_konto, tmp_path):
    s, c = app_mit_konto, moderator
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    hochladen(c, [("s1.jpg", jpg(heftseite(1)))])                       # Englisch, Vokabelheft
    from heftpilot_server.models import Original
    o = s.scalar(select(Original))
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="1")                                            # vokabeln-s01 exists
    h = o.heft
    url = f"/konto/scans/hefte/{h.id}"
    daten = {"csrf": c.cookies["hp_csrf"]}
    r = c.post(f"{url}/thema", data={**daten, "aktion": "anlegen", "nummer": "I.5",
                                     "name": "Begrüßung"})
    assert "Thema „I.5 Begrüßung“ angelegt" in r.text
    t = s.scalar(select(Thema).where(Thema.heft_id == h.id))
    assert c.post(f"{url}/thema", data={**daten, "aktion": "anlegen", "nummer": "I.5",
                                        "name": "Doppelt"}).status_code == 400
    # assign the ticked row: its entry goes into the topic
    r = c.post(f"{url}/thema-zuweisen", data={**daten, f"zeile_{x.id}": "ja",
                                              "ziel_thema": str(t.id)})
    assert "jetzt in „I.5 Begrüßung“" in r.text
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s01.md")
    s.refresh(d)
    assert d.thema_id == t.id
    seite = c.get(url).text
    assert 'id="thema-' in seite and "I.5 Begrüßung" in seite
    # not empty: not deleted; renamed; prompt names the topics
    r = c.post(f"{url}/thema", data={**daten, "aktion": "loeschen", "thema": str(t.id)})
    assert r.status_code == 400 and "noch Einträge" in r.text
    r = c.post(f"{url}/thema", data={**daten, "aktion": "aendern", "thema": str(t.id),
                                     "nummer": "1", "name": "Hello"})
    assert "heißt jetzt „1 Hello“" in r.text
    editor = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1").text
    assert "Themen, die es in diesem Heft schon gibt" in editor and "1 Hello" in editor
    info = mcp_dienst.heftstelle_info(s, pid, KLASSE, "englisch", heftseite=1)
    assert info["themen"] == [{"themanummer": "1", "thema": "Hello"}]
    # out of the topic, then the empty topic goes
    c.post(f"{url}/thema-zuweisen", data={**daten, f"zeile_{x.id}": "ja", "ziel_thema": "ohne"})
    r = c.post(f"{url}/thema", data={**daten, "aktion": "loeschen", "thema": str(t.id)})
    assert "gelöscht" in r.text and s.scalar(select(Thema)) is None


def test_thema_bleibt_beim_bearbeiten(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s01.md")
    from heftpilot_server.models import Heft
    h = Heft(klasse_id=k.id, fach_id="englisch", nummer=1, name="Vokabelheft", ordnung="seite")
    s.add(h)
    s.flush()
    t = themen.anlegen(s, pid, h, "1", "Unit 1")
    themen.zuweisen(s, pid, [d], t)
    s.commit()
    # editor and MCP show the header with the topic – a later change keeps it
    text = entwuerfe.text_von(s, d)
    assert "themanummer: 1\nthema: Unit 1\ntitel:" in text
    assert "thema: Unit 1" in mcp_dienst.eintrag_text(s, pid, KLASSE, "englisch/vokabeln-s01.md")
    (eintrag,) = [e for e in mcp_dienst.eintraege_liste(s, pid, KLASSE, "englisch")
                  if e["pfad"] == "englisch/vokabeln-s01.md"]
    assert eintrag["thema"] == "Unit 1" and eintrag["themanummer"] == "1"
    editor = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad=englisch/vokabeln-s01.md").text
    assert "thema: Unit 1" in editor
