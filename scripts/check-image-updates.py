#!/usr/bin/env python3
"""List, and optionally apply, newer container image versions.

Every pinned image in roles/*/defaults/main.yml is marked like this:

    # image: linuxserver/jackett
    jackett_image_version: "v0.22.1391-ls672"

A playbook's group_vars can override the version; that is what the server
runs. This script reads both, asks the image registries (Docker Hub, ghcr.io)
anonymously which tags exist, and prints for each image:

  - the version the server runs, and the shared one in the role if different
  - the newest version in the same major line
  - the newest version overall, when that is a major upgrade

Only tags shaped like the current one count, so "develop", "nightly" or beta
tags are ignored. Calendar versions (2026.4.1) and date tags (251130) have no
major line: every newer one counts as the same line. Images pinned with a
digest ("<tag>@sha256:...") also report a newer build of the same tag.

Usage:
    scripts/check-image-updates.py [--group-vars FILE ...] [--write TARGET] [--markdown FILE]

  --group-vars FILE  overrides to read (default: playbooks/nas_vm/group_vars/all.yml if present)
  --write roles      raise the shared versions in roles/*/defaults/main.yml
  --write FILE       raise the versions set in that group_vars file
  --markdown FILE    also write the table of applied updates as Markdown

--write only applies updates within the same major line; major upgrades are
listed for a separate decision. Without --write nothing is changed.
"""

import argparse
import concurrent.futures
import json
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_GROUP_VARS = REPO_ROOT / "playbooks" / "nas_vm" / "group_vars" / "all.yml"
TIMEOUT = 20
MANIFEST_TYPES = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])

MARKED = re.compile(r'^# image: (?P<image>\S+)\n(?P<var>\w+):\s*"?(?P<value>[^"\n]+)"?', re.M)


def read_roles():
    images = []
    for path in sorted(REPO_ROOT.glob("roles/*/defaults/main.yml")):
        for m in MARKED.finditer(path.read_text()):
            images.append({"role": path.parts[-3], "image": m["image"], "var": m["var"],
                           "shared": m["value"].strip(), "file": path})
    return images


def var_pattern(name):
    return re.compile(rf'^({name}:[ \t]*)"?([^"\n]+?)"?[ \t]*$', re.M)


def read_overrides(paths, names):
    found = {}
    for path in paths:
        text = pathlib.Path(path).read_text()
        for name in names:
            m = var_pattern(name).search(text)
            if m:
                found[name] = (m.group(2).strip(), pathlib.Path(path))
    return found


def split(value):
    tag, _, digest = value.partition("@")
    return tag, digest or None


def registry_path(image):
    for prefix in ("ghcr.io/", "lscr.io/"):
        if image.startswith(prefix):
            return "ghcr.io", image[len(prefix):]
    return "registry-1.docker.io", image if "/" in image else "library/" + image


def open_url(url, headers=None, method="GET"):
    request = urllib.request.Request(url, headers=headers or {}, method=method)
    return urllib.request.urlopen(request, timeout=TIMEOUT)


def bearer(registry, path):
    if registry == "ghcr.io":
        url = f"https://ghcr.io/token?scope=repository:{path}:pull"
    else:
        url = ("https://auth.docker.io/token?service=registry.docker.io"
               f"&scope=repository:{path}:pull")
    return {"Authorization": "Bearer " + json.load(open_url(url))["token"]}


def list_tags(registry, path, auth):
    tags, url = [], f"https://{registry}/v2/{path}/tags/list?n=1000"
    while url:
        response = open_url(url, auth)
        tags += json.load(response).get("tags") or []
        link = response.headers.get("Link")
        url = None
        if link:
            m = re.search(r"<([^>]+)>", link)
            if m:
                url = urllib.parse.urljoin(f"https://{registry}", m.group(1))
    return tags


def tag_digest(registry, path, auth, tag):
    try:
        response = open_url(f"https://{registry}/v2/{path}/manifests/{tag}",
                            {**auth, "Accept": MANIFEST_TYPES}, method="HEAD")
        return response.headers.get("Docker-Content-Digest")
    except urllib.error.HTTPError:
        return None


def shape(tag):
    """Regex for tags shaped like `tag`: same text, any numbers.
    An all-digit tag (a date such as 251130) keeps its length."""
    if tag.isdigit():
        return re.compile(rf"^\d{{{len(tag)}}}$")
    return re.compile("^" + re.sub(r"\\?\d+", r"\\d+", re.escape(tag)) + "$")


def numbers(tag):
    return tuple(int(n) for n in re.findall(r"\d+", tag))


def no_major_line(tag):
    """Date tags and calendar versions (year first) have no major version."""
    first = numbers(tag)[:1]
    return tag.isdigit() or (first and first[0] >= 2000)


def check(item, value):
    """Return (same_line, major, new_value): the newest version in the same
    major line (or a note), the newest major upgrade, and the full pinned
    value to write for the same-line update (None when there is none)."""
    tag, digest = split(value)
    registry, path = registry_path(item["image"])
    auth = bearer(registry, path)

    def pinned(new_tag):
        if not digest:
            return new_tag
        new_digest = tag_digest(registry, path, auth, new_tag)
        return f"{new_tag}@{new_digest}" if new_digest else None

    if not any(ch.isdigit() for ch in tag):
        now = tag_digest(registry, path, auth, tag)
        if digest and now and now != digest:
            return f"new {tag} build", "", f"{tag}@{now}"
        return "up to date", "", None

    wanted = shape(tag)
    current = numbers(tag)
    newer = sorted((t for t in list_tags(registry, path, auth)
                    if wanted.match(t) and numbers(t) > current), key=numbers)
    same = newer if no_major_line(tag) else [t for t in newer if numbers(t)[:1] == current[:1]]
    major = newer[-1] if newer and newer[-1] not in same else ""
    if same:
        return same[-1], major, pinned(same[-1])
    if digest:
        now = tag_digest(registry, path, auth, tag)
        if now and now != digest:
            return f"new {tag} build", major, f"{tag}@{now}"
    return "up to date", major, None


def short(value):
    tag, digest = split(value)
    return f"{tag}@{digest[7:19]}…" if digest else tag


def write_value(path, var, old, new):
    text = path.read_text()
    pattern = var_pattern(var)
    m = pattern.search(text)
    if not m or m.group(2).strip() != old:
        raise RuntimeError(f"{path}: {var} is not {old!r}")
    path.write_text(text[:m.start()] + f'{m.group(1)}"{new}"' + text[m.end():])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--group-vars", action="append", default=None)
    parser.add_argument("--write")
    parser.add_argument("--markdown")
    args = parser.parse_args()

    images = read_roles()
    if args.write == "roles":
        group_vars = []
    elif args.write:
        group_vars = [args.write]
    else:
        group_vars = args.group_vars or ([DEFAULT_GROUP_VARS] if DEFAULT_GROUP_VARS.exists() else [])
    overrides = read_overrides(group_vars, [i["var"] for i in images])
    for item in images:
        value, source = overrides.get(item["var"], (item["shared"], item["file"]))
        item["running"], item["source"] = value, source

    def run(item):
        try:
            return item, check(item, item["running"])
        except Exception as error:  # report and carry on with the other images
            return item, (f"error: {error}", "", None)

    print(f"Versions from: {', '.join(str(p) for p in group_vars) or 'role defaults'}\n")
    header = f"{'role':14} {'image':48} {'current':24} {'newer, same line':24} {'major upgrade':20} shared in role"
    print(header)
    print("-" * len(header))
    applied, failed = [], False
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for item, (same, major, new_value) in pool.map(run, images):
            failed |= same.startswith("error")
            shared = "" if item["shared"] == item["running"] else short(item["shared"])
            print(f"{item['role']:14} {item['image']:48} {short(item['running']):24} "
                  f"{same:24} {major:20} {shared}", flush=True)
            if args.write and new_value and new_value != item["running"]:
                target = item["file"] if args.write == "roles" else item["source"]
                if args.write != "roles" and item["var"] not in overrides:
                    continue  # not set in that file; the role default applies
                write_value(target, item["var"], item["running"], new_value)
                applied.append((item, new_value, major))

    if args.write:
        print(f"\nUpdated {len(applied)} version(s) in {args.write}.")
    if args.markdown:
        lines = ["| Image | From | To | Major upgrade available |", "|---|---|---|---|"]
        for item, new_value, major in sorted(applied, key=lambda a: a[0]["image"]):
            lines.append(f"| `{item['image']}` | `{short(item['running'])}` | `{short(new_value)}` | {major and f'`{major}`'} |")
        pathlib.Path(args.markdown).write_text("\n".join(lines) + "\n")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
