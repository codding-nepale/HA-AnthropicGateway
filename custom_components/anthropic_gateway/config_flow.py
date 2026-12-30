"""Ask for the gateway address and key, and check them before saving."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_API_KEY
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import normalise_base_url
from .const import CONF_BASE_URL, DOMAIN

SCHEMA = vol.Schema(
    {
        vol.Required(CONF_BASE_URL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.URL)
        ),
        vol.Required(CONF_API_KEY): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class AnthropicGatewayConfigFlow(ConfigFlow, domain=DOMAIN):
    """Collect one gateway."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Single step: address and key, verified against the gateway."""
        errors: dict[str, str] = {}

        if user_input is not None:
            base_url = normalise_base_url(user_input[CONF_BASE_URL])
            key = user_input[CONF_API_KEY]

            await self.async_set_unique_id(base_url)
            self._abort_if_unique_id_configured()

            errors = await _check(self.hass, base_url, key)
            if not errors:
                return self.async_create_entry(
                    title=_label(base_url),
                    data={CONF_BASE_URL: base_url, CONF_API_KEY: key},
                )

        return self.async_show_form(
            step_id="user", data_schema=SCHEMA, errors=errors
        )


def _label(base_url: str) -> str:
    """A readable entry title: the host alone."""
    return base_url.split("://", 1)[-1].split("/", 1)[0] or base_url


async def _check(hass: Any, base_url: str, key: str) -> dict[str, str]:
    """Ask the gateway for its model list. Never sends the key elsewhere."""
    client = get_async_client(hass)
    try:
        response = await client.get(
            f"{base_url}/v1/models",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
            timeout=15,
        )
    except Exception:  # noqa: BLE001 - any transport failure means unreachable
        return {"base": "cannot_connect"}

    if response.status_code in (401, 403):
        return {"base": "invalid_auth"}
    if response.status_code >= 400:
        return {"base": "cannot_connect"}
    return {}
