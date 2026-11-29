"""The overview (/konto/, „Übersicht“) as the entry point: one block per class with the links the
role allows (parents read and upload, moderators also drafts and scans)."""
from heftpilot_server import konten

from test_konto import KLASSE, MAIL, app_mit_konto, neuer_browser, post  # noqa: F401
from test_scans import anmelden_als


def test_eltern_und_moderator_sehen_ihre_kacheln(app_mit_konto, post):
    s = app_mit_konto
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get("/konto/").text
    assert '<span class="etikett">Eltern</span>' in seite and "<b>Lesen</b>" in seite
    assert "<b>Scannen</b>" in seite and "Inhalte-Server die Adresse" in seite
    assert '<details class="klasse" open>' in seite              # one class: open
    assert f"https://www.heftpilot.de/{KLASSE}/" in seite
    assert "<b>Freigeben" not in seite and "Weiter scannen" not in seite
    konten.moderator(s, MAIL, KLASSE)
    seite = c.get("/konto/").text
    assert '<span class="etikett">Moderator</span>' in seite and "<b>Freigeben</b>" in seite
    # „Weiter scannen“ is the top of „Fotos“: no tile of its own
    assert "<b>Weiter scannen</b>" not in seite and "/konto/scans/weiter" not in seite
    assert 'href="?ki=1#ki"' in seite
    # „Mein Konto“ below the classes, folded; open when coming from „KI verbinden“
    assert seite.index('<details class="klasse konto" id="konto">') > \
        seite.index("<b>Freigeben</b>")
    assert '<details class="klasse konto" id="konto" open>' in c.get("/konto/?ki=1").text
    # settings are collapsed with a short state; the tile opens the AI block
    assert '<details class="bereich" id="ki">' in seite and "nicht verbunden" in seite
    assert "neue Inhalte: " in seite and "1 Browser" in seite
    assert '<details class="bereich" id="ki" open>' in c.get("/konto/?ki=1").text


def test_gruppen_und_favoriten(app_mit_konto, post):
    s = app_mit_konto
    konten.moderator(s, MAIL, KLASSE)
    c = neuer_browser()
    anmelden_als(c, post, MAIL)
    seite = c.get("/konto/").text
    # the same groups for every role, by what one does, in this order
    teile = [seite.index("<b>Lesen</b>")] + [
        seite.index(f'<p class="gruppe">{g}</p>')
        for g in ("Mitmachen", "Klasse verwalten", "Einrichten")]
    assert teile == sorted(teile) and "Zu tun" not in seite       # nothing open
    # the moderator keeps books, timetable and overview with the class
    for kachel in ("Hefte", "Stundenplan", "Verlauf", "Mitglieder"):
        assert teile[2] < seite.index(f"<b>{kachel}</b>") < teile[3], kachel
    assert teile[-1] < seite.index("<b>Nach Anki</b>") < seite.index("<b>KI verbinden</b>")
    assert "Favoriten wählen" in seite and "Alle Funktionen" not in seite
    wahl = c.get("/konto/favoriten").text
    assert 'name="f_entwuerfe"' in wahl and 'name="f_scans"' not in wahl
    r = c.post("/konto/favoriten", data={"csrf": c.cookies["hp_csrf"], "f_entwuerfe": "1",
                                         "f_lesen": "1", "f_unsinn": "1"},
               follow_redirects=False)
    assert r.status_code == 303
    seite = c.get("/konto/").text
    favoriten = seite[seite.index('<p class="gruppe">Favoriten</p>'):seite.index("Alle Funktionen")]
    assert "<b>Lesen</b>" in favoriten and "<b>Freigeben</b>" in favoriten
    assert "<b>Mitglieder</b>" not in favoriten
    assert "Alle Funktionen (" in seite and "<b>Mitglieder</b>" in seite
    assert "Favoriten ändern" in seite
    assert 'name="f_lesen" value="1" checked' in c.get("/konto/favoriten").text
    # nothing ticked: as before
    c.post("/konto/favoriten", data={"csrf": c.cookies["hp_csrf"]})
    assert "Alle Funktionen" not in c.get("/konto/").text


def test_angemeldet_fuehrt_anmelden_zur_uebersicht(app_mit_konto, post):
    c = neuer_browser()
    assert c.get("/konto/anmelden").status_code == 200            # not signed in: the form
    anmelden_als(c, post, MAIL)
    r = c.get("/konto/anmelden", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("/konto/")
