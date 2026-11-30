"""Trigger delivery from a server that can reach GitHub but cannot reach Telegram."""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


WORKFLOW = "https://api.github.com/repos/fedornikulin1/kursovaya/actions/workflows/telegram-delivery.yml"


def request(path, credential, payload=None):
    headers = {
        "Authorization": f"Bearer {credential}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if payload is not None:
        headers["Content-Type"] = "application/json"
    body = None if payload is None else json.dumps(payload).encode()
    with urlopen(Request(WORKFLOW + path, data=body, headers=headers), timeout=15) as response:
        return response.status, (json.load(response) if response.status != 204 else {})


def already_running(runs, now):
    if not runs:
        return False
    run = runs[0]
    updated = datetime.fromisoformat(run["updated_at"].replace("Z", "+00:00"))
    age = (now - updated).total_seconds()
    if run["status"] != "completed":
        return age < 600
    return run.get("conclusion") == "success" and age < 240


def main():
    try:
        credential = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "github-dispatch-token").read_text().strip()
        if not credential.startswith("github_pat_"):
            print("A fine-grained GitHub token is required.", file=sys.stderr)
            return 1
        _, state = request("/runs?branch=main&per_page=1", credential)
        if already_running(state["workflow_runs"], datetime.now(timezone.utc)):
            print("Delivery recently ran or is already running.")
            return 0
        status, _ = request("/dispatches", credential, {"ref": "main"})
    except HTTPError as error:
        print(f"GitHub rejected the delivery check or dispatch (HTTP {error.code}).", file=sys.stderr)
        return 1
    except (OSError, URLError, KeyError, ValueError):
        print("Delivery dispatch failed. Check the credential and GitHub connection.", file=sys.stderr)
        return 1
    if status not in {200, 204}:
        print(f"GitHub did not start the workflow (HTTP {status}).", file=sys.stderr)
        return 1
    print("Telegram delivery job queued.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
