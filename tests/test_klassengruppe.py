"""The lasting class (Klassengruppe, 19a M4a.0): roles hold for all school
years of a class; a new school year without a group gets its own."""
from sqlalchemy import select

from heftpilot_server import konten, rollen, scans
from heftpilot_server.models import Klasse, Klassengruppe, Rollenzuweisung

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als


def test_neue_klasse_bekommt_eigene_gruppe(app_mit_konto):
    s = app_mit_konto
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert k.gruppe.kennung == KLASSE and k.gruppe.schule.kuerzel == "gap"
    neu = Klasse(ordner="gap-2026-27-5b", schuljahr="2026/27", jahrgang=5, name="5b")
    s.add(neu)
    s.commit()
    assert neu.gruppe.kennung == "gap-2026-27-5b" and neu.gruppe_id != k.gruppe_id


def test_rollen_gelten_im_naechsten_schuljahr(app_mit_konto, post):
    # the 6c of 2027/28 continues the 5c: same group, the family reads it,
    # the moderator moderates it – without anybody being added again
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    k5 = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k6 = Klasse(ordner="gap-2027-28-6c", schuljahr="2027/28", jahrgang=6, name="6c",
                schule=k5.schule, gruppe=k5.gruppe)
    s.add(k6)
    s.commit()
    eintrag = next(e for e in konten.liste(s) if e.mail == MAIL)
    p = s.scalar(select(Rollenzuweisung.person_id).where(Rollenzuweisung.rolle == "moderator"))
    assert rollen.rollen(s, p, k6.id) == {"eltern", "moderator"}
    assert scans.ist_moderator(s, p, k6.id) and scans.darf_hochladen(s, p, k6.id)
    assert [k.ordner for k in rollen.klassen(s, p, "eltern")] == [KLASSE, "gap-2027-28-6c"]
    assert "gap-2027-28-6c (Eltern)" in eintrag.klassen
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert c.get("/konto/lesen/gap-2027-28-6c/").status_code == 200
    assert "Klasse 6c" in c.get("/konto/").text
    assert s.scalar(select(Klassengruppe).where(Klassengruppe.kennung == KLASSE)) is k5.gruppe
    assert s.scalar(select(Klassengruppe).where(Klassengruppe.kennung == "gap-2027-28-6c")) is None
