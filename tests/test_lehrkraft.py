"""Teachers and class teacher (plan step 20, entwurf-lehrkraft.md): invited
by a moderator with subjects, read only their subjects, approve, edit and
lock there (own material at once), see the scans of their subjects without
who uploaded them unless switched off, get mails for their subjects; the
class teacher reads everything and has an overview."""
import re

import pytest
from sqlalchemy import select

from heftpilot_server import benachrichtigung, entwuerfe, konten, lehrkraft
from heftpilot_server.models import (Dokument, Entwurf, Klasse, Klassenleitung, Lehrauftrag,
                                     Original, Person, Rollenzuweisung)

from test_entwuerfe import NEU, pid
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, foto, hochladen  # noqa: F401

LEHRER = "lehrkraft@example.org"


def _klasse(s):
    return s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))


def _moderator(s, post):
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    return c


def _lehrkraft_einladen(c, post, faecher=("englisch",), leitung=False, mail=LEHRER):
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "mail": mail,
             "name": "Herr Lehrer", "rolle": "lehrkraft"}
    daten.update({f"fach_{f}": "ja" for f in faecher})
    if leitung:
        daten["klassenleitung"] = "ja"
    r = c.post("/konto/mitglieder/einladen", data=daten)
    assert r.status_code == 200, r.text
    return re.search(r"/konto/einladung/([A-Za-z0-9_-]+)", post[-1][1]).group(1)


def _beitreten(s, post, token, mail=LEHRER):
    neu = neuer_browser()
    seite = neu.get(f"/konto/einladung/{token}").text
    assert "Bedingungen für Lehrkräfte" in seite and "privat" in seite
    assert "sorgeberechtigt" not in seite
    r = neu.post(f"/konto/einladung/{token}",
                 data={"csrf": neu.cookies["hp_csrf"], "zusage": "ja"}, follow_redirects=False)
    assert r.status_code == 303
    browser = neuer_browser()
    anmelden_als(browser, post, mail)                 # full session (drafts, scans)
    return browser


def _geographie_entwurf(s, k, inhalte, von):
    d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                        Dokument.fach_id == "geographie"))
    text = re.sub(r"^titel: (.*)$", r"titel: \1 (überarbeitet)", entwuerfe.text_von(s, d),
                  count=1, flags=re.M)
    e, _ = entwuerfe.speichern(s, von, k, inhalte, f"{d.schluessel}.md", text)
    s.commit()
    return e


def test_einladen_annehmen_lesen_nur_eigene_faecher(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    token = _lehrkraft_einladen(c, post)
    betreff, text, an_ = post[-1]
    assert an_ == LEHRER and "Lehrkraft: Englisch" in text
    # teachers are addressed with Sie (anrede.py), in the mail and on the page
    assert text.startswith("Guten Tag") and "lädt Sie" in text and " dich " not in text
    assert "Englisch" in c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    einladung = neuer_browser().get(f"/konto/einladung/{token}").text
    assert "nur dem Abgleich" in einladung and "Bevor Sie beitreten" in einladung
    lehrer = _beitreten(s, post, token)
    p = s.scalar(select(Person).where(Person.email == LEHRER))
    k = _klasse(s)
    # at the school year, no role in the lasting class
    assert lehrkraft.lehr_faecher(s, p.id, k.id) == {"englisch"}
    assert not s.scalars(select(Rollenzuweisung).where(Rollenzuweisung.person_id == p.id)).all()
    konto = lehrer.get("/konto/").text
    assert "Lehrkraft Englisch" in konto and "Einträge der eigenen Fächer" in konto
    assert p.anrede == "sie" and "Heftpilot siezt Sie" in konto
    # teachers scan too, in their subjects (21.10.2026)
    assert "<b>Mitglieder</b>" not in konto and "<b>Scannen</b>" in konto
    # reading: only English
    seite = lehrer.get(f"/konto/lesen/{KLASSE}/").text
    assert "Englisch" in seite and "Geographie" not in seite
    assert lehrer.get(f"/konto/lesen/{KLASSE}/geographie/").status_code == 404
    assert lehrer.get(f"/konto/lesen/{KLASSE}/englisch/").status_code == 200
    # members list shows the teacher, not as candidate for moderator
    liste = c.get(f"/konto/mitglieder/?klasse={KLASSE}").text
    assert "Herr Lehrer" in liste and "Lehrkraft (Englisch)" in liste


def test_entwuerfe_freigeben_eigenes_material_sperren(app_mit_konto, post, inhalte):
    s = app_mit_konto
    c = _moderator(s, post)
    lehrer = _beitreten(s, post, _lehrkraft_einladen(c, post))
    k = _klasse(s)
    k.quelle = "db"
    s.commit()
    lp = pid(s, LEHRER)
    # a moderator's drafts: English for the teacher, Geography not
    en, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    geo = _geographie_entwurf(s, k, inhalte, pid(s))
    s.commit()
    seite = lehrer.get("/konto/entwuerfe/").text
    assert "vokabeln-s02" in seite and geo.pfad not in seite
    assert lehrer.get(f"/konto/entwuerfe/{geo.id}").status_code == 404
    with pytest.raises(entwuerfe.EntwurfFehler, match="Lehrkraft des Fachs"):
        entwuerfe.freigeben(s, lp, geo, inhalte, ohne_scan_bestaetigt=True)
    # her approval of the moderator's draft counts as the second check
    r = lehrer.post(f"/konto/entwuerfe/{en.id}/freigeben",
                    data={"csrf": lehrer.cookies["hp_csrf"], "ohne_scan": "ja"})
    assert r.status_code == 200 and s.get(Entwurf, en.id).status == "freigegeben"
    # own material: at once, without second check and without scan
    eigen, _ = entwuerfe.speichern(s, lp, k, inhalte, "englisch/vokabeln-s03.md",
                                   NEU.replace("heftseite: 2", "heftseite: 3")
                                   .replace("titel: Schule", "titel: Familie"))
    s.commit()
    assert "Ihr eigenes Material" in lehrer.get(f"/konto/entwuerfe/{eigen.id}").text
    entwuerfe.freigeben(s, lp, eigen, inhalte)
    s.commit()
    assert s.get(Entwurf, eigen.id).status == "freigegeben"
    # recorded: her own material, written and checked by her; the moderator's
    # draft approved by her stays a transcription, written by the moderator
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s03.md")
    assert (d.herkunft, d.erstellt_von, d.geprueft_von) == ("lehrkraft", lp, lp)
    d2 = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    assert (d2.herkunft, d2.erstellt_von, d2.geprueft_von) == ("abschrift", pid(s), lp)
    # she cannot save in another subject, but locks in hers
    with pytest.raises(entwuerfe.EntwurfFehler, match="Lehrkraft des Fachs"):
        _geographie_entwurf(s, k, inhalte, lp)
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s03.md")
    entwuerfe.sichtbarkeit(s, lp, d, in_app=False)
    assert d.status == "gesperrt"
    geo_d = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.fach_id == "geographie"))
    with pytest.raises(entwuerfe.EntwurfFehler):
        entwuerfe.sichtbarkeit(s, lp, geo_d, in_app=False)
    # the editor only for her subjects
    assert lehrer.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad=englisch/vokabeln-s02.md"
                      ).status_code == 200
    assert lehrer.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad={geo_d.schluessel}.md"
                      ).status_code == 403


def test_scans_nur_zum_abgleich_und_abwaehlbar(app_mit_konto, post, archiv):
    s = app_mit_konto
    c = _moderator(s, post)
    # the moderator (a parent) uploads: English and Geography
    assert hochladen(c, [("en.jpg", foto())]).status_code == 200
    assert hochladen(c, [("geo.jpg", foto(farbe=(10, 200, 10)))],
                     heft="neu:geographie").status_code == 200
    en, geo = s.scalars(select(Original).order_by(Original.hochgeladen)).all()
    lehrer = _beitreten(s, post, _lehrkraft_einladen(c, post))
    seite = lehrer.get(f"/konto/scans/lehrkraft?klasse={KLASSE}").text
    assert f"/konto/scans/{en.id}" in seite and f"/konto/scans/{geo.id}" not in seite
    assert "Elternteil" not in seite                     # not who uploaded it
    assert lehrer.get(f"/konto/scans/{en.id}/datei").status_code == 200
    assert lehrer.get(f"/konto/scans/{geo.id}").status_code == 404
    assert "Elternteil" not in lehrer.get(f"/konto/scans/{en.id}").text
    # the upload page tells families, and the uploader switches it off
    hinweis = " ".join(c.get(f"/konto/scans/?klasse={KLASSE}").text.split())
    assert "Lehrkraft des Fachs (Englisch)" in hinweis and "nur zum Abgleich" in hinweis
    r = c.post(f"/konto/scans/{en.id}/fuer-lehrkraft",
               data={"csrf": c.cookies["hp_csrf"], "ja": "nein"}, follow_redirects=False)
    assert r.status_code == 303
    assert lehrer.get(f"/konto/scans/{en.id}").status_code == 404
    assert f"/konto/scans/{en.id}" not in lehrer.get(
        f"/konto/scans/lehrkraft?klasse={KLASSE}").text
    # only the uploader decides
    r = lehrer.post(f"/konto/scans/{en.id}/fuer-lehrkraft",
                    data={"csrf": lehrer.cookies["hp_csrf"], "ja": "ja"})
    assert r.status_code == 404
    # a new upload with the box unticked
    c.get(f"/konto/scans/?klasse={KLASSE}")
    r = c.post("/konto/scans/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                      "heft": str(en.heft_id), "zustimmung": "ja",
                                      "bedingungen": "ja",
                                      "lehrkraft_gefragt": "ja"},
               files=[("dateien", ("en2.jpg", foto(farbe=(1, 2, 3)), "image/jpeg"))])
    assert r.status_code == 200
    neu = s.scalars(select(Original).order_by(Original.hochgeladen.desc())).first()
    assert neu.fuer_lehrkraft is False
    # the teacher scans too: into English (her subject), not into Geography
    seite = lehrer.get(f"/konto/scans/?klasse={KLASSE}").text
    assert f'name="heft" value="{en.heft_id}"' in seite
    assert f'name="heft" value="{geo.heft_id}"' not in seite
    assert 'value="neu:geographie"' not in seite

    def senden(heft, datei, farbe):
        return lehrer.post("/konto/scans/", data={
            "csrf": lehrer.cookies["hp_csrf"], "klasse": KLASSE, "heft": str(heft),
            "zustimmung": "ja", "bedingungen_mit": "ja"},
            files=[("dateien", (datei, foto(farbe=farbe), "image/jpeg"))])
    assert senden(en.heft_id, "lk.jpg", (9, 9, 90)).status_code == 200
    eigen = s.scalars(select(Original).order_by(Original.hochgeladen.desc())).first()
    lp = s.scalar(select(Person).where(Person.email == LEHRER))
    assert eigen.hochgeladen_von == lp.id and eigen.heft_id == en.heft_id
    assert senden(geo.heft_id, "lk2.jpg", (90, 9, 9)).status_code == 400
    assert s.scalars(select(Original).where(Original.heft_id == geo.heft_id)).all() == [geo]
    # the moderators see who uploaded it
    assert f"von {lp.anzeigename}" in c.get(f"/konto/scans/?klasse={KLASSE}").text


def test_mail_nur_fuer_ihre_faecher(app_mit_konto, post, inhalte):
    s = app_mit_konto
    c = _moderator(s, post)
    _beitreten(s, post, _lehrkraft_einladen(c, post, faecher=("geographie",)))
    k = _klasse(s)
    empfaenger = dict((p.email, f) for p, f in benachrichtigung.empfaenger_mit_faechern(s, k))
    assert empfaenger[MAIL] is None and empfaenger[LEHRER] == {"geographie"}
    d_en = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                           Dokument.fach_id == "englisch"))
    assert benachrichtigung.text(s, k, [(d_en.schluessel, "neu")], "X", {"geographie"}) is None
    d_geo = s.scalar(select(Dokument).where(Dokument.klasse_id == k.id,
                                            Dokument.fach_id == "geographie"))
    assert d_geo.titel in benachrichtigung.text(s, k, [(d_geo.schluessel, "neu")], "X",
                                                {"geographie"})


def test_klassenleitung_liest_alles_und_ueberblick(app_mit_konto, post, inhalte):
    s = app_mit_konto
    c = _moderator(s, post)
    leitung = _beitreten(s, post, _lehrkraft_einladen(c, post, faecher=(), leitung=True))
    k = _klasse(s)
    p = s.scalar(select(Person).where(Person.email == LEHRER))
    assert s.get(Klassenleitung, (p.id, k.id)) is not None
    seite = leitung.get(f"/konto/lesen/{KLASSE}/").text
    assert "Englisch" in seite and "Geographie" in seite
    konto = leitung.get("/konto/").text
    assert "Klassenleitung" in konto and "<b>Verlauf</b>" in konto and "<b>Freigeben" not in konto
    ueberblick = leitung.get(f"/konto/ueberblick/?klasse={KLASSE}")
    assert ueberblick.status_code == 200 and "Geographie" in ueberblick.text
    assert "Elternteil" not in ueberblick.text
    # no drafts without a subject of her own
    geo = _geographie_entwurf(s, k, inhalte, pid(s))
    assert leitung.get(f"/konto/entwuerfe/{geo.id}").status_code in (403, 404)


def test_entfernen_nimmt_lehrauftraege_und_konto(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    _beitreten(s, post, _lehrkraft_einladen(c, post, faecher=("englisch", "geographie")))
    p = s.scalar(select(Person).where(Person.email == LEHRER))
    assert len(s.scalars(select(Lehrauftrag).where(Lehrauftrag.person_id == p.id)).all()) == 2
    r = c.post("/konto/mitglieder/entfernen",
               data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "person": str(p.id),
                     "bestaetigt": "ja"})
    assert r.status_code == 200
    assert s.scalar(select(Person).where(Person.email == LEHRER)) is None
    assert not s.scalars(select(Lehrauftrag)).all()


def test_einladen_braucht_faecher(app_mit_konto, post):
    s = app_mit_konto
    c = _moderator(s, post)
    r = c.post("/konto/mitglieder/einladen",
               data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "mail": LEHRER,
                     "name": "Herr Lehrer", "rolle": "lehrkraft"})
    assert r.status_code == 400 and "Fächer" in r.text


def test_lehrkraft_verbindet_ihr_handy(app_mit_konto, post, monkeypatch):
    """A teacher (and a class teacher without a subject) connects the app by
    QR code like a family – to see what she approved."""
    monkeypatch.setenv("HEFTPILOT_APP_ZUGANG", "true")
    s = app_mit_konto
    c = _moderator(s, post)
    for faecher, leitung, mail in ((("englisch",), False, LEHRER),
                                   ((), True, "leitung@example.org")):
        lehrer = _beitreten(s, post, _lehrkraft_einladen(c, post, faecher=faecher,
                                                         leitung=leitung, mail=mail), mail=mail)
        assert "<b>App verbinden</b>" in lehrer.get("/konto/").text
        r = lehrer.post("/konto/app/qr", data={"csrf": lehrer.cookies["hp_csrf"],
                                               "klasse": KLASSE, "geraet": "Diensthandy"})
        assert r.status_code == 200 and "<svg" in r.text
        code = r.text.split("&amp;code=")[1].split('"')[0]
        d = neuer_browser().post("/konto/verbinden", json={"code": code}).json()
        assert d["geraet"] == "Diensthandy" and d["passwort"]
