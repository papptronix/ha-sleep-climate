"""A small Oura API v2 client on Home Assistant's OAuth2 session."""
from __future__ import annotations

import datetime as dt
from typing import Any

from aiohttp import ClientError, ClientResponseError

from homeassistant.helpers.config_entry_oauth2_flow import OAuth2Session

from .const import OURA_API


class OuraAuthError(Exception):
    """The Oura sign-in needs renewing."""


class OuraError(Exception):
    """Oura couldn't be reached or answered with an error."""


class OuraClient:
    def __init__(self, session: OAuth2Session) -> None:
        self._session = session

    async def _get(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        """Every page of a collection (Oura splits long ranges with next_token)."""
        out: list[dict[str, Any]] = []
        params = dict(params)
        while True:
            try:
                resp = await self._session.async_request("get", OURA_API + path, params=params)
                if resp.status in (401, 403):
                    raise OuraAuthError(f"Oura answered {resp.status}")
                resp.raise_for_status()
                page = await resp.json()
            except ClientResponseError as err:
                raise OuraError(f"Oura answered {err.status}") from err
            except ClientError as err:
                raise OuraError(str(err)) from err
            out += page.get("data") or []
            nxt = page.get("next_token")
            if not nxt:
                return out
            params["next_token"] = nxt

    async def sleeps(self, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
        return await self._get("sleep", {"start_date": start.isoformat(), "end_date": end.isoformat()})

    async def readiness(self, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
        return await self._get("daily_readiness", {"start_date": start.isoformat(), "end_date": end.isoformat()})

    async def user_id(self) -> str:
        resp = await self._session.async_request("get", OURA_API + "personal_info")
        if resp.status in (401, 403):
            raise OuraAuthError(f"Oura answered {resp.status}")
        resp.raise_for_status()
        return str((await resp.json())["id"])
