# type: ignore
import uuid

import pytest

from db_models.council_model import Council_DB
from db_models.post_model import Post_DB
from db_models.teknologappen_synced_member_model import TeknologappenSyncedMember_DB
from services.teknologappen.client import GROUP_EXISTS, TeknologappenError
from services.teknologappen.sync import TeknologappenSync, to_slug
from .basic_factories import auth_headers, create_membered_user

ME = "api-key:f-web"
ROOT = "tlth.f"

PUT_GROUP_KEYS = {
    "path",
    "name",
    "description",
    "propagate_member_visibility_access",
    "parent_members_can_join",
    "logo_id",
}


class FakeClient:
    """In-memory stand-in for Teknologappen, following github.com/lth-fed/backend"""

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
            "propagate_member_visibility_access": True,
            "parent_members_can_join": False,
            "deleted": deleted,
            "logo_id": "logo",
            "logo_url": "",
            "admin_ids": list(admins or []),
        }
        self.members[gid] = set(members or [])
        return gid

    def by_path(self, path):
        return next(g for g in self.groups.values() if g["path"] == path and not g["deleted"])

    def hide(self, group_id):
        """Like DELETE /admin/groups/{id}: hides the group and everything under it"""
        path = self.groups[group_id]["path"]
        for g in self.groups.values():
            if g["path"] == path or g["path"].startswith(path + "."):
                g["deleted"] = True

    def get_me(self):
        return {"id": ME, "admin_group_ids": []}

    def get_group_tree(self):
        # Hidden groups are left out
        return [dict(g, admin_ids=list(g["admin_ids"])) for g in self.groups.values() if not g["deleted"]]

    def _path_taken(self, path, group_id):
        return any(g["path"] == path and g["id"] != group_id for g in self.groups.values())

    def put_group(self, group_id, body):
        assert set(body) == PUT_GROUP_KEYS
        existing = self.groups.get(group_id)
        parent_path = body["path"].rsplit(".", 1)[0]
        if existing is None:
            self._require_admin(self.by_path(parent_path)["id"])
        else:
            self._require_admin(group_id)
            if existing["path"].rsplit(".", 1)[0] != parent_path:
                self._require_admin(self.by_path(parent_path)["id"])
        if self._path_taken(body["path"], group_id):
            raise TeknologappenError(403, "taken", GROUP_EXISTS)
        self.calls.append(("put_group", body["path"]))

        if existing is None:
            self.groups[group_id] = {**body, "id": group_id, "deleted": False, "logo_url": "", "admin_ids": [ME]}
            self.members[group_id] = set()
            return
        old_path = existing["path"]
        for g in self.groups.values():
            if g["path"].startswith(old_path + "."):
                g["path"] = body["path"] + g["path"][len(old_path) :]
        existing.update(body)

    def add_group_admin(self, group_id, user_id):
        parent = self.groups[group_id]["path"].rsplit(".", 1)[0]
        if ME not in self.groups[group_id]["admin_ids"]:
            self._require_admin(self.by_path(parent)["id"])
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


def holder(client, db_session, post, n=1, stil_id="ab1234cd-s"):
    user = make_user(client, db_session, n, stil_id)
    user.posts.append(post)
    db_session.commit()
    return user




def test_rename_and_description_are_pushed(client, db_session, tapp, post):
    holder(client, db_session, post)
    run(db_session, tapp)
    gid = post.teknologappen_group_id

    post.name_sv = "Vice Kassör"
    post.name_en = "Vice Treasurer"
    post.description_sv = "Hjälper kassören"
    db_session.commit()
    summary = run(db_session, tapp)

    group = tapp.groups[gid]
    assert post.teknologappen_group_id == gid
    assert group["path"] == "tlth.f.styrelsen.vice_kassor"
    assert group["name"] == {"sv": "Vice Kassör", "en": "Vice Treasurer"}
    assert group["description"] == {"sv": "Hjälper kassören", "en": "Hjälper kassören"}
    assert tapp.members[gid] == {"lund-university:ab1234cd-s"}
    assert summary.updated_groups == 1 and summary.created_groups == 0

    # Nothing changed, nothing pushed
    tapp.calls.clear()
    summary = run(db_session, tapp)
    assert summary.updated_groups == 0 and tapp.calls == []


def test_council_rename_moves_its_post_groups(client, db_session, tapp, post):
    holder(client, db_session, post)
    run(db_session, tapp)

    post.council.name_sv = "Presidiet"
    db_session.commit()
    summary = run(db_session, tapp)

    assert tapp.groups[post.council.teknologappen_group_id]["path"] == "tlth.f.presidiet"
    assert tapp.groups[post.teknologappen_group_id]["path"] == "tlth.f.presidiet.vice_ordforande"
    assert summary.updated_groups == 1 and summary.failures == 0


def test_post_moved_to_another_council_moves_its_group(client, db_session, tapp, post):
    holder(client, db_session, post)
    run(db_session, tapp)
    gid = post.teknologappen_group_id

    other = Council_DB(name_sv="Näringslivsutskottet", name_en="Industry", description_sv="", description_en="")
    db_session.add(other)
    db_session.commit()
    post.council_id = other.id
    db_session.commit()
    run(db_session, tapp)

    assert post.teknologappen_group_id == gid
    assert tapp.groups[gid]["path"] == "tlth.f.naringslivsutskottet.vice_ordforande"




def test_hidden_group_is_replaced(client, db_session, tapp, post):
    holder(client, db_session, post)
    run(db_session, tapp)
    old = post.teknologappen_group_id

    tapp.hide(old)
    summary = run(db_session, tapp)

    new = post.teknologappen_group_id
    assert new != old
    # The hidden group still holds the old path
    assert tapp.groups[new]["path"] == "tlth.f.styrelsen.vice_ordforande_2"
    assert tapp.members[new] == {"lund-university:ab1234cd-s"}
    assert recorded(db_session, old) == set()
    assert recorded(db_session, new) == {"lund-university:ab1234cd-s"}
    assert summary.failures == 0

    # Settled: the next run changes nothing
    summary = run(db_session, tapp)
    assert summary.created_groups == 0 and summary.added == 0 and summary.failures == 0


def test_hidden_council_group_is_replaced(client, db_session, tapp, post):
    holder(client, db_session, post)
    run(db_session, tapp)
    old_council = post.council.teknologappen_group_id

    # Hiding the council group hides the post group under it too
    tapp.hide(old_council)
    summary = run(db_session, tapp)

    assert post.council.teknologappen_group_id != old_council
    assert tapp.groups[post.council.teknologappen_group_id]["path"] == "tlth.f.styrelsen_2"
    assert tapp.groups[post.teknologappen_group_id]["path"] == "tlth.f.styrelsen_2.vice_ordforande"
    assert tapp.members[post.teknologappen_group_id] == {"lund-university:ab1234cd-s"}
    assert summary.failures == 0




def test_hiding_a_post_removes_our_members(client, db_session, tapp, post):
    holder(client, db_session, post)
    run(db_session, tapp)
    gid = post.teknologappen_group_id
    tapp.members[gid].add("lund-university:bo2222bb-s")

    post.hide_in_teknologappen = True
    db_session.commit()
    run(db_session, tapp)

    # The group and the hand-added member stay, ours is removed
    assert post.teknologappen_group_id == gid
    assert tapp.members[gid] == {"lund-university:bo2222bb-s"}
    assert recorded(db_session, gid) == set()

    # Unhiding brings them back into the same group
    post.hide_in_teknologappen = False
    db_session.commit()
    run(db_session, tapp)
    assert tapp.members[gid] == {"lund-university:bo2222bb-s", "lund-university:ab1234cd-s"}


def test_post_endpoint_sets_and_clears_hide_in_teknologappen(client, admin_token, db_session, post):
    headers = auth_headers(admin_token)
    response = client.patch(f"/posts/{post.id}", json={"hide_in_teknologappen": True}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["hide_in_teknologappen"] is True

    response = client.patch(f"/posts/{post.id}", json={"hide_in_teknologappen": False}, headers=headers)
    assert response.json()["hide_in_teknologappen"] is False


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


# ---- client ----

import json as _json

import httpx

from services.teknologappen.client import TeknologappenClient


def test_client_requests_match_the_api():
    requests = []

    def handler(request: httpx.Request):
        requests.append((request.method, str(request.url), request.content))
        if "access-token" in str(request.url):
            return httpx.Response(200, json={"access_token": "t", "expires_in": 900})
        if request.method == "PUT" and "/groups/taken" in str(request.url):
            return httpx.Response(403, json={"message": GROUP_EXISTS, "field": None})
        if str(request.url).endswith("/members"):
            return httpx.Response(200, json=[{"user_id": "lund-university:ab1234cd-s", "name": None, "until": None}])
        return httpx.Response(200, json={})

    api = TeknologappenClient("key", http=httpx.Client(transport=httpx.MockTransport(handler)))
    api.get_me()
    api.get_group_tree()
    assert api.get_group_members("g") == ["lund-university:ab1234cd-s"]
    api.add_group_member("g", "lund-university:ab1234cd-s")
    with pytest.raises(TeknologappenError) as error:
        api.put_group("taken", {})
    assert error.value.status_code == 403 and error.value.api_message == GROUP_EXISTS

    calls = [(method, url) for method, url, _ in requests[1:]]
    assert calls == [
        ("GET", "https://api.teknologappen.se/v1/user"),
        ("GET", "https://api.teknologappen.se/v1/groups/tree"),
        ("GET", "https://api.teknologappen.se/v0/admin/groups/g/members"),
        ("PUT", "https://api.teknologappen.se/v0/admin/groups/g/members/lund-university%3Aab1234cd-s"),
        ("PUT", "https://api.teknologappen.se/v0/admin/groups/taken"),
    ]
    # Adding a member needs a body, even an empty one
    assert _json.loads(requests[4][2]) == {}
    # One token for all calls
    assert sum("access-token" in url for _, url, _ in requests) == 1
