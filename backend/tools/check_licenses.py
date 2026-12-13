"""Fail if an installed runtime dependency has a license on the deny list.

Run with: uv run --no-dev python tools/check_licenses.py
(The project's own distribution is skipped; its license is pending owner approval.)
"""

import re
import sys
from importlib.metadata import Distribution, distributions

DENY = (
    re.compile(r"\bA?GPL"),
    re.compile(r"SSPL"),
    re.compile(r"BUSL"),
    re.compile(r"Commons Clause"),
)
SKIP = {"simai"}


def license_of(dist: Distribution) -> str:
    meta = dist.metadata
    expr = meta.get("License-Expression")
    if expr:
        return expr
    classifiers = [
        c.split(" :: ")[-1] for c in meta.get_all("Classifier") or [] if c.startswith("License ::")
    ]
    if classifiers:
        return " OR ".join(classifiers)
    raw = (meta.get("License") or "").strip()
    return raw.splitlines()[0][:80] if raw else ""


def main() -> int:
    denied: list[str] = []
    unknown: list[str] = []
    seen = 0
    for dist in distributions():
        name = dist.metadata["Name"]
        if not name or name.lower() in SKIP:
            continue
        seen += 1
        lic = license_of(dist)
        if not lic:
            unknown.append(name)
        elif any(p.search(lic) for p in DENY) and "LGPL" not in lic and "Lesser" not in lic:
            denied.append(f"{name}: {lic}")
    print(f"checked {seen} distributions")
    if unknown:
        print("unknown license (review manually):", ", ".join(sorted(unknown)))
    if denied:
        print("DENIED:", *denied, sep="\n  ")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
