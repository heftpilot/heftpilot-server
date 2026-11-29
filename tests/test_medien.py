"""Media store per class (medien.py, plan-medien 22.10.2026): from Wikimedia
Commons (faked here) or own files, made small, vorgemerkt until the entry is
approved, laid into the class folder for check and packages, placeholders
of an AI program, MCP, the draft page, clean-up and take-over."""
import io
from datetime import timedelta
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import select

import heftpilot_format as fmt
from heftpilot_server import entwuerfe, mcp_dienst, medien
from heftpilot_server.models import Ablagemedium, Entwurf

from test_entwuerfe import k, pid  # noqa: F401
from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als


def png(breite=1600, hoehe=1200) -> bytes:
    raus = io.BytesIO()
    Image.effect_noise((breite, hoehe), 80).convert("RGB").save(raus, "PNG")
    return raus.getvalue()


INFO = {"File:Kompass.png": {"LicenseShortName": "CC BY-SA 4.0", "Artist": "<a>Anna Muster</a>"},
        "File:Unfrei.jpg": {"LicenseShortName": "CC BY-NC 2.0", "Artist": "X"},
        "File:Alt.png": {"LicenseShortName": "Public domain", "Artist": "unbekannt"}}


@pytest.fixture
def commons(monkeypatch):
    geladen = []

    def api(parameter):
        if parameter.get("generator") == "search":
            return {"query": {"pages": [
                {"title": t, "index": i, "imageinfo": [{"url": "u", "thumburl": "t",
                                                        "size": 1000, "extmetadata": {
                    k_: {"value": v} for k_, v in meta.items()}}]}
                for i, (t, meta) in enumerate(INFO.items())]}}
        titel = parameter["titles"]
        if titel not in INFO:
            return {"query": {"pages": [{"title": titel, "missing": True}]}}
        return {"query": {"pages": [{"title": titel, "imageinfo": [{
            "url": f"https://upload.wikimedia.org/{titel}", "size": 5000, "mime": "image/png",
            "extmetadata": {k_: {"value": v} for k_, v in INFO[titel].items()}}]}]}}

    def laden(url):
        geladen.append(url)
        return png()
    monkeypatch.setattr(medien, "_api", api)
    monkeypatch.setattr(medien, "_laden", laden)
    return geladen


EINTRAG = """---
fach: geographie
art: eintrag
schuljahr: 2026/27
jahrgang: 5
klasse: 5c
datum: 2026-10-20
quelle: heft
titel: Himmelsrichtungen
---

# Himmelsrichtungen

Norden, Osten, Süden, Westen.

## Karten

- F: Wohin zeigt die Kompassnadel?
  id: nadel
{medium}  A: Nach [Norden].
- F: Was liegt gegenüber von Osten?
  id: osten
  A: [Westen]
"""


def test_commons_titel_und_lizenz(app_mit_konto, commons):
    assert medien.commons_titel("https://commons.wikimedia.org/wiki/File:Kompass_rose.png") \
        == "File:Kompass rose.png"
    assert medien.commons_titel("Datei:Kompass.png") == "File:Kompass.png"
    with pytest.raises(medien.MedienFehler, match="Nur Dateien von Wikimedia"):
        medien.commons_titel("https://example.org/x.png")
    assert medien.commons_info("File:Kompass.png")["quelle"] == \
        "Anna Muster, Wikimedia Commons, CC BY-SA 4.0"
    assert medien.commons_info("File:Alt.png")["lizenz"] == "gemeinfrei"
    with pytest.raises(medien.MedienFehler, match="nur CC0, gemeinfrei, CC BY oder CC BY-SA"):
        medien.commons_info("File:Unfrei.jpg")
    with pytest.raises(medien.MedienFehler, match="gibt es auf Commons nicht"):
        medien.commons_info("File:Gibtsnicht.png")
    # the search leaves the non-free one out
    assert [t["commons"] for t in medien.commons_suchen("kompass")] == ["File:Kompass.png",
                                                                       "File:Alt.png"]


def test_holen_verkleinert_und_ist_vorgemerkt(app_mit_konto, k, commons):
    s = app_mit_konto
    m = medien.aus_commons(s, k, "geographie", "Datei:Kompass.png", pid(s))
    assert (m.name, m.art, m.ablage, m.stand) == ("kompass.webp", "bild", "paket", "vorgemerkt")
    assert m.quelle == "Anna Muster, Wikimedia Commons, CC BY-SA 4.0, verkleinert"
    bild = Image.open(medien.datei(m.sha256))
    assert bild.format == "WEBP" and max(bild.size) <= 1200 and m.groesse <= 300 * 1024
    assert medien.zeile(m) == ('B: medien/kompass.webp "Quelle: Anna Muster, Wikimedia '
                               'Commons, CC BY-SA 4.0, verkleinert"')
    # the same file again: the medium there, fetched once
    assert medien.aus_commons(s, k, "geographie", "File:Kompass.png").id == m.id
    assert len(commons) == 1
    # an own picture of the same name gets another name
    own = medien.speichern(s, k, "geographie", "Kompass.jpg", png(300, 200), "selbst "
                           "fotografiert", "selbst", pid(s))
    assert own.name == "kompass-2.webp" and own.quelle == "selbst fotografiert"


def test_pruefen_freigabe_und_paket(app_mit_konto, k, inhalte, commons):
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    m = medien.aus_commons(s, k, "geographie", "File:Kompass.png", pid(s))
    text = EINTRAG.format(medium="  " + medien.zeile(m) + "\n")
    p = entwuerfe.pruefen(s, k, inhalte, "geographie/2026-10-20-himmelsrichtungen.md", text)
    assert p["ok"], p["fehler"]
    assert any("kompass.webp ist neu" in h for h in p["hinweise"])
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte,
                               "geographie/2026-10-20-himmelsrichtungen.md", text)
    entwuerfe.freigeben(s, pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    s.commit()
    assert s.get(Ablagemedium, m.id).stand == "frei"
    d = entwuerfe.dokument_zu(s, k, e.pfad)
    karte = d.karten[0]
    assert karte.medien[0].medium.sha256 == m.sha256       # the same file, by checksum
    assert not medien.hinweise(s, k, text)


def test_platzhalter_der_ki(app_mit_konto, k, commons):
    s = app_mit_konto
    text = EINTRAG.format(medium='  B: commons:"Datei:Kompass.png"\n'
                                 "  T: https://commons.wikimedia.org/wiki/File:Unfrei.jpg\n")
    neu, meldungen = medien.platzhalter_aufloesen(s, k, text, pid(s))
    assert '  B: medien/kompass.webp "Quelle: Anna Muster' in neu
    assert "File:Unfrei.jpg" in neu                      # not free: left, with an error
    assert [m[0] for m in meldungen] == ["ok", "fehler"]
    # without a header (no subject) nothing is fetched
    assert medien.platzhalter_aufloesen(s, k, "ohne Kopf", pid(s)) == ("ohne Kopf", [])


def test_ton_und_video(app_mit_konto, k, monkeypatch):
    s = app_mit_konto
    mp3 = b"ID3" + b"\0" * 1000
    t = medien.speichern(s, k, "englisch", "house.mp3", mp3, "selbst aufgenommen", "selbst")
    assert (t.art, t.name, t.stand) == ("ton", "house.mp3", "vorgemerkt")
    if not __import__("shutil").which("ffmpeg"):
        with pytest.raises(medien.MedienFehler, match="ffmpeg fehlt"):
            medien.speichern(s, k, "englisch", "house.ogg", b"OggS", "x", "selbst")
    # a large video goes on the server (server:)
    monkeypatch.setattr(medien, "video_umwandeln", lambda daten, endung: b"\0" * 2000)
    monkeypatch.setattr(medien, "VIDEO_PAKET", 1000)
    v = medien.speichern(s, k, "geographie", "Flug.webm", b"x", "selbst gefilmt", "selbst")
    assert (v.ablage, v.name, v.stand) == ("server", "flug.mp4", "vorgemerkt")
    assert medien.zeile(v) == 'V: server:flug.mp4 "Quelle: selbst gefilmt"'
    # a converted video of Commons names the change (CC BY-SA), as pictures say „verkleinert“
    c = medien.speichern(s, k, "geographie", "Tori.webm", b"y", "A, Wikimedia Commons, CC0",
                         "commons", commons="File:Tori.webm")
    assert c.quelle == "A, Wikimedia Commons, CC0, umgewandelt"
    # a fitting MP3 stays as it is – no change to name
    assert t.quelle == "selbst aufgenommen"
    with pytest.raises(medien.MedienFehler, match="Dateiart .exe"):
        medien.speichern(s, k, "geographie", "x.exe", b"x", "x", "selbst")


def test_video_im_hintergrund_erst_nach_dem_commit(app_mit_konto, k, inhalte, monkeypatch):
    """23.10.2026: the thread looked for the row before the upload was
    committed, found nothing and left the video in 'umwandeln' for good. Now
    it starts after the commit; an error or a lost thread ends as 'fehler',
    and check and approval say so instead of „Datei fehlt“."""
    s = app_mit_konto
    gestartet = []

    class Faden:
        def __init__(self, target, args, daemon):
            self.lauf = lambda: target(*args)

        def start(self):
            gestartet.append(self)

    monkeypatch.setattr(medien, "IM_HINTERGRUND", True)
    # only in medien – threading.Thread itself stays (Timer of freigabe_mail)
    from types import SimpleNamespace
    monkeypatch.setattr(medien, "threading", SimpleNamespace(Thread=Faden))
    # the thread's own session on the test database
    from sqlalchemy.orm import sessionmaker
    from heftpilot_server import db
    monkeypatch.setattr(db, "sitzung", sessionmaker(bind=s.get_bind()))
    monkeypatch.setattr(medien, "video_umwandeln", lambda daten, endung: b"\0" * 2000)
    v = medien.speichern(s, k, "geographie", "Lampe.mov", b"x", "selbst gefilmt", "selbst")
    assert v.stand == "umwandeln" and not gestartet          # not before the commit
    # meanwhile: the check says it is being converted (no „Datei fehlt“),
    # saving goes, approving waits
    text = EINTRAG.format(medium='  V: medien/lampe.mp4 "Quelle: selbst gefilmt"\n')
    pfad = "geographie/2026-10-20-himmel.md"
    p = entwuerfe.pruefen(s, k, inhalte, pfad, text)
    assert p["ok"], p["fehler"]
    assert any("lampe.mp4 wird gerade umgewandelt" in h for h in p["hinweise"])
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, pfad, text)
    s.commit()
    assert len(gestartet) == 1
    with pytest.raises(entwuerfe.EntwurfFehler, match="wird gerade umgewandelt"):
        entwuerfe.freigeben(s, pid(s), e, inhalte, selbst_bestaetigt=True,
                            ohne_scan_bestaetigt=True)
    s.rollback()
    gestartet[0].lauf()                                     # the thread, after the commit
    s.expire_all()
    assert s.get(Ablagemedium, v.id).stand == "vorgemerkt"
    assert entwuerfe.pruefen(s, k, inhalte, pfad, text)["ok"]
    # an error while converting: 'fehler', not 'umwandeln' forever
    monkeypatch.setattr(medien, "video_umwandeln",
                        lambda daten, endung: (_ for _ in ()).throw(RuntimeError("kaputt")))
    w = medien.speichern(s, k, "geographie", "Kaputt.mov", b"y", "selbst gefilmt", "selbst")
    s.commit()
    gestartet[-1].lauf()
    s.expire_all()
    assert s.get(Ablagemedium, w.id).stand == "fehler"
    # a video left in 'umwandeln' (thread lost, server restarted) counts as
    # failed after 30 minutes
    h = medien.speichern(s, k, "geographie", "Alt.mov", b"z", "selbst gefilmt", "selbst")
    h.vorgemerkt_am = medien._jetzt() - timedelta(minutes=31)
    s.commit()
    alt = EINTRAG.format(medium='  V: medien/alt.mp4 "Quelle: selbst gefilmt"\n')
    p = entwuerfe.pruefen(s, k, inhalte, pfad, alt)
    assert any("abgebrochen – bitte die Datei noch einmal hochladen" in f for f in p["fehler"])
    assert h.stand == "fehler"


def test_zeile_folgt_der_ablage(app_mit_konto, k, inhalte, monkeypatch):
    """A video above 5 MB lands on the server only after converting: the
    medien/ line given before is changed to server: by check and save."""
    s = app_mit_konto
    monkeypatch.setattr(medien, "video_umwandeln", lambda daten, endung: b"\0" * 2000)
    monkeypatch.setattr(medien, "VIDEO_PAKET", 1000)
    v = medien.speichern(s, k, "geographie", "Flug.webm", b"x", "selbst gefilmt", "selbst")
    text = EINTRAG.format(medium='  V: medien/flug.mp4 "Quelle: selbst gefilmt"\n')
    p = entwuerfe.pruefen(s, k, inhalte, "geographie/2026-10-20-himmel.md", text)
    assert p["ok"], p["fehler"]
    assert "V: server:flug.mp4" in p["text_angeglichen"]
    assert any("wird beim Speichern angepasst" in h for h in p["hinweise"])
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "geographie/2026-10-20-himmel.md", text)
    assert '  V: server:flug.mp4 "Quelle: selbst gefilmt"' in e.markdown
    assert v.ablage == "server"


def test_einbringen_und_www(app_mit_konto, k, tmp_path, monkeypatch):
    s = app_mit_konto
    b = medien.speichern(s, k, "geographie", "Karte.png", png(400, 300), "selbst", "selbst")
    monkeypatch.setattr(medien, "video_umwandeln", lambda daten, endung: b"\0" * 2000)
    monkeypatch.setattr(medien, "VIDEO_PAKET", 1000)
    v = medien.speichern(s, k, "geographie", "Flug.mp4", b"x", "selbst", "selbst")
    root, rel = tmp_path / "root", Path("2026-27/5/5c")
    (root / rel).mkdir(parents=True)
    (root / rel / "klasse.md").write_text("---\nart: klasse\nschuljahr: 2026/27\njahrgang: 5\n"
                                         "klasse: 5c\nschule: gap\n---\n", encoding="utf-8")
    medien.einbringen(s, k, root, rel)
    assert (root / rel / "geographie" / "medien" / b.name).is_file()
    assert (root / "server-medien" / "gap-2026-27-5c" / "5" / "geographie" / "flug.mp4").is_file()
    # only approved large videos into the web folder
    www = tmp_path / "www"
    assert medien.in_www(s, k, www) == []
    v.stand = "frei"
    assert medien.in_www(s, k, www) == [f"{k.ordner}/medien/5/geographie/flug.mp4"]


def test_aufraeumen_nach_30_tagen(app_mit_konto, k):
    s = app_mit_konto
    m = medien.speichern(s, k, "geographie", "a.png", png(50, 50), "selbst", "selbst")
    frei = medien.speichern(s, k, "geographie", "b.png", png(60, 60), "selbst", "selbst")
    frei.stand = "frei"
    datei = medien.datei(m.sha256)
    assert medien.aufraeumen(s, m.vorgemerkt_am + timedelta(days=29)) == 0
    assert medien.aufraeumen(s, m.vorgemerkt_am + timedelta(days=31)) == 1
    assert not datei.exists() and medien.liste(s, k) == [frei]


def test_mcp(app_mit_konto, k, commons):
    s = app_mit_konto
    erg = mcp_dienst.medium_holen_text(s, pid(s), KLASSE, "geographie", "Datei:Kompass.png",
                                       "Windrose")
    assert erg["name"] == "windrose.webp" and erg["zeile"].startswith("B: medien/windrose.webp")
    liste = mcp_dienst.medien_text(s, pid(s), KLASSE, "geographie", "windrose")
    assert [m["name"] for m in liste["medien"]] == ["windrose.webp"]
    assert mcp_dienst.medien_suchen_text("kompass")[0]["lizenz"] == "CC BY-SA 4.0"
    from mcp.server.mcpserver.exceptions import ToolError
    with pytest.raises(ToolError, match="Lizenz"):
        mcp_dienst.medium_holen_text(s, pid(s), KLASSE, "geographie", "File:Unfrei.jpg")


def test_entwurfsseite_medium_an_karte(app_mit_konto, k, inhalte, post, commons):
    s = app_mit_konto
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "geographie/2026-10-20-himmel.md",
                               EINTRAG.format(medium=""))
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(f"/konto/entwuerfe/{e.id}")
    assert "Bild, Ton oder Video an eine Karte" in r.text
    # an own photo needs the confirmation
    r = c.post(f"/konto/entwuerfe/{e.id}/medium",
               data={"csrf": c.cookies["hp_csrf"], "karte": "1"},
               files={"datei": ("windrose.png", png(500, 500), "image/png")})
    assert r.status_code == 400 and "Bitte bestätigen" in r.text
    r = c.post(f"/konto/entwuerfe/{e.id}/medium",
               data={"csrf": c.cookies["hp_csrf"], "karte": "1", "selbst": "ja"},
               files={"datei": ("windrose.png", png(500, 500), "image/png")})
    assert r.status_code == 200 and "windrose.webp an Karte 2 gesetzt" in r.text
    s.expire_all()
    text = s.get(Entwurf, e.id).markdown
    assert '  id: osten\n  B: medien/windrose.webp "Quelle: selbst fotografiert"\n  A: [Westen]' \
        in text
    # shown in the card, served from the store
    assert f'<img src="/konto/entwuerfe/{e.id}/medium/windrose.webp"' in r.text
    bild = c.get(f"/konto/entwuerfe/{e.id}/medium/windrose.webp")
    assert bild.status_code == 200 and bild.headers["content-type"] == "image/webp"
    # from Commons onto the first card
    r = c.post(f"/konto/entwuerfe/{e.id}/medium",
               data={"csrf": c.cookies["hp_csrf"], "karte": "0",
                     "commons": "https://commons.wikimedia.org/wiki/File:Kompass.png"})
    assert "kompass.webp an Karte 1 gesetzt (Anna Muster" in r.text


def test_uebersicht_und_loeschen(app_mit_konto, k, inhalte, post):
    s = app_mit_konto
    k.quelle = "db"
    s.commit()
    benutzt = medien.speichern(s, k, "geographie", "Karte.png", png(400, 300), "selbst",
                               "selbst", pid(s))
    frei_ = medien.speichern(s, k, "geographie", "Uebrig.png", png(200, 200), "selbst",
                             "selbst", pid(s))
    text = EINTRAG.format(medium="  " + medien.zeile(benutzt) + "\n")
    e, _ = entwuerfe.speichern(s, pid(s), k, inhalte, "geographie/2026-10-20-himmel.md", text)
    entwuerfe.freigeben(s, pid(s), e, inhalte, ohne_scan_bestaetigt=True)
    s.commit()
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = c.get(f"/konto/videos/?klasse={KLASSE}")
    # each subject folded, with what it has; the filter names the unused ones
    assert '<details class="bereich" id="fach-geographie">' in r.text
    assert "2 Medien, 1 ungenutzt" in r.text and "Nur ungenutzte Medien (1)" in r.text
    assert f'<img src="/konto/videos/medium/{benutzt.id}"' in r.text
    assert "in: Himmelsrichtungen" in r.text and "in keinem Eintrag" in r.text
    assert c.get(f"/konto/videos/medium/{benutzt.id}").headers["content-type"] == "image/webp"
    nur = c.get(f"/konto/videos/?klasse={KLASSE}&nur=ungenutzt").text
    assert f'id="m-{frei_.id}"' in nur and f'id="m-{benutzt.id}"' not in nur
    # in use: not removed (the packages need it)
    r = c.post("/konto/videos/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "geographie", "medium": str(benutzt.id),
                                       "aktion": "medium_entfernen"})
    assert r.status_code == 400 and "steht noch in „Himmelsrichtungen“" in r.text
    # deleted: back to the same place, the subject open, the message there
    r = c.post("/konto/videos/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "fach": "geographie", "anker": f"m-{benutzt.id}",
                                       "medium": str(frei_.id), "aktion": "medium_entfernen"},
               follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith(f"#m-{benutzt.id}")
    r = c.get(r.headers["location"].split("#")[0])
    assert '<details class="bereich" id="fach-geographie" open>' in r.text
    assert "uebrig.webp ist aus den Medien der Klasse gelöscht" in r.text
    assert [m.name for m in medien.liste(s, k)] == ["karte.webp"]
    # all unused at once, only with the tick
    for n in ("a", "b"):
        medien.speichern(s, k, "englisch", f"{n}.png", png(50 + len(n), 50), "selbst", "selbst")
    s.commit()
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "aktion": "ungenutzte_entfernen"}
    assert c.post("/konto/videos/", data=daten).status_code == 400
    r = c.post("/konto/videos/", data={**daten, "bestaetigt": "ja"})
    assert "2 ungenutzte(s) Medium/Medien gelöscht" in r.text
    assert [m.name for m in medien.liste(s, k)] == ["karte.webp"]
    # another person (no moderator) does not see the files
    from test_scans import ANDERE_MAIL
    from heftpilot_server import konten
    konten.anlegen(s, ANDERE_MAIL, "Eltern", KLASSE)
    andere = neuer_browser()
    anmelden_als(andere, post, ANDERE_MAIL)
    assert andere.get(f"/konto/videos/medium/{benutzt.id}").status_code == 404


def test_altes_servervideo_gilt_als_benutzt(app_mit_konto, k, monkeypatch):
    """A large video imported before the store has a stand-in checksum of its
    server path: it still counts as used by its name (it was deleted as
    „in keinem Eintrag“, 22.10.2026)."""
    from heftpilot_server.models import KarteMedium, Medium
    s = app_mit_konto
    d = entwuerfe.dokument_zu(s, k, "geographie/2026-10-02-luftbilder.md")
    alt = Medium(sha256="0" * 64, art="video", ablage="server", quelle="q",
                 pfad_alt="5/geographie/flug-hd.mp4")
    s.add(alt)
    s.flush()
    s.add(KarteMedium(karte_id=d.karten[0].id, seite="vorne", pos=9, medium_id=alt.id))
    monkeypatch.setattr(medien, "video_umwandeln", lambda daten, endung: b"\0" * 2000)
    monkeypatch.setattr(medien, "VIDEO_PAKET", 1000)
    m = medien.speichern(s, k, "geographie", "Flug-HD.mp4", b"x", "q", "repo")
    assert m.name == "flug-hd.mp4"
    assert medien.in_gebrauch(s, k, m) == [d.titel]
    with pytest.raises(medien.MedienFehler, match="steht noch in"):
        medien.entfernen(s, k, m.id)


def test_platzhalter_im_format(inhalte):
    datei = inhalte / "2026-27" / "5" / "5c" / "geographie" / "2026-10-20-himmel.md"
    datei.write_text(EINTRAG.format(medium='  B: commons:"Datei:Kompass.png"\n'),
                     encoding="utf-8")
    b = fmt.Bericht(inhalte)
    fmt.datei_lesen(inhalte, datei, b)
    assert any("Commons-Datei noch nicht geholt" in f for f in b.fehler)


def test_uebernehmen_aus_dem_repo(app_mit_konto, k, inhalte):
    s = app_mit_konto
    neu = medien.uebernehmen(s, k, inhalte, inhalte / "www")
    assert [(m.name, m.stand, m.herkunft) for m in neu] == [("bild.jpg", "frei", "repo")]
    assert medien.uebernehmen(s, k, inhalte, inhalte / "www") == []
    assert s.scalars(select(Ablagemedium)).one().quelle == "Wikimedia Commons, CC0"
