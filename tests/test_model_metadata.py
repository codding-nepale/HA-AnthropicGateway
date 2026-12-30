"""Offline checks for the model-name repair.

The module under test is loaded by path rather than imported as part of the
package, so these run without Home Assistant installed.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys
import time
import types
from typing import Any

import pytest

MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "custom_components"
    / "anthropic_gateway"
    / "model_metadata.py"
)


def _load() -> Any:
    """Load model_metadata without pulling in the rest of the package."""
    spec = importlib.util.spec_from_file_location("_model_metadata", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


metadata = _load()


class _Model:
    """Stands in for the SDK's ModelInfo."""

    def __init__(self, identifier: Any, display_name: Any = None) -> None:
        self.id = identifier
        self.display_name = display_name


@pytest.mark.parametrize(
    ("identifier", "expected"),
    [
        ("claude-haiku-5-5", "Claude Haiku 5.5"),
        ("claude-opus-5-6", "Claude Opus 5.6"),
        ("claude-sonnet-4-5-20250929", "Claude Sonnet 4.5 20250929"),
        ("claude-3-5-sonnet-latest", "Claude 3.5 Sonnet Latest"),
        ("gpt-oss-120b", "Gpt Oss 120b"),
        ("mixtral_8x7b", "Mixtral 8x7b"),
        ("single", "Single"),
        ("already Spaced", "Already Spaced"),
    ],
)
def test_a_name_is_derived_from_the_identifier(identifier: str, expected: str) -> None:
    """Any identifier reads as words, with version digits kept together."""
    assert metadata.display_name_from_id(identifier) == expected


def test_a_missing_name_is_filled_in() -> None:
    """A model the gateway sent without a name gets one."""
    model = _Model("claude-haiku-5-5")
    assert metadata.repair(model) is True
    assert model.display_name == "Claude Haiku 5.5"


def test_a_name_the_gateway_sent_is_kept() -> None:
    """Nothing is overwritten: the gateway's own wording wins."""
    model = _Model("claude-haiku-5-5", "Haiku, fifth of its name")
    assert metadata.repair(model) is False
    assert model.display_name == "Haiku, fifth of its name"


@pytest.mark.parametrize("identifier", [None, "", "   ", 42])
def test_nothing_is_invented_without_an_identifier(identifier: Any) -> None:
    """With no usable identifier there is nothing to derive a name from."""
    model = _Model(identifier)
    assert metadata.repair(model) is False
    assert model.display_name is None


def test_a_page_without_private_attributes_does_not_raise() -> None:
    """Reading the client off a bare pydantic page must stay safe."""

    class Unprepared:
        def __getattr__(self, name: str) -> Any:
            raise TypeError("'NoneType' object is not subscriptable")

    assert metadata._owner_client(Unprepared()) is None


def test_an_unknown_client_is_not_repaired() -> None:
    """Only clients this integration redirected are touched."""

    class Client:
        pass

    assert metadata._is_routed(Client()) is False
    assert metadata._is_routed(None) is False


def test_a_remembered_client_is_recognised() -> None:
    """A redirected client is recognised by identity, not by address."""

    class Client:
        pass

    client = Client()
    metadata.remember_routed_client(client)
    assert metadata._is_routed(client) is True


def test_a_long_identifier_stays_cheap() -> None:
    """A digit-heavy identifier must not stall the event loop.

    Gathering a run of numbers and joining it once is linear; growing the
    string one digit at a time was quadratic, and a long enough identifier
    served by the far end froze Home Assistant for tens of seconds.
    """
    identifier = "-".join(["1"] * 50_000)
    started = time.monotonic()
    name = metadata.display_name_from_id(identifier)
    assert time.monotonic() - started < 2.0
    assert name == "1" + ".1" * 49_999


def test_install_declines_when_the_sdk_is_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the SDK there is nothing to wrap, and nothing to raise."""

    def _missing(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(
        metadata, "importlib", types.SimpleNamespace(import_module=_missing)
    )
    assert metadata.install() is False


def test_install_declines_when_the_sdk_moved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A reshaped SDK must leave redirection working rather than raise.

    The repair is cosmetic; the redirection beside it is what keeps a
    gateway key away from api.anthropic.com.
    """

    class Page:
        """No _get_page_items any more."""

    class Models:
        """No retrieve any more."""

    class Info:
        """Still a model type."""

    moved = {
        "anthropic.pagination": types.SimpleNamespace(AsyncPage=Page),
        "anthropic.resources.models": types.SimpleNamespace(AsyncModels=Models),
        "anthropic.types": types.SimpleNamespace(ModelInfo=Info),
    }
    monkeypatch.setattr(
        metadata, "importlib", types.SimpleNamespace(import_module=moved.__getitem__)
    )
    assert metadata.install() is False


requires_sdk = pytest.mark.skipif(
    importlib.util.find_spec("anthropic") is None,
    reason="the anthropic SDK is not installed",
)


def _page(client: Any) -> Any:
    """Build the page shape the SDK hands back for /v1/models."""
    from anthropic.pagination import AsyncPage
    from anthropic.types import ModelInfo

    page = AsyncPage[ModelInfo].construct(
        data=[ModelInfo.construct(id="claude-haiku-5-5", object="model")],
        has_more=False,
    )
    page._set_private_attributes(model=ModelInfo, options=None, client=client)
    return page


@requires_sdk
def test_the_sdk_classes_are_wrapped() -> None:
    """Installing twice is a no-op and reports success."""
    assert metadata.install() is True
    assert metadata.install() is True


@requires_sdk
def test_a_routed_client_gets_names_through_the_page() -> None:
    """Listing models through a gateway yields readable names."""

    class Client:
        pass

    client = Client()
    metadata.install()
    metadata.remember_routed_client(client)
    names = [model.display_name for model in _page(client)._get_page_items()]
    assert names == ["Claude Haiku 5.5"]


@requires_sdk
def test_a_direct_client_is_left_alone() -> None:
    """A client talking to Anthropic itself is never rewritten."""

    class Client:
        pass

    metadata.install()
    names = [model.display_name for model in _page(Client())._get_page_items()]
    assert names == [None]
