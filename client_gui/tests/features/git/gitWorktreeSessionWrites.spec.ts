import { afterEach, describe, expect, it } from 'vitest'
import type { WorktreeStatus } from '@/features/git/types'
import { gitError, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { worktreeFile, worktreeStatus } from '@testkit/seed/features/git/worktreeData'
import {
  argsOf,
  countOf,
  disposeSessions,
  failOnce,
  FLOW,
  G,
  holdAnswer,
  holdCall,
  openFlow,
  P,
  readCounts,
  setupSession,
  type Session,
} from '@testkit/seed/features/git/worktreeSessionFixture'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const G2 = 'p.m.0002'
const P2 = 'p2'

type WriteOp = 'stage' | 'unstage' | 'revert' | 'remove' | 'commit' | 'suggest'
type Move = 'flow' | 'project' | 'gate' | 'dispose'

const STAGED_FILE = worktreeFile('s.ts', { staged: 'M', unstaged: null, canStage: false, canUnstage: true })
const NEW_FILE = worktreeFile('n.ts', { inHead: false, unstaged: null, untracked: true, canRevert: false, canRemove: true })
const mixedStatus = () => worktreeStatus({ files: [worktreeFile('src/a.ts'), STAGED_FILE, NEW_FILE] })

// The source method of a write: an AI draft is `suggestCommitMessage`.
const sourceOf = (op: WriteOp): string => (op === 'suggest' ? 'suggestCommitMessage' : op)

function startWrite(t: Session, op: WriteOp): Promise<void> {
  switch (op) {
    case 'stage':
      return t.session.stagePath('src/a.ts')
    case 'unstage':
      return t.session.unstagePath('s.ts')
    case 'revert':
      return t.session.revert('src/a.ts')
    case 'remove':
      return t.session.remove('n.ts')
    case 'commit': {
      t.session.setMessage('feat: A commit')
      const snapshot = t.session.commitSnapshot()
      if (!snapshot) throw new Error('commit not allowed')
      return t.session.commit(snapshot)
    }
    case 'suggest':
      return t.session.suggest()
  }
}

async function moveOn(t: Session, move: Move) {
  if (move === 'flow') return openFlow(t, { groupId: G2, name: '다른 Flow' })
  if (move === 'project') {
    t.git.setContext(P2, FLOW)
    return settle()
  }
  if (move === 'gate') {
    failOnce(t.fake, 'loadStatus', gitError(500, 'git_error'))
    await t.git.refresh()
    return settle()
  }
  t.session.dispose()
}

const OPS: WriteOp[] = ['stage', 'unstage', 'revert', 'remove', 'commit', 'suggest']
const MOVES: Move[] = ['flow', 'project', 'gate', 'dispose']
const CASES = OPS.flatMap((op) => MOVES.map((move) => [op, move] as const))

afterEach(() => {
  disposeSessions()
})

describe('gitWorktreeSession — one action at a time, 403 locks writes', () => {
  it('a second write while one runs is not sent, and the commit stays disabled meanwhile', async () => {
    const t = setupSession()
    await openFlow(t)
    const gate = holdCall(t.wt, 'stage')
    const first = t.session.stageAll()
    await settle()
    await t.session.stagePath('src/a.ts')
    expect(countOf(t.wt, 'stage')).toBe(1)
    expect(t.session.reasons.value.commit).toEqual({ disabled: true, code: null })
    gate.release()
    await first
    expect(t.session.state.busy).toBeNull()
  })

  it('a 403 on a write locks every write button with forbidden for the session', async () => {
    const t = setupSession()
    await openFlow(t)
    failOnce(t.wt, 'stage', gitError(403, 'forbidden'))
    await t.session.stagePath('src/a.ts')
    expect(t.session.state.forbidden).toBe(true)
    expect(t.session.reasons.value.stage.code).toBe('forbidden')
    expect(t.session.reasons.value.unstageAll.code).toBe('forbidden')
    await t.session.stageAll()
    expect(countOf(t.wt, 'stage')).toBe(1)
  })

  it('reads again when a base action ends, not on every poll', async () => {
    const t = setupSession()
    await openFlow(t)
    const before = readCounts(t)
    // A base action is running: the status poll sees it, and nothing is read again.
    t.fake.db.status = gitStatus({ baseDirty: { files: ['x.ts'], mergeInProgress: false, aiRun: false } })
    await t.git.refresh()
    await settle()
    expect(readCounts(t)).toEqual(before)
    t.git.setCommitMessage('base fix')
    await t.git.commit()
    await settle()
    expect(readCounts(t)).toEqual({ status: before.status + 1, merge: before.merge + 1, results: before.results + 1, list: before.list })
  })
})

// Every write answer, success as much as refusal, applies only in the context it was sent in. Each write is held at the
// source (the server has done it), the context moves on, then the answer arrives.
describe('gitWorktreeSession — late write answers after the context moved on', () => {
  it.each(CASES)('%s answered after a %s change changes nothing of the new context', async (op, move) => {
    const t = setupSession({ wt: { status: mixedStatus() } })
    await openFlow(t)
    expect(t.session.state.providerId).toBe('opus')
    const held = holdAnswer(t.wt, sourceOf(op))
    const pending = startWrite(t, op)
    await settle()
    expect(countOf(t.wt, sourceOf(op))).toBe(1)
    expect(t.session.state.busy).toBe(op)

    await moveOn(t, move)
    if (move !== 'dispose' && move !== 'gate') {
      // The new context is read and used: a typed message and a selection of its own.
      expect(t.session.state.status).not.toBeNull()
      t.session.setMessage('B typed')
      t.session.setSelected('src/a.ts', true)
    }
    const before = {
      status: JSON.parse(JSON.stringify(t.session.state.status)),
      message: t.session.state.message,
      suggestion: t.session.state.suggestion,
      selected: [...t.session.state.selected],
      notices: { ...t.session.state.notices },
      merge: t.session.state.merge,
      busy: t.session.state.busy,
      reads: readCounts(t),
      refreshes: t.refreshes.length,
    }

    held.release()
    await pending
    await settle()

    expect(JSON.parse(JSON.stringify(t.session.state.status))).toEqual(before.status)
    expect(t.session.state.message).toBe(before.message)
    expect(t.session.state.suggestion).toEqual(before.suggestion)
    expect(t.session.state.selected).toEqual(before.selected)
    expect(t.session.state.notices).toEqual(before.notices)
    expect(t.session.state.merge).toEqual(before.merge)
    expect(t.session.state.busy).toBe(before.busy)
    // No dependent read and no Center Diff refresh follow the late answer.
    expect(readCounts(t)).toEqual(before.reads)
    expect(t.refreshes).toHaveLength(before.refreshes)
    if (move === 'gate') expect(t.session.state.status).toBeNull()
  })

  it('a late stage answer of the old Flow never becomes the status of the new one while it reads its first status', async () => {
    const t = setupSession()
    await openFlow(t)
    const held = holdAnswer(t.wt, 'stage')
    const pending = t.session.stagePath('src/a.ts')
    await settle()
    const firstOfB = deferred<WorktreeStatus>()
    t.wt.once('loadStatus', () => firstOfB.promise)
    await openFlow(t, { groupId: G2, name: '다른 Flow' })
    expect(argsOf(t.wt, 'loadStatus').at(-1)?.[0]).toBe(G2)
    held.release()
    await pending
    await settle()
    expect(t.session.state.status).toBeNull()
    expect(t.session.state.statusLoad).toBe('loading')
    expect(t.session.state.notices).toEqual({})
    firstOfB.resolve(worktreeStatus({ groupId: G2, worktreeToken: 'wt-b' }))
    await settle()
    expect(t.session.state.status?.groupId).toBe(G2)
    expect(t.session.state.status?.worktreeToken).toBe('wt-b')
  })

  it('a late AI draft of the old Flow never replaces the message typed in the new one', async () => {
    const t = setupSession({ wt: { status: mixedStatus() } })
    await openFlow(t)
    const held = holdAnswer(t.wt, 'suggestCommitMessage')
    const pending = t.session.suggest()
    await settle()
    await openFlow(t, { groupId: G2, name: '다른 Flow' })
    t.session.setMessage('B typed')
    held.release()
    await pending
    await settle()
    expect(t.session.state.message).toBe('B typed')
    expect(t.session.state.suggestion).toBeNull()
  })

  it('a late refusal of the old Flow shows no notice in the new one and reads nothing again', async () => {
    const t = setupSession({ wt: { status: mixedStatus() } })
    await openFlow(t)
    const answer = deferred<never>()
    t.wt.once('stage', () => answer.promise)
    const pending = t.session.stagePath('src/a.ts')
    await settle()
    await openFlow(t, { groupId: G2, name: '다른 Flow' })
    const before = readCounts(t)
    answer.reject(gitError(409, 'worktree_changed'))
    await pending
    await settle()
    expect(t.session.state.notices).toEqual({})
    expect(readCounts(t)).toEqual(before)
  })
})

describe('gitWorktreeSession — a confirm is bound to the context it was opened in', () => {
  async function opened() {
    const t = setupSession({ wt: { status: mixedStatus() } })
    await openFlow(t)
    return t
  }

  it('ticket(): project, Flow group and generation while the gate is open; null when closed', async () => {
    const t = await opened()
    const ticket = t.session.ticket()
    expect(ticket).toMatchObject({ projectId: P, groupId: G })
    expect(t.session.isCurrent(ticket!)).toBe(true)
    failOnce(t.fake, 'loadStatus', gitError(500, 'git_error'))
    await t.git.refresh()
    await settle()
    expect(t.session.ticket()).toBeNull()
    expect(t.session.isCurrent(ticket!)).toBe(false)
    // The gate opening again is a new generation: the old ticket stays stale.
    await t.git.refresh()
    await settle()
    expect(t.session.gateOpen.value).toBe(true)
    expect(t.session.isCurrent(ticket!)).toBe(false)
    expect(t.session.isCurrent(t.session.ticket()!)).toBe(true)
  })

  it.each(MOVES)('a commit snapshot of the old Flow sends nothing after a %s change, even with the same index token', async (move) => {
    const t = await opened()
    t.session.setMessage('A commit')
    const snapshot = t.session.commitSnapshot()!
    expect(snapshot.ticket).toMatchObject({ projectId: P, groupId: G })
    await moveOn(t, move)
    if (move === 'gate') {
      await t.git.refresh()
      await settle()
    }
    // The new context shows the same index token; the bound context keeps the commit from going there.
    expect(t.session.state.status?.indexToken ?? snapshot.indexToken).toBe(snapshot.indexToken)
    await t.session.commit(snapshot)
    await settle()
    expect(countOf(t.wt, 'commit')).toBe(0)
  })

  it.each(MOVES)('revert, remove and AI with a ticket of the old Flow send nothing after a %s change', async (move) => {
    const t = await opened()
    const ticket = t.session.ticket()!
    await moveOn(t, move)
    if (move === 'gate') {
      await t.git.refresh()
      await settle()
    }
    await t.session.revert('src/a.ts', ticket)
    await t.session.remove('n.ts', ticket)
    await t.session.suggest(ticket)
    await settle()
    expect(countOf(t.wt, 'revert')).toBe(0)
    expect(countOf(t.wt, 'remove')).toBe(0)
    expect(countOf(t.wt, 'suggestCommitMessage')).toBe(0)
  })

  it('a current ticket sends to its own group', async () => {
    const t = await opened()
    await t.session.revert('src/a.ts', t.session.ticket())
    expect(argsOf(t.wt, 'revert')).toContainEqual([G, ['src/a.ts'], 'wt-1'])
    t.session.setMessage('feat: mine')
    await t.session.commit(t.session.commitSnapshot()!)
    expect(countOf(t.wt, 'commit')).toBe(1)
    expect(argsOf(t.wt, 'commit')[0][0]).toBe(G)
  })
})
