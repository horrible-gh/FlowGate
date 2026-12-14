import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import {
  FLOW_A, FLOW_B, badges, defaultChanges, expand, holdChanges, mountExplorer, requestsTo, row, rowPaths, serveExplorer,
  type ExplorerServer,
} from '@testkit/seed/features/files/explorerServer'
import { settle } from '@testkit/time/settle'

let server: ExplorerServer
beforeEach(() => {
  server = serveExplorer()
})

describe('Designer File Explorer — Changed against the configured project Base', () => {
  it.each(['v0.2', 'main', 'release/2026'])('lists commits + worktree changes against Base %s, never the group work base', async (base) => {
    server.base = base
    const w = await mountExplorer()
    const changeRequests = requestsTo('/changes')
    expect(changeRequests).toHaveLength(1)
    expect(changeRequests[0].query).toEqual({ base })
    // a confirmed Base is not spelled out on screen, only as the tooltip.
    expect(w.find('[data-test="dfx-base-label"]').exists()).toBe(false)
    expect(w.get('[data-test="dfx-filter-changed"]').attributes('title')).toBe(`Base ${base} 대비`)
    expect(w.get('[data-test="dfx-changed-count"]').text()).toBe('3')

    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    // Only changed paths and their ancestors; the deletion the Flow already committed is
    // kept as a virtual row even though it is no longer in the HEAD tree.
    expect(rowPaths(w)).toEqual(['docs', 'src'])
    expect(row(w, 'src').get('[data-test="dfx-folder-changed"]').text()).toBe('2')
    await expand(w, 'src')
    await expand(w, 'docs')
    expect(rowPaths(w)).toEqual(['docs', 'docs/old.md', 'src', 'src/app.ts', 'src/new.ts'])
    expect(badges(w)).toEqual(['D', 'M', 'A'])

    // A deleted file cannot be opened, but its diff can — with the Base the list used.
    await row(w, 'docs/old.md').trigger('dblclick')
    expect(w.emitted('open')).toBeUndefined()
    await row(w, 'docs/old.md').get('[data-test="dfx-open-diff"]').trigger('click')
    expect(w.emitted('open-diff')![0][0]).toMatchObject({ status: 'D', baseBranch: base, groupId: FLOW_A.groupId })
  })

  it('shows the same Base-relative badges in the All view', async () => {
    const w = await mountExplorer()
    await expand(w, 'src')
    expect(row(w, 'src/app.ts').get('[data-test="dfx-status"]').text()).toBe('M')
    expect(row(w, 'src/util.ts').find('[data-test="dfx-status"]').exists()).toBe(false)
  })

  it('rejects an answer computed against another branch (a server that ignores base)', async () => {
    server.base = 'main'
    server.changes = () => ({ base_branch: 'v0.2', changes: [{ path: 'src/app.ts', status: 'M' }] })
    const w = await mountExplorer()
    await expand(w, 'src')
    expect(badges(w)).toEqual([])
    expect(w.find('[data-test="dfx-changed-count"]').exists()).toBe(false)
    expect(w.get('[data-test="dfx-changed-unknown"]').text()).toBe('?')
    expect(w.get('[data-test="dfx-base-label"]').text()).toBe('Base 미확정')
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    const unresolved = w.get('[data-test="dfx-base-unresolved"]').text()
    expect(unresolved).toContain('main')
    expect(unresolved).toContain('v0.2')
    expect(w.find('[role="tree"]').exists()).toBe(false)
  })

  it('treats an answer that does not name its Base as unresolved', async () => {
    server.changes = () => ({ base_branch: null, changes: [{ path: 'src/app.ts', status: 'M' }] })
    const w = await mountExplorer()
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-base-unresolved"]').text()).toContain('어떤 Base branch와 비교했는지')
    expect(badges(w)).toEqual([])
  })

  it.each([null, '', '   '])('does not ask for changes when the project has no Base (%j) — not even the server main fallback', async (base) => {
    server.base = base
    const w = await mountExplorer()
    expect(requestsTo('/changes')).toHaveLength(0)
    expect(w.get('[data-test="dfx-base-label"]').text()).toBe('Base 미확정')
    expect(badges(w)).toEqual([])
    expect(w.find('[data-test="dfx-changed-count"]').exists()).toBe(false)
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-base-unresolved"]').text()).toContain('Base branch가 설정되어 있지 않습니다')
  })

  it('does not compare when the server cannot say whether its Base is configured', async () => {
    server.base = 'main'
    server.statusShape = 'legacy'
    const w = await mountExplorer()
    expect(requestsTo('/changes')).toHaveLength(0)
    expect(w.get('[data-test="dfx-base-label"]').text()).toBe('Base 미확정')
  })

  it('does not ask for changes when the project Git status cannot be read', async () => {
    server.base = 'fail'
    const w = await mountExplorer()
    expect(requestsTo('/changes')).toHaveLength(0)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-base-unresolved"]').text()).toContain('Git 상태를 읽지 못해')
  })

  it('shows a change-list failure as an error with retry, not as "no changes"', async () => {
    server.changes = () => 'fail'
    const w = await mountExplorer()
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.find('[data-test="dfx-changes-error"]').exists()).toBe(true)
    expect(w.find('[data-test="dfx-empty"]').exists()).toBe(false)
    server.changes = defaultChanges
    await w.get('[data-test="dfx-changes-error"] button').trigger('click')
    await settle(3)
    expect(rowPaths(w)).toEqual(['docs', 'src'])
  })

  it('opens nothing while the change list failed, then opens the diff a changed file needs once it answers', async () => {
    server.changes = () => 'fail'
    const w = await mountExplorer()
    await expand(w, 'src')
    // Without the comparison the row has no badge, which does not make it unchanged.
    expect(row(w, 'src/app.ts').find('[data-test="dfx-status"]').exists()).toBe(false)
    await row(w, 'src/app.ts').trigger('dblclick')
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')).toBeUndefined()
    expect(w.get('[data-test="dfx-open-unconfirmed"]').text()).toContain('app.ts')
    server.changes = defaultChanges
    await w.get('[data-test="dfx-open-retry"]').trigger('click')
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')![0][0]).toMatchObject({ status: 'M', baseBranch: 'v0.2' })
    expect(w.find('[data-test="dfx-open-unconfirmed"]').exists()).toBe(false)
  })

  it('holds an open asked before the change list answers and runs it on the answer', async () => {
    const held = holdChanges(server)
    const w = await mountExplorer()
    await expand(w, 'src')
    await row(w, 'src/new.ts').trigger('keydown', { key: 'Enter' })
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')).toBeUndefined()
    held.release()
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')![0][0]).toMatchObject({ status: 'A', baseBranch: 'v0.2' })
  })

  it('says so when nothing changed against the Base', async () => {
    server.changes = (base) => ({ base_branch: base ?? null, changes: [] })
    const w = await mountExplorer()
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-empty"]').text()).toBe('변경된 파일이 없습니다.')
  })
})

describe('Designer File Explorer — readonly / permission / busy protection', () => {
  async function selectIntent(w: VueWrapper) {
    await row(w, 'README.md').trigger('click')
    const all = w.emitted('select')!
    return all[all.length - 1][0] as { canMutate: boolean }
  }

  it('is writable only with a writable slot, a confirmed idle AI state and no readonly/busy prop', async () => {
    const w = await mountExplorer()
    expect((await selectIntent(w)).canMutate).toBe(true)
  })

  it.each([
    ['slot not writable', () => { server.slots = [{ group_id: FLOW_A.groupId, writable: false }] }, {}, 'readonly'],
    ['slot field missing (older server)', () => { server.slots = [{ group_id: FLOW_A.groupId }] }, {}, 'readonly'],
    ['no slot for this Flow', () => { server.slots = [] }, {}, 'readonly'],
    ['AI running on the Flow', () => { server.active = true }, {}, 'busy'],
    ['AI activity unknown', () => { server.active = 'fail' }, {}, 'readonly'],
    ['readonly prop', () => {}, { readonly: true }, 'readonly'],
    ['busy prop', () => {}, { busy: true }, 'busy'],
  ] as const)('locks mutation when %s', async (_name, arrange, props) => {
    arrange()
    const w = await mountExplorer(props)
    expect((await selectIntent(w)).canMutate).toBe(false)
  })

  it('drops the previous writable state when switching to a Flow whose status cannot be read', async () => {
    const w = await mountExplorer()
    expect((await selectIntent(w)).canMutate).toBe(true)
    server.base = 'fail'
    await w.setProps({ flow: FLOW_B })
    await settle(3)
    expect(rowPaths(w)).toEqual(['lib'])
    await row(w, 'lib').trigger('click')
    await row(w, 'lib/search.ts').trigger('click')
    const all = w.emitted('select')!
    expect((all[all.length - 1][0] as { canMutate: boolean }).canMutate).toBe(false)
  })

  it('drops write access when a refresh of the same Flow cannot confirm it', async () => {
    const w = await mountExplorer()
    expect((await selectIntent(w)).canMutate).toBe(true)
    server.base = 'fail'
    await w.get('[data-test="dfx-refresh"]').trigger('click')
    await settle(3)
    expect((await selectIntent(w)).canMutate).toBe(false)
  })
})
