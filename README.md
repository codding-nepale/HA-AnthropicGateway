<img src="custom_components/anthropic_gateway/logo.png" alt="Anthropic" height="48">

# Anthropic Gateway — Home Assistant integration

[![Open your Home Assistant instance and open this repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=codding-nepale&repository=HA-AnthropicGateway&category=integration)

Send Home Assistant's built-in **Anthropic** integration to an endpoint of your
choosing instead of `api.anthropic.com` — while an ordinary entry on the
official API keeps working next to it.

Set up from the interface, in fifteen languages. No fork: the official
integration stays official and keeps receiving its updates.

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
constructor and keeps a small routing table.

| Key presented | Where the request goes |
|---|---|
| A key this integration is routing | Its gateway |
| Any other key | `api.anthropic.com`, unchanged |

Because routing is a table rather than something captured inside the wrapper,
removing a gateway stops its redirection at once.

## Requirements

- Home Assistant **2024.9** or newer — the release that introduced the
  Anthropic integration.
- A gateway speaking the **Anthropic Messages API**: `/v1/models` and
  `/v1/messages`, authenticating with the **`x-api-key`** header. Gateways
  that only accept `Authorization: Bearer` will not work, because Home
  Assistant hands the key to the SDK, which sends it as `x-api-key`.

## Install

**With HACS** — add this repository as a custom repository, category
*Integration*, install it, restart.

**By hand** — copy `custom_components/anthropic_gateway/` into your
`config/custom_components/` folder and restart.

## Setting it up — order matters

1. **Add this integration first.** *Settings → Devices and services → Add
   integration → Anthropic Gateway*. Give it the gateway's base address and
   its key. It asks the gateway for its model list before saving, so a wrong
   address or a rejected key is caught on the spot rather than later.
2. **Then the official Anthropic entry**, if you want one, with your
   Anthropic key. It goes straight to `api.anthropic.com`, untouched.
3. **Then the Anthropic entry for the gateway**, with the gateway key. Home
   Assistant validates it by calling the API — and because that key is being
   routed, the call already goes to your gateway.

Adding the gateway's Anthropic entry **before** this integration sends that
key to `api.anthropic.com`, where it is rejected. The integration notices on
the next start, redirects the entry, and raises a repair telling you to
**rotate the key** — because it did leave your control, however briefly.

## What it tells you

Three repairs, in the interface rather than buried in the log:

| Repair | Meaning |
|---|---|
| **Gateway key sent to Anthropic** | The order above was not followed. Rotate that key. |
| **The gateway entry is not loading** | The address, the key or the gateway itself is wrong. |
| **Anthropic SDK has changed** | `AsyncAnthropic` is gone from the SDK; the integration refuses to load rather than silently let requests reach the default host. |

## How it works

At setup the integration wraps `anthropic.AsyncAnthropic.__init__` and adds
the entry's key to its routing table. On every client built afterwards it
looks the `api_key` argument up in that table; on a hit, and only when the
caller has not already chosen an address, it fills in `base_url`.

It is careful in four ways. It **never logs a key**, not even a truncated one.
It installs **once**, so reloading cannot stack wrappers. It **fails closed**:
if the SDK no longer exposes `AsyncAnthropic`, setup fails loudly instead of
letting the key reach the default host. And it declares the `anthropic`
package as a requirement, so the wrapper is in place before any client exists.

That requirement deliberately carries **no version**. Home Assistant treats an
unversioned requirement as met by whatever is already installed, so it never
fights the exact pin the official Anthropic integration sets — and pinning the
same version here would force a downgrade on the day Home Assistant moves that
pin forward.

It reloads the gateway's Anthropic entry at startup, but only when that entry
has actually failed — `SETUP_ERROR`, `SETUP_RETRY` or `NOT_LOADED`. Home
Assistant marks a healthy `LOADED` entry as "recoverable" too, so relying on
that flag would reload a working entry on every restart.

## Model names a gateway does not send

Home Assistant draws its model picker from each model's `display_name`. A
gateway answering `/v1/models` in the OpenAI shape has no such field, so the
SDK parses it as `None` and Home Assistant hands `{"label": None}` to a
selector whose schema requires a string. The validation error comes back as a
bare `400 Bad Request` with an empty body: the conversation dialog cannot be
opened at all, and nothing is written to the log to say why.

This integration fills that gap, for its own clients only, by reading a name
out of the model's own identifier:

| Served as | Shown as |
|---|---|
| `claude-haiku-5-5` | Claude Haiku 5.5 |
| `claude-opus-5-6` | Claude Opus 5.6 |
| `claude-sonnet-4-5-20250929` | Claude Sonnet 4.5 20250929 |

The rule reads the shape of the string rather than a list of known models, so
a model released tomorrow needs no change here. A name the gateway did send is
never overwritten, and a client talking to `api.anthropic.com` is never
touched.

Nothing else is filled in. A gateway that omits `capabilities` leaves Home
Assistant without the thinking and effort settings, and its models out of the
AI-task picker — that field still accepts a model id typed by hand. Inventing
a partial `capabilities` object would be worse than leaving it absent: Home
Assistant raises an `AttributeError` on a half-filled one rather than ignoring
it.

## What it does not do

- **It does not fail over by itself.** It makes two entries able to coexist,
  which is the prerequisite; choosing between them on a `429` belongs to
  whatever calls the conversation agents.
- **It does not translate protocols.** A gateway speaking the OpenAI API is a
  different problem — point Home Assistant's OpenAI integration at that one.
- **It touches nothing else.** Any key it is not routing behaves exactly as it
  did before this integration existed.

## Languages

Czech, Danish, Dutch, English, French, German, Italian, Norwegian Bokmål,
Polish, Portuguese, Russian, Simplified Chinese, Slovak, Spanish, Swedish.

## Trademarks

Anthropic and Claude are trademarks of Anthropic PBC. This project is not
affiliated with, endorsed by or sponsored by Anthropic. The brand images in
`custom_components/anthropic_gateway/` come from the Home Assistant brands
collection and are used only to identify the service this integration
connects to.

## Licence

MIT.
