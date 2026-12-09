"""
Thin client for the parts of the Teknologappen API the post sync needs.
API docs: https://api.teknologappen.se/v0/docs, source: https://github.com/lth-fed/backend
"""

import time
from typing import Any, TypedDict
from urllib.parse import quote

import httpx

AUTH_URL = "https://api.auth.teknologappen.se/api/v0/api-key-get-access-token"
API_URL = "https://api.teknologappen.se"
CALLBACK_URL_V1 = "https://api.teknologappen.se/v0/user/auth-callback/v1"

# Refresh the token a bit before it actually expires
TOKEN_MARGIN_SECONDS = 60

# The message of the 403 Teknologappen answers when a new group's path is taken, also by a hidden group
GROUP_EXISTS = "GRP_EXISTS"


class TeknologappenGroup(TypedDict):
    """`FatGroup` in the Teknologappen API. The group tree never includes hidden groups"""

    id: str
    path: str
    name: dict[str, str]
    description: dict[str, str]
    propagate_member_visibility_access: bool
    parent_members_can_join: bool
    deleted: bool
    logo_id: str
    logo_url: str
    admin_ids: list[str] | None


class TeknologappenPutGroup(TypedDict):
    """`PutGroup` in the Teknologappen API"""

    path: str
    name: dict[str, str]
    description: dict[str, str]
    propagate_member_visibility_access: bool
    parent_members_can_join: bool
    logo_id: str


class TeknologappenError(Exception):
    def __init__(self, status_code: int | None, message: str, api_message: str | None = None):
        super().__init__(f"Teknologappen error {status_code}: {message}")
        self.status_code = status_code
        self.message = message
        # The `message` field of Teknologappen's error body, e.g. GRP_EXISTS
        self.api_message = api_message


class TeknologappenClient:
    def __init__(self, api_key: str, http: httpx.Client | None = None):
        self._api_key = api_key
        self._http = http or httpx.Client(timeout=20)
        self._token: str | None = None
        self._token_expires_at = 0.0

    def close(self):
        self._http.close()

    def _get_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires_at:
            return self._token

        try:
            res = self._http.post(
                AUTH_URL,
                json={
                    "key": self._api_key,
                    "callback_url_v1": CALLBACK_URL_V1,
                    "default_name": "F-sektionen",
                    "default_language": "sv",
                },
            )
        except httpx.HTTPError as e:
            raise TeknologappenError(None, f"could not reach auth server: {e}") from e

        if res.status_code >= 400:
            raise TeknologappenError(res.status_code, f"authentication failed: {res.text}")

        data = res.json()
        token = data.get("access_token")
        if not token:
            raise TeknologappenError(res.status_code, "authentication response had no access token")

        self._token = token
        self._token_expires_at = time.monotonic() + int(data["expires_in"]) - TOKEN_MARGIN_SECONDS
        return token

    def _request(self, method: str, path: str, json: Any = None) -> Any:
        token = self._get_token()
        try:
            res = self._http.request(
                method, f"{API_URL}{path}", json=json, headers={"Authorization": f"Bearer {token}"}
            )
        except httpx.HTTPError as e:
            raise TeknologappenError(None, f"could not reach Teknologappen ({method} {path}): {e}") from e

        if res.status_code >= 400:
            api_message: str | None = None
            try:
                body: Any = res.json()
                if isinstance(body, dict):
                    message: Any = body.get("message")  # type: ignore[reportUnknownMemberType]
                    if isinstance(message, str):
                        api_message = message
            except ValueError:
                pass
            raise TeknologappenError(res.status_code, f"{method} {path}: {api_message or res.text}", api_message)

        if not res.content:
            return None
        return res.json()

    def get_me(self) -> dict[str, Any]:
        """The account the API key logs in as (`Me`)"""
        return self._request("GET", "/v1/user")

    def get_group_tree(self) -> list[TeknologappenGroup]:
        """Every visible group under the top groups we are a member of (e.g. all of `tlth`). Hidden groups are left out"""
        return self._request("GET", "/v1/groups/tree")

    def put_group(self, group_id: str, group: TeknologappenPutGroup) -> None:
        """Creates or fully replaces a group. The caller picks the id of new groups.
        Creating needs adminship in the parent and makes us admin of the new group.
        Changing needs adminship in the group, and moving it also in the new parent"""
        self._request("PUT", f"/v0/admin/groups/{group_id}", group)

    def add_group_admin(self, group_id: str, user_id: str) -> None:
        """Requires adminship in the group or its parent"""
        self._request("POST", f"/v0/admin/groups/{group_id}/admins", {"user_id": user_id})

    def get_group_members(self, group_id: str) -> list[str]:
        """User ids of the group's direct members, admins left out. Requires adminship in the group"""
        members = self._request("GET", f"/v0/admin/groups/{group_id}/members")
        return [m["user_id"] for m in members]

    def add_group_member(self, group_id: str, member_id: str) -> None:
        """Adds a member without an end date"""
        self._request("PUT", f"/v0/admin/groups/{group_id}/members/{quote(member_id, safe='')}", {})

    def remove_group_member(self, group_id: str, member_id: str) -> None:
        self._request("DELETE", f"/v0/admin/groups/{group_id}/members/{quote(member_id, safe='')}")
