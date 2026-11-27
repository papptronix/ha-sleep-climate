"""Oura sign-in (OAuth2) through Home Assistant's application credentials."""
from __future__ import annotations

import logging

from aiohttp import ClientResponseError

from homeassistant.components.application_credentials import (
    AuthImplementation,
    AuthorizationServer,
    ClientCredential,
)
from homeassistant.core import HomeAssistant

from .const import OAUTH2_AUTHORIZE, OAUTH2_TOKEN, OAUTH2_TOKEN_LEGACY

_LOGGER = logging.getLogger(__name__)


class OuraImplementation(AuthImplementation):
    """Tries Oura's current token endpoint first, then the legacy one.

    The current endpoint goes first because a rejected authorization-code exchange uses up the single-use code; a
    refresh-token retry is always safe."""

    async def _token_request(self, data: dict) -> dict:
        try:
            return await super()._token_request(data)
        except ClientResponseError as err:
            if self.token_url == OAUTH2_TOKEN_LEGACY or err.status not in (400, 401):
                raise
            _LOGGER.debug("Oura token endpoint returned %s; retrying the legacy endpoint", err.status)
            self.token_url = OAUTH2_TOKEN_LEGACY
            return await super()._token_request(data)


async def async_get_authorization_server(hass: HomeAssistant) -> AuthorizationServer:
    return AuthorizationServer(authorize_url=OAUTH2_AUTHORIZE, token_url=OAUTH2_TOKEN)


async def async_get_auth_implementation(
    hass: HomeAssistant, auth_domain: str, credential: ClientCredential
) -> OuraImplementation:
    return OuraImplementation(
        hass, auth_domain, credential, AuthorizationServer(authorize_url=OAUTH2_AUTHORIZE, token_url=OAUTH2_TOKEN)
    )


async def async_get_description_placeholders(hass: HomeAssistant) -> dict[str, str]:
    return {
        "developer_url": "https://developer.ouraring.com/applications",
        "redirect_url": "https://my.home-assistant.io/redirect/oauth",
    }
