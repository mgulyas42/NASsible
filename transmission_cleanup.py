#!/usr/bin/env python3
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone

import requests


def _load_dotenv(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    """Load KEY=VALUE lines from the gitignored .env next to this script.
    Variables already set in the environment win."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


_load_dotenv()

# ---- Config ----
TRANSMISSION_RPC_URL = "http://192.168.2.113:9091/transmission/rpc"
TRANSMISSION_USERNAME = os.environ.get("TRANSMISSION_USERNAME", "")
TRANSMISSION_PASSWORD = os.environ.get("TRANSMISSION_PASSWORD", "")

DELETE_COMPLETED_AFTER_DAYS = 14
DRY_RUN = True
VERBOSE = True


def _log(msg: str):
    if VERBOSE:
        print(msg)


def _log_item(header: str):
    if VERBOSE:
        print("")
        print(header)


def transmission_session() -> requests.Session:
    s = requests.Session()
    if TRANSMISSION_USERNAME:
        s.auth = (TRANSMISSION_USERNAME, TRANSMISSION_PASSWORD)
    s.headers.update({"Accept": "application/json"})
    return s


def tr_rpc(tr: requests.Session, method: str, arguments: dict | None = None) -> dict:
    payload = {"method": method, "arguments": arguments or {}}

    r = tr.post(TRANSMISSION_RPC_URL, json=payload, timeout=60)
    if r.status_code == 409:
        sid = r.headers.get("X-Transmission-Session-Id")
        if sid:
            tr.headers.update({"X-Transmission-Session-Id": sid})
            r = tr.post(TRANSMISSION_RPC_URL, json=payload, timeout=60)

    r.raise_for_status()
    data = r.json() if r.content else {}
    if data.get("result") != "success":
        raise RuntimeError(f"Transmission RPC failed method={method} result={data.get('result')}")
    return data.get("arguments") or {}


def cleanup_completed_torrents(tr: requests.Session) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=DELETE_COMPLETED_AFTER_DAYS)

    args = tr_rpc(
        tr,
        "torrent-get",
        {
            "fields": [
                "id",
                "name",
                "percentDone",
                "isFinished",
                "doneDate",
                "downloadDir",
            ]
        },
    )

    torrents = (args.get("torrents") or []) if isinstance(args, dict) else []

    candidates: list[tuple[dict, datetime]] = []
    for t in torrents:
        try:
            done_date = int(t.get("doneDate") or 0)
        except (TypeError, ValueError):
            done_date = 0

        if done_date <= 0:
            continue

        done_dt = datetime.fromtimestamp(done_date, tz=timezone.utc)
        if done_dt > cutoff:
            continue

        finished = bool(t.get("isFinished")) or (float(t.get("percentDone") or 0.0) >= 1.0)
        if not finished:
            continue

        candidates.append((t, done_dt))

    removed = 0
    for t, done_dt in sorted(candidates, key=lambda x: x[1]):
        tid = t.get("id")
        if tid is None:
            continue

        _log_item(f"TORRENT id={tid} name=\"{t.get('name','')}\"")
        _log(
            f"REMOVE completedAt={done_dt.isoformat()} downloadDir=\"{t.get('downloadDir','')}\" "
            f"deleteLocalData=true"
        )

        if DRY_RUN:
            print(f"DRY_RUN transmission remove torrentId={tid} delete-local-data=true")
            continue

        tr_rpc(tr, "torrent-remove", {"ids": [tid], "delete-local-data": True})
        removed += 1

    return removed


def parse_args(argv: list[str]):
    p = argparse.ArgumentParser(description="Remove completed Transmission torrents older than N days (delete local data).")
    p.add_argument("--rpc-url", default=TRANSMISSION_RPC_URL)
    p.add_argument("--username", default=TRANSMISSION_USERNAME)
    p.add_argument("--password", default=TRANSMISSION_PASSWORD)
    p.add_argument("--days", type=int, default=DELETE_COMPLETED_AFTER_DAYS)

    # Compatibility with older Python: avoid BooleanOptionalAction.
    p.add_argument("--dry-run", action="store_true", default=DRY_RUN)
    p.add_argument("--no-dry-run", dest="dry_run", action="store_false")
    p.add_argument("--verbose", action="store_true", default=VERBOSE)
    p.add_argument("--quiet", dest="verbose", action="store_false")

    return p.parse_args(argv)


def main() -> int:
    args = parse_args(sys.argv[1:])

    global TRANSMISSION_RPC_URL, TRANSMISSION_USERNAME, TRANSMISSION_PASSWORD
    global DELETE_COMPLETED_AFTER_DAYS, DRY_RUN, VERBOSE

    TRANSMISSION_RPC_URL = args.rpc_url
    TRANSMISSION_USERNAME = args.username
    TRANSMISSION_PASSWORD = args.password
    DELETE_COMPLETED_AFTER_DAYS = args.days
    DRY_RUN = bool(args.dry_run)
    VERBOSE = bool(args.verbose)

    tr = transmission_session()
    removed = cleanup_completed_torrents(tr)
    print(f"DONE dry_run={DRY_RUN} removed={removed} olderThanDays={DELETE_COMPLETED_AFTER_DAYS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
