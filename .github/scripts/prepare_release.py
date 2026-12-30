"""Validate a manual release and change only the manifest version."""

import json
import os
import re
import subprocess
from pathlib import Path

MANIFEST = Path("custom_components/eight_sleep/manifest.json")
NUMBER = r"(0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:\.beta\.{NUMBER})?")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], text=True).strip()


def check_beta() -> None:
    """Only fold in beta history if its sole difference is a version bump."""
    base = git("merge-base", "HEAD", "origin/beta")
    changes = git("diff", "--name-only", base, "origin/beta")
    if not changes:
        return
    if changes == MANIFEST.as_posix():
        original, beta = (
            json.loads(git("show", f"{ref}:{MANIFEST.as_posix()}"))
            for ref in (base, "origin/beta")
        )
        beta["version"] = original["version"]
        if beta == original:
            return
    raise SystemExit("Beta has changes beyond the version. Reconcile them with main first.")


def main() -> None:
    version = os.environ["VERSION"]
    prerelease = os.environ["PRERELEASE"] == "true"
    match = VERSION.fullmatch(version)
    if not match or bool(match[4]) != prerelease:
        expected = "X.Y.Z.beta.N" if prerelease else "X.Y.Z"
        raise SystemExit(f"Expected version {expected} without a leading v.")
    if git("rev-parse", "HEAD") != git("rev-parse", "origin/main"):
        raise SystemExit("Main has moved. Start a new run from main.")
    if git("tag", "--list", version, f"v{version}"):
        raise SystemExit(f"Tag for {version} already exists.")

    source = MANIFEST.read_text(encoding="utf-8")
    manifest = json.loads(source)
    current = manifest["version"]
    if tuple(map(int, match.groups()[:3])) <= tuple(map(int, current.split("."))):
        raise SystemExit(f"Target version must be newer than stable {current}.")
    if prerelease:
        check_beta()
        prefix = version.rsplit(".", 1)[0]
        for tag in git("tag", "--list", f"{prefix}.*").splitlines():
            previous = VERSION.fullmatch(tag)
            if previous and int(previous[4]) >= int(match[4]):
                raise SystemExit(f"Beta must be newer than {tag}.")

    updated = source.replace(f'"version": "{current}"', f'"version": "{version}"')
    manifest["version"] = version
    if json.loads(updated) != manifest:
        raise SystemExit("Could not update just the manifest version.")
    MANIFEST.write_text(updated, encoding="utf-8")
    print(f"Prepared {current} -> {version}")


if __name__ == "__main__":
    main()
