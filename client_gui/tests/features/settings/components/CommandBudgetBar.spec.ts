import { describe, expect, it } from 'vitest'
import CommandBudgetBar from '@/features/settings/components/CommandBudgetBar.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('CommandBudgetBar', () => {
  it('shows the overflow and says the commands will wait; within the budget it says so', async () => {
    const { wrapper } = await mountApp(CommandBudgetBar, {
      props: { budgetMb: 16384, totalMb: 20480, heldMb: 3072, source: 'auto', applied: true },
    })
    expect(wrapper.get('[data-testid="budget-now"]').text()).toBe('지금 3 GB 잡힘 / 예산 16 GB')
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="budget-over-line"]').text()).toContain('4 GB')
    await wrapper.setProps({ totalMb: 16384 })
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="budget-fits"]').text()).toBe('다 채워도 예산 안 (16 GB)')
  })

  it('an unknown budget says so and never says commands wait', async () => {
    const { wrapper } = await mountApp(CommandBudgetBar, {
      props: { budgetMb: null, totalMb: 20480, heldMb: 0, source: 'auto', applied: true },
    })
    expect(wrapper.get('[data-testid="budget-now"]').text()).toBe('지금 0 GB 잡힘 / 예산 계산 불가')
    expect(wrapper.find('[data-testid="budget-unknown"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-mark"]').exists()).toBe(false)
  })

  it('a line refused at once is named apart from the lines that wait', async () => {
    const { wrapper } = await mountApp(CommandBudgetBar, {
      props: { budgetMb: 4096, totalMb: 8192, waitTotalMb: 2048, heldMb: 0, source: 'saved', applied: true, blocked: [{ name: 'AI 명령', ramMb: 6144 }] },
    })
    expect(wrapper.get('[data-testid="budget-blocked-line"]').text()).toBe(
      'AI 명령: 명령 하나의 RAM 상한 6 GB가 예산 4 GB보다 커서 기다리지 않고 바로 거절됩니다.')
    expect(wrapper.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-fits"]').exists()).toBe(false)
    await wrapper.setProps({ waitTotalMb: 6144 })
    expect(wrapper.get('[data-testid="budget-over-line"]').text()).toContain('2 GB')
  })
})
