#!/usr/bin/env python3
"""List newer container image versions for the roles in this repo.

Every pinned image in roles/*/defaults/main.yml is marked like this:

    # image: linuxserver/jackett
    jackett_image_version: "v0.22.1391-ls672"

A playbook's group_vars can override the version; that is what the server
runs. This script reads both, asks the image registries (Docker Hub, ghcr.io)
which tags exist, and prints for each image:

  - the version the server runs and the shared one in the role, if different
  - the newest version with the same major version
  - the newest version overall, flagged when it is a major upgrade

Only tags shaped like the current one count, so "develop", "nightly" or beta
tags are ignored. Images pinned as "latest@sha256:..." are reported when the
tag now points to a newer build.

It only reads: registries are queried anonymously, nothing is changed.

Usage:
    scripts/check-image-updates.py [playbooks/<name>/group_vars/all.yml ...]
Without arguments it reads playbooks/nas_vm/group_vars/all.yml if it exists.
"""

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
            images.append({"role": path.parts[-3], "image": m["image"],
                           "var": m["var"], "shared": m["value"].strip()})
    return images


def read_overrides(paths, names):
    found = {}
    for path in paths:
        text = pathlib.Path(path).read_text()
        for name in names:
            m = re.search(rf'^{name}:\s*"?([^"\n]+)"?', text, re.M)
            if m:
                found[name] = m.group(1).strip()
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


def check(item):
    tag, digest = split(item["running"])
    registry, path = registry_path(item["image"])
    try:
        auth = bearer(registry, path)
        if not any(ch.isdigit() for ch in tag):
            now = tag_digest(registry, path, auth, tag)
            if digest and now and now != digest:
                return {**item, "same_major": f"new {tag} build", "newest": ""}
            return {**item, "same_major": "up to date", "newest": ""}
        wanted = shape(tag)
        candidates = [t for t in list_tags(registry, path, auth) if wanted.match(t)]
        current = numbers(tag)
        newer = sorted((t for t in candidates if numbers(t) > current), key=numbers)
        # A date tag (all digits) has no major version: every newer one is in the same line.
        same = newer if tag.isdigit() else [t for t in newer if numbers(t)[:1] == current[:1]]
        result = {**item, "same_major": same[-1] if same else "up to date",
                  "newest": newer[-1] if newer and newer[-1] not in same else ""}
        if digest and not newer:
            now = tag_digest(registry, path, auth, tag)
            if now and now != digest:
                result["same_major"] = f"new {tag} build"
        return result
    except Exception as error:  # report and carry on with the other images
        return {**item, "same_major": f"error: {error}", "newest": ""}


def short(value):
    tag, digest = split(value)
    return f"{tag}@{digest[7:19]}…" if digest else tag


def main():
    group_vars = sys.argv[1:] or ([DEFAULT_GROUP_VARS] if DEFAULT_GROUP_VARS.exists() else [])
    images = read_roles()
    overrides = read_overrides(group_vars, [i["var"] for i in images])
    for item in images:
        item["running"] = overrides.get(item["var"], item["shared"])

    print(f"Server versions from: {', '.join(str(p) for p in group_vars) or 'role defaults only'}\n")
    header = f"{'role':14} {'image':46} {'server':24} {'newer, same major':24} {'major upgrade':20} shared in role"
    print(header)
    print("-" * len(header))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for r in pool.map(check, images):
            shared = "" if r["shared"] == r["running"] else short(r["shared"])
            print(f"{r['role']:14} {r['image']:46} {short(r['running']):24} "
                  f"{r['same_major']:24} {r['newest']:20} {shared}", flush=True)


if __name__ == "__main__":
    main()
