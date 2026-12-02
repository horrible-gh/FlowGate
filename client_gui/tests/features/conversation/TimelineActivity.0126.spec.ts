import { mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { resetChangeFold } from '@/features/conversation/changeFold'
import TimelineActivity from '@/features/conversation/TimelineActivity.vue'
import type { WorkChangeActivity } from '@/features/conversation/types'

// flowgate.v02test.0126 (ported from 0073 #41): a 「작업 변경」 card with more than 5 files starts folded, opens by its header
// button (aria-expanded / aria-controls), keeps its state per run id outside the component, and a card
// with 5 files or fewer looks as before.
registerAppMessages(i18n)

let wrapper: VueWrapper | null = null

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  resetChangeFold()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

function change(n: number, runId = 'run-46'): WorkChangeActivity {
  const files = Array.from({ length: n }, (_, i) => ({
    path: `src/dir${i % 3}/file${i + 1}.ts`,
    status: i % 2 === 0 ? 'M' : 'A',
    insertions: 2,
    deletions: 1,
  }))
  return { kind: 'change', id: runId, runId, createdAt: null, files, filesChanged: n, insertions: n * 2, deletions: n, anchor: null }
}

function mountCard(activity: WorkChangeActivity) {
  wrapper = mount(TimelineActivity, { props: { activity }, attachTo: document.body, global: { plugins: [i18n] } })
  return wrapper
}

const find = (sel: string) => wrapper!.find(`[data-test="${sel}"]`)
const fold = () => find('tl-change-fold')

describe('change card fold (0126, from 0073 #41)', () => {
  it('starts folded with 46 files: totals and [변경 보기] only, no list', () => {
    mountCard(change(46))
    expect(fold().exists()).toBe(true)
    expect(fold().element.tagName).toBe('BUTTON')
    expect(fold().attributes('type')).toBe('button')
    expect(fold().attributes('aria-expanded')).toBe('false')
    expect(find('tl-change-files').exists()).toBe(false)
    expect(wrapper!.findAll('[data-test="tl-change-file"]')).toHaveLength(0)
    expect(find('tl-change-count').text()).toBe('46 files')
    expect(find('tl-change-added').text()).toBe('+92')
    expect(find('tl-change-removed').text()).toBe('−46')
    expect(wrapper!.find('.tl-change-name').text()).toBe('file1.ts 외 45')
    expect(find('tl-change-open').exists()).toBe(true)
  })

  it('emits open-change while folded', async () => {
    mountCard(change(46))
    await find('tl-change-open').trigger('click')
    expect(wrapper!.emitted('open-change')).toHaveLength(1)
  })

  it('unfolds and folds again through the header button (aria-expanded, aria-controls, scroll class)', async () => {
    mountCard(change(46))
    await fold().trigger('click')
    expect(fold().attributes('aria-expanded')).toBe('true')
    const list = find('tl-change-files')
    expect(list.exists()).toBe(true)
    expect(list.attributes('id')).toBe('tl-change-files-run-46')
    expect(fold().attributes('aria-controls')).toBe(list.attributes('id'))
    expect(list.classes()).toContain('tl-change-files--scroll')
    expect(wrapper!.findAll('[data-test="tl-change-file"]')).toHaveLength(46)
    expect(fold().attributes('title')).toBe('파일 목록 접기')
    await fold().trigger('click')
    expect(fold().attributes('aria-expanded')).toBe('false')
    expect(find('tl-change-files').exists()).toBe(false)
    expect(fold().attributes('title')).toBe('파일 목록 펼치기')
  })

  it('emits open-file(runId, path) when an unfolded file is pressed', async () => {
    mountCard(change(46))
    await fold().trigger('click')
    await wrapper!.findAll('[data-test="tl-change-file"]')[2]!.trigger('click')
    expect(wrapper!.emitted('open-file')).toEqual([['run-46', 'src/dir2/file3.ts']])
  })

  it('keeps the state when the component is mounted again, per run id', async () => {
    mountCard(change(46))
    await fold().trigger('click')
    wrapper!.unmount()
    mountCard(change(46))
    expect(fold().attributes('aria-expanded')).toBe('true')
    expect(find('tl-change-files').exists()).toBe(true)
    wrapper!.unmount()
    mountCard(change(46, 'run-other'))
    expect(fold().attributes('aria-expanded')).toBe('false')
    expect(find('tl-change-files').exists()).toBe(false)
  })

  it('keeps the state when the timeline redraws the run with a new activity object', async () => {
    mountCard(change(46))
    await fold().trigger('click')
    await wrapper!.setProps({ activity: change(46) })
    expect(fold().attributes('aria-expanded')).toBe('true')
    expect(wrapper!.findAll('[data-test="tl-change-file"]')).toHaveLength(46)
  })

  it('shows every file of a card with 5 files as before: plain header, no fold button, id or scroll class', () => {
    mountCard(change(5, 'run-5'))
    expect(fold().exists()).toBe(false)
    expect(wrapper!.find('.tl-act-head').element.tagName).toBe('DIV')
    const list = find('tl-change-files')
    expect(list.exists()).toBe(true)
    expect(list.attributes('id')).toBeUndefined()
    expect(list.classes()).not.toContain('tl-change-files--scroll')
    expect(wrapper!.findAll('[data-test="tl-change-file"]')).toHaveLength(5)
  })

  it('folds from the 6th file on', () => {
    mountCard(change(6, 'run-6'))
    expect(fold().attributes('aria-expanded')).toBe('false')
    expect(find('tl-change-files').exists()).toBe(false)
  })

  it('tells how many rows are left below an unfolded list and drops the hint at the end (0126 scroll hint)', async () => {
    mountCard(change(12, 'run-12'))
    await fold().trigger('click')
    expect(find('tl-change-more').exists()).toBe(false)
    const list = find('tl-change-files').element as HTMLElement
    const rows = Array.from(list.children) as HTMLElement[]
    // jsdom has no layout: 12 rows at a 21px pitch (19px row) in a 197px box.
    let top = 0
    Object.defineProperty(list, 'scrollHeight', { configurable: true, get: () => 12 * 21 })
    Object.defineProperty(list, 'clientHeight', { configurable: true, get: () => 197 })
    Object.defineProperty(list, 'scrollTop', { configurable: true, get: () => top })
    list.getBoundingClientRect = () => ({ top: 0, bottom: 197 }) as DOMRect
    rows.forEach((row, i) => {
      row.getBoundingClientRect = () => ({ top: i * 21 - top, bottom: i * 21 + 19 - top }) as DOMRect
    })
    await find('tl-change-files').trigger('scroll')
    expect(find('tl-change-more').text()).toContain('아래에 3개 더')
    expect(find('tl-change-scroll').classes()).toContain('is-more')
    top = 12 * 21 - 197
    await find('tl-change-files').trigger('scroll')
    expect(find('tl-change-more').exists()).toBe(false)
    expect(find('tl-change-scroll').classes()).not.toContain('is-more')
  })

  it.each(['ko', 'en', 'ja'] as const)('has the fold wording in %s', async (locale) => {
    i18n.global.locale.value = locale
    mountCard(change(46))
    const closed = fold().attributes('title')!
    expect(closed).not.toContain('gui.conversation.change')
    await fold().trigger('click')
    const open = fold().attributes('title')!
    expect(open).not.toContain('gui.conversation.change')
    expect(open).not.toBe(closed)
  })
})
