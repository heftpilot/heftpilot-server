"""Editing in the browser (stage 1 of 19b) and versions: open, check,
save as a draft, restore an older version, start from a scanned page."""
from sqlalchemy import select

from heftpilot_server import entwuerfe, konten, mcp_dienst
from heftpilot_server.models import Entwurf, Klasse, Person

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg

PFAD = "englisch/vokabeln-s01.md"


def _moderator(s, post):
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    return c


def _pid(s):
    return s.scalar(select(Person).where(Person.email == MAIL)).id


def test_bearbeiten_pruefen_speichern_versionen(app_mit_konto, inhalte, post):
    s = app_mit_konto
    c = _moderator(s, post)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    k.quelle = "db"                      # approvals write new versions into the database
    s.commit()
    # the reading page offers editing to moderators
    seite = c.get(f"/konto/lesen/{KLASSE}/englisch/vokabeln-s01").text
    assert "/konto/bearbeiten/?klasse=" in seite and "Versionen (1)" in seite
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad={PFAD}")
    assert r.status_code == 200 and "| Welcome | Willkommen |" in r.text
    alt = entwuerfe.text_von(s, entwuerfe.dokument_zu(s, k, PFAD))
    kaputt = alt.replace("titel:", "tittel:")
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": PFAD, "markdown": kaputt,
                                           "aktion": "speichern"})
    assert r.status_code == 400 and "nicht vorgesehen: tittel" in r.text
    assert not s.scalars(select(Entwurf)).all()                 # nothing saved
    neu = alt.replace("Willkommen", "Herzlich willkommen")
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": PFAD, "markdown": neu, "aktion": "pruefen"})
    assert r.status_code == 200 and "Keine Fehler" in r.text and "Vorschau" in r.text
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": PFAD, "markdown": neu, "aktion": "speichern"},
               follow_redirects=False)
    assert r.status_code == 303 and "/konto/entwuerfe/" in r.headers["location"]
    e = s.scalars(select(Entwurf)).one()
    entwuerfe.freigeben(s, _pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    s.commit()
    # two versions now; restoring version 1 opens it in the editor
    r = c.get(f"/konto/versionen/?klasse={KLASSE}&pfad={PFAD}")
    assert "Version 2</b> (aktuell)" in r.text and "Herzlich willkommen" in r.text
    assert f'pfad={PFAD}">bearbeiten</a>' in r.text                     # current one
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad={PFAD}&version=1")
    assert "Version 1 (zum Wiederherstellen)" in r.text and "Herzlich" not in r.text
    # MCP: list and text of an old version
    v = mcp_dienst.versionen_text(s, _pid(s), KLASSE, PFAD)
    assert v["aktuell"] == 2 and [x["version"] for x in v["versionen"]] == [2, 1]
    assert "Herzlich" not in mcp_dienst.versionen_text(s, _pid(s), KLASSE, PFAD, 1)["markdown"]


def test_langer_eintrag_wird_nicht_abgeschnitten(app_mit_konto, post):
    """Until 17.11.2026 forms were read up to 10 000 bytes: a long entry
    (umlauts, line breaks – URL-encoded several bytes each) lost its end."""
    s = app_mit_konto
    c = _moderator(s, post)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    alt = entwuerfe.text_von(s, entwuerfe.dokument_zu(s, k, PFAD))
    lang = alt.rstrip("\n") + "\n\nÜbung für später: Größenänderung – „äöü“.\n" * 400 \
        + "\nLETZTE ZEILE\n"
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": PFAD, "markdown": lang, "aktion": "speichern"},
               follow_redirects=False)
    assert r.status_code == 303
    assert s.scalars(select(Entwurf)).one().markdown.rstrip().endswith("LETZTE ZEILE")


def test_nur_moderatoren(app_mit_konto, post):
    fremd = neuer_browser()                                   # not signed in: to sign in
    for weg in ("bearbeiten", "versionen"):
        r = fremd.get(f"/konto/{weg}/?klasse={KLASSE}&pfad={PFAD}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].endswith("/konto/anmelden")
    c = neuer_browser()
    anmelden_als(c, post, MAIL)                                  # parent, not moderator
    assert c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad={PFAD}").status_code == 403
    assert "/konto/bearbeiten/" not in c.get(f"/konto/lesen/{KLASSE}/englisch/vokabeln-s01").text


def test_neuer_eintrag_aus_einem_scan(app_mit_konto, inhalte, post, archiv):
    s = app_mit_konto
    c = _moderator(s, post)
    hochladen(c, [("s.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    from heftpilot_server.models import Original, ScanSeite
    o = s.scalars(select(Original)).one()
    x = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)).one()
    c.post(f"/konto/scans/seite/{x.id}/zuordnen",
           data={"csrf": c.cookies["hp_csrf"], "datum": "2026-10-06"})
    assert "Abschreiben bzw. bearbeiten" in c.get(f"/konto/scans/{o.id}").text
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1")
    assert r.status_code == 200 and 'value="mathe/2026-10-06-thema.md"' in r.text
    assert "datum: 2026-10-06" in r.text and "Verknüpft mit 1 Foto" in r.text
    # from a photo the editor belongs to „Abschreiben“: marked, still a link
    assert (f'<a href="/konto/scans/abschreiben?klasse={KLASSE}" class="offen aktiv" '
            'aria-current="true">Abschreiben (1)</a>') in r.text
    # a photo of another notebook, still to place: shown after this one is done
    hochladen(c, [("e.jpg", jpg(heftseite(5)))])
    text = (r.text.split('name="markdown"', 1)[1].split(">", 1)[1].split("</textarea>")[0]
            .replace("&#39;", "'").replace("&quot;", '"').replace("&amp;", "&"))
    text = text.replace("titel: Titel", "titel: Runden").replace("# Titel", "# Runden")
    r = c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                           "pfad": "mathe/2026-10-06-runden.md", "markdown": text,
                                           "scans": str(o.id), "aktion": "speichern"},
               follow_redirects=False)
    assert r.status_code == 303, r.text
    e = s.scalars(select(Entwurf)).one()
    assert e.scans == [str(o.id)] and e.pfad == "mathe/2026-10-06-runden.md"
    r = c.get(f"/konto/entwuerfe/{e.id}").text
    assert "In diesem Heft ist sonst nichts mehr abzuschreiben." in r
    assert (f'href="/konto/scans/abschreiben?klasse={KLASSE}">Weiter abschreiben: noch 1 in '
            'anderen Heften</a>') in r


def test_bearbeiten_verknuepft_den_scan_der_heftstelle(app_mit_konto, inhalte, post, archiv):
    # editing an entry links the scans of its spot – no „kein Scan“ for a correction
    from heftpilot_server.models import Original, ScanSeite
    s = app_mit_konto
    c = _moderator(s, post)
    hochladen(c, [("s1.jpg", jpg(heftseite(1)))])                  # Englisch, Heft 1
    o = s.scalars(select(Original)).one()
    x = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)).one()
    c.post(f"/konto/scans/seite/{x.id}/zuordnen", data={"csrf": c.cookies["hp_csrf"],
                                                         "seite": "1"})
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&pfad={PFAD}")
    assert "Verknüpft mit 1 Foto" in r.text and f'value="{o.id}"' in r.text
