from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from .base_model import BaseModel_DB


class TeknologappenSyncedMember_DB(BaseModel_DB):
    """
    A membership in a Teknologappen group that our post sync created (or claimed).
    The sync only ever removes members recorded here, so members added by hand in
    Teknologappen are left alone. The exception is a hand-added member who also
    holds the post here: the sync claims them, so they are recorded here and removed
    when they leave the post, even though they were first added by hand.

    Deliberately not foreign keys to users or posts: a row must outlive the user,
    their stil-id or the post, so we can still take the membership back out.
    """

    __tablename__ = "teknologappen_synced_member_table"

    group_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    member_id: Mapped[str] = mapped_column(String(128), primary_key=True)  # e.g. "lund-university:ab1234cd-s"
