"""Send subscribed alerts from a Telegram-capable runner."""

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def post(url, payload, headers=None, *, timeout=12):
    request = Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, {}
    except (URLError, TimeoutError, ValueError):
        return 0, {}


def main():
    delivery_url = os.environ.get("DOSKA_DELIVERY_URL", "")
    delivery_key = os.environ.get("DOSKA_DELIVERY_KEY", "")
    bot_token = os.environ.get("DOSKA_TELEGRAM_TOKEN", "")
    if not delivery_url.startswith("https://") or not delivery_key or not bot_token:
        print("Delivery credentials or HTTPS URL are missing.", file=sys.stderr)
        return 1
    bot_api = f"https://api.telegram.org/bot{bot_token}/"
    if os.environ.get("DOSKA_VERIFY_BOT") == "true":
        status, identity = post(bot_api + "getMe", {})
        if status != 200 or not identity.get("ok"):
            print(f"Telegram Bot API verification failed (HTTP {status}).", file=sys.stderr)
            return 1
    headers = {"Authorization": f"Bearer {delivery_key}"}
    return deliver_alerts(bot_api, delivery_url, headers)


def deliver_alerts(bot_api, delivery_url, headers):
    status, response = post(delivery_url, {"action": "claim"}, headers)
    if status != 200:
        print(f"Could not fetch Telegram deliveries (HTTP {status}).", file=sys.stderr)
        return 1
    send_url = bot_api + "sendMessage"
    sent = 0
    failed = 0
    for item in response["deliveries"]:
        status, result = post(send_url, item["message"])
        if status == 429:
            failed += 1
            break
        if status == 403:
            outcome = "blocked"
        elif status == 200 and result.get("ok"):
            outcome = "sent"
        else:
            failed += 1
            continue
        ack_status, _ = post(delivery_url, {"action": "ack", "receipt": item["receipt"], "status": outcome}, headers)
        if ack_status != 200:
            failed += 1
        elif outcome == "sent":
            sent += 1
    print(f"Telegram deliveries sent: {sent}; errors: {failed}.")
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
