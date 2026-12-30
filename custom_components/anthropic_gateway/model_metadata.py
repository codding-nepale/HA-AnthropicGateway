"""Give a gateway's models the display name Home Assistant expects.

Home Assistant builds its model picker from each model's ``display_name``.
A gateway that answers ``/v1/models`` in the OpenAI shape has no such field,
so the SDK parses it as ``None``. Home Assistant then hands ``{"label":
None}`` to a selector whose schema requires a string, and the resulting
validation error is turned into a bare HTTP 400: the conversation dialog
cannot be opened at all, and nothing is written to the log to say why.

The name is derived from the model's own identifier, so a model released
tomorrow is handled like any other and nothing has to be listed here:
``claude-haiku-5-5`` reads as ``Claude Haiku 5.5``.

Nothing else is filled in. A partial ``capabilities`` object, for instance,
breaks Home Assistant worse than a missing one -- it raises an
``AttributeError`` deep in the options code rather than hiding a field --
so a field the gateway did not send stays absent.
"""

from __future__ import annotations

import importlib
import logging
import threading
from typing import Any
from weakref import WeakSet

_LOGGER = logging.getLogger(__name__)

# Clients this integration pointed at a gateway. Membership is the only
# thing that makes the repair apply, so a client built for the real
# api.anthropic.com -- which always sends a display name -- is left alone.
# A weak set keeps no client alive beyond its own lifetime.
_ROUTED_CLIENTS: WeakSet[Any] = WeakSet()

# Set on the SDK classes once they are wrapped, so a second call is a no-op.
# Two entries set up at once reach install() from two executor threads, and
# reading the marker then setting it is not one step -- hence the lock.
_MARKER = "_anthropic_gateway_metadata"
_INSTALL_LOCK = threading.Lock()

# Word separators used by every model identifier seen in the wild.
_SEPARATORS = ("-", "_")

# A version number split across separators is at most two digits per part;
# anything longer is a date stamp such as 20250929 and stays its own word.
_MAX_VERSION_PART = 2


def remember_routed_client(client: Any) -> None:
    """Record a client whose address this integration replaced."""
    try:
        _ROUTED_CLIENTS.add(client)
    except TypeError:
        _LOGGER.debug("Client cannot be tracked; its models stay as served.")


def _is_routed(client: Any) -> bool:
    """Return whether this client was pointed at a gateway."""
    if client is None:
        return False
    try:
        return client in _ROUTED_CLIENTS
    except TypeError:
        return False


def _owner_client(holder: Any) -> Any:
    """Return the client behind a page or a resource, or None.

    A pydantic page whose private attributes were never initialised raises
    ``TypeError`` on attribute access rather than returning a default, so a
    plain ``getattr`` with a fallback is not enough here.
    """
    try:
        return getattr(holder, "_client", None)
    except (AttributeError, TypeError, KeyError):
        return None


def _split(identifier: str) -> list[str]:
    """Split an identifier into words on its separators."""
    spaced = identifier
    for separator in _SEPARATORS:
        spaced = spaced.replace(separator, " ")
    return spaced.split()


def _rejoin_versions(words: list[str]) -> list[str]:
    """Read "5", "5" back as "5.5" rather than as two separate words.

    A run of short numbers is gathered and joined once, rather than grown one
    digit at a time. The identifier comes from the far end, this runs on the
    event loop, and repeatedly rebuilding a string that keeps growing would
    let a long enough identifier stall Home Assistant outright.
    """
    rejoined: list[str] = []
    run: list[str] = []

    def flush() -> None:
        if run:
            rejoined.append(".".join(run))
            run.clear()

    for word in words:
        # Two digits at most: anything longer is a date stamp, not a version.
        if word.isdigit() and len(word) <= _MAX_VERSION_PART:
            run.append(word)
            continue
        flush()
        rejoined.append(word)

    flush()
    return rejoined


def _capitalise(word: str) -> str:
    """Raise the first letter and leave the rest as the gateway wrote it."""
    return word[:1].upper() + word[1:]


def display_name_from_id(identifier: str) -> str:
    """Derive a readable name from a model identifier.

    ``claude-haiku-5-5`` becomes ``Claude Haiku 5.5``. The rule is purely
    about the shape of the string, so it needs no list of known models.
    """
    words = _rejoin_versions(_split(identifier))
    return " ".join(_capitalise(word) for word in words)


def repair(model: Any) -> bool:
    """Give one model a display name if the gateway sent none."""
    if getattr(model, "display_name", None):
        return False

    identifier = getattr(model, "id", None)
    if not isinstance(identifier, str) or not identifier.strip():
        return False

    try:
        model.display_name = display_name_from_id(identifier) or identifier
    except (AttributeError, TypeError, ValueError):
        return False
    return True


def install() -> bool:
    """Wrap the two paths by which a model reaches Home Assistant.

    Listing goes through a page, retrieving one model does not, and the two
    do not share a call.

    This never raises. The repair is cosmetic, while the redirection it sits
    next to is what keeps a gateway key away from api.anthropic.com: if the
    SDK is ever reshaped, the name stays missing and the redirection still
    happens. Returns whether the repair is in place.
    """
    try:
        pagination = importlib.import_module("anthropic.pagination")
        resources = importlib.import_module("anthropic.resources.models")
        types = importlib.import_module("anthropic.types")
    except ImportError:
        return False

    page_class = getattr(pagination, "AsyncPage", None)
    models_class = getattr(resources, "AsyncModels", None)
    model_class = getattr(types, "ModelInfo", None)
    # _get_page_items is private to the SDK and generated, so read it the
    # same careful way as the rest rather than assuming it is there.
    original_items = getattr(page_class, "_get_page_items", None)
    original_retrieve = getattr(models_class, "retrieve", None)

    if (
        page_class is None
        or models_class is None
        or model_class is None
        or original_items is None
        or original_retrieve is None
    ):
        _LOGGER.warning(
            "The anthropic SDK no longer exposes the model classes this "
            "integration repairs; a gateway that omits display names will "
            "keep breaking the conversation dialog."
        )
        return False

    def _get_page_items(self: Any) -> Any:
        items = original_items(self)
        if _is_routed(_owner_client(self)):
            for item in items:
                if isinstance(item, model_class):
                    repair(item)
        return items

    async def _retrieve(self: Any, *args: Any, **kwargs: Any) -> Any:
        model = await original_retrieve(self, *args, **kwargs)
        if isinstance(model, model_class) and _is_routed(_owner_client(self)):
            repair(model)
        return model

    with _INSTALL_LOCK:
        if getattr(page_class, _MARKER, False):
            return True
        try:
            page_class._get_page_items = _get_page_items  # noqa: SLF001
            models_class.retrieve = _retrieve
            setattr(page_class, _MARKER, True)
        except (AttributeError, TypeError, ValueError):
            _LOGGER.warning(
                "The anthropic SDK would not accept the model-name repair; "
                "a gateway that omits display names will keep breaking the "
                "conversation dialog."
            )
            return False

    _LOGGER.debug("Model names will be derived for gateways that omit them.")
    return True
