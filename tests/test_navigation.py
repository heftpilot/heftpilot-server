"""Navigation between the areas of a class (navigation.py): one row on every
account page, by role, current page marked; links from an entry to its
photos and from a photo to its entry – only for who may see the scans."""
from sqlalchemy import select

from heftpilot_server import entwuerfe, konten
from heftpilot_server.models import Klasse, Lehrauftrag, Original, Person

from test_entwuerfe import NEU
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, moderator, seiten_von, zuordnen  # noqa: F401

ANDERE = "andere@example.org"


def _zeile(seite: str) -> str:
    """The row of areas of a page ('' if there is none)."""
    if 'class="wege bereiche"' not in seite:
        return ""
    return seite.split('class="wege bereiche"')[1].split("</nav>")[0]


def test_zeile_je_rolle(app_mit_konto, post, archiv):
    s = app_mit_konto
    konten.anlegen(s, ANDERE, "Andere Familie", KLASSE)
    s.commit()
    eltern = neuer_browser()
    anmelden_als(eltern, post, ANDERE)
    z = _zeile(eltern.get(f"/konto/scans/?klasse={KLASSE}").text)
    assert ">Lesen<" in z and ">Hefte<" in z and "Abschreiben" not in z and "Freigeben" not in z
    assert "Wochenplan" not in z                                      # moderators only
    assert 'aria-current="page">Scannen<' in z                        # this page
    # the reading pages of the account have it too, the overview not
    assert 'aria-current="page">Lesen<' in _zeile(eltern.get(f"/konto/lesen/{KLASSE}/").text)
    assert _zeile(eltern.get("/konto/").text) == ""
    # a moderator: transcribe and drafts; a teacher: scans of her subjects, drafts
    konten.moderator(s, MAIL, KLASSE)
    mod = neuer_browser()
    anmelden_als(mod, post, MAIL)
    z = _zeile(mod.get(f"/konto/scans/hefte?klasse={KLASSE}").text)
    # the same order as on the overview: read, the steps of the work, notebooks, Heftcrew
    teile = [z.index(w) for w in ("Lesen", "Scannen", "Abschreiben", "Freigeben", "Hefte<",
                                  "Wochenplan", "Heftcrew")]
    assert teile == sorted(teile)
    assert 'aria-current="page">Hefte<' in z
    # weekly plan: its own way and tile (23.11.2026, was only behind „Hefte“)
    wp = mod.get(f"/konto/scans/hervorheben?klasse={KLASSE}").text
    assert 'aria-current="page">Wochenplan<' in _zeile(wp)
    assert f"/konto/scans/hervorheben?klasse={KLASSE}" in mod.get("/konto/").text
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    lehrer = Person(email="lehrer@example.org", anzeigename="Herr L")
    s.add(lehrer)
    s.flush()
    s.add(Lehrauftrag(person_id=lehrer.id, klasse_id=k.id, fach_id="englisch"))
    s.commit()
    lk = neuer_browser()
    anmelden_als(lk, post, "lehrer@example.org")
    z = _zeile(lk.get(f"/konto/lesen/{KLASSE}/").text)
    # teachers scan too (21.10.2026): the same areas as parents, notebooks included
    assert ">Scannen<" in z and "Freigeben" in z and ">Hefte<" in z
    fotos = lk.get(f"/konto/scans/?klasse={KLASSE}").text
    assert "Scannen – Klasse 5c" in fotos and "nur zum" in fotos
    assert lk.get(f"/konto/scans/lehrkraft?klasse={KLASSE}").url.path == "/konto/scans/"


def test_eintrag_und_foto_verlinkt(moderator, app_mit_konto, post, archiv, tmp_path):
    s, c = app_mit_konto, moderator
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"
    s.commit()
    pid = s.scalar(select(Person).where(Person.email == MAIL)).id
    leer = tmp_path / "kein-repo"
    leer.mkdir()
    hochladen(c, [("s2.jpg", jpg(heftseite(2)))])
    o = s.scalar(select(Original).order_by(Original.hochgeladen.desc()).limit(1))
    (x,) = seiten_von(s, o)
    zuordnen(c, x, seite="2")
    e, _ = entwuerfe.speichern(s, pid, k, leer, "englisch/vokabeln-s02.md", NEU, [str(o.id)])
    entwuerfe.freigeben(s, pid, e, leer, selbst_bestaetigt=True)
    s.commit()
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    # entry → photo (the moderator may see it), photo → entry
    lesen = c.get(f"/konto/lesen/{KLASSE}/{d.schluessel}").text
    assert f'/konto/scans/seite/{x.id}/bild"' in lesen and 'id="heftseite"' in lesen
    assert c.get(f"/konto/scans/seite/{x.id}/bild").status_code == 200
    # tapping a photo: the page in full size, on its own (zoom on the phone)
    assert f'/konto/scans/seite/{x.id}/gross"' in lesen
    gross = c.get(f"/konto/scans/seite/{x.id}/gross")
    assert gross.status_code == 200 and gross.headers["content-type"] == "image/jpeg"
    assert f'/konto/lesen/{KLASSE}/{d.schluessel}">Lesen: {d.titel}</a>' in \
        c.get(f"/konto/scans/{o.id}").text
    # subject → its notebook; transcribe list and notebook → the entry
    fach = c.get(f"/konto/lesen/{KLASSE}/englisch/").text
    assert f'/konto/scans/hefte/{o.heft_id}">Heft: ' in fach
    lesen_weg = f'/konto/lesen/{KLASSE}/{d.schluessel}"'
    assert lesen_weg in c.get(f"/konto/scans/abschreiben?klasse={KLASSE}").text
    assert lesen_weg in c.get(f"/konto/scans/hefte/{o.heft_id}").text
    # another family reads the entry but does not see the scan
    konten.anlegen(s, ANDERE, "Andere Familie", KLASSE)
    s.commit()
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE)
    seite = andere.get(f"/konto/lesen/{KLASSE}/{d.schluessel}").text
    assert d.titel in seite and "Foto der Heftseite" not in seite
    assert andere.get(f"/konto/scans/seite/{x.id}/bild").status_code == 404
    assert andere.get(f"/konto/scans/seite/{x.id}/gross").status_code == 404
    # once the photo is gone (end of the school year), the entry shows none
    o.datei_geloescht = o.hochgeladen
    s.commit()
    assert 'id="heftseite"' not in c.get(f"/konto/lesen/{KLASSE}/{d.schluessel}").text
    # … and from the subject the photos of the notebook (not the moderators' page)
    fach = andere.get(f"/konto/lesen/{KLASSE}/englisch/").text
    assert f"heft={o.heft_id}\">Fotos: " in fach.replace("&amp;", "&")
