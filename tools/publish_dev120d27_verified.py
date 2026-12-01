#!/usr/bin/env python3
"""Publish the exact audited D27 standalone patch, without changing Stable.

Requires Python 3, GitHub CLI (gh auth login), the clean EU Track 01 and
ISS26_0.9.8_DEV120D27_Test.iss26p. Default mode is read-only verification.
Run with --publish only after reviewing the verification output.
"""
import argparse
import base64
import hashlib
import json
import struct
import subprocess
import tempfile
from pathlib import Path

REPO = "Nevmerlyk/ISS26-Updates"
VERSION = "0.9.8-dev120-d27-test"
TAG = "v" + VERSION
ASSET = "ISS26_0.9.8_DEV120D27_Test.iss26p"
PATCH = "131f5f1a5f527e303205b82d5beb537d5d338de2370832d176e62189abe65a18"
BASE = "d9b483bdea7774346df437febf038e68cb2c4ad9932a7ad993d3c2b1f620ea44"
SECTOR = 2352
RECORD = 2388
COUNT = 1741
FEED = "test/latest.json"
URL = f"https://github.com/{REPO}/releases/download/{TAG}/{ASSET}"

def require(ok, message):
    if not ok:
        raise ValueError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def gh(*args, input_text=None):
    return subprocess.run(["gh", *args], input=input_text, text=True,
                          capture_output=True, check=True).stdout

def verify(patch, original):
    data = patch.read_bytes()
    require(len(data) == 12 + COUNT * RECORD, "Unexpected patch length")
    require(sha(data) == PATCH, "D27 SHA256 mismatch")
    require(data[:8] == b"ISS26X01", "Unexpected patch magic")
    require(struct.unpack_from("<I", data, 8)[0] == COUNT, "Wrong record count")
    n = original.stat().st_size
    require(n > 0 and n % SECTOR == 0, "Original is not raw 2352-byte BIN")
    records = {}
    previous = -1
    for offset in range(12, len(data), RECORD):
        lba = struct.unpack_from("<I", data, offset)[0]
        require(previous < lba < n // SECTOR, "Invalid or duplicate LBA")
        previous = lba
        records[lba] = (data[offset+4:offset+36], data[offset+36:offset+RECORD])
    source = hashlib.sha256()
    result = hashlib.sha256()
    with original.open("rb") as f:
        for lba in range(n // SECTOR):
            old = f.read(SECTOR)
            require(len(old) == SECTOR, "Truncated original")
            source.update(old)
            if lba in records:
                guard, delta = records[lba]
                require(hashlib.sha256(old).digest() == guard, f"Guard mismatch at {lba}")
                require(any(delta), f"Empty delta at {lba}")
                result.update(bytes(a ^ b for a, b in zip(old, delta)))
            else:
                result.update(old)
        require(not f.read(1), "Original grew during verification")
    require(source.hexdigest() == BASE, "Wrong clean EU original")
    return {"schemaVersion": 1, "channel": "test", "latest": {
        "version": VERSION, "patchUrl": URL, "patchSha256": PATCH.upper(),
        "baseSha256": BASE.upper(), "resultSha256": result.hexdigest().upper()},
        "notes": "DEV120-D27 cumulative experimental graphics; static audit passed in prior build, runtime QA pending. Stable unchanged."}

def get_feed():
    obj = json.loads(gh("api", f"repos/{REPO}/contents/{FEED}?ref=main"))
    feed = json.loads(base64.b64decode(obj["content"]))
    require(feed.get("channel") == "test", "Not a test manifest")
    require(feed.get("latest", {}).get("version") in ("0.9.8-dev118-test", VERSION),
            "Test feed changed; refusing to overwrite an unexpected version")
    return obj, feed

def publish(patch, feed):
    old_obj, old_feed = get_feed()
    with tempfile.TemporaryDirectory() as tmp:
        # Use exact expected asset basename even if user's copy has a suffix.
        local = Path(tmp) / ASSET
        local.write_bytes(patch.read_bytes())
        require(sha(local.read_bytes()) == PATCH, "Patch changed after verification")
        releases = json.loads(gh("release", "list", "--repo", REPO,
                                 "--limit", "100", "--json", "tagName"))
        if not any(r["tagName"] == TAG for r in releases):
            gh("release", "create", TAG, str(local), "--repo", REPO,
               "--target", "main", "--prerelease", "--latest=false",
               "--title", "ISS26 0.9.8 DEV120-D27 TEST",
               "--notes", "Experimental cumulative graphics. D27 SELECT medium NZL route. Runtime QA pending.")
        release = json.loads(gh("api", f"repos/{REPO}/releases/tags/{TAG}"))
        require(release["prerelease"] and not release["draft"], "Not a public prerelease")
        assets = [a for a in release["assets"] if a["name"] == ASSET]
        require(len(assets) == 1 and assets[0]["size"] == local.stat().st_size
                and assets[0]["browser_download_url"] == URL, "Remote asset mismatch")
        remote = Path(tmp) / "remote"
        remote.mkdir()
        gh("release", "download", TAG, "--repo", REPO, "--pattern", ASSET,
           "--dir", str(remote))
        require(sha((remote / ASSET).read_bytes()) == PATCH, "Remote SHA256 mismatch")
        current_obj, current_feed = get_feed()
        require(current_obj["sha"] == old_obj["sha"], "Feed changed during release; refusing update")
        if current_feed != feed:
            body = {"message": "Activate exact verified DEV120-D27 in Test Game",
                    "content": base64.b64encode((json.dumps(feed, indent=2) + "\n").encode()).decode(),
                    "sha": current_obj["sha"], "branch": "main"}
            gh("api", "--method", "PUT", f"repos/{REPO}/contents/{FEED}",
               "--input", "-", input_text=json.dumps(body))
        _, final_feed = get_feed()
        require(final_feed == feed, "Feed readback mismatch")
        print("D27 Test Game manifest published and verified; Stable untouched.")

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--patch", required=True, type=Path)
    p.add_argument("--original", required=True, type=Path)
    p.add_argument("--publish", action="store_true")
    a = p.parse_args()
    feed = verify(a.patch, a.original)
    print(json.dumps(feed, indent=2))
    if a.publish:
        publish(a.patch, feed)
    else:
        print("Read-only verification completed. No remote changes.")

if __name__ == "__main__":
    main()
