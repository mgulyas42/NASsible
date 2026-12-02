#!/usr/bin/env python3
import os
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin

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
HOST = "192.168.2.113"

JELLYFIN_URL = f"http://{HOST}:8096"
JELLYFIN_TOKEN = os.environ.get("JELLYFIN_TOKEN", "")

JELLYSEERR_URL = f"http://{HOST}:5055"
JELLYSEERR_API_KEY = os.environ.get("JELLYSEERR_API_KEY", "")

RADARR_URL = f"http://{HOST}:7878"
RADARR_API_KEY = os.environ.get("RADARR_API_KEY", "")

SONARR_URL = f"http://{HOST}:8989"
SONARR_API_KEY = os.environ.get("SONARR_API_KEY", "")

# Used read-only, to spot files a torrent still holds. If Transmission is unreachable the
# plan is still built, just without the "HELD BY TORRENT" column.
TRANSMISSION_RPC_URL = f"http://{HOST}:9091/transmission/rpc"
TRANSMISSION_USERNAME = os.environ.get("TRANSMISSION_USERNAME", "")
TRANSMISSION_PASSWORD = os.environ.get("TRANSMISSION_PASSWORD", "")

# Archive paths can look different depending on whether you look from the host (local)
# or from inside containers (volume). Configure both.
ARCHIVE_MOVIES_LOCAL_ROOT = "/mnt/archived-videos"
ARCHIVE_MOVIES_VOLUME_ROOT = "/archived-videos"

ARCHIVE_TV_LOCAL_ROOT = "/mnt/archived-series"
ARCHIVE_TV_VOLUME_ROOT = "/archived-series"

DAYS_OLD = 60
DELETE_JELLYSEERR_REQUESTS = True
VERBOSE = True

# Optional: if /Users/Me is not available in your Jellyfin deployment, set this to a valid
# Jellyfin user Id (GUID string) to use for item listing.
JELLYFIN_ITEMS_USER_ID = None

ACTION_ARCHIVE_MOVIE = "archive_movie"
ACTION_DELETE_MOVIE = "delete_movie"
ACTION_ARCHIVE_SERIES = "archive_series"
ACTION_SKIP = "skip"

MAX_TITLE_WIDTH = 38
MAX_PATH_WIDTH = 56
MAX_TORRENT_WIDTH = 38

JELLYSEERR_STATUS = {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}


def _url(base: str, path: str) -> str:
    return urljoin(base.rstrip("/") + "/", path.lstrip("/"))


def _parse_jellyfin_dt(value):
    if not value:
        return None
    s = str(value).strip()
    if s.endswith("Z"):
        s = s[:-1]
    if "." in s:
        head, frac = s.split(".", 1)
        frac = "".join(ch for ch in frac if ch.isdigit())
        frac = (frac + "000000")[:6]
        s = f"{head}.{frac}"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _path_is_under(path: str | None, root: str) -> bool:
    if not path:
        return False
    p = str(path)
    r = root.rstrip("/") + "/"
    return p.startswith(r) or p == root.rstrip("/")


def _path_is_under_any(path: str | None, roots: list[str]) -> bool:
    for root in roots:
        if root and _path_is_under(path, root):
            return True
    return False


def _radarr_movie_is_archived(movie: dict) -> bool:
    return _path_is_under_any(
        movie.get("path"),
        [ARCHIVE_MOVIES_LOCAL_ROOT, ARCHIVE_MOVIES_VOLUME_ROOT],
    )


def _sonarr_series_is_archived(series: dict) -> bool:
    if (series.get("rootFolderPath") or "") == ARCHIVE_TV_VOLUME_ROOT:
        return True
    return _path_is_under_any(
        series.get("path"),
        [ARCHIVE_TV_LOCAL_ROOT, ARCHIVE_TV_VOLUME_ROOT],
    )


def _log(msg: str):
    if VERBOSE:
        print(msg)


def _to_int(value):
    if value is None:
        return None
    try:
        return int(str(value))
    except (ValueError, TypeError):
        return None


def _fmt_date(value) -> str:
    dt = _parse_jellyfin_dt(value)
    return dt.strftime("%Y-%m-%d") if dt else "-"


def _fmt_size(num) -> str:
    if num is None:
        return "-"
    n = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024.0 or unit == "TB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return "-"


def _shorten(text, width: int) -> str:
    s = str(text or "")
    if len(s) <= width:
        return s
    if width <= 3:
        return s[:width]
    keep = width - 3
    head = keep // 2
    tail = keep - head
    return s[:head] + "..." + s[len(s) - tail:]


def _series_sort_key(key):
    tvdb, tmdb = key
    return (
        tvdb is None,
        tvdb if tvdb is not None else 0,
        tmdb is None,
        tmdb if tmdb is not None else 0,
    )


def jellyfin_session():
    s = requests.Session()
    s.headers.update({"X-Emby-Token": JELLYFIN_TOKEN, "Accept": "application/json"})
    return s


def jellyseerr_session():
    s = requests.Session()
    s.headers.update({"X-Api-Key": JELLYSEERR_API_KEY, "Accept": "application/json"})
    return s


def transmission_session():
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


def transmission_file_index(tr: requests.Session):
    """(basename, exact size) -> torrents holding such a file. None if Transmission is down."""
    try:
        args = tr_rpc(tr, "torrent-get",
                      {"fields": ["id", "name", "downloadDir", "files"]})
    except (requests.RequestException, RuntimeError, ValueError) as e:
        print(f"WARNING: could not reach Transmission ({e}).")
        print("         Continuing without the torrent check - 'HELD BY TORRENT' will show '?'.")
        return None

    idx = {}
    for t in args.get("torrents") or []:
        download_dir = (t.get("downloadDir") or "").rstrip("/")
        for f in t.get("files") or []:
            name = f.get("name") or ""
            size = _to_int(f.get("length"))
            if not name or size is None:
                continue
            base = name.rsplit("/", 1)[-1].lower()
            idx.setdefault((base, size), []).append({
                "torrent_id": t.get("id"),
                "torrent_name": t.get("name") or "",
                "path": f"{download_dir}/{name}" if download_dir else name,
            })
    return idx


def torrent_holders(tr_idx, file_path, file_size):
    """Torrents holding a file with this basename and exact byte size."""
    if tr_idx is None or not file_path or file_size is None:
        return []
    base = str(file_path).rsplit("/", 1)[-1].lower()
    return tr_idx.get((base, int(file_size)), [])


def arr_session(api_key: str):
    s = requests.Session()
    s.headers.update({"X-Api-Key": api_key, "Accept": "application/json"})
    return s


def jf_get(s: requests.Session, path: str, params=None):
    r = s.get(_url(JELLYFIN_URL, path), params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def jf_post(s: requests.Session, path: str, params=None, json_body=None):
    r = s.post(_url(JELLYFIN_URL, path), params=params, json=json_body, timeout=60)
    r.raise_for_status()
    if r.status_code == 204 or not r.content:
        return None
    return r.json()


def js_get(s: requests.Session, path: str, params=None):
    r = s.get(_url(JELLYSEERR_URL, path), params=params, timeout=60)
    r.raise_for_status()
    return r.json()


def js_delete(s: requests.Session, path: str):
    r = s.delete(_url(JELLYSEERR_URL, path), timeout=60)
    if r.status_code in (200, 204, 404):
        return
    r.raise_for_status()


def arr_get(s: requests.Session, base: str, path: str, params=None):
    r = s.get(_url(base, path), params=params, timeout=120)
    r.raise_for_status()
    return r.json()


def arr_put(s: requests.Session, base: str, path: str, json_body=None):
    r = s.put(_url(base, path), json=json_body, timeout=120)
    r.raise_for_status()
    if not r.content:
        return None
    return r.json()


def arr_delete(s: requests.Session, base: str, path: str, params=None):
    r = s.delete(_url(base, path), params=params, timeout=120)
    if r.status_code in (200, 202, 204, 404):
        return
    r.raise_for_status()


def get_jellyfin_users(jf: requests.Session):
    users = jf_get(jf, "/Users")
    if not isinstance(users, list):
        raise RuntimeError("Unexpected /Users response (expected JSON array)")
    return users


def get_jellyfin_me(jf: requests.Session):
    return jf_get(jf, "/Users/Me")


def get_jellyfin_items_user_id(jf: requests.Session):
    if JELLYFIN_ITEMS_USER_ID:
        return str(JELLYFIN_ITEMS_USER_ID)

    try:
        me = get_jellyfin_me(jf)
        me_id = me.get("Id")
        if me_id:
            return str(me_id)
    except requests.HTTPError as e:
        if e.response is None or e.response.status_code != 400:
            raise

    users = get_jellyfin_users(jf)
    for u in users:
        policy = u.get("Policy") or {}
        if isinstance(policy, dict) and policy.get("IsAdministrator") is True:
            uid = u.get("Id")
            if uid:
                return str(uid)
    for u in users:
        uid = u.get("Id")
        if uid:
            return str(uid)
    raise RuntimeError("No Jellyfin users found to use for item listing")


def iter_jellyfin_items(jf: requests.Session, user_id: str, include_item_types: str):
    start = 0
    limit = 500
    while True:
        data = jf_get(
            jf,
            f"/Users/{user_id}/Items",
            params={
                "Recursive": "true",
                "IncludeItemTypes": include_item_types,
                "StartIndex": start,
                "Limit": limit,
                "Fields": "ProviderIds,DateCreated,Path,ProductionYear",
            },
        )
        items = data.get("Items") or []
        total = int(data.get("TotalRecordCount") or 0)
        for it in items:
            yield it
        start += len(items)
        if start >= total or not items:
            break


def iter_user_favorites(jf: requests.Session, user_id: str):
    start = 0
    limit = 500
    while True:
        data = jf_get(
            jf,
            f"/Users/{user_id}/Items",
            params={
                "Recursive": "true",
                "Filters": "IsFavorite",
                "IncludeItemTypes": "Movie,Series",
                "StartIndex": start,
                "Limit": limit,
                "Fields": "ProviderIds,DateCreated,Path",
            },
        )
        items = data.get("Items") or []
        total = int(data.get("TotalRecordCount") or 0)
        for it in items:
            yield it
        start += len(items)
        if start >= total or not items:
            break


def build_favorites_union(jf: requests.Session, cutoff: datetime):
    users = get_jellyfin_users(jf)

    favorite_movie_tmdb_any = set()
    favorite_movie_tmdb_archive = set()

    favorite_series_keys_any = set()
    favorite_series_keys_archive = set()
    series_details = {}

    for u in users:
        uid = u.get("Id")
        if not uid:
            continue

        for item in iter_user_favorites(jf, uid):
            t = (item.get("Type") or "").lower()
            provider = item.get("ProviderIds") or {}
            dt = _parse_jellyfin_dt(item.get("DateCreated"))

            if t == "movie":
                tmdb = _to_int(provider.get("Tmdb") or provider.get("TMDb") or provider.get("tmdb"))
                if tmdb is None:
                    continue
                favorite_movie_tmdb_any.add(tmdb)
                if dt and dt <= cutoff:
                    favorite_movie_tmdb_archive.add(tmdb)

            elif t == "series":
                tvdb = _to_int(provider.get("Tvdb") or provider.get("TVDb") or provider.get("tvdb"))
                tmdb = _to_int(provider.get("Tmdb") or provider.get("TMDb") or provider.get("tmdb"))
                key = (tvdb, tmdb)
                if tvdb is None and tmdb is None:
                    continue
                favorite_series_keys_any.add(key)
                series_details.setdefault(
                    key,
                    {"name": item.get("Name") or "", "dateCreated": item.get("DateCreated")},
                )
                if dt and dt <= cutoff:
                    favorite_series_keys_archive.add(key)

    return {
        "favorite_movie_tmdb_any": favorite_movie_tmdb_any,
        "favorite_movie_tmdb_archive": favorite_movie_tmdb_archive,
        "favorite_series_keys_any": favorite_series_keys_any,
        "favorite_series_keys_archive": favorite_series_keys_archive,
        "series_details": series_details,
    }


def jellyseerr_requests_index(js: requests.Session):
    take = 100
    skip = 0

    idx = {}
    while True:
        data = js_get(js, "/api/v1/request", params={"take": take, "skip": skip, "filter": "all"})
        results = data.get("results") or []
        if not results:
            break

        for r in results:
            rid = r.get("id")
            if rid is None:
                continue

            media_type = (r.get("type") or r.get("mediaType") or "").lower()
            media_id = r.get("mediaId")
            media = r.get("media") or {}

            tmdb = (
                media.get("tmdbId")
                if isinstance(media, dict)
                else None
            )
            tmdb = tmdb if tmdb is not None else media_id
            tmdb = _to_int(tmdb)

            if not media_type or tmdb is None:
                continue

            user = r.get("requestedBy") or {}
            requested_by = (
                user.get("displayName")
                or user.get("username")
                or user.get("jellyfinUsername")
                or user.get("plexUsername")
                or user.get("email")
                or "-"
            )

            idx.setdefault((media_type, tmdb), []).append({
                "id": str(rid),
                "type": media_type,
                "tmdb": tmdb,
                "requested_by": requested_by,
                "status": JELLYSEERR_STATUS.get(_to_int(r.get("status")), str(r.get("status"))),
                "requested_at": r.get("createdAt"),
            })

        skip += take

    return idx


def jellyseerr_requests_for(req_index: dict, media_type: str, tmdb_id):
    if not DELETE_JELLYSEERR_REQUESTS or tmdb_id is None:
        return []
    return list(req_index.get((media_type, tmdb_id), []))


def radarr_movie_index(rad: requests.Session):
    movies = arr_get(rad, RADARR_URL, "/api/v3/movie")
    idx = {}
    for m in movies or []:
        tmdb = _to_int(m.get("tmdbId"))
        mid = m.get("id")
        if tmdb is None or mid is None:
            continue
        idx[tmdb] = m
    return idx


def radarr_move_movie(rad: requests.Session, movie_id: int):
    body = {"movieIds": [movie_id], "rootFolderPath": ARCHIVE_MOVIES_VOLUME_ROOT, "moveFiles": True}
    arr_put(rad, RADARR_URL, "/api/v3/movie/editor", json_body=body)


def radarr_delete_movie(rad: requests.Session, movie_id: int):
    arr_delete(rad, RADARR_URL, f"/api/v3/movie/{movie_id}", params={"deleteFiles": "true", "addImportExclusion": "false"})


def sonarr_series_index(son: requests.Session):
    series = arr_get(son, SONARR_URL, "/api/v3/series")
    idx = {"tvdb": {}, "tmdb": {}}
    for s in series or []:
        sid = s.get("id")
        if sid is None:
            continue
        tvdb = _to_int(s.get("tvdbId"))
        tmdb = _to_int(s.get("tmdbId"))
        if tvdb is not None:
            idx["tvdb"][tvdb] = s
        if tmdb is not None:
            idx["tmdb"][tmdb] = s
    return idx


def sonarr_episode_files(son: requests.Session, series_id: int):
    try:
        return arr_get(son, SONARR_URL, "/api/v3/episodefile",
                       params={"seriesId": series_id}) or []
    except requests.RequestException:
        return []


def sonarr_move_series(son: requests.Session, series_id: int):
    body = {"seriesIds": [series_id], "rootFolderPath": ARCHIVE_TV_VOLUME_ROOT, "moveFiles": True}
    arr_put(son, SONARR_URL, "/api/v3/series/editor", json_body=body)


def jellyfin_refresh(jf: requests.Session):
    jf_post(jf, "/Library/Refresh")


def build_plan(jf: requests.Session, js: requests.Session, rad: requests.Session,
               son: requests.Session, tr: requests.Session, cutoff: datetime):
    """Read-only. Returns the list of actions that WOULD be taken."""
    fav = build_favorites_union(jf, cutoff)
    js_req_idx = jellyseerr_requests_index(js)
    rad_idx = radarr_movie_index(rad)
    son_idx = sonarr_series_index(son)
    tr_idx = transmission_file_index(tr)

    me_id = get_jellyfin_items_user_id(jf)

    delete_movie_tmdb = []
    archive_movie_tmdb = []
    movie_info = {}

    for item in iter_jellyfin_items(jf, me_id, "Movie"):
        provider = item.get("ProviderIds") or {}
        tmdb = _to_int(provider.get("Tmdb") or provider.get("TMDb") or provider.get("tmdb"))
        if tmdb is None:
            continue

        if tmdb not in movie_info:
            movie_info[tmdb] = {
                "name": item.get("Name") or "",
                "path": item.get("Path"),
                "dateCreated": item.get("DateCreated"),
            }

        dt = _parse_jellyfin_dt(item.get("DateCreated"))
        if not dt or dt > cutoff:
            continue

        path = item.get("Path")
        if _path_is_under_any(path, [ARCHIVE_MOVIES_LOCAL_ROOT, ARCHIVE_MOVIES_VOLUME_ROOT]):
            continue

        if tmdb in fav["favorite_movie_tmdb_any"]:
            if tmdb in fav["favorite_movie_tmdb_archive"]:
                archive_movie_tmdb.append(tmdb)
        else:
            delete_movie_tmdb.append(tmdb)

    plan = []

    for kind, tmdb_list in ((ACTION_ARCHIVE_MOVIE, archive_movie_tmdb),
                            (ACTION_DELETE_MOVIE, delete_movie_tmdb)):
        for tmdb in sorted(set(tmdb_list)):
            info = movie_info.get(tmdb) or {}
            m = rad_idx.get(tmdb)

            if not m:
                plan.append({
                    "kind": ACTION_SKIP,
                    "would_be": kind,
                    "reason": "not in Radarr",
                    "title": info.get("name", ""),
                    "tmdb": tmdb,
                    "tvdb": None,
                    "jf_path": info.get("path"),
                    "arr_path": None,
                    "date_added": info.get("dateCreated"),
                })
                continue

            if _radarr_movie_is_archived(m):
                reason = ("already archived" if kind == ACTION_ARCHIVE_MOVIE
                          else "already archived (kept, not deleted)")
                plan.append({
                    "kind": ACTION_SKIP,
                    "would_be": kind,
                    "reason": reason,
                    "title": m.get("title", ""),
                    "tmdb": tmdb,
                    "tvdb": None,
                    "jf_path": info.get("path"),
                    "arr_path": m.get("path"),
                    "date_added": info.get("dateCreated"),
                })
                continue

            movie_file = m.get("movieFile") or {}
            file_path = movie_file.get("path") or info.get("path")
            file_size = _to_int(movie_file.get("size"))
            holders = torrent_holders(tr_idx, file_path, file_size)

            plan.append({
                "kind": kind,
                "title": m.get("title", "") or info.get("name", ""),
                "tmdb": tmdb,
                "tvdb": None,
                "arr_id": int(m["id"]),
                "jf_path": info.get("path"),
                "arr_path": m.get("path"),
                "date_added": info.get("dateCreated"),
                "size": file_size,
                "file_count": 1 if file_path else 0,
                "held_count": 1 if holders else 0,
                "held_size": file_size if holders else 0,
                "torrents": holders,
                "torrent_known": tr_idx is not None,
                "js_requests": jellyseerr_requests_for(js_req_idx, "movie", tmdb),
            })

    for key in sorted(fav["favorite_series_keys_archive"], key=_series_sort_key):
        tvdb, tmdb = key
        details = fav["series_details"].get(key) or {}

        series = None
        if tvdb is not None:
            series = son_idx["tvdb"].get(tvdb)
        if series is None and tmdb is not None:
            series = son_idx["tmdb"].get(tmdb)

        if not series:
            plan.append({
                "kind": ACTION_SKIP,
                "would_be": ACTION_ARCHIVE_SERIES,
                "reason": "not in Sonarr",
                "title": details.get("name", ""),
                "tmdb": tmdb,
                "tvdb": tvdb,
                "jf_path": None,
                "arr_path": None,
                "date_added": details.get("dateCreated"),
            })
            continue

        if _sonarr_series_is_archived(series):
            plan.append({
                "kind": ACTION_SKIP,
                "would_be": ACTION_ARCHIVE_SERIES,
                "reason": "already archived",
                "title": series.get("title", ""),
                "tmdb": tmdb,
                "tvdb": tvdb,
                "jf_path": None,
                "arr_path": series.get("path"),
                "date_added": details.get("dateCreated"),
            })
            continue

        ep_files = sonarr_episode_files(son, int(series["id"]))
        total_size = 0
        held_count = 0
        held_size = 0
        holders = []
        for ef in ep_files:
            size = _to_int(ef.get("size")) or 0
            total_size += size
            found = torrent_holders(tr_idx, ef.get("path"), size)
            if found:
                held_count += 1
                held_size += size
                holders.extend(found)

        plan.append({
            "kind": ACTION_ARCHIVE_SERIES,
            "title": series.get("title", "") or details.get("name", ""),
            "tmdb": tmdb,
            "tvdb": tvdb,
            "arr_id": int(series["id"]),
            "jf_path": None,
            "arr_path": series.get("path"),
            "date_added": details.get("dateCreated"),
            "size": total_size or None,
            "file_count": len(ep_files),
            "held_count": held_count,
            "held_size": held_size,
            "torrents": holders,
            "torrent_known": tr_idx is not None,
            "js_requests": jellyseerr_requests_for(js_req_idx, "tv", tmdb),
        })

    return plan


def _render_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(str(cell)))

    def line(cells):
        return ("  " + "  ".join(str(c).ljust(widths[i]) for i, c in enumerate(cells))).rstrip()

    out = [line(headers), "  " + "  ".join("-" * w for w in widths)]
    out.extend(line(r) for r in rows)
    return out


def _print_group(header: str, headers: list[str], rows: list[list[str]], notes=()):
    if not rows:
        return
    print("")
    print(f"{header}  ({len(rows)})")
    for l in _render_table(headers, rows):
        print(l)
    for note in notes:
        if note:
            print(f"  {note}")


def _held_cell(rec: dict) -> str:
    if not rec.get("torrent_known"):
        return "?"
    if not rec.get("held_count"):
        return "-"
    names = []
    for t in rec.get("torrents") or []:
        n = t.get("torrent_name") or ""
        if n and n not in names:
            names.append(n)
    if rec.get("file_count", 1) > 1:
        return f"{rec['held_count']}/{rec['file_count']} files"
    return _shorten(names[0] if names else "yes", MAX_TORRENT_WIDTH)


def _held_note(recs: list[dict]) -> str:
    if not recs:
        return ""
    if not recs[0].get("torrent_known"):
        return "Transmission unreachable - cannot tell which of these still have a torrent."
    held = [r for r in recs if r.get("held_count")]
    if not held:
        return "None are still held by a torrent; all of this space is reclaimed."
    held_bytes = sum(r.get("held_size") or 0 for r in held)
    return (f"{len(held)} of {len(recs)} still held by a torrent - {_fmt_size(held_bytes)} "
            f"will NOT be freed until those torrents are removed.")


def _movie_rows(recs):
    return [
        [
            r["tmdb"],
            _shorten(r["title"], MAX_TITLE_WIDTH),
            _fmt_date(r["date_added"]),
            _fmt_size(r.get("size")),
            _held_cell(r),
        ]
        for r in recs
    ]


def print_plan(plan: list[dict], cutoff: datetime):
    by_kind = {}
    for rec in plan:
        by_kind.setdefault(rec["kind"], []).append(rec)

    print("")
    print(f"DRY RUN - nothing has been changed. Cutoff: items added on or before "
          f"{cutoff.strftime('%Y-%m-%d')} ({DAYS_OLD} days).")

    deletes = by_kind.get(ACTION_DELETE_MOVIE, [])
    _print_group(
        "DELETE MOVIES  (Radarr, files removed)",
        ["TMDB", "TITLE", "ADDED", "SIZE", "HELD BY TORRENT"],
        _movie_rows(deletes),
        notes=[_held_note(deletes)],
    )

    archives = by_kind.get(ACTION_ARCHIVE_MOVIE, [])
    _print_group(
        f"ARCHIVE MOVIES  (move to {ARCHIVE_MOVIES_VOLUME_ROOT})",
        ["TMDB", "TITLE", "ADDED", "SIZE", "HELD BY TORRENT"],
        _movie_rows(archives),
        notes=[_held_note(archives)],
    )

    series = by_kind.get(ACTION_ARCHIVE_SERIES, [])
    _print_group(
        f"ARCHIVE SERIES  (move to {ARCHIVE_TV_VOLUME_ROOT})",
        ["TVDB", "TMDB", "TITLE", "ADDED", "SIZE", "HELD BY TORRENT"],
        [
            [
                r["tvdb"] if r["tvdb"] is not None else "-",
                r["tmdb"] if r["tmdb"] is not None else "-",
                _shorten(r["title"], MAX_TITLE_WIDTH),
                _fmt_date(r["date_added"]),
                _fmt_size(r.get("size")),
                _held_cell(r),
            ]
            for r in series
        ],
        notes=[_held_note(series)],
    )

    todo = actionable(plan)
    requests_rows = []
    for r in todo:
        for req in r.get("js_requests") or []:
            requests_rows.append([
                req["id"],
                req["type"],
                req["tmdb"] if req["tmdb"] is not None else "-",
                _shorten(r["title"], MAX_TITLE_WIDTH),
                _shorten(req["requested_by"], 16),
                req["status"],
                _fmt_date(req["requested_at"]),
            ])

    _print_group(
        "JELLYSEERR REQUESTS TO DELETE",
        ["REQ", "TYPE", "TMDB", "TITLE", "REQUESTED BY", "STATUS", "REQUESTED"],
        requests_rows,
        notes=[_jellyseerr_note(todo, len(requests_rows))],
    )

    _print_group(
        "SKIPPED  (no action taken)",
        ["WOULD BE", "ID", "TITLE", "REASON"],
        [
            [
                {
                    ACTION_ARCHIVE_MOVIE: "archive movie",
                    ACTION_DELETE_MOVIE: "delete movie",
                    ACTION_ARCHIVE_SERIES: "archive series",
                }.get(r.get("would_be"), r.get("would_be", "")),
                (f"tvdb={r['tvdb']}" if r.get("tvdb") is not None else f"tmdb={r['tmdb']}"),
                _shorten(r["title"], MAX_TITLE_WIDTH),
                r["reason"],
            ]
            for r in by_kind.get(ACTION_SKIP, [])
        ],
    )


def _jellyseerr_note(todo: list[dict], total_requests: int) -> str:
    none_count = sum(1 for r in todo if not (r.get("js_requests") or []))
    many_count = sum(1 for r in todo if len(r.get("js_requests") or []) > 1)

    note = f"{total_requests} requests across {len(todo)} items"
    extras = []
    if none_count:
        extras.append(f"{none_count} {'has' if none_count == 1 else 'have'} none")
    if many_count:
        extras.append(f"{many_count} {'has' if many_count == 1 else 'have'} more than one")
    if extras:
        note += ": " + ", ".join(extras)
    return note + "."


def actionable(plan: list[dict]) -> list[dict]:
    return [r for r in plan if r["kind"] != ACTION_SKIP]


def confirm(plan: list[dict]) -> bool:
    todo = actionable(plan)
    counts = {}
    for r in todo:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    js_total = sum(len(r.get("js_requests") or []) for r in todo)

    print("")
    if not todo:
        print("Nothing to do.")
        return False

    parts = []
    if counts.get(ACTION_DELETE_MOVIE):
        parts.append(f"{counts[ACTION_DELETE_MOVIE]} movie(s) DELETED with their files")
    if counts.get(ACTION_ARCHIVE_MOVIE):
        parts.append(f"{counts[ACTION_ARCHIVE_MOVIE]} movie(s) moved to {ARCHIVE_MOVIES_VOLUME_ROOT}")
    if counts.get(ACTION_ARCHIVE_SERIES):
        parts.append(f"{counts[ACTION_ARCHIVE_SERIES]} series moved to {ARCHIVE_TV_VOLUME_ROOT}")
    if js_total:
        parts.append(f"{js_total} Jellyseerr request(s) deleted")

    print("About to apply:")
    for p in parts:
        print(f"  - {p}")

    held = [r for r in todo if r.get("held_count")]
    if held:
        held_bytes = sum(r.get("held_size") or 0 for r in held)
        print("")
        print(f"NOTE: {len(held)} item(s) are still held by a torrent. "
              f"{_fmt_size(held_bytes)} will not be freed until those")
        print("      torrents are removed (run transmission_cleanup.py). "
              f"Nothing here touches Transmission.")

    if not sys.stdin.isatty():
        print("")
        print("stdin is not a terminal - refusing to act without an interactive confirmation.")
        return False

    print("")
    try:
        answer = input("Proceed? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("")
        return False

    return answer in ("y", "yes")


def execute(plan: list[dict], jf: requests.Session, js: requests.Session,
            rad: requests.Session, son: requests.Session):
    acted = 0
    failed = []

    for rec in actionable(plan):
        kind = rec["kind"]
        label = f"{rec['title']} (tmdb={rec['tmdb']}, tvdb={rec['tvdb']})"

        try:
            if kind == ACTION_ARCHIVE_MOVIE:
                _log(f"ARCHIVE movie {label}")
                radarr_move_movie(rad, rec["arr_id"])
            elif kind == ACTION_DELETE_MOVIE:
                _log(f"DELETE  movie {label}")
                radarr_delete_movie(rad, rec["arr_id"])
            elif kind == ACTION_ARCHIVE_SERIES:
                _log(f"ARCHIVE series {label}")
                sonarr_move_series(son, rec["arr_id"])
            else:
                continue

            for req in rec.get("js_requests") or []:
                js_delete(js, f"/api/v1/request/{req['id']}")

            acted += 1
        except (requests.RequestException, RuntimeError, KeyError, ValueError) as e:
            print(f"FAILED  {kind} {label}: {e}")
            failed.append((kind, label, str(e)))

    _log("")
    _log("Refreshing Jellyfin library...")
    try:
        jellyfin_refresh(jf)
    except requests.RequestException as e:
        print(f"FAILED  jellyfin library refresh: {e}")
        failed.append(("refresh", "jellyfin", str(e)))

    return acted, failed


def main():
    missing = []
    if not JELLYFIN_TOKEN or JELLYFIN_TOKEN == "REPLACE_ME":
        missing.append("JELLYFIN_TOKEN")
    if not JELLYSEERR_API_KEY or JELLYSEERR_API_KEY == "REPLACE_ME":
        missing.append("JELLYSEERR_API_KEY")
    if not RADARR_API_KEY or RADARR_API_KEY == "REPLACE_ME":
        missing.append("RADARR_API_KEY")
    if not SONARR_API_KEY or SONARR_API_KEY == "REPLACE_ME":
        missing.append("SONARR_API_KEY")
    if missing:
        raise SystemExit(f"Set these in .env or the environment: {', '.join(missing)}")

    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS_OLD)

    jf = jellyfin_session()
    js = jellyseerr_session()
    rad = arr_session(RADARR_API_KEY)
    son = arr_session(SONARR_API_KEY)
    tr = transmission_session()

    plan = build_plan(jf, js, rad, son, tr, cutoff)
    print_plan(plan, cutoff)

    if not confirm(plan):
        print("Aborted - nothing changed.")
        return 0

    print("")
    acted, failed = execute(plan, jf, js, rad, son)

    print("")
    print(f"DONE acted={acted} failed={len(failed)} cutoff={cutoff.isoformat()}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
