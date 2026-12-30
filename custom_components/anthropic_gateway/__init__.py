"""Point Home Assistant's Anthropic integration at a private gateway.

Home Assistant builds its Anthropic client with the API key alone and no
address, so the SDK falls back to the ANTHROPIC_BASE_URL environment
variable. That variable cannot be set on Home Assistant OS, and it would be
process-wide anyway: two config entries -- a gateway and a direct account --
would read the same address.

This integration therefore wraps the SDK's client constructor and picks the
address from the key presented. The key declared here goes to the gateway;
every other key keeps the default, api.anthropic.com. That lets both entries
live side by side, which is what makes a failover possible.

The key is read from configuration.yaml, through !secret, rather than looked
up in an existing entry. That is deliberate: Home Assistant validates a key by
calling the API *before* the entry exists, so it has no title and no data yet.
Looking the entry up would be circular, and the gateway entry could never be
created in the first place.

The wrapper is installed once, never logs a key, and disables itself if the
SDK's signature ever changes.
"""

from __future__ import annotations

import importlib
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_API_KEY, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

DOMAIN = "anthropic_gateway"
ANTHROPIC_DOMAIN = "anthropic"

CONF_BASE_URL = "base_url"
CONF_KEY = "key"

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = vol.Schema(
    {
        DOMAIN: vol.Schema(
            {
                vol.Required(CONF_BASE_URL): cv.string,
                vol.Required(CONF_KEY): cv.string,
            }
        )
    },
    extra=vol.ALLOW_EXTRA,
)

# The only states where reloading means anything: the entry failed, usually
# because it was set up before the wrapper was installed. Home Assistant also
# marks LOADED as "recoverable", hence this explicit set rather than that
# flag -- otherwise every restart would reload a healthy entry for nothing.
RELOADABLE_STATES = frozenset(
    {
        ConfigEntryState.SETUP_ERROR,
        ConfigEntryState.SETUP_RETRY,
        ConfigEntryState.NOT_LOADED,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Install the wrapper, then reload the entry if it started too early."""
    settings = config.get(DOMAIN)
    if not settings:
        return True

    base_url: str = settings[CONF_BASE_URL].rstrip("/")
    key: str = settings[CONF_KEY]

    # The address must be the service root. The SDK appends "/v1/messages"
    # itself; an address ending in "/v1" would produce "/v1/v1/messages" and
    # a 404 that is hard to trace back here.
    if base_url.endswith("/v1"):
        base_url = base_url[: -len("/v1")]
        _LOGGER.warning(
            "The gateway address ended in '/v1'; the suffix was removed, "
            "the SDK appends it itself."
        )

    installed = await hass.async_add_executor_job(_install_wrapper, base_url, key)

    if not installed:
        # The anthropic package is not installed yet; it will be once the
        # Anthropic integration sets up. Try again when Home Assistant starts.
        @callback
        def _retry_later(_event: Event) -> None:
            hass.async_create_task(_install_then_reload(hass, base_url, key))

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _retry_later)
        return True

    @callback
    def _on_start(_event: Event) -> None:
        hass.async_create_task(_reload_if_needed(hass, key))

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_start)
    return True


def _install_wrapper(base_url: str, key: str) -> bool:
    """Wrap AsyncAnthropic.__init__. Returns False if the package is missing."""
    try:
        anthropic = importlib.import_module("anthropic")
    except ImportError:
        _LOGGER.info(
            "The anthropic package is not installed yet; will try again "
            "once Home Assistant has started."
        )
        return False

    client_class = getattr(anthropic, "AsyncAnthropic", None)
    if client_class is None:
        _LOGGER.error(
            "anthropic.AsyncAnthropic not found: this integration does nothing."
        )
        return True

    if getattr(client_class, "_anthropic_gateway_installed", False):
        return True

    original = client_class.__init__

    def _init(self: Any, *args: Any, **kwargs: Any) -> Any:
        # Leave the call alone if the caller already chose an address, and
        # redirect only the key declared in configuration.yaml.
        if kwargs.get("base_url") is None and kwargs.get("api_key") == key:
            kwargs["base_url"] = base_url
            _LOGGER.info("Anthropic client pointed at the gateway.")
        return original(self, *args, **kwargs)

    client_class.__init__ = _init
    client_class._anthropic_gateway_installed = True
    _LOGGER.info(
        "Wrapper installed: the declared key goes to the gateway, "
        "every other key to Anthropic."
    )
    return True


async def _reload_if_needed(hass: HomeAssistant, key: str) -> None:
    """Reload the gateway entry only if it failed to set up."""
    for entry in hass.config_entries.async_entries(ANTHROPIC_DOMAIN):
        if entry.data.get(CONF_API_KEY) != key:
            continue
        if entry.state in RELOADABLE_STATES:
            _LOGGER.info(
                "Entry '%s' is in %s; reloading it so it picks up the gateway.",
                entry.title,
                entry.state.name,
            )
            await hass.config_entries.async_reload(entry.entry_id)


async def _install_then_reload(hass: HomeAssistant, base_url: str, key: str) -> None:
    """Second attempt, once the anthropic package exists."""
    if await hass.async_add_executor_job(_install_wrapper, base_url, key):
        await _reload_if_needed(hass, key)
