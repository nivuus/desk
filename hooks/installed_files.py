#!/usr/bin/env python3
"""The configuration files that `install` LAYS DOWN, and the secrets it draws.

Extracted from `hooks/install.py` on 30 August 2026, in a DEDICATED commit and
BEFORE any addition — never by compressing afterwards. Reason: the final branch
review requires two more guards of `install.py` (a pre-flight that refuses
before a secret is written, and the drop of the Node runtime), and the file
was at 454 lines out of 500. This repository paid twelve times for retroactive
compression; the rule is "EXTRACT, NEVER COMPRESS, in a task
dedicated to it BEFORE the one that adds".

Like `hooks/commun.py`, `hooks/depot_arbre.py` and `hooks/env_file.py`, this module
IS NOT a hook runnable on its own (no `--phase`, no stdin JSON):
`hooks/install.py` imports it, and Python automatically adds the directory
of the LAUNCHED script (`hooks/`) at the head of `sys.path`, so the import resolves without
any extra manipulation.

⚠️ VERBATIM EXTRACTION: the three functions and the constant below are
moved WITHOUT A SINGLE BEHAVIOUR CHANGE — their docstrings, which
carry the reason for each choice (the atomic 0600 mode, the extrapolated coturn
format), travel with them. Only the deictics "above" /
"this file" that pointed to `install.py` were renamed so as not to
lie in their new location.
"""
import pathlib
import secrets

from atomic_file import replace_file
from turn_peers import peer_restriction_lines

# The standard TURN port, written as `listening-port` into turnserver.conf —
# the only value that makes the URL announced to clients (TURN_URL) match
# the port coturn actually listens on.
PORT_TURN = 3478


def write_secret() -> str:
    """Draws a FRESH random secret — never asked for, never constant.

    The word "FRESH" is deliberate: this function, on its own, draws a
    NEW secret on EVERY call, without exception — that is the behaviour
    wanted the very first time a secret is needed (none exists
    yet to reuse). `secrets.token_hex(32)` returns 64 hexadecimal
    characters, well above the minimum of 32 that
    `MIN_SECRET_LENGTH` demands.

    🔴 THIS FUNCTION ALONE DOES NOT CARRY THE INVARIANT "drawn only once,
    never recomputed" — an earlier docstring claimed it HERE, wrongly
    (real bug, found and fixed on 2026-09-08: `install.py` called this
    function unconditionally on every run, so two installations on
    the same root drew two DIFFERENT secrets — `PLATEFORME_SECRET_JETON`
    included — and silently invalidated all sessions as well as
    coturn authentication on every install REPLAY, exactly the
    path the update of this plan takes). `PLATEFORME_SECRET_JETON` has
    moreover NO default on the product side
    (`plateforme/src/config.ts::lireConfig`): that is precisely why a
    secret that changes on every hook run is a defect, never a
    feature.

    The invariant is now carried by the CALLER, never by this
    function: `install.py` must first try `lire_secret_persiste()` on
    the `desk.env` already in place at the TARGET root, and call
    `write_secret()` only if nothing there is reusable.
    """
    return secrets.token_hex(32)


def lire_secret_persiste(chemin_env: pathlib.Path, cle: str) -> str | None:
    """Reads back a secret already written by an earlier installation of `desk.env`.

    It is THIS function, called by `install.py` BEFORE `write_secret()`,
    that really carries the invariant "drawn only once, never
    recomputed" that the `write_secret` docstring described without
    enforcing it (bug fixed on 2026-09-08 — see its own docstring).

    Three cases are treated as "nothing to reuse", never as an
    error that would make the install fail for a reason unrelated to
    the installation itself — in ALL three, `return None`,
    silently:
      - `chemin_env` does not exist (first install on this root);
      - `chemin_env` vanished BETWEEN the existence test and the read — a
        real race, but one that comes back to the same case as above: nothing to
        read, never a failure to report;
      - `cle` is present but its value is empty, or made only of
        spaces (a truncated or hand-edited file), or `chemin_env`
        exists without carrying `cle` (an earlier installation of a version
        that did not write this key yet).

    🔴 A FOURTH CASE IS DELIBERATELY *EXCLUDED* FROM THIS LIST, AND THAT IS
    THE POINT OF THIS FIX (2026-09-08, review): `chemin_env` EXISTS but
    can NOT be read — permissions skewed by a partial migration,
    disk error, anything that is not "the file is simply not
    there". An `except OSError` that swallowed THAT case too would redo
    EXACTLY the bug this module fixes, through a narrower door:
    a `desk.env` present but momentarily unreadable would draw a
    NEW secret SILENTLY — the same silent rotation as the original bug,
    just triggered differently. This function therefore does NOT swallow it:
    only `FileNotFoundError` (the TOCTOU race above) is caught;
    any OTHER `OSError` (`PermissionError`, a disk error, …) propagates
    to the caller as is. `install.py` catches it in turn and
    REFUSES the installation rather than drawing a hallucinated secret — see
    its own comment at the call site.
    """
    if not chemin_env.is_file():
        return None
    try:
        contenu = chemin_env.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    for ligne in contenu.splitlines():
        ligne = ligne.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle_ligne, _, value = ligne.partition("=")
        if cle_ligne.strip() != cle:
            continue
        value = value.strip()
        return value or None
    return None


def write_env(chemin: pathlib.Path, values: dict) -> None:
    """Writes `chemin` as KEY=VALUE, one per line, owner-only (0600).

    The file holds `PLATEFORME_SECRET_JETON` in plain text. It is REPLACED
    atomically by `atomic_file.replace_file` (see its docstring): the path
    always holds either the complete previous file or the complete new one,
    the content is never readable by "other" at any instant, and the final
    mode is 0600 whatever the mode of the file it replaces — `O_CREAT`'s
    mode, used here before, only applied to a NEW file.
    """
    corps = "\n".join(f"{cle}={value}" for cle, value in values.items()) + "\n"
    replace_file(chemin, corps, 0o600)


def write_turnserver_conf(chemin: pathlib.Path, turn_ecoute: str,
                            turn_relais: str, secret: str,
                            vm_address: str) -> None:
    """Lays down the native configuration of the Debian `coturn` package.

    The directive names and their syntax were checked against the coturn
    4.6.1 sources, the version Debian trixie ships (4.6.1-2), and the file is
    RUN by that coturn in `scripts/prove-native-coturn.sh` (2026-12-01): no
    configuration complaint, listener and relay on the written addresses,
    an allocation with `ice.ts` credentials relays to the allowed peer, a
    denied private peer gets 403, a wrong credential gets nothing.

    The relay's peers are confined by `turn_peers.peer_restriction_lines`:
    every non-public destination and the relay's own addresses are denied,
    and only `vm_address` — the controlled machine (`commun.
    read_vm_address`) — is allowed back. An invalid `vm_address` raises
    `ValueError` BEFORE anything is written: coturn would skip the entry it
    cannot parse and start anyway.

    Nothing here starts coturn. The Debian package, which the manifest's
    `apt:` list installs, enables and starts `coturn.service` at
    installation, and that unit (read in 4.6.1-2: `User=turnserver`,
    `Type=notify`, `ExecStart=/usr/bin/turnserver -c /etc/turnserver.conf
    --pidfile=`) has no `EnvironmentFile`: `/etc/default/coturn` and its
    TURNSERVER_ENABLED are only read by the SysV init script, irrelevant on
    systemd. `activate` restarts the unit so it reads the file just laid
    (`service_start.bring_up_relay`).

    🔴 An unreadable file is not a refusal: coturn logs "Cannot find config
    file" and starts on its DEFAULTS — every interface, and in the
    scripts/prove-native-coturn.sh run against the previous 0600 root:root
    file, it relayed to a private peer this file denies. Hence the required
    group below, never a silent 0600.
    """
    restrictions = "\n".join(
        peer_restriction_lines(vm_address, (turn_ecoute, turn_relais)))
    corps = f"""# turnserver.conf — laid down by the install hook of the desk package.
# Run by the real coturn 4.6.1 of Debian trixie: scripts/prove-native-coturn.sh.
listening-port={PORT_TURN}
listening-ip={turn_ecoute}
relay-ip={turn_relais}
min-port=49160
max-port=49200
fingerprint
use-auth-secret
static-auth-secret={secret}
realm=nivuus
no-tls
no-dtls
no-cli
log-file=stdout
# Peers: every non-public destination and the relay's own addresses are
# denied; only the controlled machine is allowed (hooks/turn_peers.py).
{restrictions}
"""
    # This file holds `static-auth-secret` in plain text: replaced atomically
    # like `write_env`, never readable by "other", and readable by the coturn
    # daemon through its group (see `relay_group_gid`).
    replace_file(chemin, corps, 0o640, relay_group_gid(chemin.parent))


# The group the Debian `coturn` package runs its daemon under, and through
# which it reads `/etc/turnserver.conf`.
RELAY_GROUP = "turnserver"


class RelayGroupMissing(RuntimeError):
    """The coturn daemon's group does not exist on the target root."""


def relay_group_gid(etc_dir: pathlib.Path) -> int:
    """The gid of `turnserver` in `<etc_dir>/group`, or RelayGroupMissing.

    The Debian `coturn` package (4.6.1-2, trixie) creates the system group
    `turnserver` in its postinst, registers `dpkg-statoverride root
    turnserver 640 /etc/turnserver.conf`, and its unit runs the daemon as
    `User=turnserver`/`Group=turnserver` (read in the installed package,
    2026-12-01). The daemon therefore reads its configuration through the
    GROUP read bit: the file must be `root:turnserver 0640`, the very
    override dpkg itself applies.

    It used to be `0600 root:root` whenever the existing file did not
    already grant group read — always on a host where coturn was installed
    after desk had laid the file, and on every fresh root. The daemon could
    not read it, and nothing said so. The group is now required: the
    manifest declares `apt: [coturn]` and the installer installs declared
    apt packages BEFORE any install hook runs (install engine and `nivuus
    update` alike), so a missing group means coturn is not installed on this
    root, and writing a file its daemon cannot read would only hide that.

    The group database is read from the TARGET root (`etc_dir` is the
    directory that holds `turnserver.conf`, i.e. `<root>/etc`), never through
    `grp`, which reads the running system's: under `--root` they differ.
    """
    path = pathlib.Path(etc_dir) / "group"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        lines = []
    for line in lines:
        fields = line.split(":")
        if len(fields) >= 3 and fields[0] == RELAY_GROUP:
            try:
                return int(fields[2])
            except ValueError:
                raise RelayGroupMissing(
                    f"{path}: the gid of group {RELAY_GROUP!r} is not a "
                    f"number ({fields[2]!r})") from None
    raise RelayGroupMissing(
        f"group {RELAY_GROUP!r} is absent from {path}: the Debian coturn "
        "package, declared in this package's manifest (apt: [coturn]), is "
        "not installed on this root, and its daemon could not read "
        "turnserver.conf. Install it (`apt-get install coturn`) and replay "
        "the install")
