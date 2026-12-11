// The server of the Flow archive for the Designer specs: the archive state of the Flow Canvas (p.ui.0002), its archive and
// restore requests, and the tree of Alpha that hides it while it is archived; and the readers of the Explorer and of the
// confirmation the toolbar asks before archiving a Flow that is not completed.
import type { VueWrapper } from '@vue/test-utils'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { SESSION_TREES } from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { settle } from '@testkit/time/settle'

const ARCHIVED_AT = '2026-01-01'

export interface FlowArchiveServer {
  /** Another person archived the Flow: only what the server answers from now on changes. */
  archiveElsewhere: () => void
  /** Another person restored it. */
  restoreElsewhere: () => void
  /** The answer a tree read gets now (the Flow is left out of the pruned tree while it is archived). */
  treeReply: (query: Record<string, string>) => Reply
}

/**
 * Serve the archive of every Flow as one shared state, not archived at first. `completed` is the server's archive-eligibility field (`null`: left out of the answer, read as not completed). Call it after `prepareDesignerSession`.
 */
export function serveFlowArchive(completed: boolean | null = true): FlowArchiveServer {
  let archived = false
  const state = () => ({
    ok: true,
    archived,
    archived_at: archived ? ARCHIVED_AT : null,
    archived_by: archived ? 'test' : null,
    eligible: !archived,
    reason: archived ? 'already_archived' : null,
    ...(completed === null ? {} : { completed }),
  })
  const treeReply = (query: Record<string, string>): Reply => {
    const nodes = (SESSION_TREES.p as { id: string }[])
      .filter((node) => node.id !== 'p.ui.0002' || !archived || query.include_archived === 'true')
      .map((node) => (node.id === 'p.ui.0002' ? { ...node, archived_at: archived ? ARCHIVED_AT : null } : node))
    return apiFake.ok({ data: { nodes } })
  }
  apiFake.on('GET /api/v1/flows/:flow/archive', () => apiFake.ok(state()))
  apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => treeReply(request.query))
  apiFake.on('POST /api/v1/flows/:flow/archive', () => { archived = true; return apiFake.ok(state()) })
  apiFake.on('POST /api/v1/flows/:flow/restore', () => { archived = false; return apiFake.ok(state()) })
  return {
    archiveElsewhere: () => { archived = true },
    restoreElsewhere: () => { archived = false },
    treeReply,
  }
}

/** The requests that archive a Flow. */
export const archiveWrites = (): RecordedRequest[] =>
  apiFake.requests.filter((request) => request.method === 'POST' && request.path.endsWith('/archive'))

/** The labels of the rows the Project Explorer shows. */
export const explorerLabels = (w: VueWrapper): string[] =>
  w.findAll('[data-test="project-explorer-label"]').map((label) => label.text())

/** What the confirmation before archiving an uncompleted Flow shows now (`shown: false` while it is closed). */
export function archiveConfirm() {
  const surface = document.body.querySelector('.ui-confirm-surface')
  return {
    shown: surface !== null,
    title: surface?.querySelector('.ui-confirm-title')?.textContent ?? null,
    message: surface?.querySelector('.ui-confirm-message')?.textContent ?? null,
    buttons: [...(surface?.querySelectorAll('.ui-confirm-actions button') ?? [])].map((button) => button.textContent?.trim() ?? ''),
  }
}

/** Press a button of that confirmation. */
export async function pressArchiveConfirm(which: 'cancel' | 'confirm'): Promise<void> {
  const buttons = document.body.querySelectorAll<HTMLButtonElement>('.ui-confirm-surface .ui-confirm-actions button')
  const button = buttons[which === 'cancel' ? 0 : 1]
  if (!button) throw new Error('the archive confirmation is not shown')
  button.click()
  await settle(8)
}
