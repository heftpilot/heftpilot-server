"""Media type of media imported without one.

The slim Docker image has no /etc/mime.types; without it Python's mimetypes
does not know .m4a, so sounds were stored with mime NULL and delivered
without audio/mp4 – an iPhone then does not play them. The importer now uses
a fixed table (importer.MIME); this fills the rows from before.
"""
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".m4a": "audio/mp4", ".mp3": "audio/mpeg",
        ".mp4": "video/mp4", ".pdf": "application/pdf"}


def upgrade():
    for endung, mime in MIME.items():
        op.execute(f"UPDATE medium SET mime = '{mime}' WHERE mime IS NULL "
                   f"AND lower(pfad_alt) LIKE '%{endung}'")


def downgrade():
    pass    # the types are right; nothing to undo
