"""Fixed link between an entry and its photos (step 2 of entwurf-themen.md).

Until now the server guessed which photos belong to an entry from the date
or page number of their spot. From now on the link is stored. This
migration links the existing entries once, by the same rules the guessing
used:

1. every spot of a notebook with its transcription: the vocabulary page or
   entry with this page number (`heftseite`) resp. date and the same
   notebook number – all photos at the spot that are not locked;
   (all entries of the spot: one notebook page may hold two dated entries;
   only entries that are in the app);
2. approved drafts: the photos of their scans that are at the place of the
   entry, or – if none is – the photos of the scan with learning content.

Written with plain SQL so it does not depend on later code.
"""
import json
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


U, D, I, S = sa.Uuid(), sa.Date(), sa.Integer(), sa.Text()


def _abfrage(sql, spalten, **parameter):
    """A typed query: ids as UUID and dates as dates on Postgres and SQLite."""
    q = sa.text(sql).columns(*(sa.column(n, t) for n, t in spalten))
    if parameter:
        q = q.bindparams(*(sa.bindparam(n, type_=t) for n, t in parameter.items()))
    return q


def upgrade():
    op.create_table(
        "dokument_seite",
        sa.Column("dokument_id", sa.Uuid(), nullable=False),
        sa.Column("scan_seite_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False, server_default="1"),
        sa.ForeignKeyConstraint(["dokument_id"], ["dokument.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["scan_seite_id"], ["scan_seite.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("dokument_id", "scan_seite_id"),
    )
    op.create_index("ix_dokument_seite_scan_seite_id", "dokument_seite", ["scan_seite_id"])
    verbinden(op.get_bind())


def verbinden(conn):
    """The links for the existing entries (also used by the test)."""
    links: dict = {}

    def dazu(d, fotos):
        vorhanden = links.setdefault(d, [])
        vorhanden.extend(f for f in fotos if f not in vorhanden)

    # 1. spots and their transcriptions
    stellen = conn.execute(_abfrage(
        "SELECT st.id, st.seite, st.datum, h.nummer, h.fach_id, h.klasse_id "
        "FROM heftstelle st JOIN heft h ON h.id = st.heft_id",
        [("id", U), ("seite", I), ("datum", D), ("nummer", I), ("fach_id", S),
         ("klasse_id", U)])).fetchall()
    for st_id, seite, datum, nummer, fach, klasse in stellen:
        # all entries of the spot (one notebook page may hold two dated entries)
        if seite is not None:
            dokumente = conn.execute(_abfrage(
                "SELECT id FROM dokument WHERE klasse_id = :k AND fach_id = :f "
                "AND heftseite = :s AND heft = :n AND status = 'freigegeben' "
                "ORDER BY schluessel", [("id", U)], k=U, f=S, s=I, n=I),
                {"k": klasse, "f": fach, "s": seite, "n": nummer}).scalars().all()
        else:
            dokumente = conn.execute(_abfrage(
                "SELECT id FROM dokument WHERE klasse_id = :k AND fach_id = :f "
                "AND datum = :d AND art <> 'vokabeln' AND heft = :n "
                "AND status = 'freigegeben' ORDER BY schluessel", [("id", U)],
                k=U, f=S, d=D, n=I),
                {"k": klasse, "f": fach, "d": datum, "n": nummer}).scalars().all()
        if not dokumente:
            continue
        fotos = conn.execute(_abfrage(
            "SELECT sp.id FROM scan_seite sp JOIN original o ON o.id = sp.original_id "
            "WHERE sp.heftstelle_id = :st AND o.gesperrt = :nein "
            "ORDER BY sp.teil, o.hochgeladen, sp.nr", [("id", U)], st=U, nein=sa.Boolean()),
            {"st": st_id, "nein": False}).scalars().all()
        for d in dokumente:
            dazu(d, fotos)

    # 2. approved drafts and their scans
    for pfad, klasse, roh in conn.execute(_abfrage(
            "SELECT pfad, klasse_id, scans FROM entwurf WHERE status = 'freigegeben' "
            "AND scans IS NOT NULL", [("pfad", S), ("klasse_id", U), ("scans", sa.JSON())]
            )).fetchall():
        scans = json.loads(roh) if isinstance(roh, str) else (roh or [])
        dok = conn.execute(_abfrage(
            "SELECT id, heft, heftseite, datum FROM dokument WHERE klasse_id = :k "
            "AND schluessel = :s", [("id", U), ("heft", I), ("heftseite", I), ("datum", D)],
            k=U, s=S), {"k": klasse, "s": pfad.removesuffix(".md")}).fetchone()
        if dok is None:
            continue
        d, heft, heftseite, datum = dok
        for sid in scans:
            try:
                oid = uuid.UUID(str(sid))
            except ValueError:
                continue
            fotos = conn.execute(_abfrage(
                "SELECT sp.id, st.seite, st.datum, h.nummer, sp.ohne_abschrift "
                "FROM scan_seite sp "
                "JOIN original o ON o.id = sp.original_id "
                "LEFT JOIN heftstelle st ON st.id = sp.heftstelle_id "
                "LEFT JOIN heft h ON h.id = st.heft_id "
                "WHERE sp.original_id = :o AND o.gesperrt = :nein ORDER BY sp.teil, sp.nr",
                [("id", U), ("seite", I), ("datum", D), ("nummer", I),
                 ("ohne_abschrift", S)], o=U,
                nein=sa.Boolean()), {"o": oid, "nein": False}).fetchall()
            passend = [f[0] for f in fotos if f[3] == (heft or 1) and (
                (f[1] is not None and f[1] == heftseite)
                or (f[2] is not None and f[2] == datum))]
            if not passend:
                # no spot fits (e.g. dated entries in a notebook by page): the
                # draft named this scan – its photos with learning content
                passend = [f[0] for f in fotos if not f[4]] or [f[0] for f in fotos]
            dazu(d, passend)

    einfuegen = sa.text("INSERT INTO dokument_seite (dokument_id, scan_seite_id, position) "
                        "VALUES (:d, :s, :p)").bindparams(
        sa.bindparam("d", type_=U), sa.bindparam("s", type_=U), sa.bindparam("p", type_=I))
    for d, fotos in links.items():
        for pos, sid in enumerate(fotos, 1):
            conn.execute(einfuegen, {"d": d, "s": sid, "p": pos})
    return sum(len(f) for f in links.values())


def downgrade():
    op.drop_index("ix_dokument_seite_scan_seite_id", "dokument_seite")
    op.drop_table("dokument_seite")
