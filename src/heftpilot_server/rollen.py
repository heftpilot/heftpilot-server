"""Who has which role in which class – one place for the question.

Roles of parents, pupils and moderators belong to the lasting class
(`Klassengruppe`, entwurf-19a-mitglieder.md M4a.0), so they hold for all
its school years: a family that joins in year 7 reads the entries of years
5 and 6, a moderator of the 5c is moderator of the 6c too. Everything else
(scans, drafts, packages) stays at the school year (`Klasse`).
"""
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from heftpilot_server.models import Klasse, Person, Rollenzuweisung


def rollen(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID) -> set[str]:
    """Roles of [person_id] in the lasting class of school year [klasse_id]."""
    return set(s.scalars(select(Rollenzuweisung.rolle).join(
        Klasse, Klasse.gruppe_id == Rollenzuweisung.gruppe_id).where(
        Klasse.id == klasse_id, Rollenzuweisung.person_id == person_id)))


def hat_rolle(s: Session, person_id: uuid.UUID, klasse_id: uuid.UUID, *gesucht: str) -> bool:
    return bool(rollen(s, person_id, klasse_id) & set(gesucht))


def klassen(s: Session, person_id: uuid.UUID, *gesucht: str) -> list[Klasse]:
    """All school years of the classes where [person_id] has one of the
    roles [gesucht], sorted by folder (the caller orders them for display)."""
    return s.scalars(select(Klasse).join(
        Rollenzuweisung, Rollenzuweisung.gruppe_id == Klasse.gruppe_id).where(
        Rollenzuweisung.person_id == person_id, Rollenzuweisung.rolle.in_(gesucht))
        .distinct().order_by(Klasse.ordner)).all()


def personen(s: Session, k: Klasse, *gesucht: str) -> list[Person]:
    """Members of the lasting class of [k] with one of the roles [gesucht]."""
    return s.scalars(select(Person).join(
        Rollenzuweisung, Rollenzuweisung.person_id == Person.id).where(
        Rollenzuweisung.gruppe_id == k.gruppe_id, Rollenzuweisung.rolle.in_(gesucht))
        .distinct()).all()


def anzahl(s: Session, k: Klasse, rolle: str) -> int:
    return s.scalar(select(func.count()).select_from(Rollenzuweisung).where(
        Rollenzuweisung.gruppe_id == k.gruppe_id, Rollenzuweisung.rolle == rolle))


def zuweisung(s: Session, person_id: uuid.UUID, k: Klasse, rolle: str) -> Rollenzuweisung | None:
    return s.scalar(select(Rollenzuweisung).where(
        Rollenzuweisung.person_id == person_id, Rollenzuweisung.gruppe_id == k.gruppe_id,
        Rollenzuweisung.rolle == rolle))


def vergeben(s: Session, person_id: uuid.UUID, k: Klasse, rolle: str) -> Rollenzuweisung:
    """Give [rolle] in the lasting class of [k] (no commit); existing stays."""
    r = zuweisung(s, person_id, k, rolle)
    if r is None:
        r = Rollenzuweisung(person_id=person_id, rolle=rolle, gruppe_id=k.gruppe_id)
        s.add(r)
    return r
