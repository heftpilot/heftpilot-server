"""Navigation between the areas of a class (decided 18.10.2026): one row on
top of every account page of a class – the same ways in the same order on
every page, filtered by role, the current page marked, what is open
highlighted. Order of the work, the same as on the overview: read, photos
(upload; a teacher sees those of her subjects), transcribe, approve,
Heftcrew, notebooks.

The account pages get it without each route passing it: `anmeldung.angemeldet`
leaves the session and the person in request.state, `lesen.seite` asks here
for every page of the account area. A page without a class (e.g. the list of
drafts of all classes) uses the class opened last (cookie hp_klasse).
"""
from fastapi import Request
from sqlalchemy import select

from heftpilot_server.models import Klasse


def wege(request: Request, klasse=None) -> list[dict] | None:
    """The ways for the signed-in person in [klasse] (or the class opened
    last); None without a signed-in person or class."""
    from heftpilot_server import entwuerfe, heftdienst, lehrkraft, rollen, scans
    angemeldet = getattr(request.state, "heftpilot", None)
    if angemeldet is None:
        return None
    s, p = angemeldet
    hier = _hier(request.url.path, request.url.query)
    k = klasse if isinstance(klasse, Klasse) else None
    if k is None and hier == "entwuerfe":
        # the drafts of all classes: the class opened last (not on the overview,
        # the settings and other pages without a class)
        ordner = request.cookies.get("hp_klasse")
        k = ordner and s.scalar(select(Klasse).where(Klasse.ordner == ordner))
    if not k:
        return None
    r = rollen.rollen(s, p.id, k.id)
    lehr = bool(lehrkraft.lehr_faecher(s, p.id, k.id))
    leitung = lehrkraft.ist_klassenleitung(s, p.id, k.id)
    mod = "moderator" in r
    if not (r or lehr or leitung):
        return None
    hochladen = scans.darf_hochladen(s, p.id, k.id)
    offen = sum(1 for e in entwuerfe.liste(s, p.id, offen=True) if e.klasse_id == k.id) \
        if (mod or lehr or leitung) else 0
    zu_tun = entwuerfe.offen_zu_tun(s, k) if mod else 0
    o = k.ordner
    # the same order as the overview (konto.KACHELN): read, the steps of the
    # work, then notebooks and Heftcrew (decided 21.10.2026)
    moegliche = [
        ("lesen", "Lesen", True, f"/konto/lesen/{o}/", 0),
        ("zeitraum", "Was war wann?", True, f"/konto/lesen/{o}/zeitraum", 0),
        ("fotos", "Scannen", hochladen, f"/konto/scans/?klasse={o}", 0),
        ("abschreiben", "Abschreiben", mod, f"/konto/scans/abschreiben?klasse={o}", zu_tun),
        ("entwuerfe", "Freigeben", mod or lehr, "/konto/entwuerfe/", offen),
        ("hefte", "Hefte", hochladen, f"/konto/scans/hefte?klasse={o}", 0),
        # weekly plan and tests at the top of the app (23.11.2026: was only
        # reachable through „Hefte“)
        ("wochenplan", "Wochenplan", mod, f"/konto/scans/hervorheben?klasse={o}", 0),
        ("heftcrew", "Heftcrew", (hochladen and heftdienst.ist_an(k)) or mod or leitung,
         f"/konto/heftdienst/?klasse={o}", 0),
    ]
    # marked on every page of its area, but a link except on the area's own
    # page: from a draft (also right after approving it) back to the list
    # without a detour through another area (21.10.2026)
    pfad = request.url.path.rstrip("/")
    return [{"schluessel": x[0], "titel": x[1], "weg": x[3], "zahl": x[4],
             "aktiv": x[0] == hier,
             "verlinkt": x[0] != hier or not pfad.endswith(x[3].split("?")[0].rstrip("/"))}
            for x in moegliche if x[2]]


def _hier(pfad: str, abfrage: str = "") -> str:
    """Which way the current page belongs to. The editor opened from a photo
    (scan=…) is part of transcribing, otherwise of approving."""
    if "/konto/bearbeiten" in pfad and "scan=" in abfrage:
        return "abschreiben"
    for anfang, schluessel in (("/zeitraum", "zeitraum"),
                               ("/konto/lesen/", "lesen"), ("/konto/scans/abschreiben", "abschreiben"),
                               ("/konto/scans/hefte", "hefte"), ("/konto/videos", "hefte"),
                               ("/konto/scans/hervorheben", "wochenplan"),
                               ("/konto/scans/", "fotos"), ("/konto/hochladen", "fotos"),
                               ("/konto/entwuerfe/", "entwuerfe"), ("/konto/bearbeiten", "entwuerfe"),
                               ("/konto/versionen", "entwuerfe"),
                               ("/konto/heftdienst/", "heftcrew")):
        if anfang in pfad:
            return schluessel
    return ""
