"""Step 2: the fixed link between an entry and its photos – set on
approval, „stimmt so“, „erledigt“ through it, migration for old entries,
deleting a scan keeps the entry."""
import importlib.util

from sqlalchemy import select

from heftpilot_server import entwuerfe, scans, seiten
from heftpilot_server.models import DokumentSeite, Klasse, Original, Person

from test_entwuerfe import NEU
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, seiten_von, zuordnen  # noqa: F401


def _neueste(s):
    return s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))


def _migration():
    pfad = ("src/heftpilot_server/migrationen/versions/0019_dokument_seite.py")
    spec = importlib.util.spec_from_file_location("m0019", pfad)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_verbindung_freigabe_stimmt_so_loeschen(moderator, app_mit_konto, archiv, tmp_path):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"
    s.commit()
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    leer = tmp_path / "kein-repo"
    leer.mkdir()
    hochladen(c, [("s2.jpg", jpg(heftseite(2)))])                     # Englisch, Vokabelheft
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="2")
    e, _ = entwuerfe.speichern(s, pid, k, leer, "englisch/vokabeln-s02.md", NEU, [str(o.id)])
    entwuerfe.freigeben(s, pid, e, leer, selbst_bestaetigt=True)
    s.commit()
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    assert seiten.seiten_des_eintrags(s, d) == [x]                 # linked on approval
    (aufgabe,) = entwuerfe.arbeitsliste(s, k)
    assert aufgabe.stand == "erledigt"

    # a new photo of the same page: vergleichen → „stimmt so“ → erledigt
    hochladen(c, [("s2b.jpg", jpg(heftseite(9)))], heft=str(o.heft_id))
    neu = _neueste(s)
    (y,) = seiten_von(s, neu)
    zuordnen(c, y, seite="2")
    (aufgabe,) = entwuerfe.arbeitsliste(s, k)
    assert aufgabe.stand == "vergleichen" and aufgabe.abschrift.id == d.id
    heft = c.get(f"/konto/scans/hefte/{o.heft_id}").text
    assert "stimmt so" in heft
    r = c.post("/konto/scans/stimmt-so", data={"csrf": c.cookies["hp_csrf"], "seite": str(y.id)})
    assert "gehören jetzt zu" in r.text
    (aufgabe,) = entwuerfe.arbeitsliste(s, k)
    assert aufgabe.stand == "erledigt"
    assert [z.id for z in seiten.seiten_des_eintrags(s, d)] == [x.id, y.id]
    assert entwuerfe.scans_des_eintrags(s, k, d) == [str(o.id), str(neu.id)]

    # deleting a scan: the entry stays, only the link goes
    scans.loeschen(s, archiv, pid, neu)
    s.commit()
    assert entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md") is not None
    assert [z.id for z in seiten.seiten_des_eintrags(s, d)] == [x.id]


def test_migration_verbindet_bestehende(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    hochladen(c, [("s1.jpg", jpg(heftseite(1)))])                     # Englisch, Vokabelheft
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="1")                                          # vokabeln-s01 exists
    for z in s.scalars(select(DokumentSeite)):
        s.delete(z)
    s.commit()
    n = _migration().verbinden(s.connection())
    s.commit()
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s01.md")
    assert n >= 1 and seiten.seiten_des_eintrags(s, d) == [x]


def test_migration_zwei_eintraege_und_datum_im_seitenheft(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    # one Geographie page of 1.10. with the existing entry, plus a second entry that day
    from heftpilot_server.models import Dokument, Entwurf
    alt = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                          Dokument.fach_id == "geographie"))
    zweiter = Dokument(klasse_id=k.id, fach_id="geographie", schluessel="geographie/zweiter",
                       titel="Zweiter", art="eintrag", datum=alt.datum, heft=1,
                       rumpf_markdown="", inhalt_sha256="0" * 64, version=1)
    s.add(zweiter)
    hochladen(c, [("g.jpg", jpg(heftseite(4)))], heft="neu:geographie")
    g = _neueste(s)
    (xg,) = seiten_von(s, g)
    zuordnen(c, xg, datum=alt.datum.isoformat())
    # a dated entry whose scan lies in a notebook by page (no spot fits)
    hochladen(c, [("e.pdf", __import__("test_seiten").pdf_aus(heftseite(5), heftseite(6)))])
    e_scan = _neueste(s)
    e1, e2 = seiten_von(s, e_scan)
    zuordnen(c, e1, seite="7")
    zuordnen(c, e2, seite="7", teil="2")
    e2.ohne_abschrift = "kein_lernstoff"
    datiert = Dokument(klasse_id=k.id, fach_id="englisch", schluessel="englisch/datiert",
                       titel="Datiert", art="eintrag", datum=alt.datum, heft=e_scan.heft.nummer,
                       rumpf_markdown="", inhalt_sha256="0" * 64, version=1)
    s.add(datiert)
    s.add(Entwurf(klasse_id=k.id, pfad="englisch/datiert.md", markdown="x", status="freigegeben",
                  scans=[str(e_scan.id)], erstellt_von=pid, erstellt=g.hochgeladen,
                  geaendert=g.hochgeladen))
    for z in s.scalars(select(DokumentSeite)):
        s.delete(z)
    s.commit()
    _migration().verbinden(s.connection())
    s.commit()
    assert seiten.seiten_des_eintrags(s, alt) == [xg]
    assert seiten.seiten_des_eintrags(s, zweiter) == [xg]          # both entries of the page
    assert seiten.seiten_des_eintrags(s, datiert) == [e1]          # without the marked page


def test_abschrift_bevorzugt_den_eintrag_der_stelle(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    from heftpilot_server.models import Dokument
    hochladen(c, [("m.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    o = _neueste(s)
    (x,) = seiten_von(s, o)
    zuordnen(c, x, datum="2026-10-06")
    from datetime import date
    falsch = Dokument(klasse_id=k.id, fach_id="mathe", schluessel="mathe/2026-10-05-a",
                      titel="A", art="eintrag", datum=date(2026, 10, 5), heft=1,
                      rumpf_markdown="", inhalt_sha256="0" * 64, version=1)
    richtig = Dokument(klasse_id=k.id, fach_id="mathe", schluessel="mathe/2026-10-06-b",
                       titel="B", art="eintrag", datum=date(2026, 10, 6), heft=1,
                       rumpf_markdown="", inhalt_sha256="0" * 64, version=1)
    s.add_all([falsch, richtig])
    s.flush()
    seiten.verbinden(s, falsch, [x])                 # linked by mistake as well
    seiten.verbinden(s, richtig, [x])
    s.commit()
    assert seiten.abschrift(s, o.heft, x.heftstelle).id == richtig.id
