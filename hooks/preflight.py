#!/usr/bin/env python3
"""The install hook's PRE-FLIGHT: everything missing is said before a secret is written.

Extracted VERBATIM from `hooks/install.py` on 1 December 2026, in a DEDICATED
commit and BEFORE any addition: `install.py` was at 497 lines out of 500 and
the next change adds a check to this pre-flight (the group the native coturn
daemon reads its configuration through). Same convention as `commun.py` and
`installed_files.py`: this module IS NOT a hook runnable on its own;
`install.py` imports it, and Python puts the launched script's directory
(`hooks/`) at the head of `sys.path`.
"""
import pathlib

from installed_files import RelayGroupMissing, relay_group_gid


# --- The PRE-FLIGHT: everything missing is said BEFORE a secret is written --
#
# 🔴 IMPORTANT FINDING OF THE FINAL BRANCH REVIEW (30 August 2026), SHOWN BY
# EXECUTION. `client/dist/` and `plateforme/node_modules/` are BOTH
# gitignored: a freshly cloned repository, or one packaged by a chain that
# never ran `npm install` nor `npm run build`, carries neither. Yet the
# copy of `client/dist` came BEFORE the `tsx` guard, so this hook
# gave a PYTHON TRACEBACK (`FileNotFoundError` raised from
# `shutil.copytree`) where it knows how to write a sentence everywhere else — and
# it gave it AFTER having already written `desk.env` WITH ITS TWO FRESHLY
# DRAWN SECRETS. An aborted `install` therefore left an orphan secrets
# file, which minor #9 ("a replayed install silently reforges the secret")
# half described without seeing that half.
#
# 🔴 THE PRE-FLIGHT ENUMERATES, IT DOES NOT STOP AT THE FIRST GAP. An operator
# who is told "`client/dist` is missing", builds it, and is then told
# "`node_modules` is missing" has paid two round trips where one
# was enough. It returns the WHOLE list.
#
# ⚠️ THIS PRE-FLIGHT DOES NOT REPLACE THE AFTER-COPY GUARDS (`proto/ts/
# plateforme.ts` found, `node_modules/.bin/tsx` found): those
# prove that the COPY succeeded, this one that the SOURCE exists. The two
# can fail independently — a partial copy on a full disk
# only shows up through the latter.

def raisons_de_pre_vol(racine_source: pathlib.Path, prefixe_node) -> list:
    """The (possibly empty) list of reasons to refuse BEFORE writing.

    `prefixe_node` is the resolved Node prefix, or None; its own failure
    reason is passed through `raison_node` in `main()`.
    """
    raisons = []
    exigences = [
        (racine_source / "plateforme" / "node_modules" / ".bin" / "tsx",
         "`npm start` means `tsx src/index.ts` (plateforme/package.json): "
         "run `npm install` in plateforme/ before packaging or "
         "installing this repository"),
        (racine_source / "client" / "dist",
         "the platform itself serves the built page (PLATEFORME_PAGE): "
         "run `npm run build` in client/ before packaging or "
         "installing this repository — this directory is gitignored, a fresh clone "
         "never carries it"),
        (racine_source / "proto" / "ts" / "plateforme.ts",
         "plateforme/src imports `../../../proto/ts/…` at run time: without "
         "these sources, `npm start` fails with ERR_MODULE_NOT_FOUND"),
    ]
    for chemin, pourquoi in exigences:
        if not chemin.exists():
            raisons.append(f"{chemin} is absent — {pourquoi}")
    if prefixe_node is None:
        raisons.append("no Node runtime to drop (see the reason "
                       "above)")
    return raisons


def raisons_relais(root: pathlib.Path) -> list:
    """The reason to refuse because coturn's daemon group is missing, if any.

    Checked here, before `desk.env` is written, rather than only where
    `turnserver.conf` is written at the very end of the hook: by then the
    secrets are drawn and the tree is copied. See
    `installed_files.relay_group_gid` for why the group is required.
    """
    try:
        relay_group_gid(pathlib.Path(root) / "etc")
    except RelayGroupMissing as exc:
        return [str(exc)]
    return []
