"""Entries and open drafts follow their photos when those are placed
elsewhere or move into another notebook; split entries stay and are named."""
from datetime import date

from sqlalchemy import select

from heftpilot_server import entwuerfe, seiten, themen
from heftpilot_server.models import Dokument, Entwurf, Heft, Klasse, Original, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, seiten_von, zuordnen  # noqa: F401


def _eintrag(s, k, fach, datum):
    d = Dokument(klasse_id=k.id, fach_id=fach, schluessel=f"{fach}/{datum}-x", titel="X",
                 art="eintrag", datum=datum, heft=1, rumpf_markdown="",
                 inhalt_sha256="0" * 64, version=1)
    s.add(d)
    s.flush()
    return d


def test_eintrag_und_entwurf_folgen_den_fotos(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    hochladen(c, [("m.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    o = s.scalar(select(Original))
    (x,) = seiten_von(s, o)
    zuordnen(c, x, datum="2026-10-05")
    d = _eintrag(s, k, "mathe", date(2026, 10, 5))
    t = themen.anlegen(s, pid, o.heft, "1.4", "Runden")
    themen.zuweisen(s, pid, [d], t)
    seiten.verbinden(s, d, [x])
    e = Entwurf(klasse_id=k.id, pfad="mathe/neu.md", status="offen", scans=[str(o.id)],
                markdown="---\nfach: mathe\nart: eintrag\ndatum: 2026-10-05\ntitel: Neu\n---\n",
                erstellt_von=pid, erstellt=o.hochgeladen, geaendert=o.hochgeladen)
    s.add(e)
    s.commit()
    # placed at another date: entry and draft follow, the topic stays (same notebook)
    zuordnen(c, x, datum="2026-10-06")
    s.refresh(d), s.refresh(e)
    assert d.datum == date(2026, 10, 6) and d.thema_id == t.id
    assert "datum: 2026-10-06" in e.markdown
    # into another notebook: the entry follows, without its topic
    c.post("/konto/scans/hefte", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "mathe", "name": "Hefter", "ordnung": "datum"})
    hefter = s.scalar(select(Heft).where(Heft.name == "Hefter"))
    c.post(f"/konto/scans/{o.id}/heft", data={"csrf": c.cookies["hp_csrf"],
                                              "heft": str(hefter.id)})
    s.refresh(d), s.refresh(e)
    assert d.heft == hefter.nummer and d.thema_id is None
    assert f"heft: {hefter.nummer}" in e.markdown


def test_geteilter_eintrag_bleibt_und_wird_genannt(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    hochladen(c, [("a.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    a = s.scalar(select(Original))
    hochladen(c, [("b.jpg", jpg(heftseite(4)))], heft=str(a.heft_id))
    b = s.scalar(select(Original).where(Original.id != a.id))
    (xa,), (xb,) = seiten_von(s, a), seiten_von(s, b)
    zuordnen(c, xa, datum="2026-10-05")
    zuordnen(c, xb, datum="2026-10-05")
    d = _eintrag(s, k, "mathe", date(2026, 10, 5))
    seiten.verbinden(s, d, [xa, xb])
    s.commit()
    zuordnen(c, xb, datum="2026-10-07")                  # only one of its two photos
    s.refresh(d)
    assert d.datum == date(2026, 10, 5)                  # stays: photos in two places
    assert entwuerfe.dokument_zu(s, k, d.schluessel + ".md") is not None


def test_teile_und_fotoreihenfolge_gleich(moderator, app_mit_konto):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    hochladen(c, [("a.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    a = s.scalar(select(Original))
    hochladen(c, [("b.jpg", jpg(heftseite(4)))], heft=str(a.heft_id))
    b = s.scalar(select(Original).where(Original.id != a.id))
    (xa,), (xb,) = seiten_von(s, a), seiten_von(s, b)
    zuordnen(c, xa, datum="2026-10-05", teil="1")
    zuordnen(c, xb, datum="2026-10-05", teil="2")
    d = _eintrag(s, k, "mathe", date(2026, 10, 5))
    seiten.verbinden(s, d, [xa, xb])
    s.commit()
    # part changed on the scan page → the entry's photos follow
    c.post(f"/konto/scans/seite/{xb.id}/teil", data={"csrf": c.cookies["hp_csrf"], "teil": "1"})
    assert [x.id for x in seiten.seiten_des_eintrags(s, d)] == [xb.id, xa.id]
    # photos ordered at the entry → the parts follow
    seiten.fotos_ordnen(s, d, [xa, xb])
    s.commit()
    s.refresh(xa), s.refresh(xb)
    assert (xa.teil, xb.teil) == (1, 2)
