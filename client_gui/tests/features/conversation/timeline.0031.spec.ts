import { flushPromises, mount } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { ConversationPanel } from '@/features/conversation'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import { createFakeSource, turn as fakeTurn } from './fakeConversationSource'
import { describe, expect, it } from 'vitest'
import {
  buildTimeline,
  chatListDate,
  firstUnreadSeq,
  formatTimelineTime,
  mergeTurns,
  replaceServerActivities,
  sendFailureOf,
  summarizeChange,
  upsertActivity,
  type PendingTurn,
} from '@/features/conversation/timeline'
import type { ActivityAnchor, ConversationActivity, ConversationTurn } from '@/features/conversation/types'

// pure timeline rules: one flow. the earlier change —
// command requests and run changes are placed by their server anchor.
const turn = (seq: number, at: string | null, speaker = 'user'): ConversationTurn => ({ seq, speaker, body: `t${seq}`, createdAt: at })
const at = (seq: number, position: 'before' | 'after'): ActivityAnchor => ({ seq, position, state: 'reply' })
const UNPLACED: ActivityAnchor = { seq: null, position: null, state: 'unresolved' }
const command = (id: string, anchor: ActivityAnchor | null, createdAt: string | null = null): ConversationActivity => ({
  kind: 'command',
  id,
  createdAt,
  command: `cmd ${id}`,
  state: 'pending_approval',
  anchor,
})
const change = (id: string, anchor: ActivityAnchor | null, createdAt: string | null = null): ConversationActivity => ({
  kind: 'change',
  id,
  runId: id,
  createdAt,
  files: [{ path: 'a/b.ts', status: 'M', insertions: 1, deletions: 0 }],
  filesChanged: 1,
  insertions: 1,
  deletions: 0,
  anchor,
})
const status = (id: string, createdAt: string | null): ConversationActivity => ({ kind: 'status', id, createdAt, tone: 'info', code: 'run_cancelled', text: null })

describe('mergeTurns', () => {
  it('orders by seq and ignores a seq already present', () => {
    const merged = mergeTurns([turn(2, null), turn(1, null)], [turn(3, null), { ...turn(2, null), body: 'dup' }])
    expect(merged.map((t) => t.seq)).toEqual([1, 2, 3])
    expect(merged[1].body).toBe('t2')
  })

  it('drops unnumbered turns', () => {
    expect(mergeTurns([], [turn(0, null)])).toEqual([])
  })
})

describe('buildTimeline', () => {
  it('places a command before and a run change after the turn the server anchored them to', () => {
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:02:00Z'), turn(2, '2026-10-06T08:03:00Z', 'ai'), turn(3, '2026-10-06T08:05:00Z')],
      // createdAt says otherwise on purpose: only the anchor counts.
      [change('c', at(2, 'after'), '2026-10-06T07:00:00Z'), command('k', at(2, 'before'), '2026-10-06T09:00:00Z')],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'command:k', 'turn:2', 'change:c', 'turn:3'])
  })

  it('keeps a run_start anchor after its turn, and a later message lands after it', () => {
    const runStart: ActivityAnchor = { seq: 1, position: 'after', state: 'run_start' }
    const before = buildTimeline([turn(1, '2026-10-06T08:00:00Z')], [command('k', runStart)], [])
    expect(before.map((i) => i.key)).toEqual(['turn:1', 'command:k'])
    const after = buildTimeline([turn(1, '2026-10-06T08:00:00Z'), turn(2, '2026-10-06T08:02:00Z')], [command('k', runStart)], [])
    expect(after.map((i) => i.key)).toEqual(['turn:1', 'command:k', 'turn:2'])
  })

  it('orders several activities at one place: before-anchors, then commands ahead of the change, then list order', () => {
    const items = buildTimeline(
      [turn(1, null), turn(2, null, 'ai')],
      [change('c', at(2, 'after')), command('k2', at(2, 'after')), command('k1', at(2, 'before')), command('k3', at(2, 'after'))],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'command:k1', 'turn:2', 'command:k2', 'command:k3', 'change:c'])
  })

  it('puts an anchor older than the loaded turns first and one past them after them', () => {
    const items = buildTimeline([turn(5, null), turn(6, null)], [command('late', at(9, 'after')), command('old', at(2, 'after')), change('zero', at(0, 'after'))], [])
    expect(items.map((i) => i.key)).toEqual(['change:zero', 'command:old', 'turn:5', 'turn:6', 'command:late'])
  })

  it('never places a command or change by its time: an unplaced (or anchor-less) one stays after every turn', () => {
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z'), turn(2, '2026-10-06T08:05:00Z')],
      [command('unplaced', UNPLACED, '2026-10-06T08:01:00Z'), change('bare', null, '2026-10-06T08:01:00Z')],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'turn:2', 'command:unplaced', 'change:bare'])
  })

  it('keeps the time rule for the client\'s own status events, untimed ones last', () => {
    const items = buildTimeline(
      [turn(1, null), turn(2, '2026-10-06T08:05:00Z')],
      [status('untimed', null), status('early', '2026-10-06T08:00:00Z'), command('k', at(2, 'after'))],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'status:early', 'turn:2', 'command:k', 'status:untimed'])
  })

  // F175: a run's result line sits at its run, not at the time the run ended.
  const runCommand = (id: string, runId: string, anchor: ActivityAnchor | null, createdAt: string | null = null): ConversationActivity =>
    ({ ...command(id, anchor, createdAt), runId } as ConversationActivity)
  const runStatus = (id: string, runId: string, createdAt: string | null): ConversationActivity =>
    ({ kind: 'status', id, runId, createdAt, tone: 'info', code: 'run_cancelled', text: null })

  it('puts a stopped run\'s line right after that run\'s last command, above the next call\'s commands', () => {
    const runStart: ActivityAnchor = { seq: 1, position: 'after', state: 'run_start' }
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z')],
      [
        runCommand('a1', 'run-a', runStart, '2026-10-06T08:00:10Z'),
        runCommand('a2', 'run-a', runStart, '2026-10-06T08:00:20Z'),
        runCommand('b1', 'run-b', runStart, '2026-10-06T08:01:10Z'),
        runCommand('b2', 'run-b', runStart, '2026-10-06T08:01:20Z'),
        // The stop finished after run-b's commands were listed: its time must not move it under them.
        runStatus('stop-a', 'run-a', '2026-10-06T08:02:00Z'),
        status('running', null),
      ],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'command:a1', 'command:a2', 'status:stop-a', 'command:b1', 'command:b2', 'status:running'])
  })

  it('puts a run\'s line after its reply and change, whatever its time says', () => {
    const reply: ConversationTurn = { ...turn(2, '2026-10-06T08:03:00Z', 'ai'), sourceRunId: 'run-a' }
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z'), reply, turn(3, '2026-10-06T08:05:00Z')],
      [runStatus('fail-a', 'run-a', '2026-10-06T09:00:00Z'), { ...change('c', at(2, 'after')), runId: 'run-a' } as ConversationActivity],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'turn:2', 'change:c', 'status:fail-a', 'turn:3'])
  })

  it('keeps a stopped run with nothing on screen above a later call\'s commands at the same place', () => {
    const runStart: ActivityAnchor = { seq: 1, position: 'after', state: 'run_start' }
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z')],
      [runCommand('b1', 'run-b', runStart, '2026-10-06T08:01:10Z'), runStatus('stop-a', 'run-a', '2026-10-06T08:00:30Z')],
      [],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'status:stop-a', 'command:b1'])
    // A line later than the command, or a command without a time, keeps the old order.
    const late = buildTimeline([turn(1, '2026-10-06T08:00:00Z')], [runCommand('b1', 'run-b', runStart, '2026-10-06T08:01:10Z'), runStatus('stop-a', 'run-a', '2026-10-06T08:02:00Z')], [])
    expect(late.map((i) => i.key)).toEqual(['turn:1', 'command:b1', 'status:stop-a'])
    const untimed = buildTimeline([turn(1, '2026-10-06T08:00:00Z')], [runCommand('b1', 'run-b', runStart), runStatus('stop-a', 'run-a', '2026-10-06T08:00:30Z')], [])
    expect(untimed.map((i) => i.key)).toEqual(['turn:1', 'command:b1', 'status:stop-a'])
  })

  it('appends unsent messages last, pending or failed', () => {
    const pending: PendingTurn[] = [
      { localId: 'a', idempotencyKey: 'a', body: 'hi', basedOnSeq: 1, createdAt: '2026-10-06T07:00:00Z', failed: false, providerId: '' },
      { localId: 'b', idempotencyKey: 'b', body: 'oops', basedOnSeq: 1, createdAt: '2026-10-06T07:00:01Z', failed: true, providerId: '' },
    ]
    const items = buildTimeline([turn(1, '2026-10-06T08:00:00Z')], [command('k', at(1, 'after'))], pending)
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'command:k', 'local:a', 'local:b'])
    const [, , a, b] = items
    expect(a.kind === 'message' && a.pending && !a.failed).toBe(true)
    expect(b.kind === 'message' && !b.pending && b.failed).toBe(true)
  })

  // A: a failed message stays where it was sent (by seq, never by time).
  const unsent = (localId: string, basedOnSeq: number, createdAt: string, failed: boolean): PendingTurn =>
    ({ localId, idempotencyKey: localId, body: localId, basedOnSeq, createdAt, failed, providerId: '', failure: failed ? sendFailureOf(422) : null })

  it('places a failed message after the turn it saw, above a message that succeeded later', () => {
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z'), turn(2, '2026-10-06T08:05:00Z')],
      [command('k', at(1, 'after')), status('send-failed', '2026-10-06T08:01:01Z')],
      [unsent('f', 1, '2026-10-06T08:01:00Z', true)],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'command:k', 'local:f', 'status:send-failed', 'turn:2'])
    expect(items[2]).toMatchObject({ kind: 'message', failed: true, pending: false, failure: { reason: 'rejected', status: 422 } })
    // A client clock ahead of the server: createdAt says "after turn 2", but only basedOnSeq counts.
    const skewed = buildTimeline([turn(1, '2026-10-06T08:00:00Z'), turn(2, '2026-10-06T08:05:00Z')], [], [unsent('f', 1, '2026-10-06T09:00:00Z', true)])
    expect(skewed.map((i) => i.key)).toEqual(['turn:1', 'local:f', 'turn:2'])
  })

  it('keeps several failed messages at one place in outbox order, and an older status above them', () => {
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z'), turn(2, '2026-10-06T08:05:00Z'), turn(3, '2026-10-06T08:06:00Z')],
      [status('run-done', '2026-10-06T08:00:30Z')],
      [unsent('b', 2, '2026-10-06T08:05:10Z', true), unsent('a', 1, '2026-10-06T08:01:00Z', true), unsent('c', 2, '2026-10-06T08:05:20Z', true)],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'status:run-done', 'local:a', 'turn:2', 'local:b', 'local:c', 'turn:3'])
  })

  it('keeps a message on its way, and a failed one sent after the last loaded turn, last in outbox order', () => {
    const items = buildTimeline(
      [turn(1, '2026-10-06T08:00:00Z'), turn(2, '2026-10-06T08:05:00Z')],
      [],
      [unsent('sending', 1, '2026-10-06T08:01:00Z', false), unsent('late', 2, '2026-10-06T08:06:00Z', true)],
    )
    expect(items.map((i) => i.key)).toEqual(['turn:1', 'turn:2', 'local:sending', 'local:late'])
    expect(items[2]).toMatchObject({ pending: true, failed: false, failure: null })
    expect(buildTimeline([], [], [unsent('f', 0, '2026-10-06T08:00:00Z', true)]).map((i) => i.key)).toEqual(['local:f'])
  })

  it('puts a failed message seen before the loaded turns ahead of them', () => {
    expect(buildTimeline([turn(5, null), turn(6, null)], [], [unsent('f', 2, '2026-10-06T08:00:00Z', true)]).map((i) => i.key))
      .toEqual(['local:f', 'turn:5', 'turn:6'])
  })

  it('classes a send failure by its HTTP status', () => {
    expect([400, 422, 413, 401, 403, 404, 409, 500, 503, null].map((s) => sendFailureOf(s).reason))
      .toEqual(['rejected', 'rejected', 'rejected', 'forbidden', 'forbidden', 'not_found', 'conflict', 'server', 'server', 'network'])
    expect(sendFailureOf(null).status).toBeNull()
  })

  it('draws the read boundary above the first unread turn only when something above was read', () => {
    const turns = [turn(1, null), turn(2, null), turn(3, null)]
    expect(buildTimeline(turns, [], [], 1).map((i) => i.key)).toEqual(['turn:1', 'boundary:2', 'turn:2', 'turn:3'])
    expect(buildTimeline(turns, [], [], 0).some((i) => i.kind === 'boundary')).toBe(false)
    expect(buildTimeline(turns, [], [], 3).some((i) => i.kind === 'boundary')).toBe(false)
    expect(firstUnreadSeq([turn(5, null)], 2)).toBe(0)
  })
})

describe('upsertActivity', () => {
  it('replaces by id and appends new ones', () => {
    const list = upsertActivity([command('k', null)], { kind: 'command', id: 'k', createdAt: null, command: 'cmd k', state: 'approved' })
    expect(list).toHaveLength(1)
    expect(list[0].kind === 'command' && list[0].state).toBe('approved')
    expect(upsertActivity(list, change('c', null))).toHaveLength(2)
  })
})

describe('summarizeChange', () => {
  const files = [
    { path: 'client/src/main/components/ConversationView.vue', status: 'M', insertions: 30, deletions: 10 },
    { path: 'x.ts', status: 'A', insertions: 4, deletions: 1 },
  ]

  it('uses the server totals and names the first file', () => {
    expect(summarizeChange({ files, filesChanged: 2, insertions: 34, deletions: 11 })).toEqual({
      fileCount: 2,
      added: 34,
      removed: 11,
      firstPath: 'client/src/main/components/ConversationView.vue',
      firstName: 'ConversationView.vue',
    })
    expect(summarizeChange({ files: [], filesChanged: 0, insertions: null, deletions: null })).toEqual({
      fileCount: 0,
      added: null,
      removed: null,
      firstPath: null,
      firstName: null,
    })
  })

  it('sums the files with numbers when a total is missing, and keeps "no numbers" (binary) as null', () => {
    const binary = { path: 'logo.png', status: 'A', insertions: null, deletions: null }
    expect(summarizeChange({ files: [...files, binary], filesChanged: 3, insertions: null, deletions: null })).toMatchObject({ fileCount: 3, added: 34, removed: 11 })
    expect(summarizeChange({ files: [binary], filesChanged: 1, insertions: null, deletions: null })).toMatchObject({ fileCount: 1, added: null, removed: null })
  })
})

describe('replaceServerActivities', () => {
  it('keeps local status events, takes every command / change from the server and drops what it no longer lists', () => {
    const current = [status('s', null), command('gone', null), command('k', null)]
    const next = replaceServerActivities(current, [{ ...(command('k', at(1, 'after')) as object), state: 'running' } as ConversationActivity, change('c', null)])
    expect(next.map((a) => `${a.kind}:${a.id}`)).toEqual(['status:s', 'command:k', 'change:c'])
    expect(next[1].kind === 'command' && next[1].state).toBe('running')
  })

  it('holds a card whose decision is in flight and carries a 403 refusal over', () => {
    const optimistic = { ...(command('k', null) as object), state: 'approving' } as ConversationActivity
    const refused = { ...(command('r', null) as object), decisionForbidden: true } as ConversationActivity
    const next = replaceServerActivities([optimistic, refused], [command('k', null), command('r', null)], ['k'])
    expect(next[0].kind === 'command' && next[0].state).toBe('approving')
    expect(next[1].kind === 'command' && next[1].decisionForbidden).toBe(true)
  })
})

describe('time labels', () => {
  const now = new Date(2026, 9, 6, 12, 0)
  it('shows HH:mm today and MM/DD HH:mm otherwise', () => {
    expect(formatTimelineTime(new Date(2026, 9, 6, 8, 3).toISOString(), now)).toBe('08:03')
    expect(formatTimelineTime(new Date(2026, 9, 4, 8, 3).toISOString(), now)).toBe('10/04 08:03')
    expect(formatTimelineTime('not a date', now)).toBe('not a date')
    expect(formatTimelineTime(null, now)).toBe('')
  })

  it('marks chat list dates as today / yesterday / MM/DD', () => {
    expect(chatListDate(new Date(2026, 9, 6, 9, 5).toISOString(), now)).toEqual({ kind: 'today', text: '09:05' })
    expect(chatListDate(new Date(2026, 9, 5, 9, 5).toISOString(), now)).toEqual({ kind: 'yesterday', text: '' })
    expect(chatListDate(new Date(2026, 9, 4, 9, 5).toISOString(), now)).toEqual({ kind: 'date', text: '10/04' })
    expect(chatListDate(null, now)).toBeNull()
  })
})

describe('0151 V13: stale display removal keeps attribution and server placement', () => {
  it.each(['ko', 'en', 'ja'] as const)('hides stale text and preserves metadata/attribution warning in %s', async (lang) => {
    registerAppMessages(i18n)
    const beforeLocale = i18n.global.locale.value
    i18n.global.locale.value = lang
    const chatId = 'p.m.0001.0002-CH'
    for (const sourceRunId of ['r1', null]) {
      const reply = fakeTurn(3, 'ai', 'saved late answer', null, { sourceRunId, basedOnSeq: 1, staleSinceSeq: 2 })
      const run = { runId: 'r1', status: 'finished' as const, endReason: 'exited', outcome: 'complete',
        exitCode: null, succeeded: true, docRef: chatId, actionScope: 'chat' }
      const card = { ...change('r1', at(3, 'after')), runId: 'r1' }
      const init = { chats: [{ id: chatId, title: 'fixture', updatedAt: null }],
        turns: { [chatId]: [fakeTurn(1, 'user', 'initial question'), fakeTurn(2, 'user', 'follow-up'), reply] },
        runDetails: { r1: run }, activities: { [chatId]: [card] } }
      const stored = JSON.stringify(init)
      const fake = createFakeSource(init)
      const wrapper = mount(ConversationPanel, { props: { projectId: 'p', groupId: 'p.m.0001', source: fake.source },
        global: { plugins: [i18n] } })
      try {
        await flushPromises(); await flushPromises()
        const session = (wrapper.vm as unknown as { session: ConversationSession }).session
        const message = wrapper.get('[data-test="tl-message"][data-seq="3"]')
        expect(message.get('.tl-text').text()).toBe('saved late answer')
        expect(message.find('.tl-note').exists()).toBe(false)
        expect(wrapper.text()).not.toContain(String(i18n.global.t('gui.conversation.message.stale', { seq: 2 })))
        expect(session.state.turns.find((t) => t.seq === 3)).toMatchObject(reply)
        expect(session.state.activities.filter((a) => a.kind === 'status').map((a) => a.code))
          .toEqual(sourceRunId ? [] : ['run_attribution_unconfirmed'])
        if (!sourceRunId) expect(wrapper.text()).toContain(String(i18n.global.t('gui.conversation.status.run_attribution_unconfirmed')))
        expect(session.timeline.value.filter((item) => item.kind !== 'status').map((item) => item.key))
          .toEqual(['turn:1', 'turn:2', 'turn:3', 'change:r1'])
        expect(JSON.stringify(init)).toBe(stored)
      } finally {
        wrapper.unmount()
      }
    }
    i18n.global.locale.value = beforeLocale
  })
})
