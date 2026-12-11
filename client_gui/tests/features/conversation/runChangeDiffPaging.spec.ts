import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { numberedLines, readyDiff, storedDiff } from '@testkit/seed/features/conversation/runChangeData'
import { renderRunChangeDiff as render } from '@testkit/seed/features/conversation/runChangeDiffScreen'

describe('large stored diff rows', () => {
  it.each(['add', 'del'] as const)('preserves all %s rows through successive pages', async (kind) => {
    const w = await render(kind === 'add' ? storedDiff(null, numberedLines(4500)) : storedDiff(numberedLines(4500), null))
    expect(w.findAll(`[data-kind="${kind}"]`)).toHaveLength(2000)
    expect(w.get('[data-test="rc-diff-more"]').text()).toContain('2500')
    await w.get('[data-test="rc-diff-show-more"]').trigger('click')
    expect(w.findAll(`[data-kind="${kind}"]`)).toHaveLength(4000)
    await w.get('[data-test="rc-diff-show-more"]').trigger('click')
    expect(w.findAll(`[data-kind="${kind}"]`)).toHaveLength(4500)
    expect(w.find('[data-test="rc-diff-more"]').exists()).toBe(false)
    await w.setProps({ mode: 'full' })
    expect(w.get('[data-test="rc-diff-basis"]').attributes('data-basis')).toBe(kind === 'del' ? 'before_delete' : 'after')
  })
})
