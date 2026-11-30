#!/usr/bin/env python3
"""Refuses an `agent.exe` that carries a known source of non-reproducibility.

`scripts/build-agent-croise.sh` runs this on every binary it produces,
before handing it to `hooks/agent_payload.py` for publication: the console
package pins the published binary by its sha256, so a build that differs
from one run to the next makes every rebuild look like a new agent and
leaves nobody able to check a published binary against its sources.

Each rule below is a cause that was MEASURED on two builds of the same
sources (2026-11-30, desk 1.2.8), not a guess:

  * the COFF header's TimeDateStamp - GNU ld writes the link time there by
    default for PE targets (`--insert-timestamp`), and the optional header's
    CheckSum covers it, so two links never agree;
  * the COFF symbol table - on windows-gnu, rustc links the import libraries
    of `raw-dylib` crates (windows-rs, windows-sys...) from a random
    temporary directory under the target dir, and their `_head_*` symbols
    are named after that path: different on every run, even in place;
  * a host path (the checkout, CARGO_HOME) embedded in the bytes - panic
    locations and C `__FILE__` strings are absolute for registry crates
    unless remapped, so the binary depends on who built it and where.

A debug directory, if a future linker flag adds one, must carry a zero
timestamp too.

Standard library only, like the hooks. Usage:

    agent_pe_check.py <agent.exe> [--forbid <host path>]...
"""
import argparse
import re
import struct
import sys

_PE_SIGNATURE = b"PE\0\0"
_OPTIONAL_MAGIC_PE32 = 0x10B
_OPTIONAL_MAGIC_PE32_PLUS = 0x20B
_DEBUG_DIRECTORY_INDEX = 6
_DEBUG_ENTRY_SIZE = 28
_SECTION_HEADER_SIZE = 40


class NotAPeFile(ValueError):
    """The bytes are not a PE image this checker can read."""


def _sections(data: bytes, first: int, count: int):
    """(virtual address, virtual size, raw pointer, raw size) per section."""
    out = []
    for index in range(count):
        offset = first + index * _SECTION_HEADER_SIZE
        if offset + _SECTION_HEADER_SIZE > len(data):
            raise NotAPeFile("section table runs past the end of the file")
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, offset + 8)
        out.append((vaddr, max(vsize, rsize), rptr, rsize))
    return out


def _rva_to_offset(sections, rva: int):
    for vaddr, vsize, rptr, rsize in sections:
        if vaddr <= rva < vaddr + vsize and rva - vaddr < rsize:
            return rptr + (rva - vaddr)
    return None


def _debug_timestamps(data: bytes, optional: int, sections):
    """TimeDateStamp of every IMAGE_DEBUG_DIRECTORY entry (none if absent)."""
    magic = struct.unpack_from("<H", data, optional)[0]
    if magic == _OPTIONAL_MAGIC_PE32_PLUS:
        directories, count_at = optional + 112, optional + 108
    elif magic == _OPTIONAL_MAGIC_PE32:
        directories, count_at = optional + 96, optional + 92
    else:
        raise NotAPeFile(f"unknown optional header magic {magic:#x}")
    if struct.unpack_from("<I", data, count_at)[0] <= _DEBUG_DIRECTORY_INDEX:
        return []
    rva, size = struct.unpack_from("<II", data,
                                   directories + 8 * _DEBUG_DIRECTORY_INDEX)
    if rva == 0 or size == 0:
        return []
    start = _rva_to_offset(sections, rva)
    if start is None:
        raise NotAPeFile("debug directory points outside every section")
    return [struct.unpack_from("<I", data, start + entry + 4)[0]
            for entry in range(0, size - size % _DEBUG_ENTRY_SIZE,
                               _DEBUG_ENTRY_SIZE)]


def _embeds(data: bytes, path: str) -> bool:
    """Whether `path` appears as a path prefix: not preceded by a path
    character (so `/src` does not match inside `registry/src/`), and followed
    by a separator or a string end."""
    needle = re.escape(path.rstrip("/").encode("utf-8"))
    return re.search(rb"(?<![\w./-])" + needle + rb"(?:/|\\|\0)", data) is not None


def problems(data: bytes, forbidden_paths=()):
    """Every reproducibility defect found in `data`, as readable lines; an
    empty list means none. Raises `NotAPeFile` on bytes that are not PE."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise NotAPeFile("no MZ header")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != _PE_SIGNATURE:
        raise NotAPeFile("no PE signature")
    coff = pe + 4
    (_machine, section_count, timestamp, symbol_table, symbol_count,
     optional_size, _characteristics) = struct.unpack_from("<HHIIIHH", data, coff)
    optional = coff + 20
    sections = _sections(data, optional + optional_size, section_count)

    found = []
    if timestamp != 0:
        found.append(f"COFF TimeDateStamp is {timestamp:#x}, not 0: the linker "
                     "wrote the link time (pass -Wl,--no-insert-timestamp)")
    if symbol_table != 0 or symbol_count != 0:
        found.append(f"a COFF symbol table is present ({symbol_count} symbols): "
                     "its raw-dylib import-library names change on every "
                     "build (strip = \"symbols\" in [profile.release])")
    for stamp in _debug_timestamps(data, optional, sections):
        if stamp != 0:
            found.append(f"a debug directory entry carries timestamp {stamp:#x}")
    for path in forbidden_paths:
        if path and path != "/" and _embeds(data, path):
            found.append(f"the host path {path!r} is embedded in the binary "
                         "(remap it with --remap-path-prefix and "
                         "-ffile-prefix-map)")
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("binary")
    parser.add_argument("--forbid", action="append", default=[],
                        metavar="PATH", help="a host path the binary must "
                        "not contain (repeatable)")
    args = parser.parse_args(argv)
    with open(args.binary, "rb") as handle:
        data = handle.read()
    try:
        found = problems(data, args.forbid)
    except NotAPeFile as error:
        print(f"🔴 {args.binary}: not a readable PE image: {error}", file=sys.stderr)
        return 2
    if found:
        print(f"🔴 {args.binary} is not reproducible:", file=sys.stderr)
        for line in found:
            print(f"   - {line}", file=sys.stderr)
        return 1
    print(f"{args.binary}: no known source of non-reproducibility")
    return 0


if __name__ == "__main__":
    sys.exit(main())
