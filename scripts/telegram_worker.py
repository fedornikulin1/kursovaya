"""Run on a trusted host with HTTPS access to both Telegram and the board."""
import base64
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen

from deliver_telegram import deliver_alerts, post


def download_photo(token, file_id):
    status, data = post(f"https://api.telegram.org/bot{token}/getFile", {"file_id": file_id})
    if status != 200 or not data.get("ok"):
        return ""
    path = data["result"].get("file_path", "")
    if not re.fullmatch(r"photos/[A-Za-z0-9_-]+\.jpg", path):
        return ""
    try:
        with urlopen(f"https://api.telegram.org/file/bot{token}/{path}", timeout=12) as response:
            content = response.read(700 * 1024 + 1)
    except OSError:
        return ""
    if len(content) > 700 * 1024:
        return ""
    return base64.b64encode(content).decode("ascii")


def process(token, url, headers, source):
    chat = source.get("chat", {})
    sender = source.get("from", {})
    if chat.get("type") != "private" or sender.get("id") != chat.get("id") or sender.get("is_bot"):
        return True
    message = {
        "message_id": source["message_id"],
        "chat": {"type": "private", "id": chat["id"]},
        "from": {"id": sender["id"]},
    }
    for key in ("text", "photo", "write_access_allowed"):
        if key in source:
            message[key] = source[key]
    status, data = post(url, {"message": message}, headers)
    if status != 200:
        return False
    reply = data.get("reply")
    if reply and "download_photo" in reply:
        message["image_data"] = download_photo(token, reply["download_photo"])
        status, data = post(url, {"message": message}, headers, timeout=25)
        if status != 200:
            return False
        reply = data.get("reply")
    if not reply:
        return True
    for delay in (1, 2, 4):
        status, result = post(f"https://api.telegram.org/bot{token}/sendMessage", reply)
        if status == 200 and result.get("ok"):
            return True
        if status in (400, 403):
            print(f"Reply rejected (HTTP {status}).", flush=True)
            return True
        time.sleep(delay)
    return False


def main():
    token = os.environ["DOSKA_TELEGRAM_TOKEN"]
    secret = os.environ["DOSKA_WEBHOOK_SECRET"]
    delivery_key = os.environ["DOSKA_DELIVERY_KEY"]
    base = os.environ["DOSKA_BOARD_URL"].rstrip("/")
    if not base.startswith("https://") or not token or not secret or not delivery_key:
        raise SystemExit("Set board HTTPS URL and credentials.")
    headers = {"X-Telegram-Bot-Api-Secret-Token": secret, "X-Doska-Worker": "1"}
    alerts = {"Authorization": f"Bearer {delivery_key}"}
    api = f"https://api.telegram.org/bot{token}/"
    offset = None
    next_check = 0
    alert_sender = ThreadPoolExecutor(max_workers=1)
    delivery = None
    while True:
        try:
            query = {"timeout": 5, "allowed_updates": ["message"], "limit": 20}
            if offset is not None:
                query["offset"] = offset
            status, batch = post(api + "getUpdates", query, timeout=15)
            if status != 200 or not batch.get("ok"):
                print(f"Polling unavailable (HTTP {status}).", flush=True)
                time.sleep(5)
                continue
            for update in batch["result"]:
                if not process(token, base + "/telegram/bot/", headers, update.get("message", {})):
                    print("Board or Telegram unavailable. Retrying.", flush=True)
                    time.sleep(3)
                    break
                offset = update["update_id"] + 1
                print("Update handled.", flush=True)
            if time.monotonic() >= next_check and (delivery is None or delivery.done()):
                delivery = alert_sender.submit(deliver_alerts, api, base + "/telegram/delivery/", alerts)
                next_check = time.monotonic() + 10
        except (OSError, ValueError, KeyError, TypeError):
            print("Temporary processing error. Retrying.", flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
