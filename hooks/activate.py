#!/usr/bin/env python3
"""Activate hook of the desk package: arm what `install` only laid down.

Protocol (see `installer/packages/runner.py` in the sibling repository, and the
docstrings of `resolve.py`/`install.py` in this package): reads
{"hw":…, "answers":…} on stdin, writes one JSON object per line on stdout.
Like `install`, this hook has NO `refuse` channel — an error here
becomes a non-zero exit code (`HookError` on the engine side), because
`activate` runs AFTER `resolve` has already validated the machine and
`install` has already written to the target disk: a failure at this stage is an
anomaly, not a decision to justify to the operator.

🔴 THE `facts` OF `resolve` ARRIVE MERGED INTO `hw`, NEVER IN A
SEPARATE `facts` KEY. Checked in `installer/packages/runner.py::run_activate`
(lines 327-337): `_run_hook(manifest, "activate",
merge_into_hw(hw, facts or {}), answers, emit=emit)` — without a `root`
parameter either (`_run_hook`'s `root` defaults to `""`, so NO `--root` is
passed in production; `argparse` below still gives it a default of
`/`, like `console/hooks/activate.py`, to stay callable the same
way by the tests). The precedence rule is in
`installer/packages/facts.py::merge_into_hw`: `hw` (the fresh detection)
wins over a fact with the same key, a fact only fills what `hw` did not
produce. No `hw` key that `resolve.py` measured (`node_version`,
`turn_ecoute`, `turn_relais`, `port`) has a known generic detector to
date, so in practice these four keys always survive the merge — but
this hook READS them from `hw`, never from a sibling `facts`, to stay correct
on the day a generic detector would produce them too.

🔴 FIX FROM THE FINAL BRANCH REVIEW (30 August 2026): this list
also carried `vm_repond`, a key that `resolve.py` NEVER measured —
it was hardcoded to `True` in the emission dict, in the very phase that this
batch established can know nothing about the VM (`resolve` runs before
`partition()`; see the head comment of `resolve.py::resoudre`). The
key was removed from the `facts`: no consumer read it, neither in this
repository (`grep -rn vm_repond hooks/`, before removal, only returned
`resolve.py` and the test fixtures) nor in the sibling repository `installer/`.
`tests/test_desk_contrat_hw.py` (guard ⑤) now refuses any future fact
that would do the same thing: a value hardcoded in the emission
dict of `resolve.py`, rather than derived from a measurement.

🔴 THIS HOOK NEVER CONTACTS THE WINDOWS GUEST (30 November 2026). It used to
enable ProjFS (and to refuse VB-Audio) through console's WinRM path, and to
exit 1 when the guest did not answer - which made `nivuus update desk` fail
almost every time, the guest being hibernated most of its life by console's
vm-idle-shutdown, although the platform restart and the agent publication
had succeeded. The guest, its power cycle and its WinRM access belong to
console, which already delivers desk's agent into it when it wakes
(console/guest/agent_sync.py). So desk DECLARES what its agent needs in the
guest - `guest-requirements.json` at the package root, which the engine
copies to `/opt/nivuus-packages/desk/` with the rest of the tree - and
console applies it whenever the guest runs
(console/guest/guest_requirements.py, nivuus-guest-requirements.timer).
Nothing below needs the guest: the account, the enrolment and the
assignment only talk to the platform's database.

🔴 ARMING IS A LINK, NEVER `systemctl enable`. Same doctrine as
`console/hooks/activate.py` (the only precedent in that sibling repository):
`systemctl` fails SILENTLY in a constrained environment — a
query subcommand prints nothing —, so an `enable` that "returns"
says nothing. A link exists or raises. `hooks/assets/
desk-plateforme.service` has carried this comment since task 4.

⚠️ DELIBERATE DIFFERENCE WITH THE `console` PRECEDENT: the link created here is
RELATIVE (`../desk-plateforme.service`), not absolute
(`/etc/systemd/system/…`). An absolute link only resolves when the
`--root` in use IS `/` — which `console/hooks/activate.py` assumes
explicitly ("The link target is an ABSOLUTE path in the running system's
namespace, not in the throwaway root"). A relative link, on the other hand, resolves
correctly on both sides: under a test `--root` as under the
real `/`, `os.path.realpath()` lands on the same file — that is what
makes `os.path.exists(os.path.realpath(lien))` checkable IN TESTS, without
ever touching the real systemd of the machine running these tests.

🔴 YOU ARM NOTHING ON THIS MACHINE. `daemon-reload` and `restart` only
run IF `--root` is `/` — never under a test `--root`:
reloading/starting there would drive the systemd of the INSTALLER (or of the test
bench), not that of the target. On `/`, `hooks/service_start.py::bring_up`
restarts the unit (an update replaced the code under the running process)
and waits for its health route; a failure is fatal, except where systemd is
not the running init — see that module.

The password of the initial account ONLY TRAVELS THROUGH STDIN, never through
`argv`: see `plateforme/src/admin/creer-utilisateur.ts`, which explicitly  # policy: allow-fr - real file name
REFUSES a `--password`/`--mdp`/… on the command line (`ps`
would expose a secret passed in argv to every user of the machine,
for the whole duration of the call, then in the shell history).

🔴 `--vm` OF `admin:agent` MEANS TWO THINGS DEPENDING ON THE MODE, READ IN
`plateforme/src/admin/enroler-agent.ts`:
  - in ENROLMENT mode (the one this hook uses), `--vm <name>` is the display
    NAME of the VM (`enroler-agent.ts:96`: "--vm <name> is
    required"; `enrolerLaVm` writes it as is into the `vm.nom` column,
    the `vm_id` identifier being a `randomUUID()` generated BY the command,
    never received);
  - in `--roter` mode (outside the scope of this hook), `--vm <id>` is this
    time the already assigned `vm_id` identifier (see its own refusal
    message, `enroler-agent.ts:183-184`: "it is `vm_id`, the one `--vm
    <name> --adresse <host>` printed at enrolment").
  This hook enrols only once, never rotates a secret:
  it therefore only uses the enrolment mode, with a NAME.
`--adresse` has NO default on the command side (`enroler-agent.ts:112-114`):
this hook must always provide one.

`AGENT_VM` — the variable that `scripts/run-agent.sh` sets on the Rust agent
(see `agent/src/plateforme/identite.rs`) — is the `vm_id` (the UUID) that the
platform checks against `agent_enrole` (`plateforme/src/agents/
enrolement.ts::verifyEnrolment` queries by `vm_id`), NOT the display
name passed to `--vm`: it is indeed the `vm_id=…` line of the output of
`admin:agent` that this hook copies into `AGENT_VM`, never the name given as
input.

⚠️ NEITHER THE NAME NOR THE ADDRESS OF THE WINDOWS VM ARE WIZARD ANSWERS
(`wizard.yaml` asks no question about them, on purpose — "Four questions,
and not one more"), and no known `hw` detector produces them
either (see above). `ADRESSE_VM_DEFAUT` therefore takes the value that
`console/guest/winrm_exec.py:37` already uses as the default of `GUEST_IP`
(`192.168.3.2`) — an address REALLY PINNED, not guessed:
`console/guest/domain.py` sets a static DHCP lease on this address
for the MAC address of the Windows VM that `console` provisions (desk requires
`console` as a prerequisite, see `nivuus-package.yaml`). The display name
`NOM_VM_DEFAUT`, on the other hand, IS NOT A MEASURED VALUE: it is an arbitrary
choice (a single VM exists in this deployment), documented as such
and left overridable — see the § Caveats of this task's report.
"""
import argparse
import json
import os
import pathlib
import sys

from administration import assign_vm_to_user, create_admin_account, enroler_agent_plateforme
from agent_payload import publish_agent
from commun import read_stdin_context, read_vm_address, vb_audio_refusal
from env_file import ACTIVATE_KEYS, add_env_variables, read_env_file
from service_start import bring_up, bring_up_relay

# --- What task 4 set up, and what this hook arms or completes -----------
UNITE = "desk-plateforme.service"
UNIT_DIR = "etc/systemd/system"
# ⚠️ MUST STAY IN SYNC with the `[Install] WantedBy=` of
# `hooks/assets/desk-plateforme.service`: it is that file that decides under
# which `.target.wants/` the link must live for systemd to take it into
# account at `multi-user.target` startup. `tests/test_desk_activate.py`
# checks this synchronisation by reading the unit itself.
WANTS_SUBDIR = "multi-user.target.wants"

ENV_RELATIF = "etc/nivuus/desk.env"
PLATEFORME_RELATIF = "opt/nivuus/desk/plateforme"

# See the top docstring for the justification of this default and of
# `commun.ADRESSE_VM_DEFAUT`.
NOM_VM_DEFAUT = "windows"


def emettre(evenement: dict) -> None:
    print(json.dumps(evenement), flush=True)


# --- Arming: a link, never an `enable` -------------------------------

def armer_unite(root: pathlib.Path, unite: str) -> pathlib.Path:
    """Links `unite` into `<UNIT_DIR>/<WANTS_SUBDIR>/`. Idempotent.

    Raises `FileNotFoundError` if the unit does not exist yet under
    `<root>/<UNIT_DIR>/`: a dead link would be worse than no link, it would
    read as armed while it is not. It is the arm the task
    deliberately tests (see the Step 5 § of the plan).

    The link created is RELATIVE (`../<unite>`) — see the top docstring
    for why this choice differs from the `console` precedent.
    """
    chemin_unite = root / UNIT_DIR / unite
    if not chemin_unite.is_file():
        raise FileNotFoundError(str(chemin_unite))

    wants_dir = root / UNIT_DIR / WANTS_SUBDIR
    wants_dir.mkdir(parents=True, exist_ok=True)
    lien = wants_dir / unite

    cible = os.path.relpath(chemin_unite, wants_dir)
    if lien.is_symlink() and os.readlink(lien) == cible:
        return lien
    if lien.exists() or lien.is_symlink():
        lien.unlink()  # a REGULAR file here would be the bug, not a state
    lien.symlink_to(cible)
    return lien


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase")
    parser.add_argument("--root", default="/")
    args = parser.parse_args()
    root = pathlib.Path(args.root.rstrip("/") or "/")

    # Guard on the shape of the input: bytes that are not UTF-8, an
    # unreadable JSON, or a root that is not an object must never raise a
    # Python traceback — task 3's fix (a `main()` that raised on a malformed
    # input) applies just as well here. Read by the helper shared with
    # resolve and install, so the verdict does not depend on the locale.
    contexte, raison = read_stdin_context()
    if raison:
        print(f"desk activate: {raison}", file=sys.stderr)
        return 1
    hw = contexte.get("hw")
    hw = hw if isinstance(hw, dict) else {}
    answers = contexte.get("answers")
    answers = answers if isinstance(answers, dict) else {}

    # VB-Audio cannot be honoured (no payload exists). `resolve` already
    # refused it before the installation; refusing again HERE, before any
    # side effect, keeps an activation replayed alone from arming, publishing
    # or enrolling on a request it will never satisfy.
    refusal = vb_audio_refusal(answers)
    if refusal:
        print(f"desk activate: {refusal}", file=sys.stderr)
        return 1

    # `hw` carries resolve's facts, MERGED (see the top
    # docstring): `port` is among them if no generic detector has
    # already produced it under that name. Purely informative here — the port itself
    # is already baked into desk.env by `install.py` — but it is the proof
    # that this hook does read `hw`, never a `facts` key that does not exist at
    # this level of the protocol.
    port_attendu = hw.get("port")
    msg_armement = "Arming the service"
    if port_attendu:
        msg_armement += f" (expected port: {port_attendu})"

    emettre({"event": "progress", "pct": 10, "msg": msg_armement})
    try:
        armer_unite(root, UNITE)
    except FileNotFoundError as exc:
        print(f"desk activate: unit absent, nothing armed: {exc}", file=sys.stderr)
        return 1

    # Only on the REAL machine: see the top docstring. A failed restart, or a
    # service that never answers its health route, is fatal there — except
    # when systemd is not the running init (see hooks/service_start.py).
    service_state = f"{UNITE} linked (not started under a test --root)"
    if str(root) == "/":
        ok, service_state = bring_up(UNITE, read_env_file(root / ENV_RELATIF))
        if not ok:
            print(f"desk activate: {service_state}", file=sys.stderr)
            return 1

    # Publishing agent.exe (see hooks/agent_payload.py). Never behind the
    # idempotence guard: `console` stages a guest payload from this
    # publication and delivers it to an existing guest when it wakes
    # (console/guest/agent_sync.py), so every activation republishes.
    emettre({"event": "progress", "pct": 20,
              "msg": "Building agent.exe and publishing it (cross build)"})
    try:
        agent = publish_agent(root)
    except (RuntimeError, OSError) as exc:
        print(f"desk activate: publishing agent.exe refused: {exc}",
              file=sys.stderr)
        return 1
    emettre({"event": "progress", "pct": 22,
              "msg": f"agent.exe published in {agent.binary.parent} "
                     f"(sha256 {agent.sha256})"})

    # What the agent needs INSIDE the guest (ProjFS for its file bridge) is
    # not set up here: see the head docstring. Said in the progress stream so
    # that an operator knows where to look.
    emettre({"event": "progress", "pct": 25,
             "msg": "Guest-side setup (guest-requirements.json) is applied by "
                    "console whenever the Windows guest runs: see "
                    "`journalctl -u nivuus-guest-requirements.service`"})

    plateforme_dir = root / PLATEFORME_RELATIF
    if not plateforme_dir.is_dir():
        print(f"desk activate: {plateforme_dir} is absent; the install hook "
              "does not seem to have run on this root", file=sys.stderr)
        return 1

    env_chemin = root / ENV_RELATIF

    # 🔴 FIX, ROUND 1 — `desk.env` MUST ALREADY EXIST AT THIS STAGE, AND
    # ITS ABSENCE IS A REFUSAL, NEVER A SILENT CREATION. Two
    # reasons, the second being the one that settles it:
    #   1. it is the SYMPTOM of a partial installation (`plateforme/`
    #      set up, `desk.env` never written or deleted since) — a problem
    #      more serious than a mere missing file, which deserves a named refusal
    #      rather than a silent fallback;
    #   2. `add_env_variables()` (below) only APPENDS the enrolment keys:
    #      a `desk.env` recreated from nothing here would carry them without
    #      the secrets `install` draws, and the service would not start.
    #      `tests/test_desk_activate.py` tests this refusal (dedicated
    #      scenario: `plateforme/` set up, `desk.env` absent).
    if not env_chemin.is_file():
        print(f"desk activate: {env_chemin} is absent; the install hook does not "
              "seem to have laid down an environment file on this "
              "root (partial installation, or file deleted since) — "
              "nothing is created in its place", file=sys.stderr)
        return 1

    env_deja_pose = read_env_file(env_chemin)

    # 🔴 IDEMPOTENCE: an ALREADY SUCCESSFUL activation replays neither the creation
    # of the account, nor the enrolment. `vm.nom` has NO uniqueness constraint
    # (`plateforme/…/0001-schema.sql`: only `utilisateur.email` is  # policy: allow-fr - SQL table name
    # `UNIQUE`) — a second `admin:agent` on a replay would therefore create one more
    # ORPHAN VM at each call, never a refusal; and a
    # second `admin:utilisateur` with the SAME email would fail on the  # policy: allow-fr - npm script name
    # `UNIQUE` constraint of `utilisateur.email`. Without this guard, a replay  # policy: allow-fr - SQL table name
    # (retried by the engine, or relaunched by hand by an operator after a
    # first success) would therefore be either CORRUPTING (orphan VMs piling
    # up), or doomed to fail forever. Same doctrine
    # as `console/hooks/activate.py::run_steps` (`step.already_done()`):
    # an already completed step is NOTED, it is not replayed.
    #
    # ⚠️ WHAT THIS GUARD DOES NOT COVER: a failure BETWEEN the creation of the
    # account and the enrolment (account created, `AGENT_VM`/`AGENT_SECRET` never
    # written) makes a replay stumble on the already taken email — a
    # PARTIAL recovery outside the scope of this task, see the
    # report, § Reservations.
    if all(env_deja_pose.get(cle) for cle in ACTIVATE_KEYS):
        return finish(root, f"desk: {service_state}; already activated (AGENT_VM/"
                            "AGENT_SECRET already present in desk.env), account "
                            "and enrolment skipped")

    email = str(answers.get("admin_email") or "")
    mot_de_passe = str(answers.get("admin_password") or "")
    if not email or not mot_de_passe:
        print("desk activate: answers.admin_email and answers.admin_password "
              "are required and absent", file=sys.stderr)
        return 1

    # `admin:utilisateur`/`admin:agent` read their configuration (which  # policy: allow-fr - npm script name
    # database, which SQLite file…) from `process.env` — see
    # `plateforme/src/config.ts::lireConfig`. These are NOT the variables
    # of this Python process: they live in desk.env, written by
    # `install.py`, and must therefore be merged into the environment
    # passed to `npm`, otherwise the administration commands
    # would open a database different from the one the started service will
    # really serve.
    env_npm = dict(os.environ)
    env_npm.update(env_deja_pose)

    emettre({"event": "progress", "pct": 40, "msg": "Creating the administrator account"})
    _identifiant, raison = create_admin_account(plateforme_dir, email, mot_de_passe, env_npm)
    if raison:
        print(f"desk activate: account creation refused: {raison}", file=sys.stderr)
        return 1

    emettre({"event": "progress", "pct": 70, "msg": "Enrolling the agent"})
    nom_vm = os.environ.get("DESK_VM_NOM", NOM_VM_DEFAUT)
    adresse_vm = read_vm_address()
    result, raison = enroler_agent_plateforme(plateforme_dir, nom_vm, adresse_vm, env_npm)
    if raison:
        print(f"desk activate: agent enrolment refused: {raison}", file=sys.stderr)
        return 1
    vm_id, secret = result

    add_env_variables(env_chemin, dict(zip(ACTIVATE_KEYS, (vm_id, secret))))

    # 🔴 TASK 13 — A HOLE FOUND IN PRODUCTION ON AUGUST 29TH, 2026: `enroler_agent_
    # plateforme()` (hence `admin:agent`, hence `enrolerLaVm`) does
    # `INSERT INTO vm(id, nom, adresse)` WITHOUT ever passing a user —
    # `vm.utilisateur_id` stayed NULL, and  # policy: allow-fr - SQL column
    # `plateforme/src/http/routes-applications.ts` had announced it IN SO MANY WORDS since before this
    # fix: "as long as no VM is assigned, EVERY AUTHENTICATED USER
    # SEES ALL THE VMS: it is NOT an isolation" — and the
    # symptom MEASURED at the owner's was the mirror of that same cell
    # left NULL: `GET /vm` returned `{"vms":[]}` for an account that was
    # indeed created, hence an empty hub. Repaired on the running instance by hand
    # (`npm run admin:attribuer -- --email … --vm windows`); what follows is
    # what was missing so that a FRESH installation never again needs
    # that manual repair.
    #
    # 🔴 PLACEMENT: NEITHER IN THE IDEMPOTENCE SHORT-CIRCUIT ABOVE, NOR OUTSIDE
    # ANY GUARD — the two obvious traps, and neither of them works:
    #   - IN the short-circuit (which only runs ON REACTIVATION, once
    #     `AGENT_VM`/`AGENT_SECRET` are already written): the NORMAL pass —
    #     the one that runs ONLY ONCE per package, at activation — would
    #     NEVER reach it. It is exactly the hole found in
    #     production: an installation that never replays activation never
    #     catches up on its own.
    #   - OUTSIDE any guard (replayed at EACH call, short-circuit included):
    #     `admin:attribuer` IS NOT idempotent for a replay — the orchestrator
    #     refuses `vm-deja-attribuee` as soon as `utilisateur_id` is no longer NULL,  # policy: allow-fr - SQL column
    #     EVEN for reassignment to the same user
    #     (`inventaire-statique.ts::attribuer`, read ①). Replaying at each
    #     reactivation would therefore make EVERY reactivation fail after the
    #     first success, on a refusal that says nothing false but
    #     is not a failure either.
    #   It therefore lives HERE, as the CONTINUATION of the normal path — protected
    #   by THE SAME guard as the account and the enrolment just above (the
    #   short-circuit skips it just as much as them): it runs only
    #   once, in the pass that has just created that account and enrolled
    #   that agent — never in the following reactivations.
    #
    # ⚠️ WHAT THIS PLACEMENT DOES NOT COVER, SAME LIMIT AS THE IDEMPOTENCE
    # GUARD ABOVE (see its own comment): a failure HERE
    # occurs AFTER `AGENT_VM`/`AGENT_SECRET` are already written (previous
    # line) — a reactivation will therefore short-circuit from now on BEFORE
    # reaching this assignment, without ever retrying it. It is the
    # LEAST bad choice of the two possible orders: writing these two variables
    # AFTER the assignment would instead reopen, on this same failure, the REPLAY of
    # `admin:agent` — which, for its part, creates one more ORPHAN VM at each
    # call (see the idempotence guard's comment above): a
    # worse regression than the one being fixed here. An assignment missed at
    # this point stays diagnosable (the message below names the cause)
    # and repairable BY HAND through this same `npm run admin:attribuer` — it is
    # exactly how the real instance of August 29th, 2026 was repaired.
    emettre({"event": "progress", "pct": 90,
             "msg": "Assigning the VM to the administrator account"})
    _sortie_attribution, raison = assign_vm_to_user(plateforme_dir, email, vm_id, env_npm)
    if raison:
        print(f"desk activate: VM assignment refused: {raison}", file=sys.stderr)
        return 1

    return finish(root, f"desk: {service_state}; account created, agent "
                        "enrolled, VM assigned")


def finish(root: pathlib.Path, summary: str) -> int:
    """Restarts the TURN relay LAST, then reports. 0, or 1 if the relay failed.

    Last on purpose: the relay only adds paths beyond the LAN, so a relay that
    cannot start (no route, an address the machine lost) must not stop the
    agent publication, the account or the enrolment that LAN sessions need.
    It still fails the activation, loudly, naming the unit. Only on the real
    machine, like the platform's restart (see the top docstring).
    """
    if str(root) == "/":
        ok, relay_state = bring_up_relay()
        if not ok:
            print(f"desk activate: {summary}; but {relay_state}", file=sys.stderr)
            return 1
        summary = f"{summary}; {relay_state}"
    emettre({"event": "progress", "pct": 100, "msg": summary})
    emettre({"event": "done"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
