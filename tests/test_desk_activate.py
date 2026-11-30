#!/usr/bin/env python3
"""Tests of the activate hook of the desk package.

The hook is exercised through its REAL interface — a subprocess called
`--phase activate --root <root>`, fed {"hw":…, "answers":…} on
stdin — exactly as `installer/packages/runner.py::run_activate`
invokes it (`hw` carries resolve's facts, MERGED; no `--root`
is passed in production, but `argparse` gives it the same default `/`
as `console/hooks/activate.py`, which makes the hook callable the same
way in a test).

Each test lays down its OWN root under `tempfile.TemporaryDirectory()`:
never `/etc/systemd/system`, `/opt` or the real PATH of the machine running
these tests. `npm` and `systemctl` are replaced by fake scripts
laid down on a `PATH` rebuilt for each call — never the
`npm`/`systemctl` of the real system.

🔴 THE WINDOWS GUEST IS NOT ON THIS HOOK'S PATH (30 November 2026). It used
to enable ProjFS through console's `winrm_exec.py` and fail when the guest
did not answer; that setup is now declared in `guest-requirements.json` and
applied by console. `appeler()` still lays down, BY DEFAULT, a fake
`console/guest/winrm_exec.py` under a test `NIVUUS_PACKAGES_DIR` - not for
the hook to use, but as a TRIPWIRE: it records every call in `winrm.log`,
and the scenarios assert that log never appears.

Run: python3 tests/test_desk_activate.py
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

from desk_activate_fixtures import (
    HOOK,
    HW_WITH_FACTS,
    RACINE,
    REPONSES,
    appeler,
    lire_commandes,
    lire_env,
    load_unit,
    poser_faux_npm,
    poser_faux_systemctl,
    poser_faux_winrm_exec,
    poser_racine_installee,
)

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")


# --- Does the unit REALLY laid down by task 4 point where this hook thinks?
# ⚠️ Synchronisation guard: if `hooks/assets/desk-plateforme.service`
# changed its target (WantedBy=), `WANTS_SUBDIR` of `activate.py` must follow
# — this test would go red before the link gets laid in the wrong place.
ini_unite = load_unit(RACINE / "hooks" / "assets" / "desk-plateforme.service")
check("the unit is WantedBy=multi-user.target (assumption of activate.py)",
      ini_unite.get("Install", "WantedBy", fallback=""), "multi-user.target")


# === Scenario 1: complete, successful activation ============================
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    poser_racine_installee(root)

    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    log_npm = root / "npm.log"
    poser_faux_npm(bin_dir, log_npm)
    log_systemctl = root / "systemctl.log"
    poser_faux_systemctl(bin_dir, log_systemctl)

    r = appeler(root, bin_dir)
    check("the hook succeeds (rc=0)", r.returncode, 0)
    if r.returncode != 0:
        failures.append(f"hook stderr: {r.stderr!r}")

    # --- Arming: a link, never an enable ---------------------------
    lien = root / "etc" / "systemd" / "system" / "multi-user.target.wants" / "desk-plateforme.service"
    check("the service is armed by a link", os.path.islink(lien), True)
    check("the link points to a unit that exists",
          os.path.exists(os.path.realpath(lien)), True)
    check("the link does point TO the unit laid down by install",
          os.path.realpath(lien),
          os.path.realpath(root / "etc" / "systemd" / "system" / "desk-plateforme.service"))

    # --- systemctl NEVER invoked under a test --root -------------------
    check("no daemon-reload/start under --root != /",
          log_systemctl.exists(), False)

    # --- The password ONLY travels through stdin --------------------------
    commandes_vues = [c["argv"] for c in lire_commandes(log_npm)]
    reponses = REPONSES
    check("no password on the command line",
          any("--password" in c or reponses["admin_password"] in " ".join(c)
              for c in commandes_vues), False)

    # --- It was indeed received, but on stdin -----------------------------
    entrees = lire_commandes(log_npm)
    user_call = next(c for c in entrees if "admin:utilisateur" in c["argv"])
    check("the password arrives on the stdin of admin:utilisateur",
          user_call["stdin"].strip(), reponses["admin_password"])
    check("--email is passed in argv (it is not a secret)",
          "ada@exemple.test" in user_call["argv"], True)

    # --- The order: account BEFORE enrolment ----------------------------------
    ordre = [c["argv"] for c in entrees]
    idx_compte = next(i for i, c in enumerate(ordre) if "admin:utilisateur" in c)
    idx_agent = next(i for i, c in enumerate(ordre) if "admin:agent" in c)
    check("the account is created BEFORE the agent enrolment", idx_compte < idx_agent, True)

    # --- admin:agent: ENROLMENT mode, --vm is a NAME, --adresse set ---
    appel_agent = next(c for c in entrees if "admin:agent" in c["argv"])
    check("--vm is present", "--vm" in appel_agent["argv"], True)
    check("--adresse is present", "--adresse" in appel_agent["argv"], True)
    check("--roter is NOT used (this hook enrols only once)",
          "--roter" in appel_agent["argv"], False)

    # --- TASK 13: the VM just enrolled is ASSIGNED to the created account --
    # Hole found in production on 29 August 2026: without this call,
    # `vm.utilisateur_id` stays NULL and `GET /vm` returns `{"vms":[]}` for
    # the user nevertheless created - see the comment of activate.py.
    appel_attribuer = next((c for c in entrees if "admin:attribuer" in c["argv"]), None)
    check("admin:attribuer is invoked after enrolment (VM assignment)",
          appel_attribuer is not None, True)
    if appel_attribuer is not None:
        check("--email is passed to the assignment (the account just created)",
              "ada@exemple.test" in appel_attribuer["argv"], True)
        check("--vm is passed to the assignment, and it is the vm_id returned by "
              "admin:agent (never the name, never invented)",
              "vm-test-uuid" in appel_attribuer["argv"], True)
        idx_attribuer = ordre.index(appel_attribuer["argv"])
        check("the assignment is launched AFTER enrolment, never before",
              idx_attribuer > idx_agent, True)
        check("no secret in the assignment call (email/vm are not secrets)",
              appel_attribuer["stdin"], "")

    # --- The environment passed to npm carries the config of desk.env --------
    # 🔴 FIX, ROUND 1: the previous version of this check looked at
    # "cwd" under a label that talked about PLATEFORME_BASE_URL — it
    # could not go red, cwd is set UNCONDITIONALLY by lancer_npm(),
    # whether the environment merge is correct or not. The fake npm
    # now logs the value REALLY received by the child process
    # (env_base_url, see FAUX_NPM); we compare it with the one written by
    # poser_racine_installee() into desk.env.
    expected_value = "/var/lib/nivuus-desk/plateforme.sqlite"
    check("PLATEFORME_BASE_URL from desk.env reaches the npm process (admin:utilisateur)",
          user_call.get("env_base_url"), expected_value)
    check("PLATEFORME_BASE_URL from desk.env reaches the npm process (admin:agent)",
          appel_agent.get("env_base_url"), expected_value)

    # --- AGENT_VM / AGENT_SECRET written into desk.env, AFTER the content already
    # there ------------------------------------------------------------------
    env_final = lire_env(root / "etc" / "nivuus" / "desk.env")
    check("AGENT_VM is the vm_id returned by admin:agent (never the name passed)",
          env_final.get("AGENT_VM"), "vm-test-uuid")
    check("AGENT_SECRET is the secret returned by admin:agent",
          env_final.get("AGENT_SECRET"), "secret-de-test-0123456789abcdef")
    check("the content already there (laid down by install) is still present",
          env_final.get("PLATEFORME_SECRET_JETON"), "x" * 64)
    check("desk.env stays in mode 600 (it carries secrets)",
          oct(os.stat(root / "etc" / "nivuus" / "desk.env").st_mode & 0o777), oct(0o600))

    # --- Idempotence: a second call replays NEITHER the account NOR
    # the enrolment (AGENT_VM/AGENT_SECRET already present) ---------------------
    # 🔴 vm.nom has NO uniqueness constraint: without the idempotence guard,
    # this second call would create one more ORPHAN VM instead of refusing.
    # It is the check that makes it visible: zero new npm command.
    log_npm.unlink()
    r2 = appeler(root, bin_dir)
    check("a second pass also succeeds (idempotent)", r2.returncode, 0)
    check("the link stays a link after a second pass", os.path.islink(lien), True)
    check("the second pass relaunches NO npm command (already activated)",
          log_npm.exists(), False)
    env_apres_second_passage = lire_env(root / "etc" / "nivuus" / "desk.env")
    check("AGENT_VM is unchanged after the second pass",
          env_apres_second_passage.get("AGENT_VM"), "vm-test-uuid")
    check("AGENT_SECRET is unchanged after the second pass",
          env_apres_second_passage.get("AGENT_SECRET"), "secret-de-test-0123456789abcdef")


# === Scenario 2: desk.env does not exist yet (install has not been
# completed) — clean refusal, never a Python traceback =========================
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    unite_dir = root / "etc" / "systemd" / "system"
    unite_dir.mkdir(parents=True)
    (unite_dir / "desk-plateforme.service").write_text(
        (RACINE / "hooks" / "assets" / "desk-plateforme.service").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    # No plateforme/, no desk.env: install never ran on
    # this root.
    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")

    r = appeler(root, bin_dir)
    check("root not installed: the hook refuses cleanly (rc != 0)",
          r.returncode != 0, True)
    check("the refusal names the missing plateforme directory",
          "plateforme" in (r.stderr or ""), True)
    check("no Python traceback reaches the operator",
          "Traceback" in (r.stderr or ""), False)
    # Arming, for its part, must still have happened: it precedes the account
    # creation in the hook's order.
    lien = unite_dir / "multi-user.target.wants" / "desk-plateforme.service"
    check("arming still happened before the refusal", os.path.islink(lien), True)


# === Scenario 2bis (FIX, ROUND 1): plateforme/ laid down, desk.env
# ABSENT — the precise case the review named: partial install, or an
# operator who deleted the file. The hook must REFUSE rather than
# recreate desk.env silently: add_env_variables() only appends, and a file
# born here would hold the enrolment keys without the install secrets. ====
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    unite_dir = root / "etc" / "systemd" / "system"
    unite_dir.mkdir(parents=True)
    (unite_dir / "desk-plateforme.service").write_text(
        (RACINE / "hooks" / "assets" / "desk-plateforme.service").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    # plateforme/ IS laid down (install partially played) ...
    (root / "opt" / "nivuus" / "desk" / "plateforme").mkdir(parents=True)
    # ... but etc/nivuus/desk.env does NOT exist.
    env_absent = root / "etc" / "nivuus" / "desk.env"
    check("scenario precondition: desk.env does not exist", env_absent.exists(), False)

    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")

    r = appeler(root, bin_dir)
    check("desk.env absent (plateforme present): clean refusal (rc != 0)",
          r.returncode != 0, True)
    check("the refusal names desk.env, not only plateforme",
          "desk.env" in (r.stderr or ""), True)
    check("no Python traceback", "Traceback" in (r.stderr or ""), False)
    check("desk.env was NOT created in its place (no silent write)",
          env_absent.exists(), False)
    check("no npm command was launched (the refusal precedes every call)",
          (root / "npm.log").exists(), False)
    # Arming, for its part, precedes this refusal: it must still have happened.
    lien = unite_dir / "multi-user.target.wants" / "desk-plateforme.service"
    check("arming still happened before this refusal too",
          os.path.islink(lien), True)


# === Scenario 3: missing answers — clean refusal =======================
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    poser_racine_installee(root)
    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")

    r = appeler(root, bin_dir, answers={"auth_mode": "motdepasse"})
    check("without admin_email/admin_password: clean refusal (rc != 0)",
          r.returncode != 0, True)
    check("no Python traceback", "Traceback" in (r.stderr or ""), False)


# === Scenario 4: malformed stdin input — clean refusal, never a traceback ==
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    poser_racine_installee(root)
    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")

    env = dict(os.environ)
    env["PATH"] = str(bin_dir) + os.pathsep + env.get("PATH", "")
    r = subprocess.run([sys.executable, str(HOOK), "--phase", "activate",
                         "--root", str(root)],
                        input="this is not JSON", env=env,
                        capture_output=True, text=True)
    check("unreadable stdin: clean refusal (rc != 0)", r.returncode != 0, True)
    check("no Python traceback on a malformed input",
          "Traceback" in (r.stderr or ""), False)

    # Bytes that are not UTF-8: the SAME named refusal whatever the stdin
    # codec the locale would pick (`PYTHONIOENCODING` stands in for it).
    for encoding in ("utf-8:strict", "latin-1"):
        r = subprocess.run([sys.executable, str(HOOK), "--phase", "activate",
                            "--root", str(root)], input=b"\xff\xfe\x00{",
                           env={**env, "PYTHONIOENCODING": encoding},
                           capture_output=True)
        stderr_text = r.stderr.decode("utf-8", "replace")
        check(f"not UTF-8 ({encoding}): clean refusal (rc != 0)", r.returncode != 0, True)
        check(f"not UTF-8 ({encoding}): no traceback", "Traceback" in stderr_text, False)
        check(f"not UTF-8 ({encoding}): names UTF-8", "UTF-8" in stderr_text, True)


# === The RED — Step 5: a link to a missing unit must RAISE =========
# Root WITHOUT the systemd unit (install did not go all the way, or a
# corrupted disk): armer_unite() must raise rather than lay a dead link.

# --- Arm 1: the function itself, called directly -------------------
import importlib.util  # noqa: E402

# `activate.py` imports its sibling modules (`commun`, `env_file`, ...) from
# `hooks/`. An import by PATH (`spec_from_file_location`) does NOT add the
# script's directory to `sys.path` (the interpreter does that for a LAUNCHED
# script only): without this line, `exec_module` raises `ModuleNotFoundError`.
sys.path.insert(0, str(HOOK.parent))

spec = importlib.util.spec_from_file_location("desk_activate", HOOK)
activate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(activate)

with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    (root / "etc" / "systemd" / "system").mkdir(parents=True)
    # The unit is NOT laid down: it is the case the task must turn red.
    a_leve = False
    try:
        activate.armer_unite(root, "desk-plateforme.service")
    except FileNotFoundError:
        a_leve = True
    check("armer_unite() raises on a missing unit (never a dead link)",
          a_leve, True)
    lien_mort = (root / "etc" / "systemd" / "system" / "multi-user.target.wants"
                 / "desk-plateforme.service")
    check("no dead link was created", os.path.lexists(lien_mort), False)

# --- Arm 2: the complete hook, as a subprocess, same scenario ------------
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    (root / "etc" / "systemd" / "system").mkdir(parents=True)
    (root / "opt" / "nivuus" / "desk" / "plateforme").mkdir(parents=True)
    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")

    r = appeler(root, bin_dir)
    check("RED: the complete hook fails (rc != 0) on a missing unit",
          r.returncode != 0, True)
    check("RED: the refusal names the missing unit",
          "desk-plateforme.service" in (r.stderr or ""), True)
    lien_mort = (root / "etc" / "systemd" / "system" / "multi-user.target.wants"
                 / "desk-plateforme.service")
    check("RED: no dead link is left behind", os.path.lexists(lien_mort), False)
    # Proof that this failure path precedes EVERYTHING else: no npm
    # command was ever launched.
    check("RED: no npm command was launched",
          (root / "npm.log").exists(), False)


# === The Windows VM is NOT on activate's path (30 November 2026) ===========
# `nivuus update desk` used to fail whenever the guest was off or hibernated -
# most of its life, console's vm-idle-shutdown hibernates it - because this
# hook enabled ProjFS through console's WinRM path and exited 1 when the guest
# did not answer, AFTER the platform restart and the agent publication had
# succeeded. The guest-side setup is now DECLARED by desk
# (`guest-requirements.json`) and APPLIED by console when the guest runs
# (console/guest/guest_requirements.py in nivuus/installer). These scenarios
# pin that activate never reaches the guest: a `winrm_exec.py` tripwire under
# NIVUUS_PACKAGES_DIR records every call, and the log must stay absent.

def _root_without_vm(tmp):
    """Installed root + fake npm, shared by the scenarios below."""
    root = pathlib.Path(tmp)
    poser_racine_installee(root)
    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")
    return root, bin_dir


def _check_completed_without_guest(prefix, r, root):
    check(f"{prefix}: the activation succeeds (rc == 0)", r.returncode, 0)
    if r.returncode != 0:
        failures.append(f"{prefix}: hook stderr: {r.stderr!r}")
    check(f"{prefix}: no Python traceback", "Traceback" in (r.stderr or ""), False)
    check(f"{prefix}: winrm_exec.py was never invoked",
          (root / "winrm.log").exists(), False)
    commandes = [c["argv"] for c in lire_commandes(root / "npm.log")]
    check(f"{prefix}: account, enrolment and assignment all ran",
          [any(s in argv for argv in commandes) for s in
           ("admin:utilisateur", "admin:agent", "admin:attribuer")],
          [True, True, True])
    check(f"{prefix}: the progress stream says console applies the guest setup",
          "applied by console" in (r.stdout or ""), True)


# --- B: console's winrm_exec.py is absent ----------------------------------
with tempfile.TemporaryDirectory() as tmp:
    root, bin_dir = _root_without_vm(tmp)
    r = appeler(root, bin_dir, packages_dir=False)
    _check_completed_without_guest("console's WinRM path absent", r, root)


# --- B-bis: console is installed but the guest does not answer: the tripwire
# fails like an unreachable guest would, AND records that it was called. -----
with tempfile.TemporaryDirectory() as tmp:
    root, bin_dir = _root_without_vm(tmp)
    packages_dir = root / "fake-packages-dir"
    poser_faux_winrm_exec(packages_dir, root / "winrm.log", code=69)
    r = appeler(root, bin_dir, packages_dir=packages_dir)
    _check_completed_without_guest("guest off or hibernated", r, root)


# --- C: VB-Audio ARMED (vb_audio=true), no payload. `hooks/resolve.py`
# refuses it before the installation; this is the DEFENCE IN DEPTH for an
# activate replayed alone. The refusal needs no guest, so it comes FIRST:
# nothing armed, nothing published, no npm, no WinRM. -----------------------
with tempfile.TemporaryDirectory() as tmp:
    root, bin_dir = _root_without_vm(tmp)
    r = appeler(root, bin_dir, answers=dict(REPONSES, vb_audio=True))
    check("vb_audio armed: clean refusal (rc != 0)", r.returncode != 0, True)
    check("vb_audio armed: the refusal names VB-Audio",
          "VB-Audio" in (r.stderr or ""), True)
    check("vb_audio armed: no Python traceback", "Traceback" in (r.stderr or ""), False)
    check("vb_audio armed: no npm launched", (root / "npm.log").exists(), False)
    check("vb_audio armed: winrm_exec.py never invoked",
          (root / "winrm.log").exists(), False)
    check("vb_audio armed: the refusal precedes the arming",
          os.path.lexists(root / "etc" / "systemd" / "system"
                          / "multi-user.target.wants" / "desk-plateforme.service"),
          False)
    check("vb_audio armed: the refusal precedes the agent publication",
          (root / "opt" / "nivuus" / "desk" / "agent").exists(), False)


# === Scenario 5 (TASK 13): the assignment is REFUSED (VM already assigned
# to another account) - the hook must fail cleanly, name the cause, and
# NOT write AGENT_VM/AGENT_SECRET as if nothing happened. ============
with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    poser_racine_installee(root)
    bin_dir = root / "fake-bin"
    bin_dir.mkdir()
    poser_faux_npm(bin_dir, root / "npm.log")

    os.environ["FAUX_NPM_ATTRIBUER_ECHEC"] = "1"
    try:
        r = appeler(root, bin_dir)
    finally:
        del os.environ["FAUX_NPM_ATTRIBUER_ECHEC"]

    check("assignment refused: the hook fails cleanly (rc != 0)",
          r.returncode != 0, True)
    check("no Python traceback", "Traceback" in (r.stderr or ""), False)
    check("the refusal names the assignment",
          "assignment" in (r.stderr or ""), True)
    entrees = lire_commandes(root / "npm.log")
    check("account AND enrolment did run before the assignment refusal",
          any("admin:agent" in c["argv"] for c in entrees), True)


if failures:
    print(f"FAIL ({len(failures)})")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("OK - activate hook tests passed")
