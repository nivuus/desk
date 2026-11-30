#!/usr/bin/env python3
"""Tests of `scripts/agent_pe_check.py`, the reproducibility guard of agent.exe.

The guard runs on every cross build; these tests exercise it WITHOUT one, on
synthetic PE images built here byte by byte, so that a regression of the
guard itself is caught on any machine. Every rule is shown both ways: a clean
image passes, and the image carrying the defect the rule names is refused.

Run: python3 tests/test_desk_agent_pe_check.py
"""
import pathlib
import struct
import subprocess
import sys
import tempfile

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts" / "agent_pe_check.py"
sys.path.insert(0, str(SCRIPT.parent))
import agent_pe_check  # noqa: E402

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


def pe_image(timestamp=0, symbols=0, debug_stamp=None, payload=b""):
    """A minimal PE32+ image: one section holding `payload`, and optionally a
    debug directory with one entry stamped `debug_stamp`."""
    e_lfanew = 0x40
    optional_size = 112 + 16 * 8
    section_table = e_lfanew + 4 + 20 + optional_size
    raw_ptr, raw_size, rva = 0x200, 0x200, 0x1000
    data = bytearray(raw_ptr + raw_size)
    data[0:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, e_lfanew)
    data[e_lfanew:e_lfanew + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", data, e_lfanew + 4, 0x8664, 1, timestamp,
                     0x400 if symbols else 0, symbols, optional_size, 0x22)
    optional = e_lfanew + 24
    struct.pack_into("<H", data, optional, 0x20B)
    struct.pack_into("<I", data, optional + 108, 16)
    body = bytearray(payload)
    if debug_stamp is not None:
        debug_rva = rva + len(body)
        entry = bytearray(28)
        struct.pack_into("<I", entry, 4, debug_stamp)
        body += entry
        struct.pack_into("<II", data, optional + 112 + 6 * 8, debug_rva, 28)
    data[section_table:section_table + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", data, section_table + 8,
                     raw_size, rva, raw_size, raw_ptr)
    data[raw_ptr:raw_ptr + len(body)] = body
    return bytes(data)


# A clean image passes, with and without a zero-stamped debug directory.
check("clean image", agent_pe_check.problems(pe_image()), [])
check("clean image with a zero-stamped debug directory",
      agent_pe_check.problems(pe_image(debug_stamp=0)), [])

# Each defect, alone, is refused - and named.
found = agent_pe_check.problems(pe_image(timestamp=0x6B0D566B))
check("link timestamp: refused", len(found), 1)
check("link timestamp: named", "TimeDateStamp" in "".join(found), True)

found = agent_pe_check.problems(pe_image(symbols=81424))
check("symbol table: refused", len(found), 1)
check("symbol table: named", "symbol table" in "".join(found), True)

found = agent_pe_check.problems(pe_image(debug_stamp=0x6B0D566B))
check("debug directory timestamp: refused", len(found), 1)

# Host paths: refused as a path prefix, whether followed by a separator or
# by the end of a C string...
leak = b"panicked at /root/.cargo/registry/src/x/lib.rs\0"
found = agent_pe_check.problems(pe_image(payload=leak), ["/root/.cargo"])
check("CARGO_HOME leak: refused", len(found), 1)
check("CARGO_HOME leak: names the path", "/root/.cargo" in "".join(found), True)
found = agent_pe_check.problems(pe_image(payload=b"/srv/desk\0"), ["/srv/desk/"])
check("checkout leak ending a string, trailing slash given: refused",
      len(found), 1)
# ...but not as the tail of a longer path (a checkout at /src must not be
# found inside the remapped "cargo-home/registry/src/..."), nor as the
# prefix of another directory name.
remapped = b"cargo-home/registry/src/index.crates.io-x/opus/celt.c\0"
check("remapped path is not a leak of /src",
      agent_pe_check.problems(pe_image(payload=remapped), ["/src"]), [])
check("/srv/desk does not match /srv/desktop",
      agent_pe_check.problems(pe_image(payload=b"/srv/desktop/a\0"),
                              ["/srv/desk"]), [])
check("the root directory is never a forbidden path",
      agent_pe_check.problems(pe_image(payload=b"/a/b\0"), ["/"]), [])

# Non-PE bytes are an error, not a pass.
for label, data in (("empty", b""), ("ELF", b"\x7fELF" + bytes(100)),
                    ("MZ without PE", b"MZ" + bytes(0x3E) + bytes(64))):
    try:
        agent_pe_check.problems(data)
        failures.append(f"{label}: accepted as PE")
    except agent_pe_check.NotAPeFile:
        pass

# The command line: exit 0 on a clean image, 1 on a defect, 2 on non-PE.
with tempfile.TemporaryDirectory() as tmp:
    cases = (("clean.exe", pe_image(), [], 0),
             ("stamped.exe", pe_image(timestamp=1), [], 1),
             ("leak.exe", pe_image(payload=leak), ["--forbid", "/root/.cargo"], 1),
             ("text.exe", b"not a PE", [], 2))
    for name, data, extra, want in cases:
        path = pathlib.Path(tmp) / name
        path.write_bytes(data)
        r = subprocess.run([sys.executable, str(SCRIPT), str(path), *extra],
                           capture_output=True, text=True)
        check(f"cli exit code on {name}", r.returncode, want)

if failures:
    print(f"FAIL ({len(failures)})")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("OK - agent PE reproducibility guard tests passed")
