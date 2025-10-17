#!/usr/bin/env python3
"""
Utility script to close the current active sprint and start the next sprint on a Jira board.

Environment variables:
  JIRA_EMAIL           Atlassian account email for authentication
  JIRA_API_KEY         Atlassian API token generated via Account settings → Security → API tokens
Optional overrides:
  JIRA_BASE_URL        Defaults to https://dongdongbh.atlassian.net
  JIRA_PROJECT_KEY     Defaults to SCRUM
  JIRA_BOARD_NAME      Exact board name to target (falls back to the first visible board)
  JIRA_BOARD_ID        Override board lookup by supplying the numeric board id directly
  SPRINT_DURATION_DAYS Length of the new sprint (defaults to 7)
"""

from __future__ import annotations

import os
import re
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional

import requests


BASE_URL = os.getenv("JIRA_BASE_URL", "https://dongdongbh.atlassian.net")
PROJECT_KEY = os.getenv("JIRA_PROJECT_KEY", "SCRUM")
BOARD_NAME_HINT = os.getenv("JIRA_BOARD_NAME")
BOARD_ID_HINT = os.getenv("JIRA_BOARD_ID")
SPRINT_DURATION_DAYS = int(os.getenv("SPRINT_DURATION_DAYS", "7"))

EMAIL = os.getenv("JIRA_EMAIL")
API_TOKEN = os.getenv("JIRA_API_KEY")


def die(message: str) -> None:
    print(f"❌ {message}", file=sys.stderr)
    sys.exit(1)


if not EMAIL or not API_TOKEN:
    die("Set both JIRA_EMAIL and JIRA_API_KEY environment variables before running.")

session = requests.Session()
session.auth = (EMAIL, API_TOKEN)
session.headers.update({"Accept": "application/json", "Content-Type": "application/json"})


def _collect_boards(project_filter: bool = True, board_type: Optional[str] = "scrum") -> Iterable[Dict]:
    start_at = 0
    while True:
        params = {"startAt": start_at, "maxResults": 50}
        if board_type:
            params["type"] = board_type
        if project_filter:
            params["projectKeyOrId"] = PROJECT_KEY
        resp = session.get(f"{BASE_URL}/rest/agile/1.0/board", params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        values = data.get("values", [])
        if not values:
            break
        for item in values:
            yield item
        if data.get("isLast"):
            break
        start_at += len(values)


def get_board_id() -> int:
    if BOARD_ID_HINT:
        print(f"📋 Using board ID {BOARD_ID_HINT} supplied via environment.")
        return int(BOARD_ID_HINT)

    boards = list(_collect_boards(project_filter=True, board_type="scrum"))
    if not boards:
        print(f"ℹ️ No Scrum boards matched project '{PROJECT_KEY}'. Trying all Scrum boards...")
        boards = list(_collect_boards(project_filter=False, board_type="scrum"))
        if not boards:
            print("ℹ️ No Scrum boards available. Listing all boards instead...")
            boards = list(_collect_boards(project_filter=False, board_type=None))
            if not boards:
                die(f"No boards available in site '{BASE_URL}'. Verify permissions or board visibility.")
        # Try to narrow by project key if possible.
        matching = [b for b in boards if str(b.get("location", {}).get("projectKey")).upper() == PROJECT_KEY.upper()]
        if matching:
            boards = matching
        else:
            print("ℹ️ Could not find a board whose location matches the requested project; defaulting to first available board.")

    print("✅ Available boards:")
    for board in boards:
        bid = board.get("id")
        name = board.get("name")
        location = board.get("location", {})
        proj = location.get("projectKey") or location.get("projectName") or "Unknown project"
        print(f"   - ID {bid}: {name} (project: {proj})")

    if BOARD_NAME_HINT:
        for board in boards:
            if board.get("name", "").lower() == BOARD_NAME_HINT.lower():
                return int(board["id"])
    # Fallback to the first board in the list.
    return int(boards[0]["id"])


def _collect_board_sprints(board_id: int) -> Iterable[Dict]:
    start_at = 0
    params = {"state": "active,future,closed", "startAt": start_at, "maxResults": 50}
    while True:
        resp = session.get(f"{BASE_URL}/rest/agile/1.0/board/{board_id}/sprint", params=params, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        values = data.get("values", [])
        if not values:
            break
        for item in values:
            yield item
        if data.get("isLast"):
            break
        start_at += len(values)
        params["startAt"] = start_at


def list_board_sprints(board_id: int) -> Iterable[Dict]:
    return list(_collect_board_sprints(board_id))


def _extract_sprint_number(name: Optional[str]) -> Optional[int]:
    if not name:
        return None
    match = re.search(r'(\d+)', name)
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def find_active_sprint(sprints: Iterable[Dict]) -> Optional[Dict]:
    for sprint in sprints:
        state = str(sprint.get("state", "")).lower()
        if state == "active":
            return sprint
    return None


def find_sprint_by_number(sprints: Iterable[Dict], number: int) -> Optional[Dict]:
    if number is None:
        return None
    pattern = re.compile(rf"(?i)\bsprint\s*0*{number}\b")
    matches = [s for s in sprints if pattern.search(s.get("name", ""))]
    if not matches:
        return None
    state_rank = {"future": 0, "active": 1, "closed": 2}
    matches.sort(key=lambda s: (state_rank.get(str(s.get("state")).lower(), 3), -int(s.get("id", 0))))
    return matches[0]


def infer_next_sprint_number(active_sprint: Dict, sprints: Iterable[Dict]) -> Optional[int]:
    active_number = _extract_sprint_number((active_sprint or {}).get("name"))
    if active_number is not None:
        return active_number + 1
    numbers = []
    for sprint in sprints:
        number = _extract_sprint_number(sprint.get("name"))
        if number is not None:
            numbers.append(number)
    if numbers:
        return max(numbers) + 1
    return None


def close_sprint(sprint: Dict, board_id: int) -> Dict:
    sprint_id = int(sprint["id"])
    details = fetch_sprint(sprint_id)
    name = details.get("name") or sprint.get("name") or f"Sprint {sprint_id}"
    start_dt = _parse_iso(details.get("startDate")) or (datetime.now(timezone.utc) - timedelta(days=SPRINT_DURATION_DAYS))
    end_dt = _parse_iso(details.get("endDate")) or datetime.now(timezone.utc)
    if end_dt < start_dt:
        end_dt = start_dt + timedelta(days=SPRINT_DURATION_DAYS)
    payload = {
        "name": name,
        "state": "closed",
        "originBoardId": details.get("originBoardId", board_id),
        "startDate": start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "endDate": end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    }
    resp = session.put(f"{BASE_URL}/rest/agile/1.0/sprint/{sprint_id}", json=payload, timeout=30)
    resp.raise_for_status()
    print(f"✅ Sprint {sprint_id} closed.")
    return fetch_sprint(sprint_id)


def start_sprint(sprint: Dict, board_id: int) -> Dict:
    sprint_id = int(sprint["id"])
    name = sprint.get("name") or f"Sprint {sprint_id}"
    now = datetime.now(timezone.utc)
    scheduled_start = _parse_iso(sprint.get("startDate"))
    start_dt = scheduled_start if scheduled_start and scheduled_start > now else now
    end_dt = start_dt + timedelta(days=SPRINT_DURATION_DAYS)
    payload = {
        "name": name,
        "state": "active",
        "startDate": start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "endDate": end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "originBoardId": board_id,
    }
    resp = session.put(f"{BASE_URL}/rest/agile/1.0/sprint/{sprint_id}", json=payload, timeout=30)
    resp.raise_for_status()
    print(f"✅ Sprint {sprint_id} started (runs until {end_dt.strftime('%Y-%m-%dT%H:%M:%S.000Z')}).")
    return fetch_sprint(sprint_id)


def fetch_sprint(sprint_id: int) -> Dict:
    resp = session.get(f"{BASE_URL}/rest/agile/1.0/sprint/{sprint_id}", timeout=30)
    resp.raise_for_status()
    return resp.json()


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def create_sprint(board_id: int, name: str, reference_sprint: Optional[Dict]) -> Dict:
    now = datetime.now(timezone.utc)
    reference_end = _parse_iso(reference_sprint.get("endDate")) if reference_sprint else None
    start_dt = (reference_end + timedelta(minutes=1)) if reference_end else now
    end_dt = start_dt + timedelta(days=SPRINT_DURATION_DAYS)
    start_date = start_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    end_date = end_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")

    if not name.strip():
        ref_number = _extract_sprint_number(reference_sprint.get("name") if reference_sprint else None)
        suffix = ref_number + 1 if ref_number is not None else int(now.timestamp())
        name = f"Sprint {suffix}"

    payload = {
        "name": name,
        "originBoardId": board_id,
        "startDate": start_date,
        "endDate": end_date,
    }
    resp = session.post(f"{BASE_URL}/rest/agile/1.0/sprint", json=payload, timeout=30)
    resp.raise_for_status()
    created = resp.json()
    sprint_id = created.get("id")
    print(f"✅ Created sprint '{name}' (ID: {sprint_id}).")
    if sprint_id is None:
        return created
    return fetch_sprint(int(sprint_id))


def _collect_sprint_issues(sprint_id: int) -> Iterable[Dict]:
    start_at = 0
    page_size = 50
    while True:
        params = {"startAt": start_at, "maxResults": page_size, "fields": "status"}
        resp = session.get(f"{BASE_URL}/rest/agile/1.0/sprint/{sprint_id}/issue", params=params, timeout=30)
        resp.raise_for_status()
        payload = resp.json()
        issues = payload.get("issues", [])
        if not issues:
            break
        for issue in issues:
            yield issue
        start_at += len(issues)
        total = payload.get("total")
        if total is not None and start_at >= int(total):
            break


def collect_incomplete_issue_keys(sprint_id: int) -> List[str]:
    incomplete = []
    for issue in _collect_sprint_issues(sprint_id):
        key = issue.get("key")
        status = issue.get("fields", {}).get("status") or {}
        category_key = str(status.get("statusCategory", {}).get("key", "")).lower()
        if key and category_key != "done":
            incomplete.append(key)
    return incomplete


def _chunked(sequence: Iterable[str], size: int) -> Iterable[List[str]]:
    bucket: List[str] = []
    for item in sequence:
        bucket.append(item)
        if len(bucket) == size:
            yield bucket
            bucket = []
    if bucket:
        yield bucket


def move_issues_to_sprint(issue_keys: Iterable[str], sprint_id: int) -> None:
    pending = [key for key in issue_keys if key]
    if not pending:
        print("ℹ️ No incomplete issues to move into the next sprint.")
        return
    for chunk in _chunked(pending, 50):
        payload = {"issues": chunk}
        resp = session.post(f"{BASE_URL}/rest/agile/1.0/sprint/{sprint_id}/issue", json=payload, timeout=30)
        resp.raise_for_status()
        print(f"✅ Moved {len(chunk)} issue(s) to sprint {sprint_id}.")


def main() -> None:
    board_id = get_board_id()
    print(f"📋 Using board ID {board_id} for project {PROJECT_KEY}.")

    sprints = list_board_sprints(board_id)
    if not sprints:
        die("No sprints found on the board; create one in Jira first.")

    active_stub = find_active_sprint(sprints)
    if not active_stub:
        die("No active sprint detected; start one manually before running this script.")

    active_details = fetch_sprint(int(active_stub["id"]))
    incomplete_issue_keys = collect_incomplete_issue_keys(int(active_details["id"]))
    if incomplete_issue_keys:
        print(f"📝 Found {len(incomplete_issue_keys)} incomplete issue(s) in sprint '{active_details.get('name')}'.")
    else:
        print("📝 All issues in the active sprint are marked done.")

    next_number = infer_next_sprint_number(active_details, sprints)
    next_name = f"Sprint {next_number}" if next_number is not None else ""
    next_stub = find_sprint_by_number(sprints, next_number) if next_number is not None else None

    if not next_stub:
        display_name = next_name or "Next Sprint"
        print(f"ℹ️ No future sprint named '{display_name}' found. Creating it now...")
        next_details = create_sprint(board_id, next_name, active_details)
    else:
        next_details = fetch_sprint(int(next_stub["id"]))

    print(f"🔍 Current sprint: {active_details.get('name')} (state: {active_details.get('state')})")
    print(f"🔍 Next sprint: {next_details.get('name')} (state: {next_details.get('state')})")

    if str(active_details.get("state", "")).lower() != "closed":
        active_details = close_sprint(active_details, board_id)
    else:
        print("ℹ️ Active sprint already closed; skipping.")

    if incomplete_issue_keys:
        move_issues_to_sprint(incomplete_issue_keys, int(next_details["id"]))

    if str(next_details.get("state", "")).lower() != "active":
        next_details = start_sprint(next_details, board_id)
    else:
        print("ℹ️ Successor sprint already active; skipping.")


if __name__ == "__main__":
    try:
        main()
    except requests.HTTPError as http_err:
        die(f"HTTP error: {http_err} -> {getattr(http_err.response, 'text', '')}")
    except Exception as exc:
        die(f"Unexpected error: {exc}")
