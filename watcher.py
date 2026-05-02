#!/usr/bin/env python3
"""
OVH VPS availability watcher.

Polls the OVH public API for VPS plan availability in target datacenters.
Sends a Telegram notification when stock appears.
"""

import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterable

# ----------------------------- configuration -----------------------------

OVH_API_BASE = "https://eu.api.ovh.com/v1"
USER_AGENT = "ovh-vps-watcher/1.0 (+https://github.com)"

# Mapping from human-friendly tariff name to OVH planCode.
# OVH kept the "2025-model" codes for the 2026 hardware generation.
PLAN_CODE_TO_NAME = {
    "vps-2025-model1": "VPS-1 (4 vCore / 8 GB / 75 GB)",
    "vps-2025-model2": "VPS-2 (6 vCore / 12 GB / 100 GB)",
    "vps-2025-model3": "VPS-3 (8 vCore / 24 GB / 200 GB)",
    "vps-2025-model4": "VPS-4 (12 vCore / 48 GB / 300 GB)",
}


def env(name: str, default: str | None = None, *, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        logging.error("Required environment variable %s is not set", name)
        sys.exit(2)
    return value or ""


def csv_env(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


# ----------------------------- OVH API client -----------------------------


class OvhAPIError(Exception):
    pass


def fetch_datacenters(
    plan_code: str,
    subsidiary: str,
    os_kind: str = "linux",
    timeout: float = 15.0,
) -> list[str]:
    """
    Returns datacenter codes where the given VPS plan is currently available
    for the specified subsidiary AND has stock for the requested OS family.

    `os_kind` is "linux" or "windows" — the API tracks stock per OS because
    Windows VPS includes a license SKU that may be in stock independently.

    Real response shape (observed 2026-05):
        {"datacenters": [
            {"datacenter": "WAW",
             "code": "eu-central-waw",
             "status": "available",
             "linuxStatus": "out-of-stock",
             "windowsStatus": "available",
             "daysBeforeDelivery": 0},
            ...
        ]}

    Note: top-level `status` is misleading — it can be "available" while the
    actual Linux stock is exhausted. We filter by `{linux,windows}Status`.
    """
    params = urllib.parse.urlencode({
        "ovhSubsidiary": subsidiary,
        "planCode": plan_code,
    })
    url = f"{OVH_API_BASE}/vps/order/rule/datacenter?{params}"

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise OvhAPIError(f"HTTP {e.code} for {plan_code}: {e.reason}") from e
    except urllib.error.URLError as e:
        raise OvhAPIError(f"Network error for {plan_code}: {e.reason}") from e

    try:
        payload = json.loads(body)
    except json.JSONDecodeError as e:
        raise OvhAPIError(f"Invalid JSON for {plan_code}: {e}") from e

    raw = payload.get("datacenters")
    if raw is None:
        raise OvhAPIError(f"Missing 'datacenters' in response for {plan_code}: {payload!r}")

    status_field = "linuxStatus" if os_kind.lower() == "linux" else "windowsStatus"

    available: list[str] = []
    for entry in raw:
        # Defensive: tolerate the old flat-string shape if OVH ever rolls back.
        if isinstance(entry, str):
            available.append(entry)
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get(status_field) == "available":
            dc = entry.get("datacenter")
            if dc:
                available.append(dc)

    return available


# ----------------------------- Telegram client -----------------------------


def send_telegram(token: str, chat_id: str, text: str, timeout: float = 15.0) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp.read()
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        logging.error("Telegram API error %s: %s", e.code, body)
    except urllib.error.URLError as e:
        logging.error("Telegram network error: %s", e.reason)


# ----------------------------- core watcher -----------------------------


def check_once(
    plan_codes: Iterable[str],
    target_datacenters: set[str],
    subsidiary: str,
    os_kind: str,
    state: dict[str, set[str]],
) -> list[tuple[str, set[str]]]:
    """
    For each plan_code, fetch availability and compute newly-appeared
    datacenters that are in our target set. Returns a list of
    (plan_code, newly_available_datacenters) for which we should notify.

    Updates `state` in place.
    """
    notifications = []

    for plan_code in plan_codes:
        try:
            available = set(fetch_datacenters(plan_code, subsidiary, os_kind=os_kind))
        except OvhAPIError as e:
            logging.warning("Skipping %s: %s", plan_code, e)
            continue

        # We only care about datacenters from the target set.
        relevant = available & target_datacenters
        previously_seen = state.get(plan_code, set())

        # New = currently available AND was not available last check.
        newly_available = relevant - previously_seen

        # Update state: store what is currently available (intersected with target),
        # so a DC that disappears and reappears triggers another notification.
        state[plan_code] = relevant

        # Log status either way.
        all_dcs = ",".join(sorted(available)) or "<empty>"
        logging.info(
            "%s: available in [%s], target match=%s, new=%s",
            plan_code,
            all_dcs,
            sorted(relevant) or "-",
            sorted(newly_available) or "-",
        )

        if newly_available:
            notifications.append((plan_code, newly_available))

    return notifications


def format_notification(plan_code: str, datacenters: set[str], subsidiary: str) -> str:
    pretty_name = PLAN_CODE_TO_NAME.get(plan_code, plan_code)
    dcs = ", ".join(sorted(datacenters))
    return (
        f"🟢 <b>OVH VPS in stock</b>\n\n"
        f"<b>Plan:</b> {pretty_name}\n"
        f"<b>Datacenters:</b> {dcs}\n"
        f"<b>Subsidiary:</b> {subsidiary}\n\n"
        f"👉 <a href=\"https://www.ovhcloud.com/{subsidiary.lower()}/vps/\">Order now</a>"
    )


def main() -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )

    bot_token = env("TELEGRAM_BOT_TOKEN", required=True)
    chat_id = env("TELEGRAM_CHAT_ID", required=True)
    subsidiary = env("OVH_SUBSIDIARY", "PL").upper()
    plan_codes = csv_env("PLAN_CODES", "vps-2025-model1,vps-2025-model2")
    target_datacenters = {dc.strip().upper() for dc in csv_env("DATACENTERS", "WAW")}
    interval = max(15, int(env("CHECK_INTERVAL", "60")))
    notify_on_start = env("NOTIFY_ON_START", "true").lower() in ("1", "true", "yes")
    os_kind = env("OS_KIND", "linux").lower()
    if os_kind not in ("linux", "windows"):
        logging.error("OS_KIND must be 'linux' or 'windows', got %r", os_kind)
        sys.exit(2)

    logging.info(
        "Starting watcher: subsidiary=%s, plans=%s, datacenters=%s, os=%s, interval=%ds",
        subsidiary, plan_codes, sorted(target_datacenters), os_kind, interval,
    )

    if notify_on_start:
        send_telegram(
            bot_token, chat_id,
            f"👀 <b>OVH watcher started</b>\n"
            f"Watching: {', '.join(plan_codes)}\n"
            f"Datacenters: {', '.join(sorted(target_datacenters))}\n"
            f"Subsidiary: {subsidiary}\n"
            f"Interval: {interval}s",
        )

    # state[plan_code] = set of currently-available target datacenters as of last check.
    # Empty on startup so the first appearance of a target DC triggers a notification.
    state: dict[str, set[str]] = {}
    consecutive_errors = 0

    while True:
        try:
            notifications = check_once(plan_codes, target_datacenters, subsidiary, os_kind, state)
            consecutive_errors = 0

            for plan_code, dcs in notifications:
                msg = format_notification(plan_code, dcs, subsidiary)
                send_telegram(bot_token, chat_id, msg)
                logging.info("Notified about %s in %s", plan_code, sorted(dcs))

        except Exception as e:  # pragma: no cover - defensive top-level guard
            consecutive_errors += 1
            logging.exception("Unhandled error in check loop (consecutive=%d)", consecutive_errors)
            if consecutive_errors == 5:
                send_telegram(
                    bot_token, chat_id,
                    f"⚠️ <b>OVH watcher errors</b>\n5 consecutive failures: <code>{e}</code>",
                )

        time.sleep(interval)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        logging.info("Interrupted, exiting.")
        sys.exit(0)
