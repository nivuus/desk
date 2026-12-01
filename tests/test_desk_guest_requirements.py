#!/usr/bin/env python3
"""What desk needs inside the Windows guest, declared for console to apply.

desk's agent needs things in the guest that Windows does not ship enabled:
its file bridge (`agent/src/pont.rs`) runs on ProjFS, the `Client-ProjFS`
optional feature. desk used to enable it itself, from `hooks/activate.py`,
through console's WinRM path - and `nivuus update desk` failed whenever the
guest was off or hibernated, which is most of its life. The guest, its
power cycle and its WinRM access are console's; desk now only DECLARES what
it needs, in `guest-requirements.json` at the package root, and console
(nivuus/installer, `console/guest/guest_requirements.py`) applies it each
time the guest runs.

The engine installs a package by copying its tracked tree to
`/opt/nivuus-packages/<name>/`, so the declaration travels with the desk
version that needs it, with no publication step. Its path and format are a
CONTRACT between two repositories: `fixtures/guest-requirements-contract.json`
is the same file in both (nivuus/installer: console/tests/fixtures/), pinned
here by its sha256. This suite checks that desk's real declaration obeys it.

Run: python3 tests/test_desk_guest_requirements.py
"""
import hashlib
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
PACKAGE_ROOT = HERE.parent

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


FIXTURE = HERE / "fixtures" / "guest-requirements-contract.json"
# Identical in nivuus/installer's console/tests/test_console_guest_requirements.py.
# Editing the fixture means editing this pin in BOTH repositories.
FIXTURE_SHA256 = "e012cbe9b404fc060295e2b115467b2a13b78b76575b263e1c68cc507bbe4721"
raw = FIXTURE.read_bytes()
check("the contract fixture is the one both repositories pinned",
      hashlib.sha256(raw).hexdigest(), FIXTURE_SHA256)
contract = json.loads(raw)

declaration_path = PACKAGE_ROOT / contract["file"]
check("the declaration sits at the package root, under the contract's name",
      declaration_path.is_file(), True)
declaration = json.loads(declaration_path.read_text(encoding="utf-8"))

check("the declaration carries exactly the contract's keys",
      sorted(declaration), sorted(contract["keys"]))
check("the declaration is at the contract's schema",
      declaration.get("schema"), contract["schema"])
features = declaration.get("windows_optional_features")
check("the features are a non-empty list", isinstance(features, list) and bool(features), True)
features = features if isinstance(features, list) else []
pattern = re.compile(contract["feature_pattern"])
check("every feature name matches the contract's pattern",
      [f for f in features if not (isinstance(f, str) and pattern.fullmatch(f))], [])
check("no feature is declared twice", len(set(map(str, features))), len(features))

# The reason the file exists: the file bridge cannot start without ProjFS.
check("the agent is built against ProjFS (the reason for the declaration)",
      '"Win32_Storage_ProjectedFileSystem"'
      in (PACKAGE_ROOT / "agent" / "Cargo.toml").read_text(encoding="utf-8"), True)
check("ProjFS is declared", "Client-ProjFS" in features, True)

if failures:
    print(f"FAIL ({len(failures)})")
    for failure in failures:
        print("  -", failure)
    sys.exit(1)
print("OK - guest requirements contract checks passed")
