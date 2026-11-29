"""Contribution conditions (Datenschutz-Paket, section 11): confirmed once
per person before the first upload, with the wording's date; a new wording
asks again."""
from sqlalchemy.orm import Session

from heftpilot_server import anmeldung as an
from heftpilot_server.models import Ereignis, Person

FASSUNG = "2026-10-17"

# (title, text); a pair (du, Sie) where the reader is addressed (anrede.py)
PUNKTE = [
    (("Was du beiträgst", "Was Sie beitragen"),
     ("Fotos von Heftseiten deines Kindes, Abschriften, Bilder, Töne und Arbeitsblätter.",
      "Fotos von Heftseiten Ihres Kindes, Abschriften, Bilder, Töne und Arbeitsblätter.")),
    (("Nur, was du darfst", "Nur, was Sie dürfen"),
     "Keine Seiten aus Schulbüchern, Arbeitsheften oder Kopiervorlagen. Arbeitsblätter einer "
     "Lehrkraft nur mit ihrer Zustimmung. Den Lernstoff in eigenen Worten abzuschreiben ist "
     "erlaubt."),
    ("Keine Personen",
     "Keine Namen von Kindern oder Lehrkräften, keine Noten, keine Anmerkungen der Lehrkraft, "
     "keine Fotos von Personen."),
    ("Nutzungsrecht",
     ("Du räumst dem Betreiber ein einfaches, unentgeltliches Recht ein, den Beitrag für die "
      "Klasse zu speichern, zu bearbeiten (auch mit KI), in die App zu bringen, zu sichern und "
      "zu exportieren. Es bleibt bestehen, wenn du austrittst, damit die Klasse weiter damit "
      "üben kann; auf Wunsch wird ein Foto gelöscht.",
      "Sie räumen dem Betreiber ein einfaches, unentgeltliches Recht ein, den Beitrag für die "
      "Klasse zu speichern, zu bearbeiten (auch mit KI), in die App zu bringen, zu sichern und "
      "zu exportieren. Es bleibt bestehen, wenn Sie austreten, damit die Klasse weiter damit "
      "üben kann; auf Wunsch wird ein Foto gelöscht.")),
    ("Wer es nutzen darf",
     ("Eigene Texte und Medien sind nur für deine Klasse da, solange du nichts anderes angibst.",
      "Eigene Texte und Medien sind nur für Ihre Klasse da, solange Sie nichts anderes "
      "angeben.")),
    ("Späterer Betreiber",
     ("Das Nutzungsrecht geht auf einen späteren Betreiber von Heftpilot über. Du wirst vorher "
      "informiert und kannst austreten.",
      "Das Nutzungsrecht geht auf einen späteren Betreiber von Heftpilot über. Sie werden "
      "vorher informiert und können austreten.")),
    ("Verantwortung",
     "Wer einen Beitrag einreicht, ist für ihn verantwortlich. Eine Freistellung des Betreibers "
     "gilt nur bei Vorsatz oder grober Fahrlässigkeit."),
    ("Melden",
     "Gehört etwas nicht hierher, genügt eine Mail an den Betreiber oder ein Wort an einen "
     "Moderator. Der Inhalt wird sofort aus der App genommen, innerhalb von 7 Tagen geprüft und "
     "dann gelöscht oder wieder freigegeben; wer ihn eingereicht hat, erfährt den Grund."),
]


def punkte(p) -> list[tuple[str, str]]:
    """PUNKTE in the address of [p] (anrede.py)."""
    from heftpilot_server import anrede
    waehlen = lambda x: anrede.text(p, *x) if isinstance(x, tuple) else x  # noqa: E731
    return [(waehlen(titel), waehlen(text)) for titel, text in PUNKTE]


def punkte_fuer(sie: bool) -> list[tuple[str, str]]:
    """PUNKTE as du or Sie – for the folded text right at the upload
    (_zustimmung.html), where the page knows only the address."""
    waehlen = lambda x: (x[1] if sie else x[0]) if isinstance(x, tuple) else x  # noqa: E731
    return [(waehlen(titel), waehlen(text)) for titel, text in PUNKTE]


def bestaetigt(p: Person) -> bool:
    """[p] confirmed the current wording."""
    return p.bedingungen is not None and p.bedingungen_fassung == FASSUNG


FEHLT = ("Bitte vor dem ersten Hochladen die Beitragsbedingungen bestätigen "
         "(einmalig, im Konto unter „Beitragsbedingungen“).")


def beim_hochladen(s: Session, p: Person, formular) -> str | None:
    """Before an upload: None if [p] has confirmed the current wording or
    ticks it now (form field bedingungen=ja, or the one checkbox of the
    upload that names them: bedingungen_mit=ja with zustimmung=ja – recorded),
    else the message. Every upload path (scan page, draft page, upload
    link) asks this."""
    if bestaetigt(p):
        return None
    if formular.get("bedingungen") == "ja" or (
            formular.get("bedingungen_mit") == "ja" and formular.get("zustimmung") == "ja"):
        bestaetigen(s, p)
        return None
    return FEHLT


def bestaetigen(s: Session, p: Person) -> None:
    """Record the confirmation of the current wording (no commit)."""
    p.bedingungen, p.bedingungen_fassung = an.jetzt(), FASSUNG
    s.add(Ereignis(person_id=p.id, aktion="bedingungen_bestaetigt", objekt="person",
                   objekt_id=p.id, daten={"fassung": FASSUNG}))
