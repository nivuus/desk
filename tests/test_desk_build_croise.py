#!/usr/bin/env python3
"""Tests of the agent cross build.

What these tests exercise: that the script REFUSES cleanly when its
tooling is missing, and that it names what is missing. They do NOT exercise that the
binary works — see task 9 and the spec §4.3: the build proves
that the agent links, never that it runs.

Run: python3 tests/test_desk_build_croise.py
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

RACINE = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "scripts" / "build-agent-croise.sh"

# ABSOLUTE path of bash: the third block below builds a sandbox PATH
# for the child process, and a "bash" without a slash would itself be
# unreachable there — it is the CHILD's PATH that subprocess consults
# to resolve argv[0], not this script's.
BASH = shutil.which("bash") or "/bin/bash"

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


check("the script exists", SCRIPT.is_file(), True)
check("the script is executable", os.access(SCRIPT, os.X_OK), True)

# Without a destination, it must refuse and SAY so — never write somewhere
# by default: a default would drop a 20 MiB binary at a place
# nobody asked for.
r = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True)
check("no destination: non-zero code", r.returncode != 0, True)
check("no destination: the reason is stated",
      "destination" in (r.stdout + r.stderr).lower(), True)

# A missing rustup target must be named, not left to cargo, which would return
# an unreadable build error.
with tempfile.TemporaryDirectory() as tmp:
    env = dict(os.environ, CIBLE_RUST="target-that-does-not-exist")
    r = subprocess.run(["bash", str(SCRIPT), tmp],
                       capture_output=True, text=True, env=env)
    check("unknown target: non-zero code", r.returncode != 0, True)
    check("unknown target: it is named",
          "target-that-does-not-exist" in (r.stdout + r.stderr), True)

# A missing mingw linker must be named, not left to an unreadable cargo
# link failure. ⚠️ On this host, /bin is a symbolic link to
# /usr/bin: a PATH that only removes /usr/bin leaves
# x86_64-w64-mingw32-gcc reachable through /bin, and this block would pass for the
# WRONG reason — unable to go red. The PATH below is a sandbox
# built tool by tool (never a whole directory removed):
# only the executables the script needs (rustup, cargo — its own
# link to rustup —, grep, mkdir, cp, stat, dirname) are reachable there, and
# x86_64-w64-mingw32-gcc is reachable nowhere.
with tempfile.TemporaryDirectory() as tmp, \
     tempfile.TemporaryDirectory() as bac_a_sable:
    outils_necessaires = ("grep", "mkdir", "cp", "stat", "dirname")
    for outil in outils_necessaires:
        chemin_reel = shutil.which(outil)
        assert chemin_reel, f"required tool not found on this host: {outil}"
        os.symlink(chemin_reel, os.path.join(bac_a_sable, outil))

    rustup_reel = shutil.which("rustup")
    assert rustup_reel, "rustup not found on this host"
    repertoire_rustup = os.path.dirname(rustup_reel)

    env = dict(os.environ, PATH=f"{bac_a_sable}:{repertoire_rustup}")
    r = subprocess.run([BASH, str(SCRIPT), tmp],
                       capture_output=True, text=True, env=env)
    check("linker missing: non-zero code", r.returncode != 0, True)
    check("linker missing: it is named",
          "x86_64-w64-mingw32-gcc" in (r.stdout + r.stderr), True)

# The binary shipped to the controlled machine must be built from the
# dependency versions of the tracked Cargo.lock: `cargo build` must carry
# `--locked`, which refuses to build if the lockfile would have to change.
# Every tool is a FAKE here: rustup reports the target as installed, the
# mingw compiler exists, and cargo only records its cargo_args then fails,
# so nothing is compiled and nothing is written in the repository.
with tempfile.TemporaryDirectory() as tmp, \
     tempfile.TemporaryDirectory() as sandbox:
    for tool in ("grep", "mkdir", "cp", "stat", "dirname", "sed", "head"):
        os.symlink(shutil.which(tool), os.path.join(sandbox, tool))
    args_log = pathlib.Path(sandbox) / "cargo.args"
    rustflags_log = pathlib.Path(sandbox) / "cargo.rustflags"
    cflags_log = pathlib.Path(sandbox) / "cargo.cflags"
    cargo_home = pathlib.Path(sandbox) / "cargo-home-of-the-builder"
    fakes = {
        "rustup": "#!/bin/sh\necho x86_64-pc-windows-gnu\n",
        "x86_64-w64-mingw32-gcc": "#!/bin/sh\necho 'mingw-gcc 14-test'\n",
        "x86_64-w64-mingw32-ld": "#!/bin/sh\necho 'GNU ld 2.44-test'\n",
        "cmake": "#!/bin/sh\necho 'cmake version 3.31-test'\n",
        # The real `rustc -vV` order: commit-hash BEFORE release.
        "rustc": ("#!/bin/sh\nprintf 'rustc 1.100.1\\ncommit-hash: 20ddd017\\n"
                  "release: 1.100.1\\n'\n"),
        "cargo": (f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{args_log}'\n"
                  f"printf '%s' \"$CARGO_ENCODED_RUSTFLAGS\" > '{rustflags_log}'\n"
                  f"printf '%s' \"$CFLAGS_x86_64_pc_windows_gnu\" > '{cflags_log}'\n"
                  "exit 3\n"),
    }
    for name, body in fakes.items():
        path = pathlib.Path(sandbox) / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
    env = dict(os.environ, PATH=sandbox, CARGO_HOME=str(cargo_home))
    for inherited in ("CIBLE_RUST", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS",
                      "CFLAGS", "CFLAGS_x86_64_pc_windows_gnu", "TARGET_CFLAGS"):
        env.pop(inherited, None)
    r = subprocess.run([BASH, str(SCRIPT), tmp],
                       capture_output=True, text=True, env=env)
    cargo_args = args_log.read_text(encoding="utf-8").split() if args_log.is_file() else []
    check("cargo is reached with the fake tools", args_log.is_file(), True)
    check("cargo build carries --locked", "--locked" in cargo_args, True)
    check("cargo builds the agent for the Windows target",
          cargo_args[:1] + cargo_args[-2:], ["build", "-p", "agent"])
    check("a failing cargo fails the script", r.returncode != 0, True)

    # The toolchain inputs a rebuild needs are printed before cargo runs:
    # the host-provided ones (mingw-w64, binutils, cmake) are pinned nowhere.
    check("the build log names rustc and its commit",
          "build inputs: rustc 1.100.1 commit 20ddd017" in r.stdout, True)
    check("the build log names mingw gcc, ld and cmake",
          "mingw-gcc 14-test | GNU ld 2.44-test | cmake version 3.31-test" in r.stdout,
          True)

    # Reproducibility (scripts/agent_pe_check.py names the causes): the link
    # carries no timestamp, and the builder's CARGO_HOME and checkout are
    # remapped for rustc AND for the C compiler, which cc does not reach
    # through rustc's flags.
    rustflags = (rustflags_log.read_text(encoding="utf-8").split("\x1f")
                 if rustflags_log.is_file() else [])
    cflags = cflags_log.read_text(encoding="utf-8").split() if cflags_log.is_file() else []
    check("the link drops its timestamp",
          "-Clink-arg=-Wl,--no-insert-timestamp" in rustflags, True)
    check("rustc remaps CARGO_HOME",
          f"--remap-path-prefix={cargo_home}=cargo-home" in rustflags, True)
    check("rustc remaps the checkout",
          f"--remap-path-prefix={RACINE}=desk" in rustflags, True)
    check("the C compiler remaps CARGO_HOME",
          f"-ffile-prefix-map={cargo_home}=cargo-home" in cflags, True)
    check("the C compiler remaps the checkout",
          f"-ffile-prefix-map={RACINE}=desk" in cflags, True)

    # Flags inherited from the caller's shell would make the published binary
    # depend on it: refused before cargo runs, never merged.
    for inherited in ("RUSTFLAGS", "CFLAGS"):
        args_log.unlink(missing_ok=True)
        r = subprocess.run([BASH, str(SCRIPT), tmp], capture_output=True,
                           text=True, env=dict(env, **{inherited: "-Cfoo"}))
        check(f"inherited {inherited}: non-zero code", r.returncode != 0, True)
        check(f"inherited {inherited}: it is named", inherited in r.stderr, True)
        check(f"inherited {inherited}: cargo is not reached",
              args_log.is_file(), False)

if failures:
    print(f"FAIL ({len(failures)})")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("OK - cross build tests passed")
