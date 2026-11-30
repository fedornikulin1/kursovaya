"""Process bot commands and send subscribed alerts from a Telegram-capable runner."""

import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def post(url, payload, headers=None):
    request = Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urlopen(request, timeout=12) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, {}
    except (URLError, TimeoutError, ValueError):
        return 0, {}


COMMANDS = frozenset({"/start", "/invite", "/catalog", "/messages", "/settings", "/call", "/help", "/stop"})


def forward_commands(bot_api, delivery_url, headers):
    updates_url = bot_api + "getUpdates"
    status, batch = post(updates_url, {"limit": 30, "allowed_updates": ["message"], "timeout": 0})
    if status != 200 or not batch.get("ok"):
        print(f"Could not receive bot commands (HTTP {status}).", file=sys.stderr)
        return False
    offset = None
    replies = 0
    failed = False
    for update in batch["result"]:
        source = update.get("message", {})
        chat, sender = source.get("chat", {}), source.get("from", {})
        if chat.get("type") == "private":
            command = source.get("text", "").strip().split(maxsplit=1)
            command = command[0].split("@", 1)[0].lower() if command else ""
            message = {
                "chat": {"id": chat.get("id"), "type": "private"},
                "from": {"id": sender.get("id"), "is_bot": sender.get("is_bot", False)},
                "text": command if command in COMMANDS else "",
            }
            if "write_access_allowed" in source:
                message["write_access_allowed"] = True
            status, parsed = post(delivery_url, {"action": "bot-message", "message": message}, headers)
            if status != 200:
                failed = True
                break
            if parsed["reply"]:
                status, sent = post(bot_api + "sendMessage", parsed["reply"])
                if status != 403 and (status != 200 or not sent.get("ok")):
                    failed = True
                    break
                replies += int(status == 200)
        offset = update["update_id"] + 1
    if offset is not None:
        status, result = post(updates_url, {"offset": offset, "limit": 1, "timeout": 0})
        failed = failed or status != 200 or not result.get("ok")
    print(f"Bot replies sent: {replies}; errors: {int(failed)}.")
    return not failed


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
    if not forward_commands(bot_api, delivery_url, headers):
        return 1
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
