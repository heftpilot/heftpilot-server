"""School holidays and public holidays in Bavaria (Heftdienst,
entwurf-heftdienst.md decision 3): no duties and no gaps there.

Holidays per school year from the Bavarian ministry
(https://www.km.bayern.de/termine/ferien-und-feiertage, Ferienordnung for
2024/25 to 2029/30) – add the next school year once a year. Public holidays
are computed (Easter). With a WebUntis subscription the cancelled lessons
come on top (later, step S1).
"""
from datetime import date, timedelta

# (first day, last day) – both school-free
FERIEN: dict[str, list[tuple[date, date]]] = {
    "2026/27": [
        (date(2026, 11, 2), date(2026, 11, 6)),      # Herbst
        (date(2026, 11, 18), date(2026, 11, 18)),    # Buß- und Bettag
        (date(2026, 12, 24), date(2027, 1, 8)),      # Weihnachten
        (date(2027, 2, 8), date(2027, 2, 12)),       # Frühjahr
        (date(2027, 3, 22), date(2027, 4, 2)),       # Ostern
        (date(2027, 5, 18), date(2027, 5, 28)),      # Pfingsten
        (date(2027, 8, 2), date(2027, 9, 13)),       # Sommer
    ],
}


def ostersonntag(jahr: int) -> date:
    """Easter Sunday (Gregorian, anonymous algorithm)."""
    a, b, c = jahr % 19, jahr // 100, jahr % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    monat = (h + l_ - 7 * m + 114) // 31
    tag = (h + l_ - 7 * m + 114) % 31 + 1
    return date(jahr, monat, tag)


def feiertage(jahr: int) -> set[date]:
    """Public holidays in Bavaria (Munich: with Mariä Himmelfahrt)."""
    o = ostersonntag(jahr)
    return {date(jahr, 1, 1), date(jahr, 1, 6), o - timedelta(days=2), o + timedelta(days=1),
            date(jahr, 5, 1), o + timedelta(days=39), o + timedelta(days=50),
            o + timedelta(days=60), date(jahr, 8, 15), date(jahr, 10, 3), date(jahr, 11, 1),
            date(jahr, 12, 25), date(jahr, 12, 26)}


def schulfrei(tag: date) -> bool:
    """Weekend, public holiday or school holidays."""
    if tag.weekday() >= 5 or tag in feiertage(tag.year):
        return True
    return any(von <= tag <= bis for liste in FERIEN.values() for von, bis in liste)


def naechste_ferien(ab: date) -> date | None:
    """First day of the next holidays (more than one day) from [ab] on."""
    kommende = [von for liste in FERIEN.values() for von, bis in liste
                if von >= ab and (bis - von).days >= 1]
    return min(kommende) if kommende else None


def schultage(montag: date) -> list[date]:
    """The school days of the week starting on [montag]."""
    return [montag + timedelta(days=i) for i in range(5)
            if not schulfrei(montag + timedelta(days=i))]
