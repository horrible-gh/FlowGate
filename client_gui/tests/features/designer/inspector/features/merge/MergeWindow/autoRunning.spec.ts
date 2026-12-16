import { beforeEach, describe, expect, it } from 'vitest'
import { mergeQ, mergeWindowScreen, mountMergeWindow } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeRunning } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

const PROGRESS_RUN = { integrationStatus: 'integrating' }

beforeEach(() => {
  fakeClock()
})

describe('the window while the server resolves the conflict automatically', () => {
  it('shows the try number, the AI in use and the tries so far, and sends nothing by being open', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply(mergeRunning())])
    const wrapper = await mountMergeWindow(card, PROGRESS_RUN)
    expect(mergeWindowScreen(wrapper)).toBe('catching_up')
    expect(mergeQ(wrapper, 'merge-box').classes()).toContain('is-info')
    expect(mergeQ(wrapper, 'merge-box').find('h4').text()).toBe('충돌 자동 해결 중 (2/3)')
    expect(mergeQ(wrapper, 'merge-catching-up-text').text()).toBe('Codex(으)로 충돌을 맞추는 중입니다.')
    expect(mergeQ(wrapper, 'merge-log').exists()).toBe(false)
    expect(mergeQ(wrapper, 'merge-auto-box').exists()).toBe(false)
    const rows = wrapper.findAll('[data-test="merge-auto-attempt"]')
    expect(rows.map((row) => row.attributes('data-result'))).toEqual(['conflicts_left', 'running'])
    expect(rows[0].text()).toContain('충돌이 남음')
    expect(rows[0].text()).toContain('충돌 표시가 남았습니다')
    expect(rows[1].text()).toContain('다시 얹고 AI로 해결')
    expect(rows[1].text()).toContain('Codex')
    expect(wrapper.findAll('button')).toHaveLength(0)
    expect(server.actions()).toEqual([])
    expect(server.reads()).toHaveLength(1)
  })

  it('lets a person pick during automatic resolution, which stops it only on submit', async () => {
    const card = mergeCard()
    const server = mergeServer(
      card,
      [mergeReply(mergeRunning({ actions: ['ai_resolve', 'pick'], integration_status: 'conflict' }))],
      [mergeReply({ auto_resolve: { state: 'stopped_by_person' } })],
    )
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-ai').exists()).toBe(true)
    expect(server.actions()).toEqual([])
    await mergeQ(wrapper, 'merge-pick-open').trigger('click')
    expect(mergeWindowScreen(wrapper)).toBe('pick')
    expect(server.actions()).toEqual([])
    await mergeQ(wrapper, 'merge-pick-latest').trigger('click')
    await mergeQ(wrapper, 'merge-pick-submit').trigger('click')
    await waitUntil(() => server.actions().length === 1)
    expect(server.actions()).toEqual([{ action: 'pick', expected_attempt_id: 'att_4', files: [{ path: 'a.ts', side: 'latest' }] }])
    await waitUntil(() => mergeQ(wrapper, 'merge-auto-note').exists())
    expect(mergeQ(wrapper, 'merge-auto-note').text()).toBe('직접 풀기를 시작해 자동 해결을 멈췄습니다.')
  })

  it('lets a person call the AI by hand during automatic resolution', async () => {
    const card = mergeCard()
    const server = mergeServer(
      card,
      [mergeReply(mergeRunning({ actions: ['ai_resolve', 'pick'] }))],
      [mergeReply({ state: 'catching_up', actions: [], auto_resolve: { state: 'stopped_by_person' } })],
    )
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-ai').trigger('click')
    await waitUntil(() => server.actions().length === 1)
    expect(server.actions()).toEqual([{ action: 'ai_resolve', expected_attempt_id: 'att_4' }])
  })

  it('names the card AI while the first try has no AI yet', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply(mergeRunning({ auto_resolve: { state: 'running', attempt: 1, max_attempts: 3, attempts: [] } }))])
    const wrapper = await mountMergeWindow(card, PROGRESS_RUN)
    expect(mergeQ(wrapper, 'merge-box').find('h4').text()).toBe('충돌 자동 해결 중 (1/3)')
    expect(mergeQ(wrapper, 'merge-catching-up-text').text()).toContain('Claude')
    expect(wrapper.find('[data-test="merge-auto-history"]').exists()).toBe(false)
  })

  it('keeps the progress box as it was when the answer has no automatic resolution', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({
      state: 'catching_up',
      resolving: { run_id: 'run_1' },
      files: [{ path: 'a.ts', resolved: true }, { path: 'b.ts', resolved: false }],
      actions: [],
    })])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-catching-up-text').text()).toBe('겹친 파일 2개를 AI가 맞추고, 검증한 뒤 병합합니다.')
    expect(wrapper.findAll('[data-test="merge-log"] > div')).toHaveLength(4)
    expect(mergeQ(wrapper, 'merge-auto-box').exists()).toBe(false)
    expect(mergeQ(wrapper, 'merge-auto-note').exists()).toBe(false)
  })
})
