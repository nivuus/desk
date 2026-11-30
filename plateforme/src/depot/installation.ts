// The `installation` repository: the request, its progress, and its outcome.
//
// 🔴 THE CLOCK IS A PARAMETER, never read here. 🔴 NO LITERAL VALUE
// in the SQL. Same rules as its four neighbours, and for the same reasons.
//
// 🔴 THIS MODULE DECIDES NO OUTCOME. The verdict is computed by
// `agent/src/apps/installation/verdict.rs`, PURE, on the VM: it is the one that
// knows the count of applications that appeared during the window, and it alone.
// Here we write what the agent reports.
//
// 🔴 AND THE EXIT CODE IS NOT INTERPRETED HERE EITHER. `msiexec` returns
// 3010 for a success that asks for a restart, and many installers
// return 0 after a cancellation: a `reussie BOOLEAN` column derived from the
// code would be wrong in both directions. The code is REPORTED, next to
// the outcome.

import { randomUUID } from 'node:crypto';
import type { Pilote } from '../base/pilote';

/// The state of the ROW, distinct from the outcome.
///
/// 🔴 IT IS WHAT GOVERNS RE-EMISSION: the platform stops pushing
/// the order as soon as the state is no longer `en_attente`. It is the FIRST of the two
/// belts against a double execution; the second is the marker on the
/// disk of the VM, and it protects against the case where the first has lost its database.
export type EtatInstallation = 'en_attente' | 'en_cours' | 'terminee';

export interface LigneInstallation {
    id: string;
    vm_id: string;
    televersement_id: string;
    demandee_a: number;
    etat: EtatInstallation;
    /// `transfert` | `execution` | `reconciliation`, or the empty string as long as
    /// nothing has started. ⚠️ `empreinte` is NOT a phase of this channel: it
    /// takes place in the browser.
    phase: string;
    octets_faits: number;
    /// Is zero in the `execution` phase, where there is nothing to total.
    octets_total: number;
    ecoule_ms: number;
    /// 🔴 `null` = THE CODE COULD NOT BE COLLECTED, and that is a fact distinct
    /// from any integer code. A `-1` sentinel would conflate them.
    code_sortie: number | null;
    issue: string | null;
    motif: string | null;
    journal: string | null;
    /// ⚠️ An integer and not a boolean: SQLite has no boolean type, and
    /// it is the convention of the rest of the schema.
    journal_tronque: number;
    terminee_a: number | null;
    maj_a: number;
}

export async function create(
    p: Pilote,
    entree: { vmId: string; televersementId: string },
    maintenant: number,
): Promise<LigneInstallation> {
    const ligne: LigneInstallation = {
        id: randomUUID(),
        vm_id: entree.vmId,
        televersement_id: entree.televersementId,
        demandee_a: maintenant,
        etat: 'en_attente',
        phase: '',
        octets_faits: 0,
        octets_total: 0,
        ecoule_ms: 0,
        code_sortie: null,
        issue: null,
        motif: null,
        journal: null,
        journal_tronque: 0,
        terminee_a: null,
        maj_a: maintenant,
    };
    await p.executer(
        'INSERT INTO installation(id,vm_id,televersement_id,demandee_a,etat,phase,octets_faits,'
            + 'octets_total,ecoule_ms,code_sortie,issue,motif,journal,journal_tronque,terminee_a,maj_a)'
            + ' VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        [
            ligne.id, ligne.vm_id, ligne.televersement_id, ligne.demandee_a, ligne.etat,
            ligne.phase, ligne.octets_faits, ligne.octets_total, ligne.ecoule_ms,
            ligne.code_sortie, ligne.issue, ligne.motif, ligne.journal,
            ligne.journal_tronque, ligne.terminee_a, ligne.maj_a,
        ],
    );
    return ligne;
}

const COLUMNS =
    'id, vm_id, televersement_id, demandee_a, etat, phase, octets_faits, octets_total,'
    + ' ecoule_ms, code_sortie, issue, motif, journal, journal_tronque, terminee_a, maj_a';

export async function lireParId(
    p: Pilote,
    id: string,
): Promise<LigneInstallation | undefined> {
    const lignes = await p.interroger<LigneInstallation>(
        `SELECT ${COLUMNS} FROM installation WHERE id = ?`,
        [id],
    );
    return lignes[0];
}

/// The installations a VM has yet to receive.
///
/// ⚠️ IT WAS THE QUERY OF THE RE-EMISSION ON ENROLMENT, and no longer is:
/// `lireNonTermineesPourVm` below replaced it (audit 2026-11-16, D2), because
/// re-sending only these rows lost every `en_cours` whose `termine` was lost.
/// What follows explains why a re-emission exists at all. A WebSocket `push` has
/// NO delivery guarantee: without this re-emission, an order sent during
/// an outage would be lost WITHOUT END. It is the same safety net as the
/// `complet = true` of the catalogue, and the G1 acceptance run saw it work on the
/// real path.
export async function lireEnAttentePourVm(
    p: Pilote,
    vmId: string,
): Promise<LigneInstallation[]> {
    return p.interroger<LigneInstallation>(
        `SELECT ${COLUMNS} FROM installation WHERE vm_id = ? AND etat = ? ORDER BY demandee_a`,
        [vmId, 'en_attente'],
    );
}

/// The installations of a VM that are NOT finished — `en_attente` AND `en_cours`.
///
/// 🔴 IT IS WHAT THE ENROLMENT RE-SENDS (audit 2026-11-16, D2). Re-sending only
/// the `en_attente` rows left an installation `en_cours` FOREVER as soon as its
/// `termine` was lost — agent restarted, network cut while the installer ran,
/// write failed: nothing ever asked the agent again, and the agent only reports
/// the outcome it holds on disk when it receives the order again. Re-sending an
/// `en_cours` order cannot run an installer twice: the agent handles orders one
/// at a time, and its `.commence`/`.termine` markers answer a known
/// installation without executing it (`agent/src/apps/installation/fil.rs`).
export async function lireNonTermineesPourVm(
    p: Pilote,
    vmId: string,
): Promise<LigneInstallation[]> {
    return p.interroger<LigneInstallation>(
        `SELECT ${COLUMNS} FROM installation WHERE vm_id = ? AND etat <> ? ORDER BY demandee_a`,
        [vmId, 'terminee'],
    );
}

/// Records a progress reported by the agent.
///
/// ⚠️ IT MOVES THE STATE TO `en_cours`, AND THAT IS WHAT STOPS THE
/// RE-EMISSION. Without this move, the platform would replay the order at the next
/// enrolment while the installer is already running — and the agent would have to
/// defend itself alone, through its disk marker.
///
/// 🔴 `AND vm_id = ?` SCOPES THE WRITE TO THE VM THAT REPORTS: the caller passes
/// the VM its socket's enrolment proved, so that an agent can only write the
/// installations of its own VM.
export async function avancer(
    p: Pilote,
    vmId: string,
    id: string,
    avancement: { phase: string; octetsFaits: number; octetsTotal: number; ecouleMs: number },
    maintenant: number,
): Promise<void> {
    await p.executer(
        'UPDATE installation SET etat = ?, phase = ?, octets_faits = ?, octets_total = ?,'
            + ' ecoule_ms = ?, maj_a = ? WHERE id = ? AND vm_id = ? AND etat <> ?',
        [
            'en_cours', avancement.phase, avancement.octetsFaits, avancement.octetsTotal,
            avancement.ecouleMs, maintenant, id, vmId, 'terminee',
        ],
    );
}

/// ⚠️ `AND etat <> 'terminee'` ON BOTH WRITES, and it is not a
/// stylistic precaution: the platform RE-EMITS, so an agent can report
/// twice. Without this guard, a late progress would overwrite an outcome already
/// set and a finished installation would become "in progress" again — that is,
/// the re-emission would start over. `AND vm_id = ?`: same scoping as `avancer`.
export async function terminer(
    p: Pilote,
    vmId: string,
    id: string,
    issue: {
        issue: string;
        motif: string | null;
        codeSortie: number | null;
        journal: string;
        journalTronque: boolean;
    },
    maintenant: number,
): Promise<void> {
    await p.executer(
        'UPDATE installation SET etat = ?, issue = ?, motif = ?, code_sortie = ?, journal = ?,'
            + ' journal_tronque = ?, terminee_a = ?, maj_a = ? WHERE id = ? AND vm_id = ? AND etat <> ?',
        [
            'terminee', issue.issue, issue.motif, issue.codeSortie, issue.journal,
            issue.journalTronque ? 1 : 0, maintenant, maintenant, id, vmId, 'terminee',
        ],
    );
}
