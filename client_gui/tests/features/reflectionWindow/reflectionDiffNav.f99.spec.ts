// F99-7 — the 파일 비교 window moves between changes: change ranges, folded unchanged stretches, ▲▼ and the scrollbar marks.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import ReflectionDiffWindow from '@/features/reflectionWindow/ReflectionDiffWindow.vue'
import { reflectionFileRead, type ReflectionFileContent } from '@/features/reflectionWindow/reflectionApi'
import {
  reflectionDiff,
  reflectionDiffHunks,
  reflectionDiffMarkerGroups,
  reflectionDiffMarkers,
  reflectionDiffMarkerTarget,
  reflectionDiffView,
  reflectionInlineChange,
  reflectionRevealLeft,
} from '@/features/reflectionWindow/reflectionDiff'
import type { ReflectionDiffWin } from '@/features/reflectionWindow/reflectionWindows'

vi.mock('@/features/reflectionWindow/reflectionApi', async (original) => ({
  ...(await original<typeof import('@/features/reflectionWindow/reflectionApi')>()),
  reflectionFileRead: vi.fn(),
  reflectionFileDownload: vi.fn(),
}))
registerAppMessages(i18n)

/** 400 lines; `changed` (1-based) lines get a new text — each one apart from the others is its own change. */
function texts(changed: readonly number[], total = 400): [string, string] {
  const before = Array.from({ length: total }, (_, i) => `line ${i + 1}`)
  const after = before.map((line, i) => (changed.includes(i + 1) ? `${line} changed` : line))
  return [before.join('\n'), after.join('\n')]
}
const THIRTEEN = [179, 190, 201, 212, 223, 234, 245, 256, 267, 278, 289, 300, 380]

describe('비교 창 변경 위치 이동 (F99-7) — pure parts', () => {
  it('hunks: one per change, as many as `changes`, with the column where the line differs', () => {
    const diff = reflectionDiff(...texts(THIRTEEN))
    const hunks = reflectionDiffHunks(diff.rows)
    expect(diff.changes).toBe(13)
    expect(hunks).toHaveLength(13)
    expect(hunks[0]).toEqual({ start: 178, end: 179, column: 'line 179'.length })
    expect(diff.rows[hunks[0].start].before?.no).toBe(179)
    // an added line starts its change at the line start; neighbouring rows are one change
    expect(reflectionDiffHunks(reflectionDiff('a\nb\nc', 'a\nx\ny\nb\nc').rows)).toEqual([{ start: 1, end: 3, column: 0 }])
    expect(reflectionDiffHunks(reflectionDiff('a\nb', 'a\nb').rows)).toEqual([])
  })

  it('inline change: the part between the common start and end; a surrogate pair is not split', () => {
    expect(reflectionInlineChange('const a = 1', 'const a = 22')).toEqual({ start: 10, beforeEnd: 11, afterEnd: 12 })
    expect(reflectionInlineChange('abc', 'abc!')).toEqual({ start: 3, beforeEnd: 3, afterEnd: 4 })
    expect(reflectionInlineChange('x😀y', 'x😁y').start).toBe(1)
  })

  it('view: unchanged stretches fold, keeping 3 rows by each change; line numbers stay; an expanded fold is shown', () => {
    const diff = reflectionDiff(...texts([179, 190]))
    const hunks = reflectionDiffHunks(diff.rows)
    const view = reflectionDiffView(diff.rows.length, hunks)
    expect(view[0]).toEqual({ kind: 'fold', start: 0, end: 175 })
    expect(view.slice(1, 5)).toEqual([175, 176, 177, 178].map((row) => ({ kind: 'row', row })))
    // 10 rows between the two changes: 3 + fold of 4 + 3
    expect(view.filter((item) => item.kind === 'fold')).toEqual([
      { kind: 'fold', start: 0, end: 175 },
      { kind: 'fold', start: 182, end: 186 },
      { kind: 'fold', start: 193, end: 400 },
    ])
    const open = reflectionDiffView(diff.rows.length, hunks, new Set([0]))
    expect(open.slice(0, 179).every((item, index) => item.kind === 'row' && item.row === index)).toBe(true)
    // fewer than 4 hidden rows are shown; no change → nothing folds
    const near = reflectionDiff(...texts([10, 16], 30))
    expect(reflectionDiffView(near.rows.length, reflectionDiffHunks(near.rows)).filter((item) => item.kind === 'fold')).toEqual([
      { kind: 'fold', start: 0, end: 6 },
      { kind: 'fold', start: 19, end: 30 },
    ])
    expect(reflectionDiffView(3, [])).toHaveLength(3)
  })

  it('markers: each change at its place among the shown rows', () => {
    const view = reflectionDiffView(20, [{ start: 10, end: 12, column: 0 }], new Set(), 3, 4)
    expect(view.length).toBe(1 + 3 + 2 + 3 + 1)
    expect(reflectionDiffMarkers(view, [{ start: 10, end: 12, column: 0 }])).toEqual([{ top: 4 / 10, size: 2 / 10 }])
    expect(reflectionDiffMarkers([], [])).toEqual([])
  })

  it('marker groups: marks that would overlap at the strip height are drawn as one, and a click steps through its changes', () => {
    // 400 shown rows beside a 240 px strip: two one-row changes two rows apart start 1.2 px apart → one mark
    const markers = [{ top: 100 / 400, size: 1 / 400 }, { top: 102 / 400, size: 1 / 400 }, { top: 300 / 400, size: 1 / 400 }]
    const groups = reflectionDiffMarkerGroups(markers, 240)
    expect(groups.map(({ first, last }) => [first, last])).toEqual([[0, 1], [2, 2]])
    expect(groups[0].top).toBe(100 / 400)
    expect(groups[0].size * 240).toBeCloseTo(1.2 + 3)
    expect(groups[1].size * 240).toBeCloseTo(3)
    // dense changes: every drawn mark is at least 3 px and starts at least 1 px below the one above
    const dense = Array.from({ length: 40 }, (_, i) => ({ top: (i * 3) / 400, size: 1 / 400 }))
    const drawn = reflectionDiffMarkerGroups(dense, 240)
    drawn.forEach((group, i) => {
      expect(group.size * 240).toBeGreaterThanOrEqual(3 - 1e-9)
      if (i > 0) expect(group.top * 240).toBeGreaterThanOrEqual((drawn[i - 1].top + drawn[i - 1].size) * 240 + 1 - 1e-9)
    })
    // every change belongs to exactly one drawn mark, in order
    expect(drawn.flatMap((group) => Array.from({ length: group.last - group.first + 1 }, (_, k) => group.first + k))).toEqual(dense.map((_, i) => i))
    // 4 px apart is enough for two marks of 3 px with 1 px between
    expect(reflectionDiffMarkerGroups([{ top: 0, size: 0 }, { top: 4 / 240, size: 0 }], 240)).toHaveLength(2)
    // no known height: one mark per change
    expect(reflectionDiffMarkerGroups(markers, 0).map(({ first, last }) => [first, last])).toEqual([[0, 0], [1, 1], [2, 2]])
    // a click goes to the mark's first change, then to each next one of it, then back to its first
    expect(reflectionDiffMarkerTarget(groups[0], 2)).toBe(0)
    expect(reflectionDiffMarkerTarget(groups[0], 0)).toBe(1)
    expect(reflectionDiffMarkerTarget(groups[0], 1)).toBe(0)
    expect(reflectionDiffMarkerTarget(groups[1], 0)).toBe(2)
  })

  it('sideways: to the leftmost changed part that is off screen, among all parts of the change', () => {
    expect(reflectionRevealLeft([], 300)).toBe(0)
    expect(reflectionRevealLeft([{ left: 100, width: 10 }], 300)).toBe(0)
    // the first line's part is in view, the second line's is after a long common start
    expect(reflectionRevealLeft([{ left: 100, width: 10 }, { left: 900, width: 10 }], 300)).toBe(820)
    expect(reflectionRevealLeft([{ left: 1500, width: 10 }, { left: 900, width: 10 }], 300)).toBe(820)
    // in view when its start and up to half the pane of it fit
    expect(reflectionRevealLeft([{ left: 100, width: 400 }], 300)).toBe(0)
    expect(reflectionRevealLeft([{ left: 200, width: 400 }], 300)).toBe(120)
  })
})

describe('비교 창 변경 위치 이동 (F99-7) — window', () => {
  let wrapper: VueWrapper | null = null
  afterEach(() => {
    wrapper?.unmount()
    wrapper = null
    document.body.innerHTML = ''
  })

  const side = (text: string | null, exists = true) => ({ exists, size: text?.length ?? null, text, truncated: false })
  async function open(before: string | null, after: string | null, extra: Partial<ReflectionFileContent> = {}) {
    i18n.global.locale.value = 'ko'
    vi.mocked(reflectionFileRead).mockResolvedValue({
      fileId: 1, path: 'WorkspaceDetailView.vue', changeType: 'M', isBinary: false, commitSha: null, commitKind: 'work',
      before: side(before, before !== null), after: side(after, after !== null), ...extra,
    })
    const win = { key: 'w', card: { flowId: 'f', nodeKey: 'n', title: 'c' }, minimized: false, x: 0, y: 0, raise: 0,
      file: { fileId: 1, path: 'WorkspaceDetailView.vue', changeType: 'M', commitShort: 'abc1234' } } as ReflectionDiffWin
    wrapper = mount(ReflectionDiffWindow, { props: { win }, attachTo: document.body, global: { plugins: [i18n], stubs: { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } } } })
    await flushPromises()
    return wrapper
  }
  const position = (w: VueWrapper) => w.get('[data-test="reflection-diff-position"]').text()
  const currentNumbers = (w: VueWrapper) => w.get('[data-side="before"]').findAll('.is-current .reflection-diff-no').map((el) => el.text())

  it('opens at change 1/13 (line 179), ▲▼ step through the 13 changes and both sides mark the current one', async () => {
    const w = await open(...texts(THIRTEEN))
    expect(position(w)).toBe('변경 1/13')
    expect(currentNumbers(w)).toEqual(['179'])
    expect(w.get('[data-side="after"]').findAll('.is-current .reflection-diff-no').map((el) => el.text())).toEqual(['179'])
    expect(w.get('[data-test="reflection-diff-prev"]').attributes('disabled')).toBeDefined()
    await w.get('[data-test="reflection-diff-next"]').trigger('click')
    await w.get('[data-test="reflection-diff-next"]').trigger('click')
    expect(position(w)).toBe('변경 3/13')
    expect(currentNumbers(w)).toEqual(['201'])
    for (let i = 0; i < 12; i++) await w.get('[data-test="reflection-diff-next"]').trigger('click')
    expect(position(w)).toBe('변경 13/13')
    expect(w.get('[data-test="reflection-diff-next"]').attributes('disabled')).toBeDefined()
    await w.get('[data-test="reflection-diff-prev"]').trigger('click')
    expect(position(w)).toBe('변경 12/13')
    // the marks beside the scrollbar: one per change, a click moves there
    const markers = w.findAll('[data-test="reflection-diff-marker"]')
    expect(markers).toHaveLength(13)
    await markers[4].trigger('click')
    expect(position(w)).toBe('변경 5/13')
    expect(currentNumbers(w)).toEqual(['223'])
  })

  it('folds unchanged stretches with the original line numbers; a click opens the stretch on both sides', async () => {
    const w = await open(...texts(THIRTEEN))
    const fold = w.get('[data-side="before"] [data-test="reflection-diff-fold"]')
    expect(fold.text()).toContain('175줄 같음')
    expect(w.get('[data-side="before"]').findAll('[data-test="reflection-diff-line"]')[0].text()).toContain('176')
    await fold.trigger('click')
    for (const key of ['before', 'after']) {
      const lines = w.get(`[data-side="${key}"]`).findAll('[data-test="reflection-diff-line"]')
      expect(lines[0].get('.reflection-diff-no').text()).toBe('1')
    }
    expect(w.findAll('[data-side="before"] [data-test="reflection-diff-fold"]').length).toBe(w.findAll('[data-side="after"] [data-test="reflection-diff-fold"]').length)
  })

  it('marks the changed part of a replaced line', async () => {
    const w = await open('keep\nconst value = 1\nkeep', 'keep\nconst value = 2\nkeep')
    expect(w.get('[data-side="before"] [data-test="reflection-diff-inline"]').text()).toBe('1')
    expect(w.get('[data-side="after"] [data-test="reflection-diff-inline"]').text()).toBe('2')
  })

  it('no change: no position, ▲▼ off, no marks; a new file keeps its empty 반영 전', async () => {
    const same = await open('a\nb', 'a\nb')
    expect(position(same)).toBe('변경된 줄 없음')
    expect(same.get('[data-test="reflection-diff-prev"]').attributes('disabled')).toBeDefined()
    expect(same.get('[data-test="reflection-diff-next"]').attributes('disabled')).toBeDefined()
    expect(same.find('[data-test="reflection-diff-overview"]').exists()).toBe(false)
    same.unmount()
    wrapper = null
    const added = await open(null, 'x\ny')
    expect(added.get('[data-side="before"] [data-test="reflection-diff-empty"]').exists()).toBe(true)
    expect(position(added)).toBe('변경 1/1')
  })

  describe('with layout stubbed (jsdom has none)', () => {
    const proto = HTMLElement.prototype
    // the last three are stubbed only by the tests that look at the scroll near the end (restored with the rest)
    const keys = ['offsetLeft', 'offsetWidth', 'clientWidth', 'clientHeight', 'scrollLeft', 'offsetTop', 'scrollHeight', 'scrollTop'] as const
    let saved: Array<readonly [string, PropertyDescriptor | undefined]> = []
    const scrolled = new WeakMap<HTMLElement, number>()
    /** 7 px per character after a 54 px gutter, for the marked part of a line. */
    const textBefore = (el: HTMLElement) => {
      let length = 0
      for (let node = el.previousSibling; node; node = node.previousSibling) if (node.nodeType === Node.TEXT_NODE) length += node.textContent?.length ?? 0
      return length
    }
    const define = (key: string, get: (el: HTMLElement) => number, set?: (el: HTMLElement, value: number) => void) =>
      Object.defineProperty(proto, key, { configurable: true, get(this: HTMLElement) { return get(this) }, ...(set ? { set(this: HTMLElement, value: number) { set(this, value) } } : {}) })
    beforeEach(() => {
      saved = keys.map((key) => [key, Object.getOwnPropertyDescriptor(proto, key)] as const)
      const inline = (el: HTMLElement) => el.classList.contains('reflection-diff-inline')
      define('offsetLeft', (el) => (inline(el) ? 54 + 7 * textBefore(el) : 0))
      define('offsetWidth', (el) => (inline(el) ? 7 * (el.textContent?.length ?? 0) : 0))
      define('clientWidth', (el) => (el.classList.contains('reflection-diff-text') ? 300 : 0))
      define('clientHeight', (el) => (el.classList.contains('reflection-diff-overview') ? 20 : 0))
      define('scrollLeft', (el) => scrolled.get(el) ?? 0, (el, value) => scrolled.set(el, value))
    })
    afterEach(() => {
      for (const [key, descriptor] of saved) {
        if (descriptor) Object.defineProperty(proto, key, descriptor)
        else delete (proto as unknown as Record<string, unknown>)[key]
      }
    })
    const scrollLefts = (w: VueWrapper) => w.findAll('[data-test="reflection-diff-text"]').map((pane) => (pane.element as HTMLElement).scrollLeft)
    const long = 'x'.repeat(200)
    // the changed part after the 200 common characters starts at 54 + 7 × 200 = 1454 px; the pane shows 300 px

    it('a changed character off screen next to an added line: both sides scroll to it', async () => {
      const w = await open(`keep\n${long}a\nkeep`, `keep\n${long}b\nadded\nkeep`)
      await nextTick()
      expect(position(w)).toBe('변경 1/1')
      expect(scrollLefts(w)).toEqual([1454 - 80, 1454 - 80])
    })

    it('the first line\'s change in view, the second line\'s off screen: both sides scroll to the second', async () => {
      const w = await open(`keep\nkey = 1\n${long}c\nkeep`, `keep\nkey = 2\n${long}d\nkeep`)
      await nextTick()
      expect(position(w)).toBe('변경 1/1')
      expect(w.findAll('[data-side="after"] .is-current [data-test="reflection-diff-inline"]').map((mark) => mark.text())).toEqual(['2', 'd'])
      expect(scrollLefts(w)).toEqual([1454 - 80, 1454 - 80])
    })

    it('every change in view from the line start: no sideways scroll', async () => {
      const w = await open('keep\nkey = 1\nkeep', 'keep\nkey = 2\nkeep')
      await nextTick()
      expect(scrollLefts(w)).toEqual([0, 0])
    })

    describe('scrolling to the last change', () => {
      // 20 lines, changes at lines 1, 5, 9, 13, 17, 20: nothing folds, 20 rows of 19 px after 6 px padding (392 px in all);
      // the last change's row starts at 6 + 19 × 19 = 367 px. A pane is 100 px high, less 16 px for a note line under it.
      const twenty = () => texts([1, 5, 9, 13, 17, 20], 20)
      const topOf = new WeakMap<HTMLElement, number>()
      function stubVertical(less: (pane: HTMLElement) => number) {
        const pane = (el: HTMLElement) => el.classList.contains('reflection-diff-text')
        define('offsetTop', (el) => (el.dataset.row !== undefined && el.parentElement ? 6 + 19 * Array.prototype.indexOf.call(el.parentElement.children, el) : 0))
        define('scrollHeight', (el) => (pane(el) ? 12 + 19 * (el.firstElementChild?.children.length ?? 0) : 0))
        define('clientHeight', (el) => (pane(el) ? 100 - less(el) : el.classList.contains('reflection-diff-overview') ? 20 : 0))
        // like a browser: a pane scrolls no further than its content allows
        define('scrollTop', (el) => topOf.get(el) ?? 0, (el, value) => topOf.set(el, Math.max(0, Math.min(value, el.scrollHeight - el.clientHeight))))
      }
      const panes = (w: VueWrapper) => w.findAll('[data-test="reflection-diff-text"]').map((pane) => pane.element as HTMLElement)
      async function toLast(w: VueWrapper) {
        while (w.get('[data-test="reflection-diff-next"]').attributes('disabled') === undefined) await w.get('[data-test="reflection-diff-next"]').trigger('click')
        await nextTick()
        expect(position(w)).toBe('변경 6/6')
      }

      it('only one side cut short: the other keeps an unseen note line, both scroll as far and stop level', async () => {
        stubVertical((el) => (el.closest('section')?.querySelector('.reflection-diff-truncated') ? 16 : 0))
        const [before, after] = twenty()
        const w = await open(before, after, { after: { ...side(after), truncated: true } })
        expect(w.find('[data-side="before"] [data-test="reflection-diff-truncated"]').exists()).toBe(false)
        expect(w.find('[data-side="after"] [data-test="reflection-diff-truncated"]').exists()).toBe(true)
        const space = w.get('[data-side="before"] [data-test="reflection-diff-truncated-space"]')
        expect(space.attributes('aria-hidden')).toBe('true')
        expect(space.classes()).toContain('is-space')
        expect(w.find('[data-side="after"] [data-test="reflection-diff-truncated-space"]').exists()).toBe(false)
        expect(panes(w).map((el) => el.firstElementChild?.children.length)).toEqual([20, 20])
        // both panes 84 px: the same furthest scroll 392 − 84 = 308
        expect(panes(w).map((el) => el.scrollHeight - el.clientHeight)).toEqual([308, 308])
        await toLast(w)
        // 367 − 28 = 339 is past the end: both stop at 308
        expect(panes(w).map((el) => el.scrollTop)).toEqual([308, 308])
      })

      it('no side cut short: no note line on either side', async () => {
        const w = await open(...twenty())
        expect(w.find('[data-test="reflection-diff-truncated"]').exists()).toBe(false)
        expect(w.find('[data-test="reflection-diff-truncated-space"]').exists()).toBe(false)
      })

      it('panes that still differ in height near the end (one side only has a sideways scrollbar): both stop where the nearer one can go', async () => {
        stubVertical((el) => (el.closest('section')?.dataset.side === 'after' ? 15 : 0))
        const w = await open(...twenty())
        // furthest scroll: before 392 − 100 = 292, after 392 − 85 = 307
        expect(panes(w).map((el) => el.scrollHeight - el.clientHeight)).toEqual([292, 307])
        await toLast(w)
        expect(panes(w).map((el) => el.scrollTop)).toEqual([292, 292])
      })
    })

    it('marks that would overlap in a short strip are one mark; each click on it goes to its next change', async () => {
      // shown items: 19; the changes at lines 179 and 181 are 2 items apart (about 2 px in a 20 px strip), line 300 is far
      const w = await open(...texts([179, 181, 300]))
      await nextTick()
      const markers = () => w.findAll('[data-test="reflection-diff-marker"]')
      expect(markers().map((mark) => [mark.attributes('data-first'), mark.attributes('data-last')])).toEqual([['0', '1'], ['2', '2']])
      expect(markers()[0].attributes('title')).toBe('변경 1~2 · 누르면 변경 2로 이동')
      await markers()[0].trigger('click')
      expect(position(w)).toBe('변경 2/3')
      expect(currentNumbers(w)).toEqual(['181'])
      await markers()[0].trigger('click')
      expect(position(w)).toBe('변경 1/3')
      await markers()[1].trigger('click')
      expect(position(w)).toBe('변경 3/3')
      expect(markers()[1].classes()).toContain('is-current')
    })
  })

  it('a binary file shows no navigation', async () => {
    const w = await open(null, null, { isBinary: true, before: side(null, true), after: side(null, true) })
    expect(w.find('[data-test="reflection-diff-binary"]').exists()).toBe(true)
    expect(w.find('[data-test="reflection-diff-changes"]').exists()).toBe(false)
  })
})
