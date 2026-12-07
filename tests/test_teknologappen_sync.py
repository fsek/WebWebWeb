# type: ignore
import uuid

import pytest

from db_models.council_model import Council_DB
from db_models.post_model import Post_DB
from db_models.teknologappen_synced_member_model import TeknologappenSyncedMember_DB
from services.teknologappen.client import TeknologappenError
from services.teknologappen.sync import TeknologappenSync, to_slug
from .basic_factories import auth_headers, create_membered_user

ME = "api-key:f-web"
ROOT = "tlth.f"


class FakeClient:
    """In-memory stand-in for Teknologappen"""

    def __init__(self):
        self.groups = {}
        self.members = {}
        self.calls = []
        self.root = self.add_group(ROOT, admins=[ME])

    def add_group(self, path, admins=None, members=None, deleted=False):
        gid = str(uuid.uuid4())
        self.groups[gid] = {
            "id": gid,
            "path": path,
            "name": {"sv": path},
            "description": {},
            "limit_membership_visibility": False,
            "propagate_member_visibility_access": True,
            "deleted": deleted,
            "logo_id": "logo",
            "logo_url": "",
            "admin_ids": list(admins or []),
        }
        self.members[gid] = set(members or [])
        return gid

    def by_path(self, path):
        return next(g for g in self.groups.values() if g["path"] == path)

    def get_me(self):
        return {"id": ME, "admin_group_ids": []}

    def get_group_tree(self):
        return [dict(g, admin_ids=list(g["admin_ids"])) for g in self.groups.values()]

    def put_group(self, group_id, body):
        self.calls.append(("put_group", body["path"]))
        existing = self.groups.get(group_id)
        admins = existing["admin_ids"] if existing else [ME]
        self.groups[group_id] = {**body, "id": group_id, "deleted": False, "logo_url": "", "admin_ids": admins}
        self.members.setdefault(group_id, set())

    def add_group_admin(self, group_id, user_id):
        self.calls.append(("add_admin", self.groups[group_id]["path"]))
        self.groups[group_id]["admin_ids"].append(user_id)

    def _require_admin(self, group_id):
        if ME not in self.groups[group_id]["admin_ids"]:
            raise TeknologappenError(403, "not admin")

    def get_group_members(self, group_id):
        self._require_admin(group_id)
        return sorted(self.members[group_id])

    def add_group_member(self, group_id, member_id):
        self._require_admin(group_id)
        self.calls.append(("add_member", member_id))
        self.members[group_id].add(member_id)

    def remove_group_member(self, group_id, member_id):
        self._require_admin(group_id)
        self.calls.append(("remove_member", member_id))
        if member_id not in self.members[group_id]:
            raise TeknologappenError(404, "not a member")
        self.members[group_id].discard(member_id)


@pytest.fixture
def tapp():
    return FakeClient()


@pytest.fixture
def council(db_session):
    council = Council_DB(name_sv="Styrelsen", name_en="The Board", description_sv="", description_en="")
    db_session.add(council)
    db_session.commit()
    return council


@pytest.fixture
def post(db_session, council):
    post = Post_DB(name_sv="Vice Ordförande", name_en="Vice Chair", council_id=council.id)
    db_session.add(post)
    db_session.commit()
    return post


def make_user(client, db_session, n, stil_id):
    user = create_membered_user(client, db_session, email=f"tapp{n}@example.com")
    user.stil_id = stil_id
    db_session.commit()
    return user


def run(db_session, tapp, mode="on"):
    db_session.expire_all()
    return TeknologappenSync(db_session, tapp, ROOT, mode).run()


def recorded(db_session, group_id):
    rows = db_session.query(TeknologappenSyncedMember_DB).filter_by(group_id=group_id).all()
    return {r.member_id for r in rows}


def test_slug():
    assert to_slug("Vice Ordförande") == "vice_ordforande"
    assert to_slug("  Sexmästare (SM) ") == "sexmastare_sm"
    assert to_slug("!!!") == ""


def test_creates_groups_and_adds_holders(client, db_session, tapp, post):
    user = make_user(client, db_session, 1, "ab1234cd-s")
    user.posts.append(post)
    db_session.commit()

    summary = run(db_session, tapp)

    group = tapp.by_path("tlth.f.styrelsen.vice_ordforande")
    assert tapp.by_path("tlth.f.styrelsen")["id"] == post.council.teknologappen_group_id
    assert post.teknologappen_group_id == group["id"]
    assert tapp.members[group["id"]] == {"lund-university:ab1234cd-s"}
    assert recorded(db_session, group["id"]) == {"lund-university:ab1234cd-s"}
    assert summary.created_groups == 2 and summary.added == 1 and summary.failures == 0


def test_skips_unheld_posts_and_users_without_stil_id(client, db_session, tapp, post):
    user = make_user(client, db_session, 1, None)
    user.posts.append(post)
    db_session.commit()

    summary = run(db_session, tapp)

    assert summary.created_groups == 0
    assert post.teknologappen_group_id is None
    assert any("no stil-id" in line for line in summary.log)


def test_removes_only_members_we_added(client, db_session, tapp, post):
    anna = make_user(client, db_session, 1, "an1111na-s")
    anna.posts.append(post)
    db_session.commit()
    run(db_session, tapp)
    gid = post.teknologappen_group_id

    # Someone adds Bob by hand in the app
    tapp.members[gid].add("lund-university:bo2222bb-s")

    # Anna leaves the post, Carl takes over
    anna.posts.remove(post)
    carl = make_user(client, db_session, 2, "ca3333rl-s")
    carl.posts.append(post)
    db_session.commit()

    summary = run(db_session, tapp)

    assert tapp.members[gid] == {"lund-university:bo2222bb-s", "lund-university:ca3333rl-s"}
    assert recorded(db_session, gid) == {"lund-university:ca3333rl-s"}
    assert summary.removed == 1 and summary.added == 1


def test_stil_id_change_swaps_member(client, db_session, tapp, post):
    user = make_user(client, db_session, 1, "ab1234cd-s")
    user.posts.append(post)
    db_session.commit()
    run(db_session, tapp)

    user.stil_id = "zz9999zz-s"
    db_session.commit()
    run(db_session, tapp)

    assert tapp.members[post.teknologappen_group_id] == {"lund-university:zz9999zz-s"}


def test_links_and_claims_existing_group(client, db_session, tapp, post):
    tapp.add_group("tlth.f.styrelsen")
    gid = tapp.add_group(
        "tlth.f.styrelsen.vice_ordforande",
        members=["lund-university:ab1234cd-s", "lund-university:ha5555nd-s"],
    )
    user = make_user(client, db_session, 1, "ab1234cd-s")
    user.posts.append(post)
    db_session.commit()

    summary = run(db_session, tapp)

    assert post.teknologappen_group_id == gid
    assert summary.created_groups == 0 and summary.claimed == 1 and summary.added == 0
    # We climbed from the root to become admin of both groups
    assert ("add_admin", "tlth.f.styrelsen") in tapp.calls
    assert ("add_admin", "tlth.f.styrelsen.vice_ordforande") in tapp.calls
    # The hand-added member is not ours, so it is left alone
    assert recorded(db_session, gid) == {"lund-university:ab1234cd-s"}


def test_member_removed_in_app_is_readded(client, db_session, tapp, post):
    user = make_user(client, db_session, 1, "ab1234cd-s")
    user.posts.append(post)
    db_session.commit()
    run(db_session, tapp)
    gid = post.teknologappen_group_id

    tapp.members[gid].clear()
    run(db_session, tapp)

    assert tapp.members[gid] == {"lund-university:ab1234cd-s"}


def test_deleted_post_is_cleaned_up(client, db_session, tapp, post):
    user = make_user(client, db_session, 1, "ab1234cd-s")
    user.posts.append(post)
    db_session.commit()
    run(db_session, tapp)
    gid = post.teknologappen_group_id
    tapp.members[gid].add("lund-university:bo2222bb-s")

    db_session.delete(post)
    db_session.commit()
    run(db_session, tapp)

    assert tapp.members[gid] == {"lund-university:bo2222bb-s"}
    assert recorded(db_session, gid) == set()


def test_dry_run_changes_nothing(client, db_session, tapp, post):
    user = make_user(client, db_session, 1, "ab1234cd-s")
    user.posts.append(post)
    db_session.commit()

    summary = run(db_session, tapp, mode="dry-run")

    assert summary.dry_run and summary.created_groups == 2 and summary.added == 1
    assert tapp.calls == []
    assert post.teknologappen_group_id is None
    assert db_session.query(TeknologappenSyncedMember_DB).count() == 0
    assert all(line.startswith("[dry-run]") for line in summary.log)


def test_missing_root_fails(db_session, tapp):
    with pytest.raises(Exception, match="root group"):
        TeknologappenSync(db_session, tapp, "tlth.nope", "on").run()


def test_sync_endpoint_requires_permission(client, member_token):
    response = client.post("/teknologappen/sync", headers=auth_headers(member_token))
    assert response.status_code == 403


def test_sync_endpoint_requires_config(client, admin_token, monkeypatch):
    monkeypatch.delenv("TEKNOLOGAPPEN_API_KEY", raising=False)
    response = client.post("/teknologappen/sync", headers=auth_headers(admin_token))
    assert response.status_code == 503


# ---- scheduler ----

import asyncio
import time

import fakeredis

from services.teknologappen import scheduler


def test_is_due_debounces_requests_and_respects_interval(monkeypatch):
    async def check():
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        monkeypatch.setenv("TEKNOLOGAPPEN_SYNC_INTERVAL_MINUTES", "60")

        # Never run before -> due
        assert await scheduler._is_due(redis)

        await redis.set(scheduler.LAST_RUN_KEY, str(time.time()))
        assert not await scheduler._is_due(redis)

        # A fresh request waits for the debounce, an old one is due
        await redis.set(scheduler.REQUESTED_KEY, str(time.time()))
        assert not await scheduler._is_due(redis)
        await redis.set(scheduler.REQUESTED_KEY, str(time.time() - scheduler.DEBOUNCE_SECONDS - 1))
        assert await scheduler._is_due(redis)

        # Interval 0 disables the timer, but requests still work
        await redis.delete(scheduler.REQUESTED_KEY, scheduler.LAST_RUN_KEY)
        monkeypatch.setenv("TEKNOLOGAPPEN_SYNC_INTERVAL_MINUTES", "0")
        assert not await scheduler._is_due(redis)

    asyncio.run(check())


def test_only_one_sync_runs_at_a_time(monkeypatch):
    monkeypatch.setattr(scheduler, "run_sync", lambda mode: mode)

    async def check():
        redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
        await redis.set(scheduler.REQUESTED_KEY, "1")

        await redis.set(scheduler.LOCK_KEY, "someone-else")
        assert await scheduler.try_run_locked(redis, "on") is None

        await redis.delete(scheduler.LOCK_KEY)
        assert await scheduler.try_run_locked(redis, "on") == "on"
        # The request is consumed, the run recorded and the lock released
        assert await redis.get(scheduler.REQUESTED_KEY) is None
        assert await redis.get(scheduler.LAST_RUN_KEY) is not None
        assert await redis.get(scheduler.LOCK_KEY) is None

    asyncio.run(check())
