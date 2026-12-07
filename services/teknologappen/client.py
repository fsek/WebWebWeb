"""
Thin client for the parts of the Teknologappen API the post sync needs.
API docs: https://api.teknologappen.se/v0/docs
"""

import time
from typing import Any, NotRequired, TypedDict
from urllib.parse import quote

import httpx

AUTH_URL = "https://api.auth.teknologappen.se/api/v0/api-key-get-access-token"
API_URL = "https://api.teknologappen.se/v0"
CALLBACK_URL_V1 = "https://api.teknologappen.se/v0/user/auth-callback/v1"

# Refresh the token a bit before it actually expires
TOKEN_MARGIN_SECONDS = 60


class TeknologappenGroup(TypedDict):
    """`FatGroup` in the Teknologappen API"""

    id: str
    path: str
    name: dict[str, str]
    description: dict[str, str]
    limit_membership_visibility: bool
    propagate_member_visibility_access: bool
    deleted: bool
    logo_id: str
    logo_url: str
    admin_ids: NotRequired[list[str]]


class TeknologappenPutGroup(TypedDict):
    """`PutGroup` in the Teknologappen API"""

    path: str
    name: dict[str, str]
    description: dict[str, str]
    limit_membership_visibility: bool
    propagate_member_visibility_access: bool
    logo_id: str


class TeknologappenError(Exception):
    def __init__(self, status_code: int | None, message: str):
        super().__init__(f"Teknologappen error {status_code}: {message}")
        self.status_code = status_code
        self.message = message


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
        self._token_expires_at = time.monotonic() + int(data.get("expires_in", 0)) - TOKEN_MARGIN_SECONDS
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
            try:
                message = res.json().get("message", res.text)
            except ValueError:
                message = res.text
            raise TeknologappenError(res.status_code, f"{method} {path}: {message}")

        if not res.content:
            return None
        return res.json()

    def get_me(self) -> dict[str, Any]:
        """The account the API key logs in as (`Me`)"""
        return self._request("GET", "/user")

    def get_group_tree(self) -> list[TeknologappenGroup]:
        return self._request("GET", "/groups/tree")

    def put_group(self, group_id: str, group: TeknologappenPutGroup) -> None:
        """Creates or fully replaces a group. The caller picks the id of new groups"""
        self._request("PUT", f"/admin/groups/{group_id}", group)

    def add_group_admin(self, group_id: str, user_id: str) -> None:
        """Requires adminship in the group's parent"""
        self._request("POST", f"/admin/groups/{group_id}/admins", {"user_id": user_id})

    def get_group_members(self, group_id: str) -> list[str]:
        """User ids of the group's direct members. Requires adminship in the group"""
        members = self._request("GET", f"/admin/groups/{group_id}/members")
        return [m["user_id"] for m in members]

    def add_group_member(self, group_id: str, member_id: str) -> None:
        self._request("PUT", f"/admin/groups/{group_id}/members/{quote(member_id, safe='')}")

    def remove_group_member(self, group_id: str, member_id: str) -> None:
        self._request("DELETE", f"/admin/groups/{group_id}/members/{quote(member_id, safe='')}")
