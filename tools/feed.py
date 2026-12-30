#!/usr/bin/env python3
"""Build the static John Jailbreak site and a flat, rootless APT source."""
from __future__ import annotations

import argparse
import bz2
from email.utils import formatdate
import gzip
import hashlib
from html import escape
import json
import lzma
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError

from releases import (ARCH, BASE, DEB_LIMIT, OWNER, ROOT, catalog, check_progress,
                      download, fetch, filename, inspect_deb, latest, require)

OUTPUT = ROOT / "build" / "site"


def deployed_state():
    try:
        data = json.loads(fetch(BASE + "state.json"))
    except HTTPError as error:
        if error.code != 404:
            raise
        # Bootstrap only when the entire source is new. Never forget an existing feed.
        try:
            fetch(BASE + "Release")
        except HTTPError as release_error:
            if release_error.code == 404:
                return {}
            raise
        raise ValueError("Missing state for an existing feed") from error
    require(data.get("revision") and data.get("packages"), "Invalid deployed state")
    return data


def plan(revision, releases, old):
    packages = {}
    for package, release in releases.items():
        current = {key: release[key] for key in ("version", "sha256")}
        last = old.get("packages", {}).get(package)
        check_progress(package, last, current)
        if last:
            # A client may still have the old index cached after the Pages switch.
            prior = last.get("previous") if current["version"] == last["version"] else last
            if prior:
                current["previous"] = {key: prior[key] for key in ("version", "sha256")}
        packages[package] = current
    return {"revision": revision, "packages": packages}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n")


def render_details(site, item, control):
    version = control["Version"]
    name = escape(control["Name"])
    project = f"https://github.com/{OWNER}/{item['project']}"
    release = f"{project}/releases/tag/v{version}"
    notes = "".join(f"<li>{escape(note)}</li>" for note in item["notes"])
    views = [
        {"class": "DepictionMarkdownView", "useSpacing": True,
         "markdown": "\n\n".join([item["summary"], *item["notes"]])},
        {"class": "DepictionSeparatorView"},
        {"class": "DepictionTableTextView", "title": "Compatibility",
         "text": item["compatibility"]},
        {"class": "DepictionTableTextView", "title": "Jailbreak", "text": "Rootless"},
        {"class": "DepictionTableButtonView", "title": f"Release v{version}", "action": release},
        {"class": "DepictionTableButtonView", "title": "Project and instructions", "action": project},
    ]
    depiction = {"class": "DepictionTabView", "tabs": [
        {"class": "DepictionStackView", "tabname": "Details", "views": views}]}
    write_json(site / "depictions" / (item["package"] + ".json"), depiction)
    return f"""
    <article class="tweak" id="{item['project']}">
      <img class="app-icon" src="icons/{item['icon']}" width="62" height="62" alt="">
      <div class="description">
        <div class="title-row"><h3>{name}</h3><span class="version">v{version}</span></div>
        <p>{escape(item['summary'])}</p>
        <details>
          <summary>Setup notes</summary>
          <ul>{notes}</ul>
          <a href="{project}">Full instructions </a>
        </details>
      </div>
      <div class="requirements">
        <span>{escape(item['compatibility'])}</span>
        <a href="{release}">Release notes </a>
      </div>
    </article>"""


def package_entry(site, item, release, data):
    package = item["package"]
    name = filename(package, release["version"])
    path = site / "pool" / name
    path.write_bytes(data)
    control = inspect_deb(path, package, release["version"])
    extra = {
        "Filename": "pool/" + name, "Size": str(len(data)),
        "SHA256": hashlib.sha256(data).hexdigest(), "SHA512": hashlib.sha512(data).hexdigest(),
        "Icon": BASE + "icons/" + item["icon"],
        "Depiction": BASE + "#" + item["project"],
        "SileoDepiction": BASE + "depictions/" + package + ".json",
    }
    require(extra["SHA256"] == release["sha256"], "Deb digest changed")
    reserved = {key.lower() for key in extra} | {"md5sum", "sha1"}
    clean = {k: v for k, v in control.items() if k.lower() not in reserved}
    stanza = "".join(f"{k}: {v}\n" for k, v in (clean | extra).items())
    return stanza + "\n", render_details(site, item, control)


def index(site, packages):
    versions = {
        "Packages": packages,
        "Packages.zst": subprocess.check_output(["zstd", "-q", "-c"], input=packages),
        "Packages.xz": lzma.compress(packages),
        "Packages.lzma": lzma.compress(packages, format=lzma.FORMAT_ALONE),
        "Packages.bz2": bz2.compress(packages),
        "Packages.gz": gzip.compress(packages, mtime=0),
    }
    release = [
        "Origin: John Jailbreak", "Label: John Jailbreak", "Suite: stable",
        "Codename: johnjailbreak", "Date: " + formatdate(usegmt=True),
        "Architectures: " + ARCH, "Components: main",
        "Description: Rootless iPhone tweaks by John Jailbreak",
    ]
    for name, data in versions.items():
        (site / name).write_bytes(data)
    for algorithm in ("SHA256", "SHA512"):
        release.append(algorithm + ":")
        for name, data in versions.items():
            digest = hashlib.new(algorithm.lower(), data).hexdigest()
            release.append(f" {digest} {len(data)} {name}")
    (site / "Release").write_text("\n".join(release) + "\n")


def assemble(site, items, releases, state):
    shutil.copytree(ROOT / "site", site)
    for directory in ("depictions", "pool", "icons"):
        (site / directory).mkdir()
    packages, cards = [], []
    for item in items:
        key = item["package"]
        release = releases[key]
        print(f"Checking {key} {release['version']} for {ARCH}")
        shutil.copyfile(ROOT / "icons" / item["icon"], site / "icons" / item["icon"])
        stanza, card = package_entry(site, item, release, download(item, release))
        packages.append(stanza)
        cards.append(card)
        previous = state["packages"][key].get("previous")
        if previous:
            name = filename(key, previous["version"])
            data = fetch(BASE + "pool/" + name, DEB_LIMIT)
            require(hashlib.sha256(data).hexdigest() == previous["sha256"],
                    f"Cached package changed: {name}")
            (site / "pool" / name).write_bytes(data)

    index(site, "".join(packages).encode())
    write_json(site / "state.json", state)
    template = site / "index.html"
    html = template.read_text().replace("{{source}}", BASE)
    require(html.count("{{tweaks}}") == 1, "Missing template placeholder")
    template.write_text(html.replace("{{tweaks}}", "\n".join(cards)))
    (site / ".nojekyll").touch()


def build(sync, skip_unchanged):
    items = catalog()
    old = deployed_state() if sync else {}
    releases = {item["package"]: latest(item) for item in items}
    state = plan(os.getenv("GITHUB_SHA", "local"), releases, old)
    if skip_unchanged and state == old:
        print("No changes to the source or stable releases. Keeping the current deployment.")
        return False
    OUTPUT.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT.parent) as work:
        site = Path(work) / "site"
        assemble(site, items, releases, state)
        if OUTPUT.exists():
            shutil.rmtree(OUTPUT)
        site.rename(OUTPUT)
    print(f"Built {len(items)} package(s) in {OUTPUT}")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync", action="store_true", help="Check against the live Pages feed")
    parser.add_argument("--skip-unchanged", action="store_true", help="Skip identical deployments")
    args = parser.parse_args()
    changed = build(args.sync, args.skip_unchanged)
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print(f"changed={str(changed).lower()}", file=out)
