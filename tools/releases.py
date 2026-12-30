"""Read the public release contract. Do not install or repackage any Deb."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://johnjailbreak.github.io/repo/"
OWNER = "JohnJailbreak"
ARCH = "iphoneos-arm64"
DEB_LIMIT = 64 * 1024 * 1024
VERSION = r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fetch(url, limit=2 * 1024 * 1024):
    headers = {"User-Agent": "JohnJailbreak-repo/1.0", "Cache-Control": "no-cache"}
    for attempt in range(3):
        try:
            request = Request(url, headers=headers)
            # Never forward an API credential when following a redirect.
            if url.startswith("https://api.github.com/") and os.getenv("GH_TOKEN"):
                request.add_unredirected_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
            with urlopen(request, timeout=45) as response:
                require(response.url.startswith("https://"), "Insecure redirect")
                data = response.read(limit + 1)
                require(len(data) <= limit, f"Oversized response from {url}")
                return data
        except (URLError, TimeoutError) as error:
            if isinstance(error, HTTPError) and error.code < 500 and error.code != 429:
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def catalog():
    items = json.loads((ROOT / "catalog.json").read_text())
    require(isinstance(items, list) and items, "Empty catalog")
    for key in ("project", "package", "icon"):
        require(len({item[key].lower() for item in items}) == len(items), f"Duplicate {key}")
    for item in items:
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item["project"]), "Bad repository")
        require(re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", item["package"]), "Bad package ID")
        require(re.fullmatch(r"[A-Za-z0-9_-]+\.png", item["icon"]), "Bad icon name")
        require((ROOT / "icons" / item["icon"]).is_file(), "Missing package icon")
        require(item["summary"] and item["compatibility"] and isinstance(item["notes"], list),
                "Missing display metadata")
    return items


def filename(package, version):
    require(re.fullmatch(VERSION, version), f"Unsupported version {version}")
    return f"{package}_{version}_{ARCH}.deb"


def select_release(item, metadata):
    tag = metadata["tag_name"]
    require(not metadata["draft"] and not metadata["prerelease"] and metadata["published_at"],
            f"{tag} is not published as stable")
    require(re.fullmatch("v" + VERSION, tag), f"Expected a vX.Y.Z tag, got {tag}")
    version = tag[1:]
    name = filename(item["package"], version)
    assets = {}
    for target in (name, "SHA256SUMS"):
        matches = [a for a in metadata["assets"] if a["name"] == target]
        require(len(matches) == 1, f"Expected exactly one {target}")
        asset = matches[0]
        require(asset["state"] == "uploaded" and 0 < asset["size"] <= DEB_LIMIT,
                f"Invalid or incomplete asset {target}")
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", asset["digest"] or ""),
                f"Missing GitHub SHA-256 for {target}")
        assets[target] = {"sha256": asset["digest"][7:], "size": asset["size"]}
    return {"version": version, "sha256": assets[name]["sha256"], "assets": assets}


def latest(item):
    url = f"https://api.github.com/repos/{OWNER}/{item['project']}/releases/latest"
    return select_release(item, json.loads(fetch(url)))


def check_progress(package, previous, current):
    if not previous:
        return
    versions = (previous["version"], current["version"])
    for version in versions:
        require(re.fullmatch(VERSION, version), f"Unexpected version {version}")
    if versions[0] == versions[1]:
        require(previous["sha256"] == current["sha256"],
                f"{package} changed bytes without increasing its version")
    else:
        result = subprocess.run(["dpkg", "--compare-versions", versions[0], "lt", versions[1]])
        require(result.returncode == 0, f"Refusing downgrade of {package} to {versions[1]}")


def check_sums(sums, name, expected):
    matches = []
    for line in sums.decode("ascii").splitlines():
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?(?:\./)?(\S+)", line.strip())
        if match and match[2] == name:
            matches.append(match[1].lower())
    require(matches == [expected], f"Missing, duplicate or incorrect SHA256SUMS entry for {name}")


def download(item, release):
    version = release["version"]
    base = f"https://github.com/{OWNER}/{item['project']}/releases/download/v{version}/"
    name = filename(item["package"], version)

    def asset(key):
        info = release["assets"][key]
        data = fetch(base + key, info["size"])
        require(len(data) == info["size"] and hashlib.sha256(data).hexdigest() == info["sha256"],
                f"GitHub size or digest mismatch for {key}")
        return data

    check_sums(asset("SHA256SUMS"), name, release["sha256"])
    return asset(name)


def parse_control(text):
    fields = {}
    key = None
    seen = set()
    for line in text.strip("\n").split("\n"):
        if key and line.startswith((" ", "\t")):
            fields[key] += "\n" + line
            continue
        key, sep, value = line.partition(":")
        require(sep and re.fullmatch("[A-Za-z0-9-]+", key) and key.lower() not in seen,
                "Invalid or duplicate control field")
        fields[key] = value.strip()
        seen.add(key.lower())
    return fields


def inspect_deb(path, package, version):
    raw = subprocess.check_output(["dpkg-deb", "--field", path], text=True)
    control = parse_control(raw)
    for field, expected in (("Package", package), ("Version", version), ("Architecture", ARCH)):
        require(control.get(field) == expected, f"{field} in {path.name} must be {expected}")
    for field in ("Maintainer", "Description", "Name"):
        require(control.get(field), f"Missing {field}")
    require("\n" not in control["Name"], "Invalid Name")

    # Read the file list without extracting any payload or running maintainer scripts.
    payload = False
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", path], stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            for entry in archive:
                part = PurePosixPath(entry.name)
                if entry.isdir() and str(part) in {".", "var", "var/jb"}:
                    continue
                require(".." not in part.parts and part.parts[:2] == ("var", "jb")
                        and len(part.parts) > 2, f"Non-rootless path {entry.name}")
                payload |= entry.isfile()
        # Drain tar padding before checking the dpkg-deb subprocess.
        while proc.stdout.read(65536):
            pass
        require(proc.wait() == 0 and payload, f"Invalid payload for {package}")
    return control
