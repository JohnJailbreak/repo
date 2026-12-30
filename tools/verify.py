#!/usr/bin/env python3
"""Cross-check the local build or the actual bytes served by GitHub Pages."""
import argparse
import bz2
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from feed import OUTPUT
from releases import (ARCH, BASE, DEB_LIMIT, catalog, fetch, filename, inspect_deb,
                      parse_control, require)


def check_indexes(read):
    release = parse_control(read("Release").decode())
    require(release["Origin"] == release["Label"] == "John Jailbreak", "Wrong source name")
    require(release["Architectures"] == ARCH and release["Date"], "Invalid Release fields")
    decoders = {
        "Packages": lambda data: data,
        "Packages.xz": lzma.decompress,
        "Packages.lzma": lzma.decompress,
        "Packages.gz": gzip.decompress,
        "Packages.bz2": bz2.decompress,
        "Packages.zst": lambda data: subprocess.check_output(["zstd", "-dc"], input=data),
    }
    files = {name: read(name) for name in decoders}
    for algorithm in ("SHA256", "SHA512"):
        seen = set()
        for line in release[algorithm].strip().splitlines():
            expected, size, name = line.split()
            require(name not in seen and name in files, f"Unexpected or repeated file {name}")
            data = files[name]
            require(int(size) == len(data) and hashlib.new(algorithm.lower(), data).hexdigest()
                    == expected, f"Incorrect {algorithm} or size for {name}")
            seen.add(name)
        require(seen == files.keys(), f"Incomplete {algorithm} table")
    for key, decompress in decoders.items():
        require(decompress(files[key]) == files["Packages"], f"Index differs in {key}")
    print("Verified six APT indexes, lengths, SHA-256 and SHA-512.")
    return [parse_control(s) for s in files["Packages"].decode().strip().split("\n\n")]


def verify(read, revision=None):
    state = json.loads(read("state.json"))
    if revision:
        require(state["revision"] == revision, f"Pages still serves {state['revision']}")
    html = read("index.html").decode()
    require(f'href="sileo://source/{BASE}"' in html and f'id="url">{BASE}<' in html,
            "Bad Sileo link or copy target")
    for name in ("mark.svg", "style.css", "app.js"):
        require(read(name), f"Empty {name}")

    def png(name):
        require(read(name).startswith(b"\x89PNG\r\n\x1a\n"), f"Bad PNG {name}")

    for name in ("CydiaIcon.png", "CydiaIcon@2x.png", "CydiaIcon@3x.png", "source.png"):
        png(name)
    entries = check_indexes(read)
    expected = {item["package"]: item for item in catalog()}
    require(len(entries) == len(expected) and {e["Package"] for e in entries}
            == expected.keys() == state["packages"].keys(), "Incomplete or unexpected packages")
    for stanza in entries:
        package, version = stanza["Package"], stanza["Version"]
        item = expected[package]
        current = state["packages"][package]
        name = filename(package, version)
        require(stanza["Filename"] == "pool/" + name and current["version"] == version,
                "Incorrect filename or version")
        data = read(stanza["Filename"])
        require(len(data) == int(stanza["Size"]) and stanza["SHA256"] == current["sha256"]
                == hashlib.sha256(data).hexdigest() and stanza["SHA512"]
                == hashlib.sha512(data).hexdigest(), f"Deb checksum mismatch for {name}")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / name
            path.write_bytes(data)
            control = inspect_deb(path, package, version)
            for key in ("Package", "Version", "Name", "Architecture", "Depends", "Description"):
                require(stanza.get(key) == control.get(key), f"Index differs from Deb in {key}")
        icon = "icons/" + item["icon"]
        require(stanza["Icon"] == BASE + icon, "Wrong icon URL")
        png(icon)
        depiction = f"depictions/{package}.json"
        require(stanza["SileoDepiction"] == BASE + depiction, "Bad Sileo depiction URL")
        native = json.loads(read(depiction))
        require(native["class"] == "DepictionTabView" and native["tabs"][0]["views"],
                "Bad Sileo depiction")
        require(f'id="{item["project"]}"' in html and f">v{version}<" in html, "Card missing")
        if "previous" in current:
            previous = current["previous"]
            old = read("pool/" + filename(package, previous["version"]))
            require(hashlib.sha256(old).hexdigest() == previous["sha256"], "Prior Deb changed")
        print(f"Verified {package} {version} ({ARCH}) {current['sha256']}")
    print(f"Source, site and Sileo details verified at revision {state['revision']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Test the public HTTPS source")
    parser.add_argument("--revision", help="Require this published commit")
    args = parser.parse_args()
    if args.live:
        verify(lambda name: fetch(BASE + name, DEB_LIMIT), args.revision)
    else:
        verify(lambda name: (OUTPUT / name).read_bytes(), args.revision)
