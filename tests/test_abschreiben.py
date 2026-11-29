"""The list for moderators of what is left to transcribe: every uploaded
page with its next step, and the hint after uploading."""
from sqlalchemy import select

from heftpilot_server import entwuerfe, konten
from heftpilot_server.models import Entwurf, Klasse, Original, Person, ScanSeite

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als, archiv, hochladen  # noqa: F401
from test_seiten import heftseite, jpg, pdf_aus, seiten_von, zuordnen


def _abschnitte(c):
    r = c.get(f"/konto/scans/abschreiben?klasse={KLASSE}")
    assert r.status_code == 200
    return r.text


def test_ohne_freigeschaltete_verbindung_keine_sackgasse(app_mit_konto, post, archiv,
                                                        monkeypatch):
    """Connecting an AI program not open for this account (HEFTPILOT_MCP_NUR):
    no link that leads nowhere, the way without a connection instead."""
    s = app_mit_konto
    monkeypatch.setenv("HEFTPILOT_MCP_NUR", "jemand@example.org")
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("s.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    seite = _abschnitte(c)
    assert "noch nicht\n          freigeschaltet" in seite or "noch nicht freigeschaltet" in \
        " ".join(seite.split())
    assert "?ki=1#ki" not in seite and "claude.ai" not in seite


def test_vom_upload_bis_erledigt(app_mit_konto, inhalte, post, archiv):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    assert "Nichts offen" in _abschnitte(c)
    r = hochladen(c, [("s.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    assert "Nächster Schritt" in r.text and "Zum Abschreiben (1 offen)" in r.text
    assert "Abschreiben (1)" in c.get("/konto/").text
    seite = _abschnitte(c)
    assert "1. Zuordnen (1)" in seite and "Prompt zum Kopieren" in seite
    # how to start, on top: per photo „In Claude“ or „Andere KI“, all open ones
    # in Claude at once, the way on to „Freigeben“ (27.11.2026)
    assert "„In Claude“" in seite and "„Andere KI“" in seite and "Danach unter" in seite
    assert 'href="https://claude.ai/new?q=Schreib%20in%20Heftpilot%20alle%20offenen' in seite
    # not yet assigned: Claude assigns and transcribes it as well
    assert 'href="https://claude.ai/new?q=Ordne%20in%20Heftpilot' in seite
    o = s.scalars(select(Original)).one()
    x = s.scalars(select(ScanSeite).where(ScanSeite.original_id == o.id)).one()
    c.post(f"/konto/scans/seite/{x.id}/zuordnen",
           data={"csrf": c.cookies["hp_csrf"], "datum": "2026-10-06"})
    seite = _abschnitte(c)
    assert "2. Abschreiben (1)" in seite and "Zuordnen (" not in seite
    assert f"/konto/bearbeiten/?klasse={KLASSE}&amp;scan={o.id}&amp;seite=1" in seite
    # per photo: Claude with a sentence naming exactly this photo, or another AI
    assert ">Andere KI</a>" in seite and ">In Claude</a>" in seite
    assert f"das%20Foto%20{o.id}%20ab" in seite
    # the editor: another AI on top, open for a new transcription
    editor = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1").text
    assert '<details class="bereich" id="andere-ki" open>' in editor
    assert editor.index('id="andere-ki"') < editor.index('name="markdown"')
    # „Antwort einfügen“ right below the prompt, the file name folded
    assert 'data-einfuegen="markdown"' in editor and "Dateiname ändern" in editor
    # a draft from the editor, linked with the scan
    r = c.get(f"/konto/bearbeiten/?klasse={KLASSE}&scan={o.id}&seite=1")
    text = (r.text.split('name="markdown"', 1)[1].split(">", 1)[1].split("</textarea>")[0]
            .replace("&#39;", "'").replace("&quot;", '"').replace("&amp;", "&"))
    text = text.replace("titel: Titel", "titel: Runden").replace("# Titel", "# Runden")
    c.post("/konto/bearbeiten/", data={"csrf": c.cookies["hp_csrf"], "klasse": KLASSE,
                                       "pfad": "mathe/2026-10-06-runden.md", "markdown": text,
                                       "scans": str(o.id), "aktion": "speichern"})
    e = s.scalars(select(Entwurf)).one()
    seite = _abschnitte(c)
    assert "3. Wartet auf Freigabe (1)" in seite and f"/konto/entwuerfe/{e.id}" in seite
    assert entwuerfe.offen_zu_tun(s, k) == 0
    ich = s.scalar(select(Person).where(Person.email == MAIL))
    entwuerfe.freigeben(s, ich.id, e, inhalte, selbst_bestaetigt=True)
    s.commit()
    seite = _abschnitte(c)
    assert "Erledigt" in seite and "Wartet auf Freigabe" not in seite
    assert [a.stand for a in entwuerfe.arbeitsliste(s, k)] == ["erledigt"]


def test_alle_offenen_seiten_eines_hefts_auf_einmal(app_mit_konto, inhalte, post, archiv):
    """A new upload of the vocabulary book: the rest of S. 1 (transcribed,
    to complete) and the beginning of S. 2 (new) – one prompt, one answer,
    two drafts."""
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    hochladen(c, [("v.pdf", pdf_aus(heftseite(1), heftseite(2, bis=0.5)))])
    o = s.scalars(select(Original)).one()
    o.heft.ordnung = "seite"
    s.commit()
    eins, zwei = seiten_von(s, o)
    zuordnen(c, eins, seite="1")
    zuordnen(c, zwei, seite="2")
    seite = _abschnitte(c)
    weg = f"/konto/bearbeiten/heft/?klasse={KLASSE}&amp;heft={o.heft_id}"
    assert weg in seite and "alle 2 auf einmal" in seite
    # a wrong page number can be changed from the list, before transcribing
    assert f"/konto/scans/{o.id}?zurueck=abschreiben#seite-2\">Seite ändern" in seite
    r = c.get(weg.replace("&amp;", "&"))
    assert r.status_code == 200
    assert "Abschrift „Begrüßung“ ergänzen" in r.text and "S. 2</b> – neu" in r.text
    assert "2 Heftstellen" in r.text and "Datei 1 – S. 1 (Foto 1)" in r.text
    assert "in EINEM einzigen Codeblock" in r.text and "Seite ändern</a>" in r.text
    assert "| they | sie | mehrere Personen |" in r.text and "heftseite: 2" in r.text
    stellen = r.text.split('name="stellen" value="')[1].split('"')[0]
    neu = ("---\nfach: englisch\nart: vokabeln\nschuljahr: 2026/27\njahrgang: 5\nklasse: 5c\n"
           "heftseite: 2\ntitel: Schule\nki: Gemini\n---\n\n| Englisch | Deutsch | Hinweis |\n"
           "|---|---|---|\n| school | Schule |  |\n")
    k = s.scalar(select(Klasse).where(Klasse.ordner == KLASSE))
    alt = (entwuerfe.text_von(s, entwuerfe.dokument_zu(s, k, "englisch/vokabeln-s01.md"))
           .rstrip("\n") + "\n| hello | hallo |  |\n")
    daten = {"csrf": c.cookies["hp_csrf"], "klasse": KLASSE, "heft": str(o.heft_id),
             "stellen": stellen}
    # only one file: nothing saved
    r = c.post("/konto/bearbeiten/heft/", data={**daten, "antwort": f"```\n{neu}```",
                                                "aktion": "speichern"})
    assert r.status_code == 400 and "In der Antwort sind 1 Dateien, erwartet sind 2" in r.text
    # both, the new page first and with a sentence around: sorted by the page
    antwort = f"Hier sind die Dateien:\n```markdown\n{neu}```\n\n```\n{alt}```\nViel Erfolg!"
    r = c.post("/konto/bearbeiten/heft/", data={**daten, "antwort": antwort,
                                                "aktion": "speichern"}, follow_redirects=False)
    assert r.status_code == 303 and "2%20Entw%C3%BCrfe%20gespeichert" in r.headers["location"]
    entwuerfe_ = {e.pfad: e for e in s.scalars(select(Entwurf))}
    assert set(entwuerfe_) == {"englisch/vokabeln-s01.md", "englisch/vokabeln-s02.md"}
    assert "hello | hallo" in entwuerfe_["englisch/vokabeln-s01.md"].markdown
    assert entwuerfe_["englisch/vokabeln-s02.md"].scans == [str(o.id)]
    # as asked now: both files in ONE code block (Gemini, 07.11.2026) – checked again
    r = c.post("/konto/bearbeiten/heft/", data={**daten, "antwort": f"```\n{alt}{neu}```",
                                                "aktion": "pruefen"})
    assert r.status_code == 200 and "Keine Fehler" in r.text
    seite = _abschnitte(c)
    assert "3. Wartet auf Freigabe (2)" in seite and "/konto/bearbeiten/heft/" not in seite


def test_dateien_aus_der_antwort_ohne_codeblock():
    from heftpilot_server import prompt
    text = "Gern:\n---\nfach: a\n---\n\n# A\n\n---\n\nText\n---\nfach: b\n---\n\n# B\n"
    a, b = prompt.dateien_aus_antwort(text)
    assert a.startswith("---\nfach: a") and "Text" in a and b.startswith("---\nfach: b")
    # one code block with both, as the prompt asks now
    a, b = prompt.dateien_aus_antwort(f"Hier:\n```markdown\n{text.removeprefix('Gern:')}```\n")
    assert a.startswith("---\nfach: a") and "Text" in a and b.startswith("---\nfach: b")


def test_nur_fuer_moderatoren(app_mit_konto, post, archiv):
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    r = hochladen(c, [("s.jpg", jpg(heftseite(3)))], heft="neu:mathe")
    # who is next, and where to see how far each photo is (27.11.2026)
    assert "schreiben die Moderatoren der Klasse die Seiten ab" in " ".join(r.text.split())
    assert 'href="#meine-fotos"' in r.text
    assert "Abschreiben" not in c.get("/konto/").text
    assert c.get(f"/konto/scans/abschreiben?klasse={KLASSE}").status_code == 403
