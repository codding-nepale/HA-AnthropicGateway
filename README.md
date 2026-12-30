<img src="custom_components/anthropic_gateway/logo.png" alt="Anthropic" height="48">

# Anthropic Gateway — Home Assistant integration

[![Open your Home Assistant instance and open this repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=codding-nepale&repository=HA-AnthropicGateway&category=integration)

Send Home Assistant's built-in **Anthropic** integration to an endpoint of your
choosing instead of `api.anthropic.com` — while an ordinary entry on the
official API keeps working next to it.

About a hundred lines, and no fork: the official integration stays official and
keeps receiving its updates.

## What this is for

Home Assistant's Anthropic integration has one address, hard-wired. These are
the situations where that is a problem:

- **A proxy or router in front of the model.** LiteLLM, a company gateway, a
  self-hosted router that logs, rate-limits or bills requests. Anything that
  speaks the Anthropic Messages API and lives at another address.
- **Credentials you do not own directly.** An endpoint handed to you by an
  employer or a provider, where the key only works against their host.
- **Two endpoints at once.** The real reason this exists: one config entry on
  your gateway and another on the official API, both live, so something above
  them can switch from one to the other when the first returns a `429`.

If you only ever call `api.anthropic.com`, you do not need this.

## Why it takes an integration at all

Home Assistant builds its Anthropic client with the API key **and nothing
else** — no address. The Anthropic SDK then falls back to the
`ANTHROPIC_BASE_URL` environment variable.

That leaves two dead ends:

- You cannot set an environment variable for Home Assistant Core on Home
  Assistant OS. There is no supported way.
- Even if you could, that variable is process-wide. Two config entries would
  read the same address, so running a gateway and the official API side by
  side would be impossible.

The SDK also reads a profile file, but only when **no key** is passed as an
argument. Home Assistant always passes one, so that road is closed too.

This integration takes the remaining one: it wraps the SDK's client
constructor and picks the address from the key presented.

| Key presented | Where the request goes |
|---|---|
| The key declared in `configuration.yaml` | Your gateway |
| Any other key | `api.anthropic.com`, unchanged |

## Requirements

- Home Assistant **2024.9** or newer — the release that introduced the
  Anthropic integration.
- A gateway speaking the **Anthropic Messages API**: a `/v1/messages`
  endpoint authenticating with the **`x-api-key`** header. Gateways that only
  accept `Authorization: Bearer` will not work, because Home Assistant hands
  the key to the SDK, which sends it as `x-api-key`.
- The gateway's **base address** — the service root, *not* ending in `/v1`.
  The SDK appends that itself. If the suffix is left on, the integration
  strips it and says so in the log.

## Install

**With HACS** — add this repository as a custom repository, category
*Integration*, install it, restart.

**By hand** — copy `custom_components/anthropic_gateway/` into your
`config/custom_components/` folder and restart.

## Configuration

In `secrets.yaml`:

```yaml
anthropic_gateway_url: "https://your.gateway"
anthropic_gateway_key: "your-gateway-key"
```

In `configuration.yaml`:

```yaml
anthropic_gateway:
  base_url: !secret anthropic_gateway_url
  key: !secret anthropic_gateway_key
```

Then restart.

## Setting up the two entries — order matters

1. **The official entry first.** *Settings → Devices and services → Add
   integration → Anthropic*, with an Anthropic key. Nothing special happens:
   it goes straight to `api.anthropic.com`. Rename it to something
   recognisable, for instance *Anthropic direct*.
2. **Then the gateway entry.** Add Anthropic a second time, with the gateway
   key. Home Assistant validates it by calling the API — and because the key
   matches the one declared in the configuration, that call already goes to
   the gateway. Rename it, for instance *Gateway*.

Creating the gateway entry **before** installing this integration makes its
validation call reach Anthropic instead, where it is rejected and the entry
fails. Nothing is lost: once the integration is in place, it reloads that
entry on the next restart by itself.

## How it works

At startup the integration wraps `anthropic.AsyncAnthropic.__init__`. On every
client built afterwards it compares the `api_key` argument with the declared
key; on a match, and only when the caller has not already chosen one, it fills
in `base_url`.

It is careful in three ways. It never logs a key, not even a truncated one. It
installs once, so reloading cannot stack wrappers. And if a future SDK no
longer exposes `AsyncAnthropic`, it logs that and does nothing, rather than
breaking the integration it extends.

It also reloads the gateway entry at startup, but only when that entry has
actually failed — `SETUP_ERROR`, `SETUP_RETRY` or `NOT_LOADED`. Home Assistant
marks a healthy `LOADED` entry as "recoverable" too, so relying on that flag
would reload a working entry on every restart.

## What it does not do

- **It does not fail over by itself.** It makes two entries able to coexist,
  which is the prerequisite; choosing between them on a `429` belongs to
  whatever calls the conversation agents.
- **It does not translate protocols.** A gateway speaking the OpenAI API is a
  different problem — point Home Assistant's OpenAI integration at that one.
- **It touches nothing else.** Any key other than the declared one behaves
  exactly as it did before this integration existed.

## Trademarks

Anthropic and Claude are trademarks of Anthropic PBC. This project is not
affiliated with, endorsed by or sponsored by Anthropic. The brand images in
`custom_components/anthropic_gateway/` come from the Home Assistant brands
collection and are used only to identify the service this integration
connects to.

## Licence

MIT.
