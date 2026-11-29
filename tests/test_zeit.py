"""Times are stored in UTC and shown in local time (Europe/Berlin)."""
from datetime import datetime, timezone

from heftpilot_server.zeit import ortszeit, zeit_text


def test_ortszeit_sommer_und_winter():
    # the upload of 13.10.2026 08:41 UTC is 10:41 on the clock in Munich
    assert zeit_text(datetime(2026, 10, 13, 8, 41, tzinfo=timezone.utc)) == "13.10.2026 10:41"
    assert zeit_text(datetime(2026, 12, 1, 23, 30, tzinfo=timezone.utc), "%d.%m.%Y") == "02.12.2026"
    # SQLite gives naive values: they count as UTC
    assert ortszeit(datetime(2026, 1, 5, 12, 0)).hour == 13
    assert zeit_text(None, leer="nie") == "nie"
