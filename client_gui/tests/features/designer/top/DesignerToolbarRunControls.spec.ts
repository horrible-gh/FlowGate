import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import DesignerToolbar from '@/features/designer/top/DesignerToolbar.vue'

describe('DesignerToolbar run controls', () => {
  it('shows the next-step and run-all buttons without a validation button', async () => {
    for (const canValidate of [true, false]) {
      const { wrapper } = await mountApp(DesignerToolbar, {
        props: { runPhase: 'idle', density: 'normal', zoom: 100, canValidate },
      })
      expect(wrapper.find('[data-command="run.validate"]').exists()).toBe(false)
      const group = wrapper.get('[data-command="run.next"]').element.parentElement!
      expect([...group.querySelectorAll('button')].map((b) => b.textContent?.trim())).toEqual(['다음 단계', '전체 실행'])
      wrapper.unmount()
    }
  })
})
