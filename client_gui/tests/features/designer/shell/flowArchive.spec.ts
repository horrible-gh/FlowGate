import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { byTest } from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  archiveConfirm,
  archiveWrites,
  explorerLabels,
  pressArchiveConfirm,
  serveFlowArchive,
  type FlowArchiveServer,
} from '@testkit/seed/features/designer/shell/flowArchiveServer'
import {
  enterDesigner,
  flowIdsOf,
  prepareDesignerSession,
  rowOf,
  seedSession,
  sessionTab,
  storedSession,
  tabIds,
} from '@testkit/seed/features/designer/shell/designerSessionScreen'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const CANVAS_TAB = { tabs: [sessionTab('p.ui.0002', 'Canvas')], activeFlowId: 'p.ui.0002' }
const ARCHIVE_PATH = '/api/v1/flows/p.ui.0002/archive'
const CONFIRM_MESSAGE = '완료되지 않은 플로우입니다. 아카이브할까요? 우클릭 → 복원으로 되돌릴 수 있습니다.'

let archive: FlowArchiveServer
let frames: ProjectEventFrames

beforeEach(() => {
  prepareDesignerSession()
  frames = projectEventFrames()
  archive = serveFlowArchive(true)
})

// The archive mark on the Flow tab: shown while the server says the Flow is archived.
const archivedMark = (w: VueWrapper): boolean => w.find('[data-test="designer-flow-tab-archived"]').exists()

describe('viewing an archived Flow after an F5', () => {
  it('keeps the archived tab through an F5 and restores the Flow into the normal tree', async () => {
    seedSession({ ...CANVAS_TAB, explorer: { selection: { kind: 'flow', id: 'p.ui.0002' }, expandedGroupIds: ['module:p:ui'] } })
    let wrapper = await enterDesigner()
    expect(tabIds(wrapper)).toContain('p.ui.0002')
    const button = byTest(wrapper, 'designer-tool-archive')
    expect((button.element as HTMLButtonElement).disabled).toBe(false)
    expect(archivedMark(wrapper)).toBe(false)

    await button.trigger('click')
    await settle(8)
    expect(archiveWrites().map((request) => request.path)).toEqual([ARCHIVE_PATH])
    expect(tabIds(wrapper)).toContain('p.ui.0002')
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0002'])
    expect(archivedMark(wrapper)).toBe(true)

    wrapper = await enterDesigner()
    expect(tabIds(wrapper)).toContain('p.ui.0002')
    expect(explorerLabels(wrapper)).not.toContain('Canvas')
    await byTest(wrapper, 'project-explorer-include-archived').setValue(true)
    await settle(8)
    await rowOf(wrapper, 'Canvas').trigger('contextmenu')
    await settle(8)
    const restore = document.body.querySelector<HTMLButtonElement>('[data-key="flow.restore"]')
    expect(restore).not.toBeNull()
    restore!.click()
    await settle(8)
    await byTest(wrapper, 'project-explorer-include-archived').setValue(false)
    await settle(8)

    expect(explorerLabels(wrapper)).toContain('Canvas')
    expect(tabIds(wrapper)).toEqual(['p.ui.0002']) // the restoration keeps the open tab
    expect(apiFake.requests.filter((request) => request.method === 'PUT')).toEqual([])
  })

  it('does not unlock the archived tab when a tree read started before the archiving arrives late', async () => {
    seedSession(CANVAS_TAB)
    const wrapper = await enterDesigner()
    frames.open()
    expect(archivedMark(wrapper)).toBe(false)

    // The next read of the tree with archived Flows waits, and will answer as the server did before the archiving.
    const gate = deferred<Reply>()
    const stale: { reply: Reply | null } = { reply: null }
    apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => {
      if (stale.reply === null && request.query.include_archived === 'true') {
        stale.reply = archive.treeReply(request.query)
        return { kind: 'hold', gate }
      }
      return archive.treeReply(request.query)
    })
    frames.reconnect()
    await settle(8)
    expect(stale.reply).not.toBeNull()

    await byTest(wrapper, 'designer-tool-archive').trigger('click')
    await settle(8)
    expect(archivedMark(wrapper)).toBe(true)

    gate.resolve(stale.reply!)
    await settle(8)
    expect(archivedMark(wrapper)).toBe(true)
    expect(tabIds(wrapper)).toEqual(['p.ui.0002'])
  })

  it('follows another session\'s archiving and a reconnect through the tree event', async () => {
    seedSession(CANVAS_TAB)
    const wrapper = await enterDesigner()
    frames.open()
    expect(tabIds(wrapper)).toContain('p.ui.0002')

    archive.archiveElsewhere()
    frames.emit('group_view_refresh', { groupId: 'p.ui.0002', payload: { reason: 'flow_archived' } })
    await settle(8)
    expect(tabIds(wrapper)).toContain('p.ui.0002')
    expect(flowIdsOf(storedSession().tabs)).toEqual(['p.ui.0002'])
    expect(archivedMark(wrapper)).toBe(true)

    archive.restoreElsewhere()
    frames.reconnect()
    await settle(8)
    const nodes = useProjectStore().getCachedGroupTree('p', true, true)!
    expect(nodes.some((node) => node.id === 'p.ui.0002')).toBe(true)
    expect(tabIds(wrapper)).toEqual(['p.ui.0002'])
    expect(archivedMark(wrapper)).toBe(false)
  })
})

describe('re-reading the archive state of the open Flow', () => {
  it('keeps the run buttons and the archive button on while an event re-reads the tree and the archive state', async () => {
    seedSession(CANVAS_TAB)
    const wrapper = await enterDesigner()
    frames.open()
    await settle(8)
    const runButtonsOff = () => wrapper.findAll('[data-test="designer-tool-run"]').map((b) => (b.element as HTMLButtonElement).disabled)
    const archiveOff = () => (byTest(wrapper, 'designer-tool-archive').element as HTMLButtonElement).disabled
    const before = runButtonsOff()
    expect(before.some((off) => !off)).toBe(true)
    expect(archiveOff()).toBe(false)

    const tree = deferred<Reply>()
    const held: { tree: Reply | null } = { tree: null }
    apiFake.on('GET /api/v1/projects/:project/groups/tree', (request) => {
      if (held.tree === null && request.query.include_archived === 'true') {
        held.tree = archive.treeReply(request.query)
        return { kind: 'hold', gate: tree }
      }
      return archive.treeReply(request.query)
    })
    const state = deferred<Reply>()
    apiFake.on('GET /api/v1/flows/:flow/archive', () => ({ kind: 'hold', gate: state }))
    frames.emit('group_view_refresh', { groupId: 'p.ui.0002', payload: {} })
    await settle(8)
    expect(held.tree).not.toBeNull()
    expect(runButtonsOff()).toEqual(before)
    expect(archiveOff()).toBe(false)

    tree.resolve(held.tree!)
    await settle(8)
    expect(runButtonsOff()).toEqual(before)
    expect(archiveOff()).toBe(false)

    state.resolve(apiFake.ok({ ok: true, archived: false, archived_at: null, archived_by: null, eligible: true, reason: null, completed: true }))
    await settle(8)
    expect(runButtonsOff()).toEqual(before)
    expect(archiveOff()).toBe(false)
  })
})

describe('archiving the open Flow from the toolbar', () => {
  it.each([false, null])('asks once before archiving a Flow that is not completed (completed: %s)', async (completed) => {
    archive = serveFlowArchive(completed)
    seedSession(CANVAS_TAB)
    const wrapper = await enterDesigner()
    expect(archiveConfirm().shown).toBe(false)
    const button = byTest(wrapper, 'designer-tool-archive')
    expect((button.element as HTMLButtonElement).disabled).toBe(false)

    await button.trigger('click')
    await settle(8)
    expect(archiveConfirm()).toEqual({ shown: true, title: '플로우 아카이브', message: CONFIRM_MESSAGE, buttons: ['취소', '아카이브'] })
    expect(archiveWrites()).toEqual([])

    await pressArchiveConfirm('confirm')
    expect(archiveConfirm().shown).toBe(false)
    expect(archiveWrites().map((request) => request.path)).toEqual([ARCHIVE_PATH])
    expect(archivedMark(wrapper)).toBe(true)
  })

  it('archives nothing when the confirmation is cancelled', async () => {
    archive = serveFlowArchive(false)
    seedSession(CANVAS_TAB)
    const wrapper = await enterDesigner()
    await byTest(wrapper, 'designer-tool-archive').trigger('click')
    await settle(8)
    expect(archiveConfirm().shown).toBe(true)

    await pressArchiveConfirm('cancel')
    expect(archiveConfirm().shown).toBe(false)
    expect(archiveWrites()).toEqual([])
    expect(archivedMark(wrapper)).toBe(false)
  })

  it('archives a completed Flow at once, without the confirmation', async () => {
    seedSession(CANVAS_TAB)
    const wrapper = await enterDesigner()
    await byTest(wrapper, 'designer-tool-archive').trigger('click')
    await settle(8)

    expect(archiveConfirm().shown).toBe(false)
    expect(archiveWrites().map((request) => request.path)).toEqual([ARCHIVE_PATH])
  })
})
