# ovh-vps-watcher

Polls the OVH public API and sends a Telegram message when a VPS plan
becomes available in a target datacenter.

No OVH credentials required — uses the public availability endpoint:

```
GET https://eu.api.ovh.com/v1/vps/order/rule/datacenter
        ?ovhSubsidiary=PL&planCode=vps-2027-model1
```

## Quick start

### 1. Create a Telegram bot

1. Open Telegram, talk to [@BotFather](https://t.me/BotFather), send `/newbot`.
2. Follow the prompts, save the **token** (looks like `123456:ABC-DEF...`).
3. Send any message to your new bot from your personal account.
4. Open in a browser:
   `https://api.telegram.org/bot<TOKEN>/getUpdates`
5. Find `"chat":{"id": <number>}` — that's your **chat id**.

### 2. Configure

```bash
cp .env.example .env
# edit .env, set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
```

### 3. Run

```bash
docker compose up -d
docker compose logs -f
```

You should see a "watcher started" message in Telegram within a few seconds,
then a status line in the logs every `CHECK_INTERVAL` seconds.

## Configuration

All settings via `.env`:

| Variable             | Default                           | Notes                                      |
|----------------------|-----------------------------------|--------------------------------------------|
| `TELEGRAM_BOT_TOKEN` | _(required)_                      | from @BotFather                            |
| `TELEGRAM_CHAT_ID`   | _(required)_                      | your personal chat id                      |
| `OVH_SUBSIDIARY`     | `PL`                              | `PL`, `FR`, `DE`, `IE`, etc.               |
| `PLAN_CODES`         | `vps-2027-model1`         | comma-separated                            |
| `DATACENTERS`        | `WAW`                             | `WAW`, `FRA`, `GRA`, `RBX`, ...            |
| `OS_KIND`            | `linux`                           | `linux` or `windows` — see API quirk below |
| `CHECK_INTERVAL`     | `60`                              | seconds, min 15                            |
| `NOTIFY_ON_START`    | `true`                            | startup ping to confirm wiring             |
| `LOG_LEVEL`          | `INFO`                            | `DEBUG`/`INFO`/`WARNING`/`ERROR`           |

### Important: top-level `status` is misleading

OVH's response includes per-datacenter entries like:

```json
{
  "datacenter": "WAW",
  "status": "available",
  "linuxStatus": "out-of-stock",
  "windowsStatus": "available"
}
```

The top-level `status` is `"available"` if **either** Linux or Windows
stock is available. This watcher filters by `linuxStatus` (or
`windowsStatus`, depending on `OS_KIND`) so notifications only fire for
the OS you actually want to install.

If you only watched the top-level field, you'd get false-positive
notifications when Windows is back in stock but Linux is still out.

### VPS plan codes (2027 generation)

Current codes come from `GET /v1/order/catalog/public/vps?ovhSubsidiary=PL`.

| Code              | Tariff                                       |
|-------------------|----------------------------------------------|
| `vps-2027-model1` | VPS-1 — 2 vCore / 4 GB / 40 GB / 500 Mbps    |
| `vps-2027-model2` | VPS-2 — 4 vCore / 8 GB / 75 GB / 1 Gbps      |
| `vps-2027-model3` | VPS-3 — 6 vCore / 12 GB / 100 GB / 2 Gbps    |
| `vps-2027-model4` | VPS-4 — 8 vCore / 24 GB / 200 GB / 3 Gbps    |

### Datacenter codes

Common codes you'll see in the API response:

- `WAW` — Warsaw (Poland)
- `FRA` — Frankfurt (Germany)
- `GRA` — Gravelines (France)
- `RBX` — Roubaix (France)
- `SBG` — Strasbourg (France)
- `BHS` — Beauharnois (Canada)
- `LON` — London (UK)
- `SGP` — Singapore

## How it works

On every tick:

1. For each `planCode`, hit the OVH availability endpoint.
2. Compare returned datacenters with the target set (`DATACENTERS`).
3. If a target DC is now available **and was not available last tick**, send a Telegram message.
4. Update internal state.

State is in-memory only — restarting the container resets it, so you may
get a duplicate notification once after a restart if stock is currently
available. That's intentional, simpler than persisting to disk for a tiny
side project.

## Operational notes

- The script uses **only the Python standard library** (no `requests`, no
  `pip install`). The image is just `python:3.13-alpine` plus one file.
- API calls are unauthenticated and rate limits are generous, but
  `CHECK_INTERVAL` is clamped to a minimum of 15 seconds to be polite.
- 5 consecutive errors send a separate "watcher errors" Telegram message
  so you notice if OVH changes the API or your network breaks.

## Stop / update

```bash
docker compose down            # stop
docker compose up -d --build   # rebuild and restart after editing
```
