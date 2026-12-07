"""
Mirrors who holds each post into Teknologappen groups.

Each post gets a group at `<root>.<council_slug>.<post_slug>`. The council and post
groups are created when needed and linked by id on Council_DB / Post_DB, so later
renames here don't break the link.

Only memberships recorded in TeknologappenSyncedMember_DB are ever removed, so
members added by hand in Teknologappen are left alone, unless they also hold the
post here. Such a member is claimed: from then on the membership counts as ours,
and it is removed when they no longer hold the post, even though it was first
added by hand. Per post group:

- desired: current holders with a stil-id, as `lund-university:<stil_id>`
- actual:  the group's direct members in Teknologappen
- ours:    our recorded rows for the group

add (desired - actual), claim (desired & actual - ours), remove (ours - desired).
Rows for groups no post links to anymore (e.g. the post was deleted) are removed too.
"""

import logging
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Callable, Literal

from sqlalchemy.orm import Session

from db_models.council_model import Council_DB
from db_models.post_model import Post_DB
from db_models.teknologappen_synced_member_model import TeknologappenSyncedMember_DB
from services.teknologappen.client import (
    TeknologappenClient,
    TeknologappenError,
    TeknologappenGroup,
    TeknologappenPutGroup,
)

logger = logging.getLogger("teknologappen")

LU_PREFIX = "lund-university:"

SyncMode = Literal["dry-run", "on"]


class SkipError(Exception):
    """This post or council can't be synced, but the rest of the sync can continue"""


@dataclass
class SyncSummary:
    dry_run: bool
    created_groups: int = 0
    linked: int = 0
    added: int = 0
    claimed: int = 0
    removed: int = 0
    failures: int = 0
    log: list[str] = field(default_factory=list)


def to_slug(name: str) -> str:
    """`Vice Ordförande` -> `vice_ordforande`"""
    decomposed = unicodedata.normalize("NFD", name.lower())
    ascii_only = "".join(c for c in decomposed if not unicodedata.combining(c))
    slug = "".join(c if c.isascii() and c.isalnum() else "_" for c in ascii_only)
    return "_".join(part for part in slug.split("_") if part)


def to_member_id(stil_id: str) -> str:
    return f"{LU_PREFIX}{stil_id.lower()}"


def _parent_path(path: str) -> str:
    return path.rsplit(".", 1)[0]


class TeknologappenSync:
    def __init__(self, db: Session, client: TeknologappenClient, root_path: str, mode: SyncMode):
        self.db = db
        self.client = client
        self.root_path = root_path
        self.dry_run = mode == "dry-run"
        self.summary = SyncSummary(dry_run=self.dry_run)

        self.groups: list[TeknologappenGroup] = []
        self.by_id: dict[str, TeknologappenGroup] = {}
        self.by_path: dict[str, TeknologappenGroup] = {}
        self.me_id = ""
        self.my_admin_group_ids: set[str] = set()
        # Groups we only pretended to become admin of (dry run), their members can't be read
        self.pretend_admin_ids: set[str] = set()
        # Groups created during this (dry) run, known to be empty
        self.new_group_ids: set[str] = set()
        # Links made during this run. Needed in dry runs, where nothing is written to the database
        self.council_links: dict[int, str] = {}
        self.post_links: dict[int, str] = {}

    # ---- helpers ----

    def _log(self, message: str):
        line = f"[dry-run] {message}" if self.dry_run else message
        self.summary.log.append(line)
        logger.info(line)

    def _warn(self, message: str):
        self.summary.log.append(f"WARNING: {message}")
        logger.warning(message)

    def _act(self, description: str, action: Callable[[], object]):
        """Runs an action that changes Teknologappen or our database, unless this is a dry run"""
        self._log(description)
        if not self.dry_run:
            action()

    def _add_group(self, group: TeknologappenGroup):
        self.groups.append(group)
        self.by_id[group["id"]] = group
        self.by_path[group["path"]] = group

    def _is_admin(self, group: TeknologappenGroup) -> bool:
        return (
            self.me_id in group.get("admin_ids", [])
            or group["id"] in self.my_admin_group_ids
            or group["id"] in self.pretend_admin_ids
        )

    def _ensure_admin(self, group: TeknologappenGroup):
        """Adminship is granted by an admin of the parent, so climb towards a group we already administer"""
        if self._is_admin(group):
            return

        parent = self.by_path.get(_parent_path(group["path"]))
        if parent is None or parent["path"] == group["path"]:
            raise SkipError(f"we are not admin of {group['path']} or any group above it")
        self._ensure_admin(parent)

        self._act(
            f"Making ourselves admin of {group['path']}",
            lambda: self.client.add_group_admin(group["id"], self.me_id),
        )
        if self.dry_run:
            self.pretend_admin_ids.add(group["id"])
        else:
            self.my_admin_group_ids.add(group["id"])

    def _create_child_group(self, parent: TeknologappenGroup, slug: str, name_sv: str, name_en: str, desc_sv: str, desc_en: str) -> TeknologappenGroup:
        self._ensure_admin(parent)
        path = f"{parent['path']}.{slug}"
        group_id = str(uuid.uuid4())
        body: TeknologappenPutGroup = {
            "path": path,
            "name": {"sv": name_sv, "en": name_en or name_sv},
            "description": {"sv": desc_sv, "en": desc_en or desc_sv},
            "limit_membership_visibility": parent["limit_membership_visibility"],
            "propagate_member_visibility_access": parent["propagate_member_visibility_access"],
            "logo_id": parent["logo_id"],
        }
        self._act(f"Creating group {path}", lambda: self.client.put_group(group_id, body))
        self.summary.created_groups += 1

        group: TeknologappenGroup = {**body, "id": group_id, "deleted": False, "logo_url": "", "admin_ids": [self.me_id]}
        self._add_group(group)
        self.new_group_ids.add(group_id)
        return group

    def _column_values(self, column) -> set[str]:
        return {value for (value,) in self.db.query(column).distinct() if value}

    def _linked_ids(self) -> set[str]:
        return (
            self._column_values(Post_DB.teknologappen_group_id)
            | self._column_values(Council_DB.teknologappen_group_id)
            | set(self.post_links.values())
            | set(self.council_links.values())
        )

    def _find_or_create(
        self,
        kind: str,
        linked_id: str | None,
        parent: TeknologappenGroup,
        name_sv: str,
        name_en: str,
        desc_sv: str,
        desc_en: str,
        link: Callable[[str], None],
    ) -> TeknologappenGroup:
        """A linked group is kept. Otherwise one at the expected path is linked, or a new one created"""
        if linked_id:
            group = self.by_id.get(linked_id)
            if group is None or group["deleted"]:
                raise SkipError(f"{kind} {name_sv}: linked group {linked_id} no longer exists in Teknologappen")
            return group

        slug = to_slug(name_sv)
        if not slug:
            raise SkipError(f"{kind} {name_sv}: the name gives an empty group path")
        path = f"{parent['path']}.{slug}"

        existing = self.by_path.get(path)
        if existing is not None:
            if existing["deleted"]:
                raise SkipError(f"{kind} {name_sv}: {path} belongs to a hidden group")
            if existing["id"] in self._linked_ids():
                raise SkipError(f"{kind} {name_sv}: {path} is already linked to something else")
            group = existing
        else:
            group = self._create_child_group(parent, slug, name_sv, name_en, desc_sv, desc_en)

        self._act(f"Linking {kind} {name_sv} to {group['path']}", lambda: link(group["id"]))
        self.summary.linked += 1
        return group

    # ---- councils & posts ----

    def _council_group(self, council: Council_DB, root: TeknologappenGroup) -> TeknologappenGroup:
        linked = council.teknologappen_group_id or self.council_links.get(council.id)

        def link(group_id: str):
            council.teknologappen_group_id = group_id
            self.db.commit()

        group = self._find_or_create(
            "council",
            linked,
            root,
            council.name_sv,
            council.name_en,
            council.description_sv or "",
            council.description_en or "",
            link,
        )
        self.council_links[council.id] = group["id"]
        return group

    def _post_group(self, post: Post_DB, root: TeknologappenGroup) -> TeknologappenGroup:
        linked = post.teknologappen_group_id or self.post_links.get(post.id)
        parent = root if linked else self._council_group(post.council, root)

        def link(group_id: str):
            post.teknologappen_group_id = group_id
            self.db.commit()

        group = self._find_or_create(
            "post",
            linked,
            parent,
            post.name_sv,
            post.name_en,
            post.description_sv,
            post.description_en,
            link,
        )
        self.post_links[post.id] = group["id"]
        return group

    # ---- members ----

    def _recorded(self, group_id: str) -> set[str]:
        rows = self.db.query(TeknologappenSyncedMember_DB).filter_by(group_id=group_id).all()
        return {row.member_id for row in rows}

    def _record(self, group_id: str, member_id: str):
        self.db.add(TeknologappenSyncedMember_DB(group_id=group_id, member_id=member_id))
        self.db.commit()

    def _unrecord(self, group_id: str, member_id: str):
        self.db.query(TeknologappenSyncedMember_DB).filter_by(group_id=group_id, member_id=member_id).delete()
        self.db.commit()

    def _remove_member(self, group: TeknologappenGroup, member_id: str, in_group: bool):
        def action():
            if in_group:
                try:
                    self.client.remove_group_member(group["id"], member_id)
                except TeknologappenError as e:
                    if e.status_code != 404:  # Already gone is fine
                        raise
            self._unrecord(group["id"], member_id)

        self._act(f"Removing {member_id} from {group['path']}", action)
        self.summary.removed += 1

    def _sync_members(self, group: TeknologappenGroup, desired: set[str]):
        if group["id"] in self.new_group_ids:
            actual: set[str] = set()
        else:
            self._ensure_admin(group)
            if group["id"] in self.pretend_admin_ids:
                self._log(f"Members of {group['path']} can be compared once we are admin of it")
                return
            actual = {m.lower() for m in self.client.get_group_members(group["id"])}

        ours = self._recorded(group["id"])

        for member_id in sorted(desired - actual):
            try:

                def add(member_id: str = member_id):
                    self.client.add_group_member(group["id"], member_id)
                    if member_id not in ours:
                        self._record(group["id"], member_id)

                self._act(f"Adding {member_id} to {group['path']}", add)
                self.summary.added += 1
            except Exception as e:
                self.db.rollback()
                self.summary.failures += 1
                self._warn(f"Could not add {member_id} to {group['path']}: {e}")

        for member_id in sorted((desired & actual) - ours):
            try:
                self._act(
                    f"Claiming {member_id} in {group['path']}",
                    lambda member_id=member_id: self._record(group["id"], member_id),
                )
                self.summary.claimed += 1
            except Exception as e:
                self.db.rollback()
                self.summary.failures += 1
                self._warn(f"Could not claim {member_id} in {group['path']}: {e}")

        for member_id in sorted(ours - desired):
            try:
                self._remove_member(group, member_id, member_id in actual)
            except Exception as e:
                self.db.rollback()
                self.summary.failures += 1
                self._warn(f"Could not remove {member_id} from {group['path']}: {e}")

    def _sync_post(self, post: Post_DB, root: TeknologappenGroup):
        desired: set[str] = set()
        for user in post.users:
            if user is None:
                continue
            if user.stil_id:
                desired.add(to_member_id(user.stil_id))
            else:
                self._log(f"{user.first_name} {user.last_name} holds {post.name_sv} but has no stil-id, skipping them")

        # Don't create groups for posts nobody holds
        if not desired and not post.teknologappen_group_id:
            return

        group = self._post_group(post, root)
        self._sync_members(group, desired)

    def _cleanup_orphans(self):
        """Removes our members from groups no post links to anymore, e.g. after the post was deleted"""
        post_group_ids = self._column_values(Post_DB.teknologappen_group_id) | set(self.post_links.values())
        orphan_ids = self._column_values(TeknologappenSyncedMember_DB.group_id) - post_group_ids

        for group_id in sorted(orphan_ids):
            group = self.by_id.get(group_id)
            members = sorted(self._recorded(group_id))
            if group is None or group["deleted"]:

                def forget(group_id: str = group_id):
                    self.db.query(TeknologappenSyncedMember_DB).filter_by(group_id=group_id).delete()
                    self.db.commit()

                self._act(f"Forgetting {len(members)} members of group {group_id}, which no longer exists", forget)
                continue

            try:
                self._ensure_admin(group)
                for member_id in members:
                    self._remove_member(group, member_id, in_group=True)
            except Exception as e:
                self.db.rollback()
                self.summary.failures += 1
                self._warn(f"Could not clean up {group['path']}: {e}")

    # ---- entry point ----

    def run(self) -> SyncSummary:
        me = self.client.get_me()
        self.me_id = me["id"]
        self.my_admin_group_ids = set(me.get("admin_group_ids", []))
        for group in self.client.get_group_tree():
            self._add_group(group)

        root = self.by_path.get(self.root_path)
        if root is None or root["deleted"]:
            raise SkipError(f"root group {self.root_path} does not exist in Teknologappen")

        posts = self.db.query(Post_DB).order_by(Post_DB.id).all()
        for post in posts:
            try:
                self._sync_post(post, root)
            except Exception as e:
                self.db.rollback()
                self.summary.failures += 1
                self._warn(f"Could not sync post {post.name_sv}: {e}")

        self._cleanup_orphans()

        s = self.summary
        self._log(
            f"Done: {s.created_groups} groups created, {s.linked} linked, {s.added} members added, "
            f"{s.claimed} claimed, {s.removed} removed, {s.failures} failures"
        )
        return s
