import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { numberedLines, readyDiff, storedDiff } from '@testkit/seed/features/conversation/runChangeData'
import { renderRunChangeDiff as render } from '@testkit/seed/features/conversation/runChangeDiffScreen'

describe('large stored diff rows', () => {
  it('shows alignment fallback separately from paging and hides it in full mode', async () => {
    // 1001 x 1001 changed lines is over the alignment cell limit, so the middle is shown as removed then added.
    const oldText = Array.from({ length: 1001 }, (_, i) => `old ${i}`).join('\n')
    const newText = Array.from({ length: 1001 }, (_, i) => `new ${i}`).join('\n')
    const w = await render(storedDiff(oldText, newText))
    const limit = w.get('[data-test="rc-diff-alignment-limit"]')
    expect(limit.text()).toBe(i18n.global.t('gui.conversation.diff.alignment_limit'))
    expect(limit.element).not.toBe(w.get('[data-test="rc-diff-more"]').element)
    expect(w.get('[data-test="rc-diff-more"]').text()).toContain(i18n.global.t('gui.conversation.diff.remaining_changes', { n: 2 }))
    expect(w.get('[data-test="rc-diff-more"]').text()).not.toContain(limit.text())
    await w.setProps({ mode: 'full' })
    expect(w.find('[data-test="rc-diff-alignment-limit"]').exists()).toBe(false)
    expect(w.get('[data-test="rc-diff-full"]').text()).toContain('new 0')
  })
})
