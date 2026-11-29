"""Teachers and class teachers (plan step 20, entwurf-lehrkraft.md).

A teacher has a Lehrauftrag per subject and school year: she reads the
entries of her subjects, approves, edits and locks them and sees their scans
(only to compare with the transcription, unless the uploader switched that
off). A class teacher reads all subjects of the school year and sees what
was entered and approved when – approving, locking and scans only where she
also has a Lehrauftrag. Neither invites families nor names moderators.

Roles of families and moderators hang at the lasting class (rollen.py);
teachers at the school year, they change with it.

Subjects as sets of `fach_id`; `None` means all subjects.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from heftpilot_server import rollen
from heftpilot_server.models import LESER, Fach, Klasse, Klassenleitung, Lehrauftrag


def lehr_faecher(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID) -> set[str]:
    """Subjects [person_id] teaches in school year [klasse_id]."""
    return set(s.scalars(select(Lehrauftrag.fach_id).where(
        Lehrauftrag.person_id == person_id, Lehrauftrag.klasse_id == klasse_id)))


def ist_klassenleitung(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID) -> bool:
    return s.get(Klassenleitung, (person_id, klasse_id)) is not None


def ist_lehrkraft(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID) -> bool:
    """Teacher or class teacher in school year [klasse_id]."""
    return bool(lehr_faecher(s, person_id, klasse_id)) or \
        ist_klassenleitung(s, person_id, klasse_id)


def lese_faecher(s: Session, person_id: uuid.UUID, k: Klasse) -> set[str] | None:
    """Subjects [person_id] may read in [k]: None = all (families,
    moderators, class teacher), else the subjects taught (may be empty)."""
    if rollen.hat_rolle(s, person_id, k.id, *LESER, "moderator") or \
            ist_klassenleitung(s, person_id, k.id):
        return None
    return lehr_faecher(s, person_id, k.id)


def darf_fach(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID, fach_id: str | None
              ) -> bool:
    """Approve, edit, lock entries of [fach_id] and see its scans: moderators
    always, teachers in their subjects."""
    if rollen.hat_rolle(s, person_id, klasse_id, "moderator"):
        return True
    return fach_id is not None and fach_id in lehr_faecher(s, person_id, klasse_id)


def bearbeiter_faecher(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID
                       ) -> set[str] | None:
    """Subjects whose drafts and entries [person_id] handles in the school
    year: None = all (moderator), else the subjects taught."""
    if rollen.hat_rolle(s, person_id, klasse_id, "moderator"):
        return None
    return lehr_faecher(s, person_id, klasse_id)


def klassen(s: Session, person_id: uuid.UUID) -> list[Klasse]:
    """School years where [person_id] teaches or is class teacher."""
    ids = set(s.scalars(select(Lehrauftrag.klasse_id).where(Lehrauftrag.person_id == person_id)))
    ids |= set(s.scalars(select(Klassenleitung.klasse_id).where(
        Klassenleitung.person_id == person_id)))
    return sorted((s.get(Klasse, i) for i in ids), key=lambda k: k.ordner)


def bearbeitbare_klassen(s: Session, person_id: uuid.UUID) -> list[Klasse]:
    """School years with drafts for [person_id]: moderated ones and those
    with a Lehrauftrag."""
    moderiert = rollen.klassen(s, person_id, "moderator")
    ids = {k.id for k in moderiert}
    mit_auftrag = [s.get(Klasse, i) for i in set(s.scalars(select(Lehrauftrag.klasse_id).where(
        Lehrauftrag.person_id == person_id))) if i not in ids]
    return sorted(moderiert + mit_auftrag, key=lambda k: k.ordner)


def lehrkraefte(s: Session, k: Klasse) -> list[tuple[uuid.UUID, set[str], bool]]:
    """Teachers of school year [k]: (person, subjects, class teacher)."""
    nach: dict[uuid.UUID, tuple[set[str], bool]] = {}
    for pid, fach in s.execute(select(Lehrauftrag.person_id, Lehrauftrag.fach_id).where(
            Lehrauftrag.klasse_id == k.id)):
        nach.setdefault(pid, (set(), False))[0].add(fach)
    for pid in s.scalars(select(Klassenleitung.person_id).where(Klassenleitung.klasse_id == k.id)):
        faecher, _ = nach.get(pid, (set(), False))
        nach[pid] = (faecher, True)
    return [(pid, f, kl) for pid, (f, kl) in nach.items()]


def personen_fuer_fach(s: Session, k: Klasse, fach_id: str) -> set[uuid.UUID]:
    """Teachers of [fach_id] and class teachers of [k] (for mails)."""
    ids = set(s.scalars(select(Lehrauftrag.person_id).where(
        Lehrauftrag.klasse_id == k.id, Lehrauftrag.fach_id == fach_id)))
    return ids | set(s.scalars(select(Klassenleitung.person_id).where(
        Klassenleitung.klasse_id == k.id)))


def faecher_text(s: Session, faecher) -> str:
    """'Englisch, Geographie' for subject ids."""
    namen = []
    for f in sorted(faecher or []):
        fach = s.get(Fach, f)
        namen.append(fach.name if fach else f)
    return ", ".join(namen)
