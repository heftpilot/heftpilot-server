"""Drafts and approval (MCP part M3a): check, save, four eyes, approval into
the database (quelle db) or as a file (quelle git), the import skips db
classes."""
import uuid

import pytest
from sqlalchemy import select

from heftpilot_server import entwuerfe, konten, mcp_dienst
from heftpilot_server.importer import importieren
from heftpilot_server.models import (Dokument, DokumentVersion, Entwurf, Ereignis, Klasse,
                                     Original, Person, Vokabel)

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_mcp import dienst, person_id  # noqa: F401
from test_scans import ANDERE_MAIL, anmelden_als, archiv  # noqa: F401

NEU = """---
fach: englisch
art: vokabeln
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
heftseite: 2
titel: Schule
---

| Englisch | Deutsch | Hinweis |
|---|---|---|
| school | Schule |  |
| pupil | Schüler |  |
"""


@pytest.fixture
def k(app_mit_konto):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    return s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))


def pid(s, mail=MAIL):
    return s.scalar(select(Person).where(Person.email == mail)).id


def test_speichern_nur_ohne_fehler_und_ersetzt_eigenen(app_mit_konto, k, inhalte):
    s = app_mit_konto
    with pytest.raises(entwuerfe.EntwurfFehler, match="Fehler"):
        entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md",
                            NEU.replace("titel: Schule\n", ""))
    e, pruefung = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    assert pruefung["ok"] and e.basis_version is None and e.status == "offen"
    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md",
                                NEU.replace("pupil", "teacher"))
    assert e2.id == e.id and "teacher" in e2.markdown
    assert len(s.scalars(select(Entwurf)).all()) == 1
    # a scan that is gone (deleted, locked) is left out, with a hint
    e3, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU,
                                ["00000000-0000-0000-0000-000000000000"])
    assert e3.scans is None and "gelöscht oder gesperrt" in " ".join(e3.hinweise)
    with pytest.raises(entwuerfe.EntwurfFehler, match="pfad"):
        entwuerfe.speichern(s, pid(s), k, inhalte, "../klasse.md", NEU)


def test_freigabe_in_die_datenbank_behaelt_schluessel(app_mit_konto, k, inhalte, tmp_path):
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    leer = tmp_path / "kein-repo"           # a db class needs no repo on the server
    leer.mkdir()
    e, _ = entwuerfe.speichern(s, pid(s), k, leer, "englisch/vokabeln-s02.md", NEU)
    assert "in die Datenbank" in entwuerfe.freigeben(s, pid(s), e, leer,
                                                     ohne_scan_bestaetigt=True)
    s.commit()
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md")
    assert (d.quelle_system, d.version, d.git_commit) == ("db", 1, None)
    assert [v.fremd for v in d.vokabeln] == ["school", "pupil"]
    v = s.get(DokumentVersion, (d.id, 1))
    assert v.geaendert_von == pid(s) and v.markdown_komplett == NEU

    # a change: new version, the words keep their ids (learning progress)
    school = s.scalar(select(Vokabel).where(Vokabel.fremd == "school")).id
    e, _ = entwuerfe.speichern(s, pid(s), k, leer, "englisch/vokabeln-s02.md",
                               NEU + "| teacher | Lehrer, Lehrerin |  |\n")
    assert e.basis_version == 1
    entwuerfe.freigeben(s, pid(s), e, leer, ohne_scan_bestaetigt=True)
    s.commit()
    s.refresh(d)
    assert d.version == 2 and len(d.vokabeln) == 3
    assert s.scalar(select(Vokabel).where(Vokabel.fremd == "school")).id == school
    assert {x.aktion for x in s.scalars(select(Ereignis))} >= {
        "entwurf_gespeichert", "entwurf_freigegeben", "dokument_neu", "dokument_geaendert"}

    # meanwhile changed: an old draft is refused
    alt, _ = entwuerfe.speichern(s, pid(s), k, leer, "englisch/vokabeln-s02.md", NEU)
    d.version = 3
    s.commit()
    with pytest.raises(entwuerfe.EntwurfFehler, match="inzwischen geändert"):
        entwuerfe.freigeben(s, pid(s), alt, leer, ohne_scan_bestaetigt=True)


def test_import_ueberspringt_db_klasse(app_mit_konto, k, inhalte):
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    datei = inhalte / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    datei.write_text(datei.read_text(encoding="utf-8") + "| yes | ja |  |\n", encoding="utf-8")
    erg = importieren(s, inhalte)
    assert any("übersprungen" in h for h in erg.hinweise)
    d = entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s01.md")
    assert d.version == 1 and "yes" not in [v.fremd for v in d.vokabeln]


def test_vier_augen_und_git_klasse(app_mit_konto, k, inhalte):
    s = app_mit_konto
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    # one moderator: may approve their own draft
    assert entwuerfe.darf_freigeben(s, pid(s), e) is None
    assert not entwuerfe.ohne_zweite_pruefung(s, pid(s), e)
    konten.anlegen(s, ANDERE_MAIL, "Zweiter Moderator", KLASSE)
    konten.moderator(s, ANDERE_MAIL, KLASSE)
    # two moderators: the author only with confirmation, the other one freely
    assert entwuerfe.ohne_zweite_pruefung(s, pid(s), e)
    assert not entwuerfe.ohne_zweite_pruefung(s, pid(s, ANDERE_MAIL), e)
    with pytest.raises(entwuerfe.EntwurfFehler, match="Ohne zweite Prüfung nur mit Bestätigung"):
        entwuerfe.freigeben(s, pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    # git class: approval only marks it, nothing in the database yet
    assert "Klassen-Repo" in entwuerfe.freigeben(s, pid(s, ANDERE_MAIL), e, inhalte,
                                                      ohne_scan_bestaetigt=True)
    s.commit()
    assert e.status == "freigegeben" and entwuerfe.dokument_zu(s, k, e.pfad) is None
    assert not e.ohne_zweite_pruefung
    eigen, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s03.md",
                                   NEU.replace("heftseite: 2", "heftseite: 3"))
    entwuerfe.freigeben(s, pid(s), eigen, inhalte, selbst_bestaetigt=True,
                        ohne_scan_bestaetigt=True)
    s.commit()
    assert eigen.status == "freigegeben" and eigen.ohne_zweite_pruefung
    with pytest.raises(entwuerfe.EntwurfFehler, match="schon entschieden"):
        entwuerfe.verwerfen(s, pid(s), e)


def test_seiten_liste_vorschau_freigeben_verwerfen(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s01.md",
                               (inhalte / "2026-27/5/5c/englisch/vokabeln-s01.md")
                               .read_text(encoding="utf-8").replace("Willkommen", "Herzlich willkommen"))
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get("/konto/").text
    assert "<b>Freigeben (1)</b>" in seite and "1 zu tun" in seite
    # on top, „Zu tun“ leads to the drafts
    assert 'href="/konto/entwuerfe/"><b>1 Entwurf freigeben</b>' in seite
    r = c.get("/konto/entwuerfe/")
    assert r.status_code == 200 and "englisch/vokabeln-s01.md" in r.text and "Änderung" in r.text
    # shortcut from the list straight to the editor
    weg = f"/konto/bearbeiten/?klasse={KLASSE}&amp;entwurf={e.id}"
    assert f'href="{weg}">bearbeiten</a>' in r.text
    assert c.get(weg.replace("&amp;", "&")).status_code == 200
    r = c.get(f"/konto/entwuerfe/{e.id}")
    assert r.status_code == 200
    assert '<div class="minus">-| Welcome | Willkommen |' in r.text
    assert '<div class="plus">+| Welcome | Herzlich willkommen |' in r.text
    r = c.get(f"/konto/entwuerfe/{e.id}/datei")
    assert r.headers["content-disposition"] == 'attachment; filename="vokabeln-s01.md"'
    assert "Herzlich willkommen" in r.text
    r = c.post(f"/konto/entwuerfe/{e.id}/freigeben", data={"csrf": c.cookies["hp_csrf"],
                                                              "ohne_scan": "ja"})
    assert r.status_code == 200 and "Datei herunterladen" in r.text

    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    # without the tick nothing happens (cannot be undone)
    r = c.post(f"/konto/entwuerfe/{e2.id}/verwerfen",
               data={"csrf": c.cookies["hp_csrf"], "kommentar": "Im Heft steht S. 3"})
    assert r.status_code == 400 and "Häkchen" in r.text
    r = c.post(f"/konto/entwuerfe/{e2.id}/verwerfen",
               data={"csrf": c.cookies["hp_csrf"], "kommentar": "Im Heft steht S. 3",
                     "bestaetigt": "ja"})
    assert "verworfen" in r.text and "Kommentar: Im Heft steht S. 3" in r.text
    assert "„Schule“: verworfen" in r.text                     # the title, not the file
    # discarded is not final: open again, then it can be approved (27.11.2026)
    r = c.post(f"/konto/entwuerfe/{e2.id}/wieder-oeffnen", data={"csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 200 and "wieder offen" in r.text and 'form="freigabe"' in r.text
    s.refresh(e2)
    assert e2.status == "offen" and e2.entschieden is None
    assert c.post(f"/konto/entwuerfe/{e2.id}/wieder-oeffnen",
                  data={"csrf": c.cookies["hp_csrf"]}).status_code == 400
    # parents who moderate nothing: no drafts
    konten.anlegen(s, ANDERE_MAIL, "Elternteil 2", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    assert andere.get("/konto/entwuerfe/").status_code == 403
    assert andere.get(f"/konto/entwuerfe/{e.id}").status_code in (403, 404)


def test_mehrere_hintereinander_freigeben(app_mit_konto, k, inhalte, post):
    """After an approval: the area „Freigeben“ stays a link and the next open
    draft is one click away – no detour through another area (21.10.2026)."""
    s = app_mit_konto
    e1, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s03.md",
                                NEU.replace("heftseite: 2", "heftseite: 3"))
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    # on the list itself the area is marked, not a link (the list has the row
    # once a class was opened)
    c.get(f"/konto/lesen/{KLASSE}/")
    assert '<span class="aktiv" aria-current="page">Freigeben (2)</span>' \
        in c.get("/konto/entwuerfe/").text
    r = c.post(f"/konto/entwuerfe/{e1.id}/freigeben", data={"csrf": c.cookies["hp_csrf"],
                                                               "ohne_scan": "ja"})
    assert r.status_code == 200, r.text
    assert '<a href="/konto/entwuerfe/" class="offen aktiv" aria-current="true">' \
           'Freigeben (1)</a>' in r.text
    # named by the title of the entry, not its file (27.11.2026)
    assert f'href="/konto/entwuerfe/{e2.id}">Nächster Entwurf: {entwuerfe.titel(e2)}' \
        in r.text and "noch 1 offen" in r.text
    r = c.post(f"/konto/entwuerfe/{e2.id}/freigeben", data={"csrf": c.cookies["hp_csrf"],
                                                               "ohne_scan": "ja"})
    assert "Keine weiteren offenen Entwürfe" in r.text
    assert '<a href="/konto/entwuerfe/" class="aktiv" aria-current="true">Freigeben</a>' \
        in r.text
    # an open draft shows no such box (the approval comes first)
    e3, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s04.md",
                                NEU.replace("heftseite: 2", "heftseite: 4"))
    s.commit()
    assert "Nächster Entwurf" not in c.get(f"/konto/entwuerfe/{e3.id}").text


def test_alle_auf_einmal_freigeben(app_mit_konto, k, inhalte, post):
    """Two pages of a vocabulary book: one page with both drafts (changes and
    photos) and one button; the same rules as one by one (12.11.2026)."""
    s = app_mit_konto
    e1, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s03.md",
                                NEU.replace("heftseite: 2", "heftseite: 3"))
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    assert f"/konto/entwuerfe/alle?klasse={KLASSE}" in c.get("/konto/entwuerfe/").text
    seite = c.get(f"/konto/entwuerfe/alle?klasse={KLASSE}").text
    assert "englisch/vokabeln-s02.md" in seite and "englisch/vokabeln-s03.md" in seite
    assert f'name="e_{e1.id}"' in seite and "kein Scan" in seite
    # without the confirmation for drafts without a scan: nothing goes
    r = c.post("/konto/entwuerfe/alle", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                              f"e_{e1.id}": "ja", f"e_{e2.id}": "ja"})
    assert r.status_code == 400 and "kein Scan" in r.text
    s.refresh(e1)
    assert e1.status == "offen"
    r = c.post("/konto/entwuerfe/alle", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                              f"e_{e1.id}": "ja", f"e_{e2.id}": "ja",
                                              "ohne_scan": "ja"})
    assert r.status_code == 200 and "Keine offenen Entwürfe" in r.text
    s.refresh(e1)
    s.refresh(e2)
    assert e1.status == e2.status == "freigegeben" and e1.ohne_scan
    # one open: no such link; two: the AI gets the one link for both
    a = mcp_dienst.entwurf_speichern_text(s, pid(s), inhalte, KLASSE,
                                          "englisch/vokabeln-s04.md",
                                          NEU.replace("heftseite: 2", "heftseite: 4"))
    assert "alle_freigeben" not in a
    assert "auf einmal" not in c.get("/konto/entwuerfe/").text
    b = mcp_dienst.entwurf_speichern_text(s, pid(s), inhalte, KLASSE,
                                          "englisch/vokabeln-s05.md",
                                          NEU.replace("heftseite: 2", "heftseite: 5"))
    assert b["alle_freigeben"].endswith(f"/konto/entwuerfe/alle?klasse={KLASSE}")


def test_arbeitsblatt_ohne_scan_sagt_nicht_hochladen(app_mit_konto, k, inhalte):
    """A publisher's worksheet never goes into the archive: for quelle:
    arbeitsblatt the AI hears „ohne Scan freigeben“, not „Fotos hochladen“
    (13.11.2026)."""
    s = app_mit_konto
    blatt = NEU.replace("art: vokabeln", "art: vokabeln\nquelle: arbeitsblatt") \
        .replace("heftseite: 2", "datum: 2026-10-05")
    e = mcp_dienst.entwurf_speichern_text(s, pid(s), inhalte, KLASSE,
                                          "englisch/2026-10-05-woerter.md", blatt)
    text = " ".join(e["hinweise"]) + e["naechster_schritt"]
    assert "NICHT hochladen" in text and "ohne Scan" in text
    assert "Fotos der Heftseite hochladen" not in text and "scans_im_archiv" not in e


def entwuerfe_karten(zeilen: str):
    from heftpilot_server.konto_entwuerfe import karten_vorschau
    text, karten = karten_vorschau("Text <b>\n\n## Karten\n\n- F: Frage?\n" + zeilen + "\n")
    assert text == "Text <b>\n\n" and len(karten) == 1
    return str(karten[0]["antwort"]), karten[0]["falsch"]


def test_video_im_entwurf_ansehen(app_mit_konto, k, inhalte, post):
    """A YouTube video of a draft can be watched on its page before approving:
    a closed player from youtube-nocookie, allowed only on that page."""
    s = app_mit_konto
    text = ("---\nfach: geographie\nart: eintrag\nschuljahr: 2026/27\njahrgang: 5\n"
            "klasse: 5c\ndatum: 2026-10-13\nquelle: heft\ntitel: Luftbilder\n---\n\n"
            "# Luftbilder\n\nText.\n\n## Karten\n\n- F: Was zeigt ein Luftbild?\n"
            "  id: luftbild\n"
            '  V: youtube:V5k3aKdhpYk "Quelle: YouTube, Kanal, Titel [neu]"\n'
            "  A: Einen Blick von oben auf die Erde.\n")
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "geographie/2026-10-13-luftbilder.md",
                               text)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(f"/konto/entwuerfe/{e.id}")
    assert "frame-src 'self' https://www.youtube-nocookie.com" in \
        r.headers["content-security-policy"]
    assert 'src="https://www.youtube-nocookie.com/embed/V5k3aKdhpYk?rel=0" loading="lazy"' \
        in r.text and "Quelle: YouTube, Kanal, Titel [neu]" in r.text
    # the cards as on the reading page: question, player, answer – no raw lines
    karte = r.text.split('<div class="kasten karte">', 1)[1].split("</div>\n</div>")[0]
    assert '<div class="frage">Was zeigt ein Luftbild?</div>' in karte
    assert karte.index("<summary>Video ansehen</summary>") < karte.index('class="antwort"')
    assert "id: luftbild" not in r.text and "V: youtube" not in r.text
    # gaps marked, wrong answers apart, R: as the right ones
    assert entwuerfe_karten("  A: Die [Rundungsstelle] bleibt.\n  X: a | b") == \
        ("Die <u>Rundungsstelle</u> bleibt.", ["a", "b"])
    # without a video: no YouTube allowed, only the embedded app (own address)
    e2, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    r = c.get(f"/konto/entwuerfe/{e2.id}")
    csp = r.headers["content-security-policy"]
    assert "youtube" not in csp and "frame-src 'self'" in csp
    assert "youtube-nocookie.com/embed" not in r.text


def test_unterschiede_gegen_die_richtige_version(app_mit_konto, k, inhalte, post, tmp_path):
    """Open draft: against what is in the app now (outdated: said so); decided
    draft: against the version it was based on; no change: said so – also on
    the versions page (22.10.2026: version 3 = version 2 showed nothing)."""
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    pfad = "englisch/vokabeln-s02.md"
    e1, _ = entwuerfe.speichern(s, pid(s), k, inhalte, pfad, NEU)
    entwuerfe.freigeben(s, pid(s), e1, inhalte, ohne_scan_bestaetigt=True)      # version 1
    alt, _ = entwuerfe.speichern(s, pid(s), k, inhalte, pfad, NEU + "| desk | Tisch |  |\n")
    s.commit()
    neu, _ = entwuerfe.speichern(s, pid(s), k, inhalte, pfad, NEU + "| chair | Stuhl |  |\n")
    s.commit()
    # neu replaced alt (same author, same file): build an outdated one by hand
    assert neu.id == alt.id
    entwuerfe.freigeben(s, pid(s), neu, inhalte, ohne_scan_bestaetigt=True)     # version 2
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    # decided: against the version before it (1), not against itself (2)
    r = c.get(f"/konto/entwuerfe/{neu.id}").text
    assert "Änderungen gegenüber Version 1 (vor diesem Entwurf)" in r
    assert "+| chair | Stuhl |" in r and "Versionen (2)" in r
    # open, unchanged: says so
    gleich, _ = entwuerfe.speichern(s, pid(s), k, inhalte, pfad, NEU + "| chair | Stuhl |  |\n")
    s.commit()
    r = c.get(f"/konto/entwuerfe/{gleich.id}").text
    assert "Änderungen gegenüber der App (Version 2)" in r
    assert "Dieser Entwurf ändert am Text nichts." in r
    # open, outdated (the entry changed after it was saved): hint
    gleich.basis_version = 1
    s.commit()
    r = c.get(f"/konto/entwuerfe/{gleich.id}").text
    assert "Der Eintrag wurde seit diesem Entwurf geändert (Entwurf auf" in r
    # versions page: a version with the same text (only a media file changed,
    # as the import counts it) says so
    d = entwuerfe.dokument_zu(s, k, pfad)
    v2 = s.get(DokumentVersion, (d.id, 2))
    s.add(DokumentVersion(dokument_id=d.id, version=3, markdown_komplett=v2.markdown_komplett,
                          geaendert_von=pid(s)))
    d.version = 3
    s.commit()
    r = c.get(f"/konto/versionen/?klasse={KLASSE}&pfad={pfad}").text
    assert "keine Änderung am Text gegenüber Version 2" in r
    assert "Änderungen gegenüber Version 1" in r


def test_mcp_entwurf_speichern_und_liste(dienst, app_mit_konto, inhalte):
    s, p = app_mit_konto, person_id(app_mit_konto)
    e = mcp_dienst.entwurf_speichern_text(s, p, inhalte, KLASSE, "englisch/vokabeln-s02.md", NEU)
    assert e["art"] == "neu" and e["freigabe"].endswith(f"/konto/entwuerfe/{e['entwurf_id']}")
    assert "Klassen-Repo" in e["quelle"]
    (eintrag,) = mcp_dienst.entwuerfe_liste(s, p, KLASSE)
    assert eintrag["status"] == "offen" and eintrag["pfad"] == "englisch/vokabeln-s02.md"
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="Fehler"):
        mcp_dienst.entwurf_speichern_text(s, p, inhalte, KLASSE, "englisch/vokabeln-s02.md",
                                          NEU.replace("art: vokabeln\n", ""))


# ------------------------------------------------------- M3b: output

def test_freigabe_baut_pakete_und_schickt_mail(app_mit_konto, k, inhalte, post, tmp_path,
                                               monkeypatch):
    """db class: after the approval the app packages are in the web folder
    at once (catalogue last) and the mail "neue Inhalte" goes out."""
    import json
    s = app_mit_konto
    www = tmp_path / "www"
    monkeypatch.setenv("HEFTPILOT_WWW", str(www))
    monkeypatch.setenv("HEFTPILOT_MAIL_WARTEN", "0")          # at once (bundled: below)
    k.quelle = "db"
    s.commit()
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.post(f"/konto/entwuerfe/{e.id}/freigeben", data={"csrf": c.cookies["hp_csrf"],
                                                              "ohne_scan": "ja"})
    assert r.status_code == 200 and "in die Datenbank übernommen" in r.text
    # says what to do in the app, not how it works inside (27.11.2026)
    assert "Startseite nach unten ziehen" in r.text
    katalog = json.loads((www / KLASSE / "katalog.json").read_text(encoding="utf-8"))
    assert {p["id"] for p in katalog["pakete"]} >= {"englisch", "geographie"}
    assert (www / KLASSE / "pakete" / "englisch.zip").is_file()
    assert not list((www / KLASSE).rglob(".*"))            # no temporary files left
    betreff, text, an = post[-1]
    assert betreff == "Heftpilot: Neues in Klasse 5c" and an == MAIL
    assert "Schule (neu)" in text and "/konto/lesen/gap-2026-27-5c/englisch/vokabeln-s02" in text
    assert "Mail „neue Inhalte“: 1 gesendet" in r.text


def test_freigabe_bleibt_wenn_webordner_fehlt(app_mit_konto, k, inhalte, post, tmp_path,
                                             monkeypatch):
    s = app_mit_konto
    gesperrt = tmp_path / "www"
    gesperrt.mkdir()
    gesperrt.chmod(0o500)
    monkeypatch.setenv("HEFTPILOT_WWW", str(gesperrt))
    k.quelle = "db"
    s.commit()
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    try:
        r = c.post(f"/konto/entwuerfe/{e.id}/freigeben", data={"csrf": c.cookies["hp_csrf"],
                                                              "ohne_scan": "ja"})
    finally:
        gesperrt.chmod(0o700)
    assert "in die Datenbank übernommen" in r.text and "App-Pakete nicht gebaut" in r.text
    assert entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s02.md") is not None


def test_sichern_und_veroeffentlichen_nur_db(app_mit_konto, k, inhalte, tmp_path):
    from heftpilot_server import ausgabe
    s = app_mit_konto
    with pytest.raises(ausgabe.AusgabeFehler, match="Klassen-Repo"):
        ausgabe.veroeffentlichen(s, k, tmp_path / "www")
    assert ausgabe.sichern(s, tmp_path / "export") == []
    k.quelle = "db"
    s.commit()
    assert ausgabe.sichern(s, tmp_path / "export") == [KLASSE]
    datei = tmp_path / "export" / KLASSE / "2026-27" / "5" / "5c" / "englisch" / "vokabeln-s01.md"
    assert datei.read_text(encoding="utf-8").startswith("---\nfach: englisch")
    # again: replaced as a whole
    (tmp_path / "export" / KLASSE / "alt.md").write_text("weg", encoding="utf-8")
    ausgabe.sichern(s, tmp_path / "export")
    assert not (tmp_path / "export" / KLASSE / "alt.md").exists()


def test_mcp_entwurf_speichern_meldet_fehlenden_scan(dienst, app_mit_konto, inhalte):
    s, p = app_mit_konto, person_id(app_mit_konto)
    e = mcp_dienst.entwurf_speichern_text(s, p, inhalte, KLASSE, "englisch/vokabeln-s02.md", NEU)
    # photos from the chat never reach the server: the answer says where to upload them
    assert any("kein Scan verknüpft" in h for h in e["hinweise"])
    assert "Freigabeseite" in e["naechster_schritt"] and "/konto/entwuerfe/" in e["freigabe"]


def test_ohne_scan_hochladen_auf_der_freigabeseite(app_mit_konto, k, inhalte, post, archiv):
    # a photo attached in the chat of the AI program never reaches the server:
    # the draft page says so, takes the photo and links it to the draft
    from test_scans import foto
    s = app_mit_konto
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(f"/konto/entwuerfe/{e.id}")
    assert "<b>kein Foto</b> vor" in r.text and 'name="ohne_scan"' in r.text
    assert "<b>kein Foto</b>" in c.get("/konto/entwuerfe/").text
    # approving needs the confirmation as long as there is no scan
    r = c.post(f"/konto/entwuerfe/{e.id}/freigeben", data={"csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 400 and "kein Scan vor" in r.text
    r = c.post(f"/konto/entwuerfe/{e.id}/scans", data={"csrf": c.cookies["hp_csrf"]},
               files=[("dateien", ("s2.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 400 and "bestätigen" in r.text           # no confirmation
    r = c.post(f"/konto/entwuerfe/{e.id}/scans",
               data={"csrf": c.cookies["hp_csrf"], "zustimmung": "ja"},
               files=[("dateien", ("s2.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 400 and "Beitragsbedingungen" in r.text     # once, first upload
    r = c.post(f"/konto/entwuerfe/{e.id}/scans",
               data={"csrf": c.cookies["hp_csrf"], "zustimmung": "ja", "bedingungen": "ja"},
               files=[("dateien", ("s2.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 200 and "mit dem Entwurf verknüpft (Englisch, S. 2)" in r.text
    s.refresh(e)
    assert len(e.scans) == 1
    o = s.get(Original, uuid.UUID(e.scans[0]))
    assert o.heft.fach_id == "englisch" and o.zustimmung_fassung
    # now it goes without the extra tick, and nothing is recorded
    r = c.post(f"/konto/entwuerfe/{e.id}/freigeben", data={"csrf": c.cookies["hp_csrf"]})
    assert r.status_code == 200
    s.refresh(e)
    assert e.status == "freigegeben" and not e.ohne_scan


def test_ohne_scan_freigegeben_und_nachgereicht(app_mit_konto, k, inhalte, post, archiv):
    from test_scans import foto
    s = app_mit_konto
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "englisch/vokabeln-s02.md", NEU)
    entwuerfe.freigeben(s, pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    s.commit()
    assert e.ohne_scan
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.post(f"/konto/entwuerfe/{e.id}/scans",
               data={"csrf": c.cookies["hp_csrf"], "zustimmung": "ja", "bedingungen": "ja"},
               files=[("dateien", ("s2.jpg", foto(), "image/jpeg"))])
    assert r.status_code == 200 and "– ohne Foto</b> (Foto nachgereicht)" in r.text
    ereignis = s.scalars(select(Ereignis).where(Ereignis.aktion == "entwurf_scan")).one()
    assert ereignis.daten["nach_freigabe"] is True
