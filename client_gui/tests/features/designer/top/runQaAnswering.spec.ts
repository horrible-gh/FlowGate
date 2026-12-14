// While an AI holds a card's question ("Answering Q"): the run commands wait for an idle or paused run the server says an
// AI holds (the server refuses them too), a running run keeps pause and stop, and the band line reads "실행 중 · Q 답변 중"
// only while an AI holds a question. The run read carries the new fields only when the server sends them.
import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { ALL_MENU_TARGETS, isMenuCommandEnabled, runBandTone, runBandView, runButtonPhase, runCommandHold, runPhaseOf, type DesignerMenuTargets } from '@/features/designer/top/designerTop'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'
import { toQuestionState } from '@/features/project/flowCanvasApi'
import { toFlowRun, toQaResponders } from '@/features/project/flowRunApi'
import type { FlowQaResponder } from '@/features/project/types'

const held = (run: Parameters<typeof runCommandHold>[0]): DesignerMenuTargets => ({ ...ALL_MENU_TARGETS, runHold: runCommandHold(run) })

const responder = (over: Partial<FlowQaResponder> = {}): FlowQaResponder => ({
  label: '작업 A · Q 답변', nodeKey: 'gn_a', cardName: '작업 A', itemId: 11, seq: 1, docId: 'p.m.0001.0002-T',
  responderRunId: 'air_r1', providerId: 'aip_b', state: 'answering', ...over,
})

describe('the run commands while an AI holds a card\'s question', () => {
  it('an idle run holds next and all, a paused run holds resume; the paused run\'s stop stays', () => {
    const idle = { status: 'idle', idleReason: 'needs_intervention', qaResponding: true }
    expect(runCommandHold(idle)).toBe(true)
    expect(isMenuCommandEnabled('run.next', 'idle', held(idle))).toBe(false)
    expect(isMenuCommandEnabled('run.all', 'idle', held(idle))).toBe(false)
    const paused = { status: 'paused', qaResponding: true }
    expect(runCommandHold(paused)).toBe(true)
    expect(isMenuCommandEnabled('run.resume', 'paused', held(paused))).toBe(false)
    expect(isMenuCommandEnabled('run.stop', 'paused', held(paused))).toBe(true)
    // released at once by the next read without it (a person's turn, or the answer came back)
    for (const status of ['idle', 'paused'] as const) {
      const after = { status, qaResponding: false }
      expect(runCommandHold(after)).toBe(false)
      expect(isMenuCommandEnabled(status === 'idle' ? 'run.all' : 'run.resume', status, held(after))).toBe(true)
    }
  })

  it('a running run whose question an AI answers keeps pause and stop (never held, the phase stays running)', () => {
    const running = { status: 'running', qaResponding: true }
    expect(runCommandHold(running)).toBe(false)
    expect(runPhaseOf(running.status)).toBe('running')
    expect(isMenuCommandEnabled('run.pause', 'running', held(running))).toBe(true)
    expect(isMenuCommandEnabled('run.stop', 'running', held(running))).toBe(true)
    expect(runCommandHold({ status: 'stopping', qaResponding: true })).toBe(false)
  })

  it('the Toolbar of a running run that answers a question shows pause and stop enabled and sends them', async () => {
    const band = runBandView({ status: 'running', mode: 'full', qaResponding: true })
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'running', density: 'normal', zoom: 100, runBand: band, targets: held({ status: 'running', qaResponding: true }) } })
    const buttons = wrapper.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map((b) => [b.attributes('data-command'), b.attributes('disabled') === undefined])).toEqual([['run.pause', true], ['run.stop', true]])
    for (const button of buttons) await button.trigger('click')
    expect(wrapper.emitted('command')).toEqual([['run.pause'], ['run.stop']])
  })

  it('an idle run an AI answers for offers pause and stop (the running run\'s buttons); next and all are not offered', async () => {
    const run = { status: 'idle', idleReason: 'waiting_answer', qaResponding: true }
    expect(runButtonPhase(run)).toBe('running')
    expect(runPhaseOf(run.status)).toBe('idle')                                 // the band keeps the server's status
    for (const after of [{ status: 'idle', qaResponding: false }, { status: 'idle' }, { status: 'paused', qaResponding: true }, null]) {
      expect(runButtonPhase(after)).toBe(runPhaseOf(after?.status))             // a person's wait / older server / others: as before
    }
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: runButtonPhase(run), density: 'normal', zoom: 100, runBand: runBandView(run), targets: held(run) } })
    const buttons = wrapper.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map((b) => [b.attributes('data-command'), b.attributes('disabled') === undefined])).toEqual([['run.pause', true], ['run.stop', true]])
    expect(wrapper.get('[data-test="designer-run-qa-band"]').text()).toBe('실행 중 · Q 답변 중')
    for (const button of buttons) await button.trigger('click')
    expect(wrapper.emitted('command')).toEqual([['run.pause'], ['run.stop']])
    expect(isMenuCommandEnabled('run.next', runButtonPhase(run), held(run))).toBe(false)
    expect(isMenuCommandEnabled('run.all', runButtonPhase(run), held(run))).toBe(false)
  })

  it('the Toolbar of a paused run that answers a question keeps resume disabled', async () => {
    const run = { status: 'paused', qaResponding: true }
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'paused', density: 'normal', zoom: 100, runBand: runBandView(run), targets: held(run) } })
    const resume = wrapper.get('[data-command="run.resume"]')
    expect(resume.attributes('disabled')).toBeDefined()
    expect(wrapper.get('[data-command="run.stop"]').attributes('disabled')).toBeUndefined()
  })
})

describe('the band line "Running · Answering Q"', () => {
  it('runBandView tells it for idle, running and paused runs the server says an AI holds, never for a stopping run', () => {
    for (const status of ['idle', 'running', 'paused']) {
      const band = runBandView({ status, idleReason: status === 'idle' ? 'needs_intervention' : null, qaResponding: true, qaResponders: [responder(), responder({ itemId: 12, seq: 2 }), responder({ label: '작업 B · Q 답변', nodeKey: 'gn_b', itemId: 13 })] })!
      expect(band.qaResponding).toBe(true)
      expect(band.qaLabels).toEqual(['작업 A · Q 답변', '작업 B · Q 답변'])
      expect(runBandTone(band)).toBe('info')                                   // a working run's colour
    }
    expect(runBandView({ status: 'stopping', qaResponding: true })!.qaResponding).toBe(false)
    for (const qaResponding of [false, undefined]) {
      const band = runBandView({ status: 'idle', idleReason: 'needs_intervention', qaResponding })!
      expect(band.qaResponding).toBe(false)
      expect(band.qaLabels).toEqual([])
      expect(runBandTone(band)).toBe('warning')                                // a person's wait, as before
    }
  })

  it('the Toolbar draws the line only while an AI holds a question, with the cards in its tooltip', async () => {
    const run = { status: 'idle', idleReason: 'needs_intervention', qaResponding: true, qaResponders: [responder()] }
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'idle', density: 'normal', zoom: 100, runBand: runBandView(run), targets: held(run) } })
    const line = wrapper.get('[data-test="designer-run-qa-band"]')
    expect(line.attributes('role')).toBe('status')
    expect(line.text()).toBe('실행 중 · Q 답변 중')
    expect(line.attributes('title')).toBe('Q 답변: 작업 A · Q 답변')
    // Q-6 on screen: next and all wait beside it
    expect(wrapper.findAll('[data-test="designer-tool-run"]').map((b) => b.attributes('disabled') !== undefined)).toEqual([true, true])
  })

  it('no line for a person\'s wait, an older server, a stopping run or without a work target', async () => {
    for (const run of [{ status: 'idle', idleReason: 'needs_intervention', qaResponding: false }, { status: 'idle', idleReason: 'needs_intervention' }, { status: 'stopping', qaResponding: true }]) {
      const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: runPhaseOf(run.status), density: 'normal', zoom: 100, runBand: runBandView(run) } })
      expect(wrapper.find('[data-test="designer-run-qa-band"]').exists()).toBe(false)
      expect(wrapper.find('[role="status"]').exists()).toBe(false)
      wrapper.unmount()
    }
    const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'running', density: 'normal', zoom: 100, disabled: true, runBand: runBandView({ status: 'running', qaResponding: true }) } })
    expect(wrapper.find('[data-test="designer-run-qa-band"]').exists()).toBe(false)
  })

  it('the line has words in ko / en / ja', async () => {
    const run = { status: 'running', qaResponding: true }
    for (const [locale, words] of [['en', 'Running · Answering Q'], ['ja', '実行中 · Q回答中']] as const) {
      const { wrapper } = await mountApp(DesignerToolbar, { props: { runPhase: 'running', density: 'normal', zoom: 100, runBand: runBandView(run) }, locale })
      expect(wrapper.get('[data-test="designer-run-qa-band"]').text()).toBe(words)
      wrapper.unmount()
    }
  })
})

describe('the run read carries the new fields', () => {
  const block = (extra: Record<string, unknown> = {}) => ({
    run_id: 'run_1', flow_id: 'f', revision_no: 1, status: 'running', mode: 'full', open_node_keys: ['gn_a'], last_event_seq: 17, ...extra,
  })

  it('qa_responders: kept only when sent, entries without a label or card left out', () => {
    const run = toFlowRun(block({
      qa_responding: true,
      qa_responders: [
        { label: '작업 A · Q 답변', node_key: 'gn_a', card_name: '작업 A', item_id: 11, seq: 1, doc_id: 'd1', responder_run_id: 'air_r1', provider_id: 'aip_b', state: 'answering' },
        { label: '작업 B · Q 답변', node_key: 'gn_b', card_name: '작업 B', item_id: 12, seq: 2, doc_id: 'd2', responder_run_id: null, provider_id: null, state: 'retry_wait' },
        { label: '', node_key: 'gn_c' }, { label: 'x' }, 'junk',
      ],
    }))!
    expect(run.qaResponders).toEqual([
      responder({ docId: 'd1' }),
      responder({ label: '작업 B · Q 답변', nodeKey: 'gn_b', cardName: '작업 B', itemId: 12, seq: 2, docId: 'd2', responderRunId: null, providerId: null, state: 'retry_wait' }),
    ])
    expect('qaResponders' in toFlowRun(block())!).toBe(false)                   // an older server: not told
    expect(toQaResponders('nope')).toEqual([])
  })

  it('node_runs[].question_state: ai_answering / awaiting_human, anything else null, absent when not sent', () => {
    const run = toFlowRun(block({ node_runs: [
      { node_key: 'gn_a', status: 'open', question: true, question_state: 'ai_answering' },
      { node_key: 'gn_b', status: 'open', question: true, question_state: 'awaiting_human' },
      { node_key: 'gn_c', status: 'open', question: false, question_state: null },
      { node_key: 'gn_d', status: 'open', question: true },
    ] }))!
    expect(run.nodeRuns!.map((n) => n.questionState)).toEqual(['ai_answering', 'awaiting_human', null, undefined])
    expect('questionState' in run.nodeRuns![3]).toBe(false)
    expect(toQuestionState('something')).toBeNull()
  })
})
