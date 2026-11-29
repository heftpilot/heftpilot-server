"""Step 5 of entwurf-themen.md: wastebasket for entries and drafts, the
list of drafts per class with the decided ones folded, someone else's draft
taken over in the browser (both authors)."""
import pytest
from sqlalchemy import select

from heftpilot_server import entwuerfe, konten
from heftpilot_server.models import Dokument, DokumentVersion, Entwurf

from test_entwuerfe import NEU, k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als, archiv  # noqa: F401


def _browser(post, mail=MAIL):
    c = neuer_browser()
    anmelden_als(c, post, mail)
    return c


def test_entwurf_in_den_papierkorb_und_zurueck(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    c = _browser(post)
    csrf = c.cookies["hp_csrf"]
    r = c.post(f"/konto/entwuerfe/{e.id}/loeschen", data={"csrf": csrf})
    assert "Häkchen" in r.text and e.geloescht is None
    r = c.post(f"/konto/entwuerfe/{e.id}/loeschen", data={"csrf": csrf, "bestaetigt": "ja"})
    s.refresh(e)
    assert e.geloescht is not None and e.status == "offen" and "Im Papierkorb" in r.text
    # gone from the list and the work, not approvable
    assert "vokabeln-s02" not in c.get("/konto/entwuerfe/").text.split("Papierkorb")[0]
    assert entwuerfe.liste(s, pid(s)) == []
    with pytest.raises(entwuerfe.EntwurfFehler, match="Papierkorb"):
        entwuerfe.freigeben(s, pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    # saving the same file again makes a new draft, the deleted one stays
    neu, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    assert neu.id != e.id
    s.commit()
    korb = c.get(f"/konto/entwuerfe/papierkorb?klasse={KLASSE}").text
    # by its title, the file small behind it (27.11.2026)
    assert "Entwurf „Schule“" in korb and "englisch/vokabeln-s02.md" in korb
    r = c.post("/konto/entwuerfe/papierkorb", data={"csrf": csrf, "klasse": KLASSE,
                                                    "was": f"entwurf:{e.id}",
                                                    "aktion": "zurueck"})
    s.refresh(e)
    assert e.geloescht is None and "wieder in der Liste" in r.text
    # for good only with the tick, only from the wastebasket
    entwuerfe.entwurf_loeschen(s, pid(s), e)
    s.commit()
    daten = {"csrf": csrf, "klasse": KLASSE, "was": f"entwurf:{e.id}", "aktion": "endgueltig"}
    assert "Häkchen" in c.post("/konto/entwuerfe/papierkorb", data=daten).text
    r = c.post("/konto/entwuerfe/papierkorb", data={**daten, "bestaetigt": "ja"})
    assert "endgültig gelöscht" in r.text
    s.expire_all()
    assert s.get(Entwurf, e.id) is None and s.get(Entwurf, neu.id) is not None
    with pytest.raises(entwuerfe.EntwurfFehler, match="Nur Entwürfe im Papierkorb"):
        entwuerfe.endgueltig_loeschen(s, pid(s), neu)


def test_eintrag_endgueltig_loeschen(app_mit_konto, k, inhalte, post, tmp_path):
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    leer = tmp_path / "kein-repo"
    leer.mkdir()
    e, _ = entwuerfe.speichern(s, pid(s), k, leer, "englisch/vokabeln-s02.md", NEU)
    entwuerfe.freigeben(s, pid(s), e, leer, ohne_scan_bestaetigt=True)
    s.commit()
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    # only from the wastebasket
    with pytest.raises(entwuerfe.EntwurfFehler, match="Papierkorb"):
        entwuerfe.endgueltig_loeschen(s, pid(s), d)
    entwuerfe.sichtbarkeit(s, pid(s), d, False)
    s.commit()
    c = _browser(post)
    korb = c.get(f"/konto/entwuerfe/papierkorb?klasse={KLASSE}").text
    assert "Schule" in korb and "wieder in die App" in korb
    did = d.id
    r = c.post("/konto/entwuerfe/papierkorb", data={
        "csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "was": f"eintrag:{did}",
        "aktion": "endgueltig", "bestaetigt": "ja"})
    assert "„Schule“ ist endgültig gelöscht" in r.text
    s.expire_all()
    assert s.get(Dokument, did) is None and s.get(DokumentVersion, (did, 1)) is None
    # the approved draft stays (its history)
    assert s.get(Entwurf, e.id).status == "freigegeben"


def test_eintrag_einer_git_klasse_nur_im_repo_loeschen(app_mit_konto, k):
    s = app_mit_konto
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id))
    entwuerfe.sichtbarkeit(s, pid(s), d, False)
    with pytest.raises(entwuerfe.EntwurfFehler, match="Git-Repo"):
        entwuerfe.endgueltig_loeschen(s, pid(s), d)


def test_entwuerfe_je_klasse_offene_oben(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    offen, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    weg, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s03.md",
                                 NEU.replace("heftseite: 2", "heftseite: 3"))
    entwuerfe.verwerfen(s, pid(s), weg)
    s.commit()
    seite = _browser(post).get("/konto/entwuerfe/").text
    oben, unten = seite.split("Freigegeben und verworfen")
    assert "vokabeln-s02" in oben and "vokabeln-s03" in unten
    # the wastebasket next to the name of its class, not next to the next class
    assert f"papierkorb?klasse={KLASSE}" in oben.split("vokabeln-s02")[0]


def test_fremden_entwurf_uebernehmen(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    konten.anlegen(s, ANDERE_MAIL, "Zweiter Moderator", KLASSE)
    konten.moderator(s, ANDERE_MAIL, KLASSE)
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    zweiter = _browser(post, ANDERE_MAIL)
    r = zweiter.get(f"/konto/bearbeiten/?klasse={KLASSE}&entwurf={e.id}")
    assert "übernimmst du ihn" in r.text and f'name="entwurf" value="{e.id}"' in r.text
    r = zweiter.post("/konto/bearbeiten/", data={
        "csrf": zweiter.cookies["hp_csrf"], "klasse": KLASSE, "pfad": e.pfad, "neu": "ja",
        "markdown": NEU.replace("pupil", "teacher"), "entwurf": str(e.id),
        "aktion": "speichern"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(str(e.id))
    s.expire_all()
    e = s.get(Entwurf, e.id)
    assert "teacher" in e.markdown and len(s.scalars(select(Entwurf)).all()) == 1
    assert entwuerfe.autoren(e) == [pid(s), pid(s, ANDERE_MAIL)]
    # both wrote it: neither approves without the confirmation
    assert entwuerfe.ohne_zweite_pruefung(s, pid(s), e)
    assert entwuerfe.ohne_zweite_pruefung(s, pid(s, ANDERE_MAIL), e)
    seite = zweiter.get(f"/konto/entwuerfe/{e.id}").text
    assert "Selbst freigeben (beim Eintrag vermerkt)" in seite and "Zweiter Moderator" in seite
    assert "ein anderer Moderator" in seite                    # friendlier (27.11.2026)
    # another open draft of the same file: a hint
    entwuerfe.speichern(s, pid(s, ANDERE_MAIL), k, inhalte, e.pfad, NEU)
    neu = s.scalars(select(Entwurf).order_by(Entwurf.erstellt.desc())).first()
    assert neu.id != e.id and any("noch einen offenen Entwurf" in h for h in neu.hinweise)
