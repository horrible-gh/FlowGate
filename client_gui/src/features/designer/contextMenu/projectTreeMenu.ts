// ① project tree menu: project / group / Flow (D ①). Snapshot +
// availability + connected commands in, items and requests out. Flow Delete requests the existing
// dispose (DC) only; the part has no permanent-delete command.
// the Group menu ends with Archive Group (Restore Group for an archived Group) — a display-only archive
// of the Group, independent of the Flow archive. Shown only where the host connects it; never offered for the
// "All" bucket of Flows without a Group (`groupArchivable: false`).
// then Delete Group (danger), a single line — the item name only, no hint line under it
// (v02test.0027 0005-T removed the Flow-count / deletable·Unavailable explanation). It stays enabled whatever the Flow count: a Group
// with Flows opens the refusal window (with Archive instead), and the server's answer is always the final word. Never for the
// "All" bucket.

import { action as a, makeMenu, separator as s } from './model'
import type { PartInput, ProjectTarget } from './types'
export interface ProjectAvailability { readonly currentProject: boolean; readonly newGroupElsewhere?: boolean; readonly disposed?: boolean; readonly gitEnabled?: boolean; readonly archived?: boolean; readonly archiveEligible?: boolean; readonly archiveBusy?: boolean; readonly archiveReason?: string; readonly groupArchived?: boolean; readonly groupArchivable?: boolean; readonly groupArchiveBusy?: boolean }
/** The "All" bucket of Flows without a Group (server tree node `module:{project}:none`): not a Group of its own. */
export const isUngroupedBucket = (target: { readonly projectId: string; readonly groupId: string }) =>
  target.groupId === `module:${target.projectId}:none`
// Project Information / Group Information are gone — no screen stood behind them, so they were always off (Not implemented).
// `currentProject` gates only the Project root's New group; Group / Flow rows act on their own Project.
export function projectTreeMenu({ target, available: v, connected }: PartInput<ProjectTarget, ProjectAvailability>) {
  const groupArchive = v.groupArchivable === false ? [] : [s('group-archive'), a(v.groupArchived ? 'group.restore' : 'group.archive', v.groupArchived ? 'groupRestore' : 'groupArchive', '▣', !!v.groupArchiveBusy)]
  // a Flow Archive that is off says why — the toolbar's text (`archiveReason`); Restore and an enabled item stay as they were.
  const archiveOff = !!v.archiveBusy || (!v.archived && !v.archiveEligible)
  const flowArchive = { ...a(v.archived ? 'flow.restore' : 'flow.archive', v.archived ? 'restore' : 'archive', '▣', archiveOff),
    ...(archiveOff && !v.archived && v.archiveReason ? { tooltip: v.archiveReason } : {}) }
  const groupDelete = v.groupArchivable === false ? []
    : [s('group-delete'), a('group.delete', 'groupDelete', '×', false, true)]
  // a root of another open Project makes its New group there.
  const newGroupOff = !v.currentProject && !v.newGroupElsewhere
  // a Group's base branch: only in a Project known to use Git (not while that is unread or its read failed), and
  // never on the bucket of Flows without a Group.
  const groupBase = target.kind === 'group' && v.gitEnabled === true && !isUngroupedBucket(target)
    ? [a('group.baseBranch', 'baseBranch', '⑂')] : []
  const items = target.kind === 'project'
    ? target.more
      ? [a('project.newGroup', 'newGroup', '＋', newGroupOff), a('project.refresh', 'refresh', '↻'), a('project.close', 'closeProject', '×')]
      : [a('project.newGroup', 'newGroup', '＋', newGroupOff)]
    : target.kind === 'group'
      ? [a('group.newFlow', 'newFlow', '＋'), s('group-rename'), a('group.rename', 'rename', '✎'), ...groupBase, ...groupArchive, ...groupDelete]
      : [a('flow.rename', 'rename', '✎', !!v.disposed || !!v.archived), ...(v.gitEnabled === false ? [] : [a('flow.baseBranch', 'baseBranch', '⑂', !!v.archived)]), s('flow-archive'), flowArchive, s('flow-delete'), a('flow.delete', 'delete', '×', !!v.disposed || !!v.archived, true)]
  // flow.delete requests the existing DC workflow; it never performs permanent deletion.
  return makeMenu(target, items, connected)
}

