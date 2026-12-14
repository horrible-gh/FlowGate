import { apiFake } from '@testkit/network/apiFake'
import { developerProject, projectRow } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { describe, expect, it } from 'vitest'
import { exposed } from '@testkit/mount/exposed'
import type { FlowWorkBase } from '@/features/project'
import { GROUP, mountPanel, PROJECT, q, text, serveGitPanelRoutes } from '@testkit/seed/features/git/gitPanelScreen'
import { DesignerGitPanel } from '@/features/git'
import { mountApp } from '@testkit/mount/mountApp'
import { createGitSourceFake, gitError, gitNetworkError, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { flowWorkBase, manualMergeView, worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { clickEl, countWorktree, openGitWindowTab, worktreeEntry } from '@testkit/seed/features/git/worktreePanelScreen'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// The Flow base shown in the header and in the status pane. Both displays consume one session;
// window disposal and the existing refresh entry points are tested here.
const FLOW = { groupId: GROUP, name: 'A' }
const FLOW_B = { groupId: 'p.m.0002', name: 'B' }
const BASE = 'feature/v0.2.0'

function setup(projectBase: string | null = 'main') {
  const wt = createWorktreeSourceFake({ workBase: { workBaseRef: BASE, effectiveWorkBaseRef: BASE } })
  const fake = createGitSourceFake({ status: gitStatus({ baseBranch: projectBase }) }, { worktree: wt.source })
  return { wt, fake }
}
type Fixture = ReturnType<typeof setup>

async function render(t: Fixture, props: Record<string, unknown> = {}) {
  return mountPanel(t.fake, { flow: FLOW, ...props })
}

const tab = (name: string) => document.body.querySelector<HTMLElement>(`[data-test="git-window-tab"][data-tab="${name}"]`)
const shell = () => q('git-window')?.closest<HTMLElement>('.ui-modeless-panel') ?? null
const reads = (t: Fixture) => countWorktree(t.wt, 'loadWorkBase')

function expectBase(value: string, label = '플로우 베이스') {
  // With a Flow the header reads `flow/<no> ← <base>`; the status pane keeps the label.
  const flowLabels = ['플로우 베이스', 'Flow base', 'フローベース']
  const header = text('git-base-branch')
  if (flowLabels.includes(label)) expect(header).toMatch(/^flow\/\d+ ← /)
  expect(flowLabels.includes(label) ? header.replace(/^flow\/\d+ ← /, '') : header).toBe(flowLabels.includes(label) ? value : `${label} · ${value}`)
  expect(text('git-status-base')).toBe(value)
  expect(q('git-status-base')!.previousElementSibling?.textContent).toBe(label)
}

function expectDiscarded() {
  for (const name of ['git-worktree', 'git-window', 'git-status', 'git-status-base', 'git-status-worktree', 'git-status-target', 'git-status-state', 'git-status-changed', 'git-status-staged', 'git-status-ahead']) {
    expect(q(name), name).toBeNull()
  }
  expect(document.body.querySelector('.ui-modeless-panel')).toBeNull()
}

const refreshOf = (w: { vm: unknown }) => exposed<{ refresh(): Promise<void> }>(w).refresh()

describe('DesignerGitPanel active Flow with the effective base', () => {
  it('header and status share the effective Flow base; other status fields and targets keep their sources', async () => {
    const t = setup()
    t.wt.db.status = worktreeStatus({ branch: 'worktree-A', files: [worktreeFile('a'), worktreeFile('b', { staged: 'M' })] })
    t.wt.db.merge = manualMergeView({ aheadOfTarget: 4 })
    const w = await render(t)
    expect(text('git-work-branch')).toBe('flowgate_v02_0008')
    await openGitWindowTab('status')
    expectBase(BASE)
    expect(['git-status-worktree', 'git-status-target', 'git-status-state'].map(text)).toEqual(['worktree-A', 'v0.2 (기본)', '4개 커밋 미반영'])
    expect(['git-status-changed', 'git-status-staged', 'git-status-ahead'].map(text)).toEqual(['2', '1', '4'])
    expect(t.fake.db.status?.baseBranch).toBe('main')
    expect(t.wt.db.merge.defaultTarget).toBe('v0.2')
    expect(reads(t)).toBe(1)
    await clickEl(tab('files'))
    await clickEl(tab('status'))
    await clickEl(shell()!.querySelector<HTMLElement>('[data-modeless-action="close"]'))
    await openGitWindowTab('status')
    expectBase(BASE)
    expect(reads(t)).toBe(1)
    w.unmount()
  })

  it.each([false, true])('worktree unavailable=%s does not supply or hide the Flow base; a legacy null uses the server effective ref', async (unavailable) => {
    const t = setup()
    t.wt.db.status = worktreeStatus({ worktreeAvailable: !unavailable, branch: null })
    t.wt.db.workBase = { workBaseRef: null, effectiveWorkBaseRef: BASE }
    await render(t)
    await openGitWindowTab('status')
    expectBase(BASE)
    expect(text('git-status-worktree')).toBe('—')
    expect(t.wt.db.workBase.workBaseRef).toBeNull()
  })

  it('switches A → B → A with both displays agreeing, including a Flow base equal to the project base', async () => {
    const t = setup()
    const w = await render(t)
    await openGitWindowTab('status')
    expectBase(BASE)
    t.wt.db.workBase = { effectiveWorkBaseRef: 'main' }
    await w.setProps({ flow: FLOW_B })
    await settle()
    expect(q('git-window')).toBeNull()
    await openGitWindowTab('status')
    expectBase('main')
    t.wt.db.workBase = { effectiveWorkBaseRef: BASE }
    await w.setProps({ flow: FLOW })
    await settle()
    expect(q('git-window')).toBeNull()
    await openGitWindowTab('status')
    expectBase(BASE)
    expect(t.fake.db.status?.baseBranch).toBe('main')
  })
})

describe('DesignerGitPanel active Flow with a loading, failed or missing base', () => {
  it('loading clears both displays; header refresh and external refresh share the running request', async () => {
    const t = setup()
    const w = await render(t)
    await openGitWindowTab('status')
    const pending = deferred<FlowWorkBase>()
    t.wt.once('loadWorkBase', () => pending.promise)
    await clickEl(q('git-refresh'))
    expectBase('—')
    const finished = refreshOf(w)
    await settle()
    expectBase('—')
    expect(reads(t)).toBe(2)
    pending.resolve(flowWorkBase(GROUP, { effectiveWorkBaseRef: 'release/new' }))
    await finished
    await settle()
    expectBase('release/new')
    expect(t.fake.db.status?.baseBranch).toBe('main')
  })

  it.each([
    ['403', () => gitError(403, 'forbidden')],
    ['404', () => gitError(404, 'not_found')],
    ['network', () => gitNetworkError()],
  ])('a %s failure shows — in both existing rows and short failure feedback; refresh recovers', async (_name, error) => {
    const t = setup()
    const w = await render(t)
    await openGitWindowTab('status')
    t.wt.once('loadWorkBase', async () => {
      throw error()
    })
    await refreshOf(w)
    await settle()
    expectBase('—')
    expect(q('git-status-failed')).not.toBeNull()
    expect(text('git-header-line')).not.toBe('')
    expect(reads(t)).toBe(2)
    await refreshOf(w)
    await settle()
    expectBase(BASE)
    expect(q('git-status-failed')).toBeNull()
  })

  it.each([null, '', '  '])('a missing effective value %s does not synthesize main or the project base', async (value) => {
    const t = setup()
    t.wt.db.workBase = { workBaseRef: null, effectiveWorkBaseRef: value }
    await render(t)
    await openGitWindowTab('status')
    expectBase('—')
    expect(q('git-status-failed')).toBeNull()
    expect(t.fake.db.status?.baseBranch).toBe('main')
  })

  it('a late success for Flow A after switching to B replaces neither display', async () => {
    const t = setup()
    const slow = deferred<FlowWorkBase>()
    t.wt.once('loadWorkBase', () => slow.promise)
    const w = await render(t)
    t.wt.db.workBase = { effectiveWorkBaseRef: 'release/B' }
    await w.setProps({ flow: FLOW_B })
    await settle()
    await openGitWindowTab('status')
    expectBase('release/B')
    slow.resolve(flowWorkBase(GROUP, { effectiveWorkBaseRef: 'stale/A' }))
    await settle()
    expectBase('release/B')
  })
})

describe('DesignerGitPanel with no Flow, and a configured or unset project base', () => {
  it.each([
    ['main', false],
    ['main', true],
    [null, false],
    [null, true],
  ] as const)('project base=%s, minimized=%s: discards the window and status, reads nothing without a Flow, and never reopens on its own', async (projectBase, minimized) => {
    const t = setup(projectBase)
    const w = await render(t)
    await openGitWindowTab('status')
    if (minimized) await clickEl(shell()!.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    // A queued click on an old entry must not reopen the closed gate.
    const oldEntry = worktreeEntry('diff')!
    await w.setProps({ flow: null })
    await settle()
    expectDiscarded()
    expect(text('git-base-branch')).toBe(`프로젝트 베이스 · ${projectBase ?? '—'}`)
    const count = reads(t)
    oldEntry.click()
    await refreshOf(w)
    await w.setProps({ active: false })
    await w.setProps({ active: true })
    await settle()
    expectDiscarded()
    expect(reads(t)).toBe(count)
    const pending = deferred<FlowWorkBase>()
    t.wt.once('loadWorkBase', () => pending.promise)
    await w.setProps({ flow: FLOW })
    await settle()
    expect(q('git-window')).toBeNull()
    expect(text('git-base-branch')).toBe('flow/0001 ← —')
    await openGitWindowTab('status')
    expectBase('—')
    expect(shell()!.classList.contains('is-minimized')).toBe(false)
    pending.resolve(flowWorkBase(GROUP, { effectiveWorkBaseRef: BASE }))
    await settle()
    expectBase(BASE)
  })
})

describe('DesignerGitPanel Git unlinked or a permission or status failure', () => {
  it.each(['off', '403', 'read error'] as const)('%s discards the open window and clears the Flow base; reopening the gate never reopens the window', async (reason) => {
    const t = setup()
    const w = await render(t)
    await openGitWindowTab('status')
    await clickEl(shell()!.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    if (reason === 'off') t.fake.db.status = gitStatus({ enabled: false, baseBranch: 'main' })
    else
      t.fake.once('loadStatus', async () => {
        throw gitError(reason === '403' ? 403 : 500, 'git_error')
      })
    await refreshOf(w)
    await settle()
    expectDiscarded()
    expect(text('git-base-branch')).toBe('flow/0001 ← —')
    if (reason === 'off') {
      expect(q('git-unlinked')).not.toBeNull()
      expect(q('git-head')!.style.display).toBe('none')
    } else expect(q('git-status-error')).not.toBeNull()
    const count = reads(t)
    t.fake.db.status = gitStatus({ baseBranch: 'main' })
    await refreshOf(w)
    await settle()
    expect(q('git-window')).toBeNull()
    expect(reads(t)).toBe(count + 1)
    await openGitWindowTab('status')
    expectBase(BASE)
    expect(shell()!.classList.contains('is-minimized')).toBe(false)
  })

  it('a project change discards an open minimized window and its values', async () => {
    const t = setup()
    const w = await render(t)
    await openGitWindowTab('status')
    await clickEl(shell()!.querySelector<HTMLElement>('[data-modeless-action="minimize"]'))
    apiFake.on('GET /api/v1/projects', apiFake.ok({ data: [projectRow('p2', developerProject())] }))
    t.wt.db.workBase = { projectId: 'p2', effectiveWorkBaseRef: 'release/p2' }
    await w.setProps({ projectId: 'p2', flow: { groupId: 'p2.m.0001', name: 'P2' } })
    await settle()
    expect(q('git-window')).toBeNull()
    expect(q('git-status')).toBeNull()
    await openGitWindowTab('status')
    expectBase('release/p2')
    expect(shell()!.classList.contains('is-minimized')).toBe(false)
  })
})

describe('existing refresh and locale contracts', () => {
  it('reactivation reads once, while repeated renders and opening or switching tabs read nothing; a remount reads fresh', async () => {
    const t = setup()
    const w = await render(t)
    await w.setProps({ active: false })
    t.wt.db.workBase = { effectiveWorkBaseRef: 'saved/0104' }
    await w.setProps({ active: true })
    await settle()
    expect(reads(t)).toBe(2)
    await openGitWindowTab('status')
    expectBase('saved/0104')
    await w.setProps({ readOnly: true })
    await clickEl(tab('files'))
    await clickEl(tab('status'))
    expect(reads(t)).toBe(2)
    w.unmount()
    await render(t)
    expect(reads(t)).toBe(3)
    expect(q('git-window')).toBeNull()
    await openGitWindowTab('status')
    expectBase('saved/0104')
  })

  it.each([
    ['ko', '플로우 베이스', '프로젝트 베이스'],
    ['en', 'Flow base', 'Project base'],
    ['ja', 'フローベース', 'プロジェクトベース'],
  ] as const)('the %s labels distinguish Flow scope from project scope', async (locale, flowLabel, projectLabel) => {
    const t = setup()
    serveGitPanelRoutes()
    const { wrapper: w } = await mountApp(DesignerGitPanel, { props: { projectId: PROJECT, flow: FLOW, source: t.fake.source }, locale })
    await settle()
    await openGitWindowTab('status')
    expectBase(BASE, flowLabel)
    await w.setProps({ flow: null })
    await settle()
    expectDiscarded()
    expect(text('git-base-branch')).toBe(`${projectLabel} · main`)
  })
})
