#!/usr/bin/env python3
"""The GUARDS of the install hook: what it REFUSES, and what it does not write.

Split from `tests/test_desk_install.py` on 30 August 2026, in a DEDICATED commit
and BEFORE the final branch review added its scenarios (the pre-flight
that refuses before any secret, the Node runtime not found, the malformed
`facts`): the scenarios file was at 392 lines out of 500 and the
additions took it to 523. EXTRACT, NEVER COMPRESS.

🔴 THE SELECTION RULE, STATED RATHER THAN SUFFERED: this file carries the
scenarios whose expected outcome is a REFUSAL (non-zero exit code, a
sentence on stderr, no Python traceback); `test_desk_install.py` carries those
whose expected outcome is an installation that SUCCEEDS. A new refusal
scenario goes here, a success scenario goes there.

The fixtures are shared: `tests/desk_install_fixtures.py`.

Run: python3 tests/test_desk_install_gardes.py
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

RACINE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "hooks"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from commun import lire_node_bin  # noqa: E402
from desk_install_fixtures import (  # noqa: E402
    FACTS,
    appeler,
    poser_faux_node_bavard,
    poser_faux_node_source,
    poser_source_minimale,
)

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


# --- Installation 4: node_modules absent on the SOURCE side -> refusal -------------
# 🔴 PROBLEM B OF BATCH 10A: `npm start` requires `node_modules/.bin/tsx`, and
# nothing guaranteed it before this batch — a freshly cloned repository (or
# one packaged by a pipeline that never ran `npm install`) would have seen
# `install` "succeed" (code 0) while laying down a service structurally
# unable to start. This scenario builds a fake SOURCE root
# (DESK_SOURCE_RACINE) carrying a `plateforme/` WITHOUT node_modules, and
# checks that `install` REFUSES rather than letting it through.
with tempfile.TemporaryDirectory() as tmp4src, tempfile.TemporaryDirectory() as tmp4dst:
    source4 = pathlib.Path(tmp4src)
    poser_source_minimale(source4)
    # Deliberately NO node_modules under source4/plateforme.

    root4 = pathlib.Path(tmp4dst)
    env_source = dict(os.environ)
    env_source["DESK_SOURCE_RACINE"] = str(source4)
    r4 = appeler(root4, facts=FACTS, env=env_source)
    check("installation 4 (node_modules absent): NON-ZERO exit code",
          r4.returncode != 0, True)
    check("installation 4: the refusal names node_modules/.bin/tsx",
          "node_modules" in (r4.stderr or "") and "tsx" in (r4.stderr or ""),
          True)

    # --- Negative control: the SAME source root, WITH node_modules/.bin/tsx,
    # must succeed --------------------------------------------------------
    bin_dir4 = source4 / "plateforme" / "node_modules" / ".bin"
    bin_dir4.mkdir(parents=True)
    (bin_dir4 / "tsx").write_text("#!/usr/bin/env node\n", encoding="utf-8")
    (bin_dir4 / "tsx").chmod(0o755)
    root4b = pathlib.Path(tempfile.mkdtemp())
    try:
        r4b = appeler(root4b, facts=FACTS, env=env_source)
        check("negative control: node_modules/.bin/tsx present -> code 0",
              r4b.returncode, 0)
    finally:
        import shutil as _shutil
        _shutil.rmtree(root4b, ignore_errors=True)

# --- Installation 6: a universal facts["hote"] MUST BE REFUSED -------------
# 🔴 CORRECTION ROUND 1 (29 August 2026): the review showed that
# `facts.get("hote")`, when truthy, short-circuited `lire_hote()` —
# the ONLY function that checked `ECOUTES_UNIVERSELLES` — and therefore went
# through WITHOUT ANY CHECK. `facts = {..., "hote": "0.0.0.0", ...}` returned
# code 0 and wrote PLATEFORME_HOTE=0.0.0.0 into desk.env: exactly the
# defect this batch exists to close, back through a second path.
# Unreachable by the real engine TODAY (it passes no `facts` to
# `install`), but the head docstring of install.py itself says this
# channel exists for "a future engine, or this test file" — and the
# `facts` contract gained keys DURING this very batch. This scenario freezes
# the contract: a universal listen address in facts["hote"] MUST refuse,
# exactly as DESK_HOTE=0.0.0.0 already does for the derived value.
with tempfile.TemporaryDirectory() as tmp6:
    root6 = pathlib.Path(tmp6)
    facts_hote_universel = dict(FACTS)
    facts_hote_universel["hote"] = "0.0.0.0"
    r6 = appeler(root6, facts=facts_hote_universel)
    check("facts['hote']='0.0.0.0': NON-ZERO exit code (refusal)",
          r6.returncode != 0, True)
    check("facts['hote']='0.0.0.0': the refusal names the universal listen address",
          "universal listen" in (r6.stderr or "").lower(), True)
    check("facts['hote']='0.0.0.0': the refusal names facts[\"hote\"] (not DESK_HOTE)",
          'facts["hote"]' in (r6.stderr or ""), True)
    check("facts['hote']='0.0.0.0': desk.env is NOT written with this value",
          (root6 / "etc" / "nivuus" / "desk.env").is_file(), False)


# --- Installation 8: THE PRE-FLIGHT REFUSES BEFORE THE FIRST SECRET -----------
# 🔴 IMPORTANT FINDING OF THE FINAL BRANCH REVIEW, DEMONSTRATED BY RUNNING IT.
# `client/dist/` is gitignored: a freshly cloned repository carries none.
# `install.py` copied `client/dist` BEFORE reaching its `tsx` guard, so
# that it returned a PYTHON TRACEBACK — and returned it AFTER having already
# written `desk.env` WITH ITS TWO SECRETS. This scenario freezes the three
# properties of the remedy: a sentence, not a traceback; the WHOLE list of what
# is missing, not the first missing item; and `desk.env` NEVER created.
with tempfile.TemporaryDirectory() as tmp8src, tempfile.TemporaryDirectory() as tmp8:
    source8 = pathlib.Path(tmp8src)
    poser_source_minimale(source8)
    # `poser_source_minimale` lays down client/dist and proto/ts; we remove
    # client/dist to reproduce the fresh repository, and node_modules/.bin/tsx
    # was never laid down.
    import shutil as _sh
    _sh.rmtree(source8 / "client" / "dist")

    root8 = pathlib.Path(tmp8)
    env8 = dict(os.environ)
    env8["DESK_SOURCE_RACINE"] = str(source8)
    r8 = appeler(root8, facts=FACTS, env=env8)
    check("installation 8 (fresh repository): NON-ZERO exit code",
          r8.returncode != 0, True)
    check("installation 8: no Python traceback",
          "Traceback" in (r8.stderr or ""), False)
    check("installation 8: the refusal names client/dist",
          "client/dist" in (r8.stderr or ""), True)
    check("installation 8: the refusal ALSO names node_modules/.bin/tsx "
          "(the whole list, never the first missing item)",
          "node_modules/.bin/tsx" in (r8.stderr or ""), True)
    check("installation 8: the refusal suggests running npm run build",
          "npm run build" in (r8.stderr or ""), True)
    # 🔴 THE CHECK THAT COUNTS: no secret has been drawn.
    check("installation 8: desk.env is NOT created (no orphan secret)",
          (root8 / "etc" / "nivuus" / "desk.env").exists(), False)
    check("installation 8: nor is turnserver.conf",
          (root8 / "etc" / "turnserver.conf").exists(), False)

# --- Installation 9: THE NODE RUNTIME NOT FOUND IS A NAMED REFUSAL ------
# The counterpart of scenario 7: when the Node prefix does not carry what
# it should, the hook SAYS so (as it already does for `tsx` and for `proto/ts`),
# it does not lay down a silent service. The guard covered two of the three
# start conditions; this is the third.
with tempfile.TemporaryDirectory() as tmp9:
    root9 = pathlib.Path(tmp9)
    prefixe_vide = root9 / "node-incomplete"
    (prefixe_vide / "bin").mkdir(parents=True)
    r9 = appeler(root9, facts=FACTS, node_source=str(prefixe_vide))
    check("installation 9 (incomplete Node runtime): NON-ZERO exit code",
          r9.returncode != 0, True)
    check("installation 9: no Python traceback",
          "Traceback" in (r9.stderr or ""), False)
    check("installation 9: the refusal names the incomplete runtime",
          "incomplete" in (r9.stderr or ""), True)
    check("installation 9: the refusal names bin/node",
          "bin/node" in (r9.stderr or ""), True)
    check("installation 9: desk.env is NOT created",
          (root9 / "etc" / "nivuus" / "desk.env").exists(), False)

# --- Installation 10: the facts ARE NO LONGER TAKEN AT THEIR WORD -------------
# 🔴 MINOR #7 OF TASK 4, OVERTURNED BY THE FINAL BRANCH REVIEW: its
# reason ("`facts` comes from us, we do not defend against it") was REFUTED
# in this very branch, on `facts["hote"]` — see installation 6. The
# neighbouring keys nevertheless kept the same written reason.
for etiquette, cle, value, attendu in [
    ("universal turn_ecoute", "turn_ecoute", "0.0.0.0", "universal listen"),
    ("universal turn_relais", "turn_relais", "::", "universal listen"),
    ("universal proxy_confiance", "proxy_confiance", "*", "universal listen"),
    ("non-integer port", "port", "three-thousand", "is not an integer"),
    ("port out of range", "port", 70000, "outside the range"),
    ("boolean port", "port", True, "is a boolean"),
]:
    with tempfile.TemporaryDirectory() as tmp10:
        root10 = pathlib.Path(tmp10)
        facts10 = dict(FACTS)
        facts10[cle] = value
        r10 = appeler(root10, facts=facts10)
        check(f"facts {etiquette}: NON-ZERO exit code", r10.returncode != 0, True)
        check(f"facts {etiquette}: no Python traceback",
              "Traceback" in (r10.stderr or ""), False)
        check(f"facts {etiquette}: the refusal names the cause",
              attendu in (r10.stderr or "").lower(), True)
        check(f"facts {etiquette}: desk.env is NOT written",
              (root10 / "etc" / "nivuus" / "desk.env").exists(), False)

# Negative control of installation 10: the SAME keys, with sound values,
# pass — otherwise the six refusals above could come from a
# hook that refuses everything.
with tempfile.TemporaryDirectory() as tmp10b:
    root10b = pathlib.Path(tmp10b)
    r10b = appeler(root10b, facts=FACTS)
    check("negative control: sound facts still pass", r10b.returncode, 0)

# --- Installation 11: NO `node` ANYWHERE -> refusal that names both places --
# A machine with no `node` on its PATH and no runtime dropped yet under the
# target (a first install from a stripped environment). The replay case,
# where the dropped runtime stands in, is the success scenario of
# tests/test_desk_install_replay.py; this is its negative control.
with tempfile.TemporaryDirectory() as tmp11, tempfile.TemporaryDirectory() as vide11:
    root11 = pathlib.Path(tmp11)
    env11 = {k: v for k, v in os.environ.items() if k != "DESK_NODE_SOURCE"}
    env11["PATH"] = vide11  # an empty directory: no `node` resolves
    r11 = appeler(root11, facts=FACTS, env=env11, node_source=False)
    check("installation 11 (no node anywhere): NON-ZERO exit code",
          r11.returncode != 0, True)
    check("installation 11: no Python traceback",
          "Traceback" in (r11.stderr or ""), False)
    check("installation 11: the refusal names node",
          "node" in (r11.stderr or ""), True)
    check("installation 11: the refusal names where a dropped runtime was looked for",
          "opt/nivuus/node" in (r11.stderr or ""), True)
    check("installation 11: desk.env is NOT created",
          (root11 / "etc" / "nivuus" / "desk.env").exists(), False)

# --- Installation 12: a dropped runtime TOO OLD for this package -> refusal --
# A later desk release may raise engines.node; a replay standing on the
# older runtime would install fine and leave a service unable to start.
# The dropped node here answers a version far below any bound.
with tempfile.TemporaryDirectory() as tmp12, tempfile.TemporaryDirectory() as vide12:
    root12 = pathlib.Path(tmp12)
    faux12 = poser_faux_node_source(root12)
    depose12 = (root12 / lire_node_bin().lstrip("/")).parent
    shutil.copytree(faux12, depose12, symlinks=True)
    poser_faux_node_bavard(depose12, "0.10.0")
    env12 = {k: v for k, v in os.environ.items() if k != "DESK_NODE_SOURCE"}
    env12["PATH"] = vide12
    r12 = appeler(root12, facts=FACTS, env=env12, node_source=False)
    check("installation 12 (dropped runtime too old): NON-ZERO exit code",
          r12.returncode != 0, True)
    check("installation 12: no Python traceback",
          "Traceback" in (r12.stderr or ""), False)
    check("installation 12: the refusal names the dropped version",
          "0.10.0" in (r12.stderr or ""), True)
    check("installation 12: the refusal names engines.node",
          "engines.node" in (r12.stderr or ""), True)
    check("installation 12: desk.env is NOT created",
          (root12 / "etc" / "nivuus" / "desk.env").exists(), False)
    check("installation 12: the dropped runtime is left intact",
          "echo v0.10.0" in (depose12 / "bin" / "node").read_text(encoding="utf-8"),
          True)

# --- Installation 13: the `node` on the PATH is TOO OLD, nothing dropped -----
# The PATH is preferred only when compatible (review of #21): an
# incompatible one with no dropped runtime to fall back on refuses, naming
# the version, the bound and the place a dropped runtime was looked for.
with tempfile.TemporaryDirectory() as tmp13, tempfile.TemporaryDirectory() as autre13:
    root13 = pathlib.Path(tmp13)
    vieux13 = poser_faux_node_source(pathlib.Path(autre13))
    env13 = {k: v for k, v in os.environ.items() if k != "DESK_NODE_SOURCE"}
    env13["PATH"] = str(poser_faux_node_bavard(vieux13, "0.10.0"))
    r13 = appeler(root13, facts=FACTS, env=env13, node_source=False)
    check("installation 13 (PATH node too old): NON-ZERO exit code",
          r13.returncode != 0, True)
    check("installation 13: no Python traceback",
          "Traceback" in (r13.stderr or ""), False)
    check("installation 13: the refusal names the PATH version",
          "0.10.0" in (r13.stderr or ""), True)
    check("installation 13: the refusal names engines.node",
          "engines.node" in (r13.stderr or ""), True)
    check("installation 13: the refusal names where a dropped runtime was looked for",
          "opt/nivuus/node" in (r13.stderr or ""), True)
    check("installation 13: desk.env is NOT created",
          (root13 / "etc" / "nivuus" / "desk.env").exists(), False)

# --- Installation 14: a dropped runtime WITHOUT bin/npm -> refusal -----------
# `npm start` is the service: node and the npm package without the
# `bin/npm` link is a service that never starts (review of #21).
with tempfile.TemporaryDirectory() as tmp14, tempfile.TemporaryDirectory() as vide14:
    root14 = pathlib.Path(tmp14)
    faux14 = poser_faux_node_source(root14)
    depose14 = (root14 / lire_node_bin().lstrip("/")).parent
    shutil.copytree(faux14, depose14, symlinks=True)
    poser_faux_node_bavard(depose14, FACTS["node_version"])
    (depose14 / "bin" / "npm").unlink()
    env14 = {k: v for k, v in os.environ.items() if k != "DESK_NODE_SOURCE"}
    env14["PATH"] = vide14
    r14 = appeler(root14, facts=FACTS, env=env14, node_source=False)
    check("installation 14 (dropped runtime without bin/npm): NON-ZERO exit code",
          r14.returncode != 0, True)
    check("installation 14: the refusal names bin/npm",
          "bin/npm" in (r14.stderr or ""), True)
    check("installation 14: desk.env is NOT created",
          (root14 / "etc" / "nivuus" / "desk.env").exists(), False)

# --- Installation 15: a malformed stdin is a sentence, whatever the locale ---
# 🔴 30 November 2026: this hook did `json.load(sys.stdin)` with no guard at
# all — unreadable JSON gave a Python traceback — and the text-mode stdin
# decoded bytes with the LOCALE's codec, so invalid UTF-8 was a JSON error
# under one locale and a `UnicodeDecodeError` under another. It now reads
# bytes as strict UTF-8 (`commun.read_stdin_context`). `PYTHONIOENCODING`
# stands in for the locales the test image does not carry.
HOOK_INSTALL = RACINE / "hooks" / "install.py"
for label, payload, expected in [
    ("not UTF-8", b"\xff\xfe\x00{", "UTF-8"),
    ("not JSON", b"this is not JSON", "not valid JSON"),
]:
    for encoding in ("utf-8:strict", "latin-1"):
        with tempfile.TemporaryDirectory() as tmp15:
            root15 = pathlib.Path(tmp15)
            env15 = {**os.environ, "PYTHONIOENCODING": encoding}
            r15 = subprocess.run(
                [sys.executable, str(HOOK_INSTALL), "--phase", "install",
                 "--root", str(root15)],
                input=payload, capture_output=True, env=env15)
            stderr_text = r15.stderr.decode("utf-8", "replace")
            name = f"installation 15 ({label}, PYTHONIOENCODING={encoding})"
            check(f"{name}: NON-ZERO exit code", r15.returncode != 0, True)
            check(f"{name}: no Python traceback", "Traceback" in stderr_text, False)
            check(f"{name}: the refusal names {expected}", expected in stderr_text, True)
            check(f"{name}: nothing is written", list(root15.iterdir()), [])

# --- Installation 16: COTURN ABSENT FROM THE ROOT IS A NAMED REFUSAL ---------
# The native relay's daemon runs as `turnserver` and reads turnserver.conf
# through that group, which only coturn's own package creates. Without it the
# file would be written unreadable by its daemon: refused in the pre-flight,
# before a secret is drawn, naming the package to install.
with tempfile.TemporaryDirectory() as tmp16:
    root16 = pathlib.Path(tmp16)
    r16 = appeler(root16, facts=FACTS, relay_group=False)
    check("installation 16 (no turnserver group): NON-ZERO exit code",
          r16.returncode != 0, True)
    check("installation 16: no Python traceback",
          "Traceback" in (r16.stderr or ""), False)
    check("installation 16: the refusal names the group and the package",
          "'turnserver'" in r16.stderr and "apt-get install coturn" in r16.stderr,
          True)
    check("installation 16: desk.env is NOT created (no orphan secret)",
          (root16 / "etc" / "nivuus" / "desk.env").exists(), False)
    check("installation 16: nor is turnserver.conf",
          (root16 / "etc" / "turnserver.conf").exists(), False)

if failures:
    print(f"FAIL ({len(failures)})")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("OK - install hook guards passed")
