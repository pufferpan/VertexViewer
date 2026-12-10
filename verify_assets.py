"""Verify fixed-build release assets without executing any payload or using the network.

Local mode (default): validate release-state.json and release-assets.json,
join payload.parts/part-* in filename order into out/VertexViewer.exe, and
verify every declared file. Emit phase/tag/build to GITHUB_OUTPUT when set.
Remote mode: --remote METADATA.json validates the draft returned by
`gh api repos/pufferpan/VertexViewer/releases/RELEASE_ID` for tag v1.0-arg-terminal.7.
Both modes fail closed; remote mode requires GitHub's SHA-256 asset digests.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tempfile

EXPECTED_REPO = "pufferpan/VertexViewer"
EXPECTED_REF = "refs/heads/release/arg-splash-f8-7"
EXPECTED_BUILD = "1.0+2026-12-10.arg-recovery.7-splash-f8"
EXPECTED_TAG = "v1.0-arg-terminal.7"
EXE_PATH = "out/VertexViewer.exe"
CHUNK_SIZE = 1024 * 1024


class VerificationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def read_json(path):
    require(not path.is_symlink() and path.is_file(), "JSON input is not a regular file")
    require(path.stat().st_size <= 4 * 1024 * 1024, "JSON input exceeds size limit")
    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    require(isinstance(value, dict), "JSON input must be an object")
    return value


def checked_path(root, relative):
    require(isinstance(relative, str) and bool(relative), "Asset path must be a string")
    require(not any(ord(c) < 32 or ord(c) == 127 for c in relative), "Control character in asset path")
    require(not any(c in relative for c in ("\\", "#", ":")), "Invalid asset path delimiter")
    parsed = PurePosixPath(relative)
    require(not parsed.is_absolute() and relative == parsed.as_posix(), "Asset path is not canonical")
    require(all(part not in ("", ".", "..") for part in parsed.parts), "Asset path traversal")
    current = root
    for part in parsed.parts:
        current = current / part
        require(not current.is_symlink(), "Symlink in release input or output")
    return current


def check_ci_environment():
    if os.environ.get("GITHUB_ACTIONS") == "true":
        require(os.environ.get("GITHUB_REPOSITORY") == EXPECTED_REPO, "Unexpected GitHub repository")
        require(os.environ.get("GITHUB_REF") == EXPECTED_REF, "Unexpected release branch")
        require(os.environ.get("GITHUB_EVENT_NAME") == "push", "Only push events may release")


def load_plan(root):
    state = read_json(checked_path(root, "release-state.json"))
    phase = state.get("phase")
    require(phase in ("prepare", "publish"), "Only prepare and publish phases are allowed")
    manifest = read_json(checked_path(root, "release-assets.json"))
    require(manifest.get("build") == EXPECTED_BUILD, "Unexpected build")
    require(manifest.get("tag") == EXPECTED_TAG, "Unexpected release tag")
    assets = manifest.get("assets")
    require(isinstance(assets, list) and 1 <= len(assets) <= 64, "Invalid asset list")
    names, paths = set(), set()
    for asset in assets:
        require(isinstance(asset, dict), "Invalid asset entry")
        name, relative = asset.get("name"), asset.get("path")
        require(isinstance(name, str) and bool(name), "Invalid asset name")
        path = checked_path(root, relative)
        require(path.name == name, "Asset name must match its local basename")
        require(name not in names and relative not in paths, "Duplicate asset name or path")
        names.add(name)
        paths.add(relative)
        require(relative == EXE_PATH or relative.startswith("attachments/"), "Unexpected asset location")
        require(name != "VertexViewer.exe" or relative == EXE_PATH, "Unexpected executable location")
        require(type(asset.get("size")) is int and asset["size"] > 0, "Invalid asset size")
        digest = asset.get("sha256")
        require(isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None,
                "Invalid SHA-256 digest")
    require(EXE_PATH in paths, "Missing out/VertexViewer.exe manifest entry")
    return phase, assets


def check_file(path, asset):
    require(not path.is_symlink() and path.is_file(), "Asset is not a regular file: " + asset["name"])
    require(path.stat().st_size == asset["size"], "Asset size mismatch: " + asset["name"])
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    require(hmac.compare_digest(digest.hexdigest(), asset["sha256"]),
            "Asset SHA-256 mismatch: " + asset["name"])


def reassemble(root, exe):
    directory = checked_path(root, "payload.parts")
    require(directory.is_dir(), "Missing payload.parts directory")
    parts = sorted(directory.glob("part-*"), key=lambda item: item.name)
    require(bool(parts), "No payload.parts/part-* files")
    for part in parts:
        require(not part.is_symlink() and part.is_file() and part.stat().st_size > 0,
                "Payload part is not a nonempty regular file")
    require(sum(part.stat().st_size for part in parts) == exe["size"], "Combined payload size mismatch")
    target = checked_path(root, EXE_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    require(not target.exists() or target.is_file(), "Executable output is not a regular file")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix=".VertexViewer-", suffix=".tmp",
                                         dir=target.parent, delete=False) as output:
            temporary = Path(output.name)
            digest = hashlib.sha256()
            size = 0
            for part in parts:
                with part.open("rb") as source:
                    for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
                        size += len(chunk)
                        require(size <= exe["size"], "Payload grew during reconstruction")
                        digest.update(chunk)
                        output.write(chunk)
        require(size == exe["size"], "Reconstructed payload size mismatch")
        require(hmac.compare_digest(digest.hexdigest(), exe["sha256"]),
                "Reconstructed payload SHA-256 mismatch")
        temporary.replace(target)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def verify_local(root, assets):
    notes = checked_path(root, "release-notes.md")
    require(notes.is_file() and notes.stat().st_size > 0, "Missing release-notes.md")
    exe = next(asset for asset in assets if asset["path"] == EXE_PATH)
    reassemble(root, exe)
    for asset in assets:
        check_file(checked_path(root, asset["path"]), asset)


def verify_remote(metadata, assets):
    release_id = metadata.get("id")
    require(type(release_id) is int and release_id > 0, "Invalid remote release ID")
    require(metadata.get("url") == f"https://api.github.com/repos/{EXPECTED_REPO}/releases/{release_id}",
            "Remote metadata is for another repository")
    require(metadata.get("tag_name") == EXPECTED_TAG, "Remote release tag mismatch")
    require(metadata.get("draft") is True, "Remote release must still be a draft")
    require(metadata.get("prerelease") is False, "Unexpected prerelease flag")
    remote_assets = metadata.get("assets")
    require(isinstance(remote_assets, list) and len(remote_assets) == len(assets),
            "Remote asset count mismatch")
    expected = {asset["name"]: asset for asset in assets}
    seen = set()
    for remote in remote_assets:
        require(isinstance(remote, dict), "Invalid remote asset")
        name = remote.get("name")
        require(isinstance(name, str) and name in expected and name not in seen,
                "Unexpected or duplicate remote asset name")
        seen.add(name)
        asset = expected[name]
        require(remote.get("state") == "uploaded", "Remote asset is not uploaded: " + name)
        require(type(remote.get("size")) is int and remote["size"] == asset["size"],
                "Remote asset size mismatch: " + name)
        digest = remote.get("digest")
        require(isinstance(digest, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", digest) is not None,
                "Remote SHA-256 digest missing or invalid: " + name)
        require(hmac.compare_digest(digest, "sha256:" + asset["sha256"]),
                "Remote asset SHA-256 mismatch: " + name)
    require(seen == set(expected), "Remote release has missing assets")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remote", type=Path, metavar="METADATA.json",
                        help="Verify draft-release JSON from gh api; do not reconstruct files")
    args = parser.parse_args()
    check_ci_environment()
    root = Path(__file__).resolve().parent
    phase, assets = load_plan(root)
    if args.remote is not None:
        verify_remote(read_json(args.remote), assets)
        mode = "remote"
    else:
        verify_local(root, assets)
        mode = "local"
        output_path = os.environ.get("GITHUB_OUTPUT")
        if output_path:
            with open(output_path, "a", encoding="utf-8") as output:
                output.write(f"phase={phase}\ntag={EXPECTED_TAG}\nbuild={EXPECTED_BUILD}\n")
    print(json.dumps({"verified": mode, "phase": phase, "tag": EXPECTED_TAG,
                      "build": EXPECTED_BUILD, "assets": len(assets)}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (VerificationError, OSError, UnicodeError, json.JSONDecodeError) as error:
        print("Release verification failed: " + str(error), file=sys.stderr)
        raise SystemExit(1)
