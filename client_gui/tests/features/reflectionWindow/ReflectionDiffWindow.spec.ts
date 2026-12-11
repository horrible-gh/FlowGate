import { describe, expect, it } from 'vitest'
import { THIRTEEN, currentNumbers, openDiff, positionOf, side, texts } from '@testkit/seed/features/reflectionWindow/diffWindow'

// The File comparison window moves between changes: it opens at the first change, ▲▼ and the marks beside the scrollbar step
// through them, unchanged stretches fold, and a replaced line marks the part that changed.
describe('reflection diff window', () => {
  it('opens at change 1/13 (line 179), steps through the 13 changes with ▲▼ and marks the current one on both sides', async () => {
    const wrapper = await openDiff(...texts(THIRTEEN))
    expect(positionOf(wrapper)).toBe('변경 1/13')
    expect(currentNumbers(wrapper)).toEqual(['179'])
    expect(currentNumbers(wrapper, 'after')).toEqual(['179'])
    expect(wrapper.get('[data-test="reflection-diff-prev"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-test="reflection-diff-next"]').trigger('click')
    await wrapper.get('[data-test="reflection-diff-next"]').trigger('click')
    expect(positionOf(wrapper)).toBe('변경 3/13')
    expect(currentNumbers(wrapper)).toEqual(['201'])
    for (let step = 0; step < 12; step++) await wrapper.get('[data-test="reflection-diff-next"]').trigger('click')
    expect(positionOf(wrapper)).toBe('변경 13/13')
    expect(wrapper.get('[data-test="reflection-diff-next"]').attributes('disabled')).toBeDefined()
    await wrapper.get('[data-test="reflection-diff-prev"]').trigger('click')
    expect(positionOf(wrapper)).toBe('변경 12/13')
    // the marks beside the scrollbar: one per change, a click moves there
    const markers = wrapper.findAll('[data-test="reflection-diff-marker"]')
    expect(markers).toHaveLength(13)
    await markers[4].trigger('click')
    expect(positionOf(wrapper)).toBe('변경 5/13')
    expect(currentNumbers(wrapper)).toEqual(['223'])
  })

  it('folds unchanged stretches with the original line numbers and opens a stretch on both sides with a click', async () => {
    const wrapper = await openDiff(...texts(THIRTEEN))
    const fold = wrapper.get('[data-side="before"] [data-test="reflection-diff-fold"]')
    expect(fold.text()).toContain('175줄 같음')
    expect(wrapper.get('[data-side="before"]').findAll('[data-test="reflection-diff-line"]')[0].text()).toContain('176')
    await fold.trigger('click')
    for (const key of ['before', 'after']) {
      const lines = wrapper.get(`[data-side="${key}"]`).findAll('[data-test="reflection-diff-line"]')
      expect(lines[0].get('.reflection-diff-no').text()).toBe('1')
    }
    expect(wrapper.findAll('[data-side="before"] [data-test="reflection-diff-fold"]').length).toBe(wrapper.findAll('[data-side="after"] [data-test="reflection-diff-fold"]').length)
  })

  it('marks the changed part of a replaced line', async () => {
    const wrapper = await openDiff('keep\nconst value = 1\nkeep', 'keep\nconst value = 2\nkeep')
    expect(wrapper.get('[data-side="before"] [data-test="reflection-diff-inline"]').text()).toBe('1')
    expect(wrapper.get('[data-side="after"] [data-test="reflection-diff-inline"]').text()).toBe('2')
  })

  it('shows no position, no steps and no marks without a change, and keeps the empty Before apply of a new file', async () => {
    const same = await openDiff('a\nb', 'a\nb')
    expect(positionOf(same)).toBe('변경된 줄 없음')
    expect(same.get('[data-test="reflection-diff-prev"]').attributes('disabled')).toBeDefined()
    expect(same.get('[data-test="reflection-diff-next"]').attributes('disabled')).toBeDefined()
    expect(same.find('[data-test="reflection-diff-overview"]').exists()).toBe(false)
    same.unmount()
    const added = await openDiff(null, 'x\ny')
    expect(added.get('[data-side="before"] [data-test="reflection-diff-empty"]').exists()).toBe(true)
    expect(positionOf(added)).toBe('변경 1/1')
  })

  it('shows no navigation for a binary file', async () => {
    const wrapper = await openDiff(null, null, { is_binary: true, before: side(null, true), after: side(null, true) })
    expect(wrapper.find('[data-test="reflection-diff-binary"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="reflection-diff-changes"]').exists()).toBe(false)
  })
})
