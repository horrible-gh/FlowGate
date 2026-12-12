import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import type { ConversationActivity } from '@/features/conversation/types'
import { conversationTurn as turn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { openChat, pollRuns, serveRuns, type ScriptedSource } from '@testkit/seed/features/conversation/sessionRunsHarness'
import {
  RUNS_CHAT_A, FINISHED_RUN, RUNNING_RUN, after, changeCards, commandCard, placedKeys, statusCodes, unplaced, workChange,
} from '@testkit/seed/features/conversation/sessionRunsFixtures'
import { deferred } from '@testkit/time/deferred'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let clock: FakeClock
beforeEach(() => { clock = fakeClock() })
const poll = (n = 1) => pollRuns(clock, n)

const INVOKE = { settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai' as const } }

/** The next POST saves the message as turn `seq` of chat A. */
function savesAs(chat: ScriptedSource, seq: number) {
  chat.once('postTurn', async (_chatId: string, input: { body: string }) => {
    const saved = turn(seq, 'user', input.body)
    chat.data.turns[RUNS_CHAT_A].push(saved)
    return { turn: saved, headSeq: seq }
  })
}

describe('cards stay where the server anchored them after a follow-up question', () => {
  it('shows the card of a finished run after turn 9 on revisit and before turn 10 starts a new run', async () => {
    const chat = await openChat({ ...INVOKE, turns: { [RUNS_CHAT_A]: [turn(8, 'user', 'fix it')] } })
    const { session, data, countOf } = chat
    // The server side: the old run answered turn 9 and finished after the client stopped tracking it.
    data.turns[RUNS_CHAT_A].push(turn(9, 'ai', 'fixed', null, { sourceRunId: 'R_old' }))
    data.activities[RUNS_CHAT_A] = [workChange('R_old', after(9), ['src/old.ts'])]
    await session.catchUp() // what coming back to the panel runs
    expect(placedKeys(session)).toEqual(['turn:8', 'turn:9', 'change:R_old'])

    const activeCalls = countOf('fetchActiveChatRun')
    let rNew = RUNNING_RUN
    serveRuns(chat, { R_new: () => rNew })
    savesAs(chat, 10)
    chat.once('startChatRun', async () => 'R_new')
    expect(await session.send('and the tests?')).toBe(true)
    await settle()
    expect(countOf('startChatRun')).toBe(1)
    expect(session.state.runId).toBe('R_new')
    await poll()
    expect(placedKeys(session)).toEqual(['turn:8', 'turn:9', 'change:R_old', 'turn:10'])

    data.turns[RUNS_CHAT_A].push(turn(11, 'ai', 'tests added', null, { sourceRunId: 'R_new' }))
    data.activities[RUNS_CHAT_A] = [workChange('R_old', after(9), ['src/old.ts']), workChange('R_new', after(11), ['src/old.test.ts'])]
    rNew = FINISHED_RUN
    await poll()
    expect(session.state.runId).toBeNull()
    expect(statusCodes(session)).toEqual([])
    expect(placedKeys(session)).toEqual(['turn:8', 'turn:9', 'change:R_old', 'turn:10', 'turn:11', 'change:R_new'])
    expect(changeCards(session).map((c) => [c.runId, c.files.map((f) => f.path)])).toEqual([
      ['R_old', ['src/old.ts']], ['R_new', ['src/old.test.ts']]])
    expect(countOf('fetchActiveChatRun')).toBe(activeCalls) // no adoption path
  })

  it('adopts a run that is still active on a 409 and lets its late answer carry the card', async () => {
    const chat = await openChat({ ...INVOKE, turns: { [RUNS_CHAT_A]: [turn(9, 'user', 'fix it')] } })
    const { session, data, countOf, callsOf } = chat
    let rOld = RUNNING_RUN
    serveRuns(chat, { R_old: () => rOld })
    data.activities[RUNS_CHAT_A] = [workChange('R_old', after(9, 'run_start'))]
    savesAs(chat, 10)
    chat.once('startChatRun', async () => { throw new ConversationRequestError('busy', 409, 'run_in_progress', 'R_old') })
    await session.send('also the tests')
    await settle()
    expect(session.state.runId).toBe('R_old')
    await poll()
    expect(callsOf('fetchRun').at(-1)).toEqual(['R_old'])
    expect(session.state.runId).toBe('R_old')
    expect(placedKeys(session)).toEqual(['turn:9', 'change:R_old', 'turn:10'])

    data.turns[RUNS_CHAT_A].push(turn(11, 'ai', 'done, tests too', null, { sourceRunId: 'R_old', basedOnSeq: 9, staleSinceSeq: 10 }))
    data.activities[RUNS_CHAT_A] = [workChange('R_old', after(11))]
    rOld = FINISHED_RUN
    await poll()
    // Turn 11 is stale since turn 10 (the old run never read it), so one follow-up call answers turn 10 after the old run.
    expect(session.state.runId).toBe('run-1')
    expect(countOf('startChatRun')).toBe(2)
    expect(statusCodes(session)).toEqual([])
    expect(placedKeys(session)).toEqual(['turn:9', 'turn:10', 'turn:11', 'change:R_old'])
    expect(changeCards(session)[0].runId).toBe('R_old')
    expect(session.state.turns.find((t) => t.seq === 11)).toMatchObject({ sourceRunId: 'R_old', staleSinceSeq: 10 })
  })

  it('places the card after turn 9 when a 409 names a run that answered turn 9 and then reads finished', async () => {
    const chat = await openChat({ ...INVOKE, turns: { [RUNS_CHAT_A]: [turn(8, 'user', 'fix it')] } })
    const { session, data, countOf, callsOf } = chat
    // The old run answered before turn 10 but still held its lease: the start is refused and the next read is already finished.
    data.turns[RUNS_CHAT_A].push(turn(9, 'ai', 'fixed', null, { sourceRunId: 'R_old' }))
    data.activities[RUNS_CHAT_A] = [workChange('R_old', after(9))]
    savesAs(chat, 10)
    chat.once('startChatRun', async () => { throw new ConversationRequestError('busy', 409, 'run_in_progress', 'R_old') })
    await session.send('and the docs?')
    await settle()
    expect(session.state.runId).toBe('R_old')
    await poll()
    expect(callsOf('fetchRun')).toContainEqual(['R_old'])
    // The old run answered before turn 10 (turn 9), so one follow-up call answers turn 10 after it.
    expect(session.state.runId).toBe('run-1')
    expect(countOf('startChatRun')).toBe(2)
    expect(statusCodes(session)).toEqual([])
    expect(placedKeys(session)).toEqual(['turn:8', 'turn:9', 'change:R_old', 'turn:10'])
  })

  it('keeps the card of a late answer after that answer and the card of the newer run after its own', async () => {
    const { session } = await openChat({
      turns: { [RUNS_CHAT_A]: [turn(9, 'user', 'fix it'), turn(10, 'user', 'and the tests'),
        turn(11, 'ai', 'fixed', null, { sourceRunId: 'R_old', basedOnSeq: 9, staleSinceSeq: 10 }),
        turn(12, 'ai', 'tests', null, { sourceRunId: 'R_new' })] },
      activities: { [RUNS_CHAT_A]: [workChange('R_old', after(11)), workChange('R_new', after(12))] },
    })
    const expected = ['turn:9', 'turn:10', 'turn:11', 'change:R_old', 'turn:12', 'change:R_new']
    expect(placedKeys(session)).toEqual(expected)
    await session.catchUp()
    await session.catchUp()
    expect(placedKeys(session)).toEqual(expected)
    expect(statusCodes(session)).toEqual([])
    for (const card of changeCards(session)) {
      expect(session.state.turns.find((t) => t.seq === card.anchor?.seq)?.sourceRunId).toBe(card.runId)
    }
  })

  it('does not set a card back to the run start when an older read answers after a later read moved it to the reply', async () => {
    const { session, data, once, countOf } = await openChat({
      turns: { [RUNS_CHAT_A]: [turn(9, 'user', 'fix it'), turn(10, 'user', 'and the tests')] },
      activities: { [RUNS_CHAT_A]: [workChange('R_old', after(9, 'run_start'))] },
    })
    expect(placedKeys(session)).toEqual(['turn:9', 'change:R_old', 'turn:10'])
    const olderRead = deferred<ConversationActivity[]>()
    once('listActivities', () => olderRead.promise)
    const reads = countOf('listActivities')
    const older = session.catchUp()
    await settle()
    expect(countOf('listActivities')).toBeGreaterThan(reads)
    data.turns[RUNS_CHAT_A].push(turn(11, 'ai', 'fixed', null, { sourceRunId: 'R_old', basedOnSeq: 9, staleSinceSeq: 10 }))
    data.activities[RUNS_CHAT_A] = [workChange('R_old', after(11))]
    await session.catchUp()
    expect(placedKeys(session)).toEqual(['turn:9', 'turn:10', 'turn:11', 'change:R_old'])
    olderRead.resolve([workChange('R_old', after(9, 'run_start'))])
    await older
    expect(placedKeys(session)).toEqual(['turn:9', 'turn:10', 'turn:11', 'change:R_old'])
    expect(changeCards(session)[0].anchor).toEqual(after(11))
  })

  // The old run answered turn 6 and turn 11; turn 12 is someone else's later message, so "last" and "after the last answer" differ.
  const MANY = [turn(5, 'user', 'fix it'), turn(6, 'ai', 'first part', null, { sourceRunId: 'R_old' }), turn(10, 'user', 'and the tests'),
    turn(11, 'ai', 'second part', null, { sourceRunId: 'R_old' }), turn(12, 'user', 'thanks')]

  it('follows the last answer when the card has a start seq and leaves it unplaced when it has none', async () => {
    const withStart = await openChat({ turns: { [RUNS_CHAT_A]: MANY.map((t) => ({ ...t })) }, activities: { [RUNS_CHAT_A]: [workChange('R_old', after(11))] } })
    const withoutStart = await openChat({ turns: { [RUNS_CHAT_A]: MANY.map((t) => ({ ...t })) }, activities: { [RUNS_CHAT_A]: [workChange('R_old', unplaced('ambiguous'))] } })
    expect(placedKeys(withStart.session)).toEqual(['turn:5', 'turn:6', 'turn:10', 'turn:11', 'change:R_old', 'turn:12'])
    expect(placedKeys(withoutStart.session)).toEqual(['turn:5', 'turn:6', 'turn:10', 'turn:11', 'turn:12', 'change:R_old'])
    for (const { session } of [withStart, withoutStart]) {
      await session.catchUp()
      expect(statusCodes(session)).toEqual([])
    }
    expect(placedKeys(withStart.session)).toEqual(['turn:5', 'turn:6', 'turn:10', 'turn:11', 'change:R_old', 'turn:12'])
    expect(placedKeys(withoutStart.session)).toEqual(['turn:5', 'turn:6', 'turn:10', 'turn:11', 'turn:12', 'change:R_old'])
    expect(changeCards(withoutStart.session)[0].anchor).toEqual(unplaced('ambiguous'))
  })

  it('treats a single answer as a reply anchor even without a start seq', async () => {
    const { session } = await openChat({
      turns: { [RUNS_CHAT_A]: [turn(5, 'user', 'fix it'), turn(11, 'ai', 'only answer', null, { sourceRunId: 'R_old' }), turn(12, 'user', 'thanks')] },
      activities: { [RUNS_CHAT_A]: [workChange('R_old', after(11))] },
    })
    expect(placedKeys(session)).toEqual(['turn:5', 'turn:11', 'change:R_old', 'turn:12'])
    expect(statusCodes(session)).toEqual([])
  })

  it('keeps a card last when it has no start seq and no answer, and puts start seq zero before the first turn', async () => {
    const turns = () => [turn(1, 'user', 'fix it'), turn(2, 'user', 'still there?')]
    const none = await openChat({ turns: { [RUNS_CHAT_A]: turns() }, activities: { [RUNS_CHAT_A]: [workChange('R_old', unplaced('unresolved'))] } })
    const zero = await openChat({ turns: { [RUNS_CHAT_A]: turns() }, activities: { [RUNS_CHAT_A]: [workChange('R_old', { seq: 0, position: 'after', state: 'run_start' })] } })
    // The old run has no answer, so the restore may add its own run line; only the card placement is asserted here.
    expect(placedKeys(none.session)).toEqual(['turn:1', 'turn:2', 'change:R_old'])
    expect(placedKeys(zero.session)).toEqual(['change:R_old', 'turn:1', 'turn:2'])
    await none.session.catchUp()
    await zero.session.catchUp()
    expect(placedKeys(none.session)).toEqual(['turn:1', 'turn:2', 'change:R_old'])
    expect(placedKeys(zero.session)).toEqual(['change:R_old', 'turn:1', 'turn:2'])
  })

  it('places each run card next to its own answer by anchor rather than by time and keeps an unanchored card last', async () => {
    const { session } = await openChat({
      turns: { [RUNS_CHAT_A]: [turn(5, 'user', 'fix a'), turn(6, 'ai', 'a fixed', null, { sourceRunId: 'R1' }),
        turn(7, 'user', 'fix b'), turn(8, 'ai', 'b fixed', null, { sourceRunId: 'R2' })] },
      activities: { [RUNS_CHAT_A]: [
        workChange('R2', after(8), ['src/b.ts'], '2026-10-06T08:00:00Z'), // older by time, later by anchor
        workChange('R1', after(6), ['src/a.ts'], '2026-10-06T09:00:00Z'),
        commandCard('k3', unplaced(null)),
      ] },
    })
    expect(placedKeys(session)).toEqual(['turn:5', 'turn:6', 'change:R1', 'turn:7', 'turn:8', 'change:R2', 'command:k3'])
    expect(changeCards(session).map((c) => [c.runId, c.files[0].path])).toEqual([['R2', 'src/b.ts'], ['R1', 'src/a.ts']])
    for (const card of changeCards(session)) {
      expect(session.state.turns.find((t) => t.seq === card.anchor?.seq)?.sourceRunId).toBe(card.runId)
    }
    expect(statusCodes(session)).toEqual([])
  })
})
