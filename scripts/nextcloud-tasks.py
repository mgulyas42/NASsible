#!/usr/bin/env python3
"""Add and list tasks and meetings in Nextcloud, per project.

A project is a Nextcloud calendar with a task list. Each task also gets the
project as its category (lower case, spaces as dashes), which the Obsidian
plugin "Tasks CalDAV Sync" can filter on.

    nextcloud-tasks.py projects
    nextcloud-tasks.py add "Project A" "Call the plumber" --due 2030-01-31 --priority high
    nextcloud-tasks.py add "Project A" "Call the plumber" --due "2030-01-31 14:00"
    nextcloud-tasks.py meeting "Project A" "Planning" --start "2030-01-31 14:00" --minutes 30
    nextcloud-tasks.py list ["Project A"]     open tasks, most urgent first
    nextcloud-tasks.py next                   the first open task of each project
    nextcloud-tasks.py meetings [--days 7]
    nextcloud-tasks.py done <id>              id as shown by list; the start is enough

A due time is kept in Nextcloud; Obsidian shows only the date.

There is no delete command on purpose. The login is read from
~/.config/nextcloud-tasks.env, which only its owner may read:

    NEXTCLOUD_URL=http://server:1056
    NEXTCLOUD_USER=assistant
    NEXTCLOUD_PASSWORD=<app password>
    TIMEZONE=Europe/London

Needs only Python 3.9 or newer.
"""
import argparse
import base64
import os
import re
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

CONFIG = os.environ.get("NEXTCLOUD_TASKS_CONFIG", "~/.config/nextcloud-tasks.env")
PRIORITIES = {"high": 1, "medium": 5, "low": 9}
NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}


def fail(message):
    sys.exit(f"error: {message}")


def load_config():
    path = os.path.expanduser(CONFIG)
    try:
        mode = os.stat(path).st_mode
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError as error:
        fail(f"cannot read {path}: {error.strerror}")
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        fail(f"{path} can be read by others; run: chmod 600 {path}")
    config = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            config[key.strip()] = value.strip()
    for key in ("NEXTCLOUD_URL", "NEXTCLOUD_USER", "NEXTCLOUD_PASSWORD", "TIMEZONE"):
        if not config.get(key):
            fail(f"{key} is missing in {path}")
    return config


# --- iCalendar text -------------------------------------------------------

def escape(text):
    text = text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
    return re.sub(r"\r\n|\r|\n", "\\\\n", text)


def unescape(text):
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], text)


def fold(line):
    """Lines are at most 75 bytes; longer ones continue after a space."""
    parts, current = [], ""
    for char in line:
        if len((current + char).encode()) > 74:
            parts.append(current)
            current = ""
        current += char
    return "\r\n ".join(parts + [current])


def unfold(ics):
    return re.sub(r"\r?\n[ \t]", "", ics).splitlines()


def component(ics, kind):
    """Properties of the first VTODO or VEVENT as {name: (parameters, value)}."""
    found, depth = {}, 0
    for line in unfold(ics):
        if depth == 0:
            depth = int(line == f"BEGIN:{kind}")
        elif line.startswith("BEGIN:"):
            depth += 1
        elif line.startswith("END:"):
            depth -= 1
            if depth == 0:
                break
        elif depth == 1:
            match = re.match(r'([A-Za-z0-9-]+)((?:;[^=]+=(?:"[^"]*"|[^;:"]*))*):(.*)', line)
            if match:
                found.setdefault(match[1].upper(), (match[2], match[3]))
    return found


def text(properties, name):
    return unescape(properties.get(name, ("", ""))[1])


def build(kind, properties):
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    uid = str(uuid.uuid4())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//NASsible//nextcloud-tasks//EN",
             f"BEGIN:{kind}", f"UID:{uid}", f"DTSTAMP:{now}", f"CREATED:{now}",
             f"LAST-MODIFIED:{now}", *properties, f"END:{kind}", "END:VCALENDAR"]
    return uid, "\r\n".join(map(fold, lines)) + "\r\n"


def complete(ics):
    """Mark the task as done and leave every other line as it was."""
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    replaced = ("STATUS", "COMPLETED", "PERCENT-COMPLETE", "LAST-MODIFIED", "DTSTAMP")
    result, depth = [], 0
    for line in unfold(ics):
        if line == "BEGIN:VTODO":
            depth = 1
        elif depth and line.startswith("BEGIN:"):
            depth += 1
        elif depth and line.startswith("END:"):
            if depth == 1:
                result += ["STATUS:COMPLETED", f"COMPLETED:{now}", "PERCENT-COMPLETE:100",
                           f"LAST-MODIFIED:{now}", f"DTSTAMP:{now}"]
            depth -= 1
        elif depth == 1 and re.split("[;:]", line)[0].upper() in replaced:
            continue
        result.append(line)
    return "\r\n".join(map(fold, result)) + "\r\n"


# --- Nextcloud ------------------------------------------------------------

class Nextcloud:
    def __init__(self, config):
        self.base = config["NEXTCLOUD_URL"].rstrip("/")
        self.user = config["NEXTCLOUD_USER"]
        login = f"{self.user}:{config['NEXTCLOUD_PASSWORD']}".encode()
        self.auth = "Basic " + base64.b64encode(login).decode()

    def request(self, method, path, body=None, **headers):
        request = urllib.request.Request(
            self.base + path, method=method, data=body.encode() if body else None)
        request.add_header("Authorization", self.auth)
        for name, value in headers.items():
            request.add_header(name.replace("_", "-"), value)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read().decode()
        except urllib.error.HTTPError as error:
            reasons = {400: "this address is not in Nextcloud's trusted domains, or the request is invalid",
                       401: "wrong user or app password",
                       403: "no permission; is the project shared with edit rights?",
                       412: "the entry changed in the meantime; try again",
                       429: "too many failed logins; wait a while"}
            fail(f"Nextcloud answered {error.code}: {reasons.get(error.code, error.reason)}")
        except OSError as error:
            fail(f"cannot reach Nextcloud: {getattr(error, 'reason', error)}")

    def projects(self):
        home = f"/remote.php/dav/calendars/{urllib.parse.quote(self.user)}/"
        answer = self.request("PROPFIND", home, (
            '<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            "<d:displayname/><d:resourcetype/><c:supported-calendar-component-set/>"
            "</d:prop></d:propfind>"), Depth="1", Content_Type="application/xml")
        found = []
        for item in ET.fromstring(answer).findall("d:response", NS):
            kinds = {c.get("name") for c in item.iterfind(".//c:comp", NS)}
            if item.find(".//d:resourcetype/c:calendar", NS) is not None and "VTODO" in kinds:
                name = item.findtext(".//d:displayname", "", NS)
                href = item.findtext("d:href", "", NS)
                if "_shared_by_" in href:
                    # Nextcloud adds the owner to the name of a shared calendar.
                    name = re.sub(r" \([^()]*\)$", "", name)
                found.append((name, href))
        return sorted(found)

    def project(self, wanted):
        projects = self.projects()
        matches = [p for p in projects if slug(p[0]) == slug(wanted)]
        if len(matches) != 1:
            names = ", ".join(name for name, _ in projects) or "none"
            fail(f"{'more than one' if matches else 'no'} project called '{wanted}'. Projects: {names}")
        return matches[0]

    def entries(self, href, kind, inner=""):
        answer = self.request("REPORT", href, (
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop>'
            f"<d:getetag/><c:calendar-data>{inner and inner[0]}</c:calendar-data></d:prop><c:filter>"
            f'<c:comp-filter name="VCALENDAR"><c:comp-filter name="{kind}">{inner and inner[1]}'
            "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"),
            Depth="1", Content_Type="application/xml")
        for item in ET.fromstring(answer).findall("d:response", NS):
            yield (item.findtext("d:href", "", NS), item.findtext(".//d:getetag", "", NS),
                   item.findtext(".//c:calendar-data", "", NS))

    def create(self, href, uid, ics):
        self.request("PUT", f"{href}{uid}.ics", ics,
                     Content_Type="text/calendar; charset=utf-8", If_None_Match="*")

    def open_tasks(self, projects, zone):
        tasks = []
        for name, href in projects:
            for entry, etag, ics in self.entries(href, "VTODO"):
                todo = component(ics, "VTODO")
                if text(todo, "STATUS") in ("COMPLETED", "CANCELLED") or "COMPLETED" in todo:
                    continue
                due, whole_day = moment(todo, "DUE", zone) if text(todo, "DUE") else (None, True)
                priority = text(todo, "PRIORITY")
                tasks.append({
                    "project": name, "href": entry, "etag": etag, "ics": ics,
                    "id": text(todo, "UID"), "title": text(todo, "SUMMARY"),
                    "due": f"{due:%Y-%m-%d}" + ("" if whole_day else f" {due:%H:%M}") if due else "",
                    "priority": int(priority) if priority.isdigit() and priority != "0" else 10})
        # Show as much of each id as is needed to tell it from the others.
        ids = [task["id"] for task in tasks]
        for task in tasks:
            length = 8
            while length < len(task["id"]) and sum(i.startswith(task["id"][:length]) for i in ids) > 1:
                length += 1
            task["short"] = task["id"][:length]
        return sorted(tasks, key=lambda t: (t["due"] or "9999", t["priority"], t["title"]))


def slug(name):
    return re.sub(r"\s+", "-", name.strip().lower())


def show(task):
    level = task["priority"]
    label = "" if level == 10 else "high" if level < 5 else "medium" if level == 5 else "low"
    extra = ", ".join(filter(None, [task["due"] and f"due {task['due']}", label]))
    print(f"[{task['project']}] {task['title']}" + (f" ({extra})" if extra else "") + f"  id:{task['short']}")


def due_moment(value):
    """A day, or a day and a time: (datetime, whether it has a time)."""
    for form in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
        try:
            found = datetime.strptime(value, form)
        except ValueError:
            continue
        return found, "%H" in form
    raise argparse.ArgumentTypeError(f"'{value}' is not YYYY-MM-DD or 'YYYY-MM-DD HH:MM'")


def moment(properties, name, zone):
    parameters, value = properties[name]
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").replace(tzinfo=zone), True
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(zone), False
    named = re.search(r'TZID="?([^;"]+)', parameters)
    try:
        source = ZoneInfo(named[1]) if named else zone
    except (KeyError, ValueError):
        source = zone
    return datetime.strptime(value, "%Y%m%dT%H%M%S").replace(tzinfo=source).astimezone(zone), False


def main():
    parser = argparse.ArgumentParser(description="Tasks and meetings in Nextcloud, per project.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("projects")
    add = commands.add_parser("add")
    add.add_argument("project")
    add.add_argument("title")
    add.add_argument("--due", type=due_moment, metavar="'YYYY-MM-DD [HH:MM]'")
    add.add_argument("--priority", choices=PRIORITIES)
    add.add_argument("--note", default="")
    meeting = commands.add_parser("meeting")
    meeting.add_argument("project")
    meeting.add_argument("title")
    meeting.add_argument("--start", required=True, type=datetime.fromisoformat, metavar="'YYYY-MM-DD HH:MM'")
    meeting.add_argument("--minutes", type=int, default=60)
    meeting.add_argument("--note", default="")
    listing = commands.add_parser("list")
    listing.add_argument("project", nargs="?")
    commands.add_parser("next")
    upcoming = commands.add_parser("meetings")
    upcoming.add_argument("--days", type=int, default=7)
    done = commands.add_parser("done")
    done.add_argument("id")
    args = parser.parse_args()

    if getattr(args, "title", "x").strip() == "":
        fail("the title is empty")
    config = load_config()
    zone = ZoneInfo(config["TIMEZONE"])
    cloud = Nextcloud(config)

    if args.command == "projects":
        for name, _ in cloud.projects():
            print(name)

    elif args.command == "add":
        name, href = cloud.project(args.project)
        due, timed = args.due or (None, False)
        if timed and due.replace(tzinfo=zone) < datetime.now(timezone.utc):
            fail("the due time is in the past")
        lines = [f"SUMMARY:{escape(args.title)}", f"CATEGORIES:{escape(slug(name))}", "STATUS:NEEDS-ACTION"]
        if timed:
            # Local time, not UTC: the Obsidian plugin takes the date as written.
            lines.append(f"DUE;TZID={zone.key}:{due:%Y%m%dT%H%M%S}")
        elif due:
            lines.append(f"DUE;VALUE=DATE:{due:%Y%m%d}")
        if args.priority:
            lines.append(f"PRIORITY:{PRIORITIES[args.priority]}")
        if args.note:
            lines.append(f"DESCRIPTION:{escape(args.note)}")
        uid, ics = build("VTODO", lines)
        cloud.create(href, uid, ics)
        print(f"added to {name}: {args.title}" + (f", due {due:%Y-%m-%d %H:%M}" if timed else "") + f"  id:{uid[:8]}")

    elif args.command == "meeting":
        name, href = cloud.project(args.project)
        if args.minutes < 1:
            fail("--minutes must be at least 1")
        start = args.start if args.start.tzinfo else args.start.replace(tzinfo=zone)
        begin = start.astimezone(timezone.utc)
        if begin < datetime.now(timezone.utc):
            fail("the meeting starts in the past")
        end = begin + timedelta(minutes=args.minutes)
        lines = [f"SUMMARY:{escape(args.title)}", f"CATEGORIES:{escape(slug(name))}",
                 f"DTSTART:{begin:%Y%m%dT%H%M%SZ}", f"DTEND:{end:%Y%m%dT%H%M%SZ}"]
        if args.note:
            lines.append(f"DESCRIPTION:{escape(args.note)}")
        uid, ics = build("VEVENT", lines)
        cloud.create(href, uid, ics)
        print(f"added to {name}: {args.title}, {begin.astimezone(zone):%Y-%m-%d %H:%M}")
        if begin - datetime.now(timezone.utc) < timedelta(minutes=30):
            print("note: it starts within 30 minutes, so the reminder may not arrive")

    elif args.command == "list":
        for task in cloud.open_tasks([cloud.project(args.project)] if args.project else cloud.projects(), zone):
            show(task)

    elif args.command == "next":
        seen = set()
        for task in cloud.open_tasks(cloud.projects(), zone):
            if task["project"] not in seen:
                seen.add(task["project"])
                show(task)

    elif args.command == "meetings":
        now = datetime.now(timezone.utc)
        span = f'start="{now:%Y%m%dT%H%M%SZ}" end="{now + timedelta(days=args.days):%Y%m%dT%H%M%SZ}"'
        found = []
        for name, href in cloud.projects():
            # "expand" turns a repeating meeting into its separate dates.
            for _, _, ics in cloud.entries(href, "VEVENT", (f"<c:expand {span}/>", f"<c:time-range {span}/>")):
                for block in re.findall(r"BEGIN:VEVENT.*?END:VEVENT", ics, re.S):
                    event = component(block, "VEVENT")
                    start, whole_day = moment(event, "DTSTART", zone)
                    found.append((start, whole_day, name, text(event, "SUMMARY")))
        for start, whole_day, name, title in sorted(found):
            print(f"{start:%Y-%m-%d}" + ("      " if whole_day else f" {start:%H:%M}") + f"  [{name}] {title}")

    elif args.command == "done":
        wanted = args.id.removeprefix("id:")
        if len(wanted) < 4:
            fail("give at least 4 characters of the id")
        matches = [t for t in cloud.open_tasks(cloud.projects(), zone) if t["id"].startswith(wanted)]
        if len(matches) != 1:
            fail(f"{len(matches)} open tasks have an id starting with '{wanted}'")
        task = matches[0]
        if re.search(r"^RRULE", "\n".join(unfold(task["ics"])), re.M):
            fail("this task repeats; complete it in Obsidian or Nextcloud")
        cloud.request("PUT", task["href"], complete(task["ics"]),
                      Content_Type="text/calendar; charset=utf-8", If_Match=task["etag"])
        print(f"done: [{task['project']}] {task['title']}")


if __name__ == "__main__":
    main()
