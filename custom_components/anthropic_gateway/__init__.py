"""Point Home Assistant's Anthropic integration at a private gateway.

Home Assistant builds its Anthropic client with the API key alone and no
address, so the SDK falls back to the ANTHROPIC_BASE_URL environment
variable. That variable cannot be set on Home Assistant OS, and it would be
process-wide anyway: two config entries -- a gateway and a direct account --
would read the same address.

This integration therefore wraps the SDK's client constructor and picks the
address from the key presented. Keys are held in a routing table rather than
captured in the wrapper, so removing this integration's entry stops the
redirection immediately: the wrapper itself stays in place for the life of
the process, but an empty table leaves it with nothing to do.

The wrapper is installed once, never logs a key, and disables itself if the
SDK's signature ever changes.

A gateway also tends to answer /v1/models in the OpenAI shape, without the
display names Home Assistant draws its model picker from. See
model_metadata, which derives a name from each model's own identifier so a
model released tomorrow needs no change here.
"""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_API_KEY, EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import (
    ANTHROPIC_DOMAIN,
    CONF_BASE_URL,
    DOMAIN,
    INSTALLED,
    ISSUE_ENTRY_FAILED,
    ISSUE_KEY_EXPOSED,
    ISSUE_SDK_CHANGED,
    NO_PACKAGE,
    SDK_CHANGED,
)
from .model_metadata import install as install_metadata_repair
from .model_metadata import remember_routed_client

_LOGGER = logging.getLogger(__name__)

# key -> base address. Read by the wrapper on every client it builds, so an
# entry that is unloaded stops redirecting at once.
_ROUTES: dict[str, str] = {}

# Two entries set up at once reach the installer from two executor threads,
# and reading the marker then setting it is not one step.
_INSTALL_LOCK = threading.Lock()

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


def normalise_base_url(raw: str) -> str:
    """Strip the trailing slash and the '/v1' the SDK appends itself."""
    address = raw.strip().rstrip("/")
    if address.endswith("/v1"):
        address = address[: -len("/v1")]
    return address


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Install the wrapper and start routing this entry's key."""
    base_url = normalise_base_url(entry.data[CONF_BASE_URL])
    key: str = entry.data[CONF_API_KEY]

    outcome = await hass.async_add_executor_job(_install_wrapper)

    if outcome == SDK_CHANGED:
        _issue(hass, ISSUE_SDK_CHANGED)
        return False

    ir.async_delete_issue(hass, DOMAIN, ISSUE_SDK_CHANGED)
    _ROUTES[key] = base_url

    # If an Anthropic entry built with this key is already loaded, it was set
    # up before the wrapper existed -- so the key has already been sent to
    # api.anthropic.com. Say so plainly: the fix is to rotate it.
    await _check_for_early_exposure(hass, key)

    if outcome == NO_PACKAGE:
        _LOGGER.info(
            "The anthropic package is not installed yet; the wrapper will be "
            "installed once Home Assistant has started."
        )

    @callback
    def _on_start(_event: Event) -> None:
        hass.async_create_task(_settle(hass, key))

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_start)
    )
    entry.async_on_unload(entry.add_update_listener(_reconfigured))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Stop routing this entry's key."""
    _ROUTES.pop(entry.data[CONF_API_KEY], None)
    return True


async def _reconfigured(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload after the address or the key was changed."""
    await hass.config_entries.async_reload(entry.entry_id)


def _install_wrapper() -> str:
    """Wrap AsyncAnthropic.__init__ and report what happened."""
    try:
        anthropic = importlib.import_module("anthropic")
    except ImportError:
        return NO_PACKAGE

    client_class = getattr(anthropic, "AsyncAnthropic", None)
    if client_class is None:
        _LOGGER.error(
            "anthropic.AsyncAnthropic not found: this integration cannot do "
            "anything, so requests would silently reach api.anthropic.com."
        )
        return SDK_CHANGED

    with _INSTALL_LOCK:
        if not getattr(client_class, "_anthropic_gateway_installed", False):
            original = client_class.__init__

            def _init(self: Any, *args: Any, **kwargs: Any) -> Any:
                # Leave the call alone if the caller already chose an address,
                # and redirect only keys this integration is currently routing.
                address = _ROUTES.get(kwargs.get("api_key"))
                if address and kwargs.get("base_url") is None:
                    kwargs["base_url"] = address
                    _LOGGER.debug("Anthropic client pointed at a gateway.")
                built = original(self, *args, **kwargs)
                if address:
                    # Remembered by identity for the metadata repair, and keyed
                    # on the key rather than on what was just done: the SDK's
                    # own copy() passes base_url back in, so a copy would
                    # otherwise be forgotten.
                    remember_routed_client(self)
                return built

            client_class.__init__ = _init
            client_class._anthropic_gateway_installed = True
            _LOGGER.info("Wrapper installed; routed keys will reach their gateway.")

    # Only once redirection is in place. A gateway may answer /v1/models
    # without the names Home Assistant draws its model picker from, but
    # repairing that must never be the reason a key keeps reaching
    # api.anthropic.com -- so it comes last, and it never raises.
    install_metadata_repair()
    return INSTALLED


@callback
def _issue(hass: HomeAssistant, key: str) -> None:
    """Raise a repair issue, so a failure is visible outside the log."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        key,
        is_fixable=False,
        severity=ir.IssueSeverity.ERROR,
        translation_key=key,
    )


def _gateway_entries(hass: HomeAssistant, key: str) -> list[ConfigEntry]:
    """Anthropic entries built with this key."""
    return [
        entry
        for entry in hass.config_entries.async_entries(ANTHROPIC_DOMAIN)
        if entry.data.get(CONF_API_KEY) == key
    ]


async def _check_for_early_exposure(hass: HomeAssistant, key: str) -> None:
    """Warn if the key already reached Anthropic before we could redirect it."""
    for entry in _gateway_entries(hass, key):
        if entry.state is ConfigEntryState.LOADED:
            _LOGGER.warning(
                "Entry '%s' was set up before this integration could redirect "
                "it, so its key has already been sent to api.anthropic.com. "
                "Rotate that key.",
                entry.title,
            )
            _issue(hass, ISSUE_KEY_EXPOSED)
            await hass.config_entries.async_reload(entry.entry_id)


async def _settle(hass: HomeAssistant, key: str) -> None:
    """Once started: install the wrapper if needed, then report the outcome."""
    outcome = await hass.async_add_executor_job(_install_wrapper)
    if outcome == SDK_CHANGED:
        _issue(hass, ISSUE_SDK_CHANGED)
        return
    ir.async_delete_issue(hass, DOMAIN, ISSUE_SDK_CHANGED)

    for entry in _gateway_entries(hass, key):
        if entry.state in RELOADABLE_STATES:
            _LOGGER.info(
                "Entry '%s' is in %s; reloading it so it reaches the gateway.",
                entry.title,
                entry.state.name,
            )
            await hass.config_entries.async_reload(entry.entry_id)

        # A reload that did not fix it means the address, the key or the
        # gateway itself is wrong -- only the user can settle that, so it
        # belongs in the interface rather than in the log.
        if entry.state is ConfigEntryState.LOADED:
            ir.async_delete_issue(hass, DOMAIN, ISSUE_ENTRY_FAILED)
        else:
            _issue(hass, ISSUE_ENTRY_FAILED)
        return
