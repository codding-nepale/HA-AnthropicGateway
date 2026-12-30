"""Constants shared by the integration and its config flow."""

DOMAIN = "anthropic_gateway"
ANTHROPIC_DOMAIN = "anthropic"

CONF_BASE_URL = "base_url"

# Outcomes of installing the wrapper. Anything other than INSTALLED is worth
# telling the user about in the interface, not only in the log.
INSTALLED = "installed"
NO_PACKAGE = "no_package"
SDK_CHANGED = "sdk_changed"

ISSUE_SDK_CHANGED = "sdk_changed"
ISSUE_ENTRY_FAILED = "gateway_entry_failed"
ISSUE_KEY_EXPOSED = "key_exposed"
