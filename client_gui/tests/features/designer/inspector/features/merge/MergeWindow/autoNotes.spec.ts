import { beforeEach, describe, expect, it } from 'vitest'
import { mergeQ, mergeWindowScreen, mountMergeWindow } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeAttempt } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { fakeClock } from '@testkit/time/fakeClock'

beforeEach(() => {
  fakeClock()
})

describe('the short automatic-resolution states', () => {
  it.each([
    ['succeeded', '충돌을 자동으로 풀었습니다.'],
    ['stopped_by_person', '직접 풀기를 시작해 자동 해결을 멈췄습니다.'],
    ['skipped_paused', '실행이 정지 중이라 자동 해결을 시작하지 않았습니다.'],
  ])('%s is one line with no box', async (state, line) => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ auto_resolve: { state, attempt: 1, max_attempts: 3, attempts: [mergeAttempt(1)], unresolved: [] } })])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-auto-note').text()).toBe(line)
    expect(mergeQ(wrapper, 'merge-auto-box').exists()).toBe(false)
    expect(wrapper.find('[data-test="merge-auto-history"]').exists()).toBe(false)
    expect(mergeWindowScreen(wrapper)).toBe('needs_choice')
    expect(mergeQ(wrapper, 'merge-ai').exists()).toBe(true)
  })

  it.each([{}, { auto_resolve: null }])('leaves the screen as it was when the answer has no automatic resolution (%j)', async (over) => {
    const card = mergeCard()
    mergeServer(card, [mergeReply(over)])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-auto-box').exists()).toBe(false)
    expect(mergeQ(wrapper, 'merge-auto-note').exists()).toBe(false)
    expect(mergeQ(wrapper, 'merge-summary').text()).toBe('자동으로 맞추지 못했습니다 · 남길 쪽을 정해 주세요.')
    expect(wrapper.findAll('[data-test="merge-files"] .mz-fr')).toHaveLength(2)
  })
})

describe('sentences with a file count', () => {
  it.each([
    ['ko', '자동으로 맞추지 못했습니다 · 남길 쪽을 정해 주세요.'],
    ['en', "This card's result and the latest code changed the same lines. Decide whose intent to keep."],
    ['ja', 'このカードの結果と最新コードが同じ箇所を変更しました。どちらの意図に従うか決めてください。'],
  ] as const)('%s: a paused conflict without a count drops the counted part', async (locale, sentence) => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ files: [], auto_resolve: { state: 'skipped_paused', attempts: [] } })])
    const wrapper = await mountMergeWindow(card, undefined, { locale })
    const text = mergeQ(wrapper, 'merge-summary').text()
    expect(text).toBe(sentence)
    expect(text).not.toMatch(/\(\s*(file\(s\)|重なったファイル\s*件)\)/)
    expect(text).not.toContain('{count}')
  })

  it('puts the number the server counted into the sentence of a paused conflict', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ files: [], auto_resolve: { state: 'skipped_paused', count: 3, attempts: [] } })])
    const wrapper = await mountMergeWindow(card, undefined, { locale: 'en' })
    expect(mergeQ(wrapper, 'merge-summary').text()).toContain('(3 file(s))')
    expect(mergeQ(wrapper, 'merge-auto-note').text()).toBe('The run is paused, so automatic resolution did not start.')
  })

  it('reads the progress box without a count when it has no file list', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ state: 'catching_up', resolving: { run_id: 'run_1' }, files: [], actions: [] })])
    const wrapper = await mountMergeWindow(card, undefined, { locale: 'en' })
    expect(mergeQ(wrapper, 'merge-catching-up-text').text()).toBe(
      "An AI is reconciling the files that overlap the latest group code, by this card's instruction and report. This screen changes when it ends.",
    )
    const log = wrapper.findAll('[data-test="merge-log"] > div').map((row) => row.text())
    expect(log.slice(0, 2)).toEqual(['✓ Files overlapping the latest group code', '● Reconciling the overlapping files — Claude'])
  })
})
