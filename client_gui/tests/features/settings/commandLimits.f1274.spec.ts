/** F127-4 (명령 실행 화면): System › 명령 실행 draws F127-3's /system/command-limits. The table and the RAM
 *  budget bar show the server's values; a committed value is saved at once (PATCH /system/command-limits).
 *  A limit total over the budget shows past the budget mark without blocking the save. A server that cannot
 *  put a RAM ceiling on a command says so next to RAM. Concurrency 0 = 금지, 1 = 한 번에 하나. */
import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'

vi.mock('@/features/settings/systemRuntimeApi', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/settings/systemRuntimeApi')>()
  return { ...actual, getCommandLimits: vi.fn(), getCommandLimitsStatus: vi.fn(), saveCommandLimits: vi.fn(), forceEndCommand: vi.fn() }
})
vi.mock('@/features/settings/components/SettingsShell.vue', () => ({
  default: defineComponent({ setup: (_p, { slots }) => () => h('div', slots.default?.()) }),
}))
vi.mock('@/features/settings/components/SettingsSubnav.vue', () => ({ default: defineComponent({ render: () => null }) }))
vi.mock('@/features/settings/components/systemNav', () => ({ useSystemNav: () => ({ value: [] }) }))

import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import CommandBudgetBar from '@/features/settings/components/CommandBudgetBar.vue'
import { amountText, budgetBar, concurrencyState, gb, limitTotal, overBudget, parseAmount, queueRows, queueTime } from '@/features/settings/components/commandBudget'
import * as api from '@/features/settings/systemRuntimeApi'
import type { CommandLimitsStatus, CommandLimitsView, CommandQueue, CommandQueueItem, RuntimeItem } from '@/features/settings/systemRuntimeApi'
import SystemCommandSettingsView from '@/features/settings/views/SystemCommandSettingsView.vue'

registerAppMessages(i18n)
const getLimits = vi.mocked(api.getCommandLimits)
const getStatus = vi.mocked(api.getCommandLimitsStatus)
const saveLimits = vi.mocked(api.saveCommandLimits)
const forceEnd = vi.mocked(api.forceEndCommand)

const int = (key: string, value: number, def: number, min: number, max: number): RuntimeItem =>
  ({ key, kind: 'int', value, default: def, min, max })

function limits(over: Partial<Record<'ai_ram' | 'card_n' | 'budget', number>> = {}, enforced = true): CommandLimitsView {
  const line = (name: 'selfcheck' | 'ai' | 'card' | 'test', cpu: number, ram: number, n: number) => ({
    line: name,
    cpu: int(`command_${name}_cpu`, cpu, cpu, 1, 16),
    ram_mb: int(`command_${name}_ram_mb`, ram, ram, 64, 1048576),
    concurrency: int(`command_${name}_concurrency`, n, 2, 0, 64),
  })
  return {
    lines: [line('selfcheck', 2, 3072, 2), line('ai', 2, over.ai_ram ?? 3072, 2), line('card', 1, 2048, over.card_n ?? 2), line('test', 2, 3072, 1)],
    budget: { ...int('command_ram_budget_mb', 0, 0, 0, 1048576), effective_mb: over.budget ?? 16384, source: 'auto', auto_mb: 16384 },
    wait_sec: int('command_wait_sec', 1800, 1800, 1, 86400),
    selfcheck: {
      serial_reserve: int('selfcheck_serial_reserve', 1, 1, 0, 3),
      queue_wait_sec: int('selfcheck_queue_wait_sec', 1800, 1800, 1, 86400),
      unblocked: { key: 'selfcheck_unblocked', kind: 'names', value: '', default: '', min: null, max: null, groups: [], fetch_and_run: [] },
    },
    ram_limit: enforced ? { enforced: true, mechanism: 'cgroup_v2', reason: null } : { enforced: false, mechanism: null, reason: 'cgroup_not_delegated' },
    processors: 16,
  }
}

const emptyQueue = (): CommandQueue => ({ waiting: [], running: [] })

function status(enforced = true): CommandLimitsStatus {
  return {
    ram_limit: enforced ? { enforced: true, mechanism: 'cgroup_v2', reason: null } : { enforced: false, mechanism: null, reason: 'cgroup_not_delegated' },
    budget: { value_mb: 16384, source: 'auto', auto_mb: 16384, reserved_mb: 3072, limit_total_mb: 16384, applied: enforced, physical_mb: 28672 },
    lines: [
      { line: 'selfcheck', cpu: 2, ram_mb: 3072, concurrency: 2, running: 1, waiting: 2, peak_7d_mb: 2662.4, queue: emptyQueue() },
      { line: 'ai', cpu: 2, ram_mb: 3072, concurrency: 2, running: 0, waiting: 0, peak_7d_mb: null, queue: emptyQueue() },
      { line: 'card', cpu: 1, ram_mb: 2048, concurrency: 2, running: 0, waiting: 0, peak_7d_mb: null, queue: emptyQueue() },
      { line: 'test', cpu: 2, ram_mb: 3072, concurrency: 1, running: 0, waiting: 0, peak_7d_mb: null, queue: emptyQueue() },
    ],
    processors: 16,
  }
}

async function screen() {
  const wrapper = mount(SystemCommandSettingsView, { global: { plugins: [i18n] }, attachTo: document.body })
  await flushPromises()
  return wrapper
}

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  getLimits.mockReset().mockResolvedValue(limits())
  getStatus.mockReset().mockResolvedValue(status())
  saveLimits.mockReset()
  forceEnd.mockReset().mockResolvedValue({ ended: true })
})
afterEach(() => {
  vi.restoreAllMocks()
  document.body.innerHTML = ''
})

describe('commandBudget — bar arithmetic', () => {
  it('limit total is Σ RAM × concurrency; a total over the budget runs past the budget mark', () => {
    expect(limitTotal([{ ram_mb: 3072, concurrency: 2 }, { ram_mb: 3072, concurrency: 2 }, { ram_mb: 2048, concurrency: 2 }])).toBe(16384)
    expect(budgetBar(16384, 16384, 0)).toMatchObject({ fitPct: 100, overPct: 0, budgetPct: 100, overMb: 0 })
    const over = budgetBar(16384, 20480, 4096)
    expect(over.overMb).toBe(4096)
    expect(over.budgetPct).toBe(80)
    expect(over.fitPct).toBe(80)
    expect(over.overPct).toBe(20)
    expect(over.heldPct).toBe(20)
  })
  it('GB has one decimal; concurrency 0 / 1 have names', () => {
    expect(gb(3072)).toBe('3')
    expect(gb(2662.4)).toBe('2.6')
    expect([concurrencyState(0), concurrencyState(1), concurrencyState(2)]).toEqual(['off', 'one', null])
  })
})

describe('CommandBudgetBar', () => {
  it('shows the overflow and says the commands will wait; within the budget it says so', async () => {
    const wrapper = mount(CommandBudgetBar, {
      props: { budgetMb: 16384, totalMb: 20480, heldMb: 3072, source: 'auto', applied: true },
      global: { plugins: [i18n] },
    })
    expect(wrapper.get('[data-testid="budget-now"]').text()).toBe('지금 3 GB 잡힘 / 예산 16 GB')
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="budget-over-line"]').text()).toContain('4 GB')
    await wrapper.setProps({ totalMb: 16384 })
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="budget-fits"]').text()).toBe('다 채워도 예산 안 (16 GB)')
  })
})

describe('명령 실행 screen', () => {
  it('draws the server values: three lines, peak, running · waiting, the footer line', async () => {
    const wrapper = await screen()
    expect(getLimits).toHaveBeenCalledTimes(1)
    expect(getStatus).toHaveBeenCalled()
    const rows = wrapper.findAll('tbody tr[data-line]')
    expect(rows.map((r) => r.attributes('data-line'))).toEqual(['selfcheck', 'ai', 'card', 'test'])
    const selfcheck = wrapper.get('tr[data-line="selfcheck"]')
    expect(selfcheck.text()).toContain('셀프체크')
    expect((selfcheck.get('[data-setting="command_selfcheck_ram_mb"] input').element as HTMLInputElement).value).toBe('3')
    expect(selfcheck.get('[data-testid="peak"]').text()).toContain('2.6 GB')
    expect(selfcheck.get('[data-testid="live"]').text().replace(/\s+/g, ' ')).toContain('1 / 2 실행 · 대기 2')
    expect(wrapper.get('tr[data-line="ai"] [data-testid="peak"]').text()).toBe('—')
    expect(wrapper.get('[data-testid="outside"]').text()).toBe('AI CLI · llama-server · FlowGate 서버는 이 한도 밖')
    expect(wrapper.find('[data-setting="selfcheck_host_limit"]').exists()).toBe(false)
    expect(wrapper.find('[data-setting="selfcheck_serial_reserve"]').exists()).toBe(true)
    expect(wrapper.find('[data-setting="selfcheck_queue_wait_sec"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="ram-limit-off"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('a committed value is saved at once and the bar follows; over the budget is not blocked', async () => {
    saveLimits.mockResolvedValue(limits({ ai_ram: 5120 }))
    const wrapper = await screen()
    const input = wrapper.get('[data-setting="command_ai_ram_mb"] input')
    await input.setValue('5')
    await input.trigger('blur')
    await flushPromises()
    expect(saveLimits).toHaveBeenCalledWith({ command_ai_ram_mb: 5120 })
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="autosave"]').text()).toBe('저장됨')
    wrapper.unmount()
  })

  it('a value out of range is not sent', async () => {
    const wrapper = await screen()
    const input = wrapper.get('[data-setting="command_card_concurrency"] input')
    await input.setValue('65')
    await input.trigger('blur')
    await flushPromises()
    expect(saveLimits).not.toHaveBeenCalled()
    expect(wrapper.get('[data-setting="command_card_concurrency"] [data-testid="setting-problem"]').text()).toBe('64 이하로 입력하세요')
    wrapper.unmount()
  })

  it('concurrency 0 reads 금지 and 1 reads 한 번에 하나', async () => {
    getLimits.mockResolvedValue(limits({ card_n: 0 }))
    const wrapper = await screen()
    expect(wrapper.get('tr[data-line="card"] [data-testid="concurrency-state"]').text()).toBe('금지')
    expect(wrapper.get('tr[data-line="card"] [data-testid="live"]').text()).toBe('—')
    wrapper.unmount()
    getLimits.mockResolvedValue({ ...limits(), lines: limits().lines.map((l) => l.line === 'ai' ? { ...l, concurrency: { ...l.concurrency, value: 1 } } : l) })
    const again = await screen()
    expect(again.get('tr[data-line="ai"] [data-testid="concurrency-state"]').text()).toBe('한 번에 하나')
    again.unmount()
  })

  it('a server without a RAM ceiling says so next to RAM', async () => {
    getLimits.mockResolvedValue(limits({}, false))
    getStatus.mockResolvedValue(status(false))
    const wrapper = await screen()
    const badge = wrapper.get('[data-testid="ram-limit-off"]')
    expect(badge.text()).toBe('적용 안 됨')
    expect(badge.attributes('title')).toContain('cgroup_not_delegated')
    expect(wrapper.find('[data-testid="budget-off"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('every new message exists in ko, en and ja', () => {
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['commands.budget.title', 'commands.limits.title', 'commands.limits.off', 'commands.limits.one',
        'commands.limits.ram_off', 'commands.lines.card', 'commands.wait.title', 'commands.outside', 'auto.units.gb']) {
        expect(i18n.global.te(`gui.settings.${key}`, locale), `${locale} ${key}`).toBe(true)
      }
    }
  })
})

// ── review fixes: unknown budget, saves in order, unit switch keeps the amount, refused vs waiting ──

const unknownBudget = (view: CommandLimitsView): CommandLimitsView =>
  ({ ...view, budget: { ...view.budget, effective_mb: null, auto_mb: null } })

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((r) => { resolve = r })
  return { promise, resolve }
}

describe('commandBudget — unknown budget, refused lines, amounts in a unit', () => {
  it('an unknown budget draws the limit total alone: no mark, nothing over', () => {
    expect(budgetBar(null, 16384, 4096)).toEqual({ fitPct: 100, overPct: 0, budgetPct: null, heldPct: 25, overMb: 0 })
  })
  it('a line is refused only when it may run and one command needs more than a known budget', () => {
    expect(overBudget({ ram_mb: 20480, concurrency: 1 }, 16384)).toBe(true)
    expect(overBudget({ ram_mb: 16384, concurrency: 1 }, 16384)).toBe(false)
    expect(overBudget({ ram_mb: 20480, concurrency: 0 }, 16384)).toBe(false)
    expect(overBudget({ ram_mb: 20480, concurrency: 2 }, null)).toBe(false)
  })
  it('the same amount reads in another unit; a typed decimal counts only when it is a whole MiB', () => {
    expect(amountText(512, 1024)).toBe('0.5')
    expect(amountText(500, 1024)).toBe('0.49')
    expect(parseAmount('0.5', 1024)).toBe(512)
    expect(parseAmount('2', 1024)).toBe(2048)
    expect(parseAmount('0.3', 1024)).toBeNull()
    expect(parseAmount('1.5', 1)).toBeNull()
    expect(parseAmount('abc', 1)).toBeNull()
  })
})

describe('CommandBudgetBar — unknown budget and refused lines', () => {
  it('an unknown budget says so and never says commands wait', () => {
    const wrapper = mount(CommandBudgetBar, {
      props: { budgetMb: null, totalMb: 20480, heldMb: 0, source: 'auto', applied: true },
      global: { plugins: [i18n] },
    })
    expect(wrapper.get('[data-testid="budget-now"]').text()).toBe('지금 0 GB 잡힘 / 예산 계산 불가')
    expect(wrapper.find('[data-testid="budget-unknown"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="budget-over"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-mark"]').exists()).toBe(false)
  })
  it('a line refused at once is named apart from the lines that wait', async () => {
    const wrapper = mount(CommandBudgetBar, {
      props: { budgetMb: 4096, totalMb: 8192, waitTotalMb: 2048, heldMb: 0, source: 'saved', applied: true,
        blocked: [{ name: 'AI 명령', ramMb: 6144 }] },
      global: { plugins: [i18n] },
    })
    expect(wrapper.get('[data-testid="budget-blocked-line"]').text()).toBe(
      'AI 명령: 명령 하나의 RAM 상한 6 GB가 예산 4 GB보다 커서 기다리지 않고 바로 거절됩니다.')
    expect(wrapper.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-fits"]').exists()).toBe(false)
    await wrapper.setProps({ waitTotalMb: 6144 })
    expect(wrapper.get('[data-testid="budget-over-line"]').text()).toContain('2 GB')
  })
})

describe('명령 실행 screen — review fixes', () => {
  it('the server could not read its RAM: budget unknown, no wait message, hint without a number', async () => {
    getLimits.mockResolvedValue(unknownBudget(limits({ ai_ram: 20480 })))
    getStatus.mockResolvedValue({ ...status(), budget: { ...status().budget, value_mb: null, auto_mb: null, physical_mb: null } })
    const wrapper = await screen()
    expect(wrapper.find('[data-testid="budget-unknown"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-blocked-line"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="ram-over-budget"]').exists()).toBe(false)
    expect(wrapper.get('[data-card="budget"]').text()).toContain('0 = 자동 (계산 불가)')
    wrapper.unmount()
  })

  it('saves go one after another, so a late first answer never puts back an older value', async () => {
    const first = deferred<CommandLimitsView>()
    const second = deferred<CommandLimitsView>()
    saveLimits.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const wrapper = await screen()
    const ai = wrapper.get('[data-setting="command_ai_ram_mb"] input')
    await ai.setValue('4')
    await ai.trigger('blur')
    const card = wrapper.get('[data-setting="command_card_concurrency"] input')
    await card.setValue('3')
    await card.trigger('blur')
    await flushPromises()
    expect(saveLimits).toHaveBeenCalledTimes(1) // the second waits for the first answer
    expect(wrapper.get('[data-testid="autosave"]').text()).toBe('저장 중…')
    first.resolve(limits({ ai_ram: 4096 }))
    await flushPromises()
    expect(saveLimits).toHaveBeenCalledTimes(2)
    expect(saveLimits).toHaveBeenLastCalledWith({ command_card_concurrency: 3 })
    expect(wrapper.get('[data-testid="autosave"]').text()).toBe('저장 중…')
    second.resolve(limits({ ai_ram: 4096, card_n: 3 }))
    await flushPromises()
    expect((wrapper.get('[data-setting="command_card_concurrency"] input').element as HTMLInputElement).value).toBe('3')
    expect((wrapper.get('[data-setting="command_ai_ram_mb"] input').element as HTMLInputElement).value).toBe('4')
    expect(wrapper.get('[data-testid="autosave"]').text()).toBe('저장됨')
    wrapper.unmount()
  })

  it('a refused save does not stop the next one', async () => {
    saveLimits.mockRejectedValueOnce(new Error('down')).mockResolvedValueOnce(limits({ card_n: 3 }))
    const wrapper = await screen()
    const ai = wrapper.get('[data-setting="command_ai_ram_mb"] input')
    await ai.setValue('4')
    await ai.trigger('blur')
    const card = wrapper.get('[data-setting="command_card_concurrency"] input')
    await card.setValue('3')
    await card.trigger('blur')
    await flushPromises()
    expect(saveLimits).toHaveBeenCalledTimes(2)
    expect((wrapper.get('[data-setting="command_card_concurrency"] input').element as HTMLInputElement).value).toBe('3')
    wrapper.unmount()
  })

  it('choosing another RAM unit keeps the amount and saves nothing; the number is saved when committed', async () => {
    getLimits.mockResolvedValue(limits({ ai_ram: 512 }))
    saveLimits.mockResolvedValue(limits({ ai_ram: 1024 }))
    const wrapper = await screen()
    const cell = wrapper.get('[data-setting="command_ai_ram_mb"]')
    expect((cell.get('input').element as HTMLInputElement).value).toBe('512')
    await cell.get('[data-testid="limit-unit"]').setValue('gb')
    await cell.get('input').trigger('blur')
    await flushPromises()
    expect((cell.get('input').element as HTMLInputElement).value).toBe('0.5')
    expect(saveLimits).not.toHaveBeenCalled()
    await cell.get('input').setValue('1')
    await cell.get('input').trigger('blur')
    await flushPromises()
    expect(saveLimits).toHaveBeenCalledWith({ command_ai_ram_mb: 1024 })
    wrapper.unmount()
  })

  it('the budget row keeps its amount on a unit switch too', async () => {
    getLimits.mockResolvedValue({ ...limits(), budget: { ...limits().budget, value: 512 } })
    const wrapper = await screen()
    const row = wrapper.get('[data-card="budget"]')
    await row.get('[data-testid="setting-unit"]').setValue('gb')
    await flushPromises()
    expect((row.get('[data-testid="setting-input"]').element as HTMLInputElement).value).toBe('0.5')
    expect(saveLimits).not.toHaveBeenCalled()
    wrapper.unmount()
  })

  it('a line whose one command needs more than the budget is marked refused, apart from waiting', async () => {
    getLimits.mockResolvedValue(limits({ ai_ram: 20480 }))
    const wrapper = await screen()
    expect(wrapper.get('tr[data-line="ai"] [data-testid="ram-over-budget"]').text()).toBe('예산 초과')
    expect(wrapper.find('tr[data-line="card"] [data-testid="ram-over-budget"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="budget-blocked-line"]').text()).toContain('AI 명령')
    // selfcheck 3 GB × 2 + card 2 GB × 2 = 10 GB fits the 16 GB budget: nobody waits
    expect(wrapper.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('without a RAM ceiling no line is refused for its RAM', async () => {
    getLimits.mockResolvedValue(limits({ ai_ram: 20480 }, false))
    getStatus.mockResolvedValue(status(false))
    const wrapper = await screen()
    expect(wrapper.find('[data-testid="ram-over-budget"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="budget-off"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('the new messages exist in ko, en and ja', () => {
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['budget.now_unknown', 'budget.budget_unknown', 'budget.unknown', 'budget.blocked',
        'budget.row_hint_unknown', 'limits.over_budget', 'limits.over_budget_tip']) {
        expect(i18n.global.te(`gui.settings.commands.${key}`, locale), `${locale} ${key}`).toBe(true)
      }
    }
  })
})

// ── F127-7: the test-card line and the waiting · running list of the execution queue ──

const item = (id: string, line: CommandQueueItem['line'], status: CommandQueueItem['status'], enqueued: string | null,
  started: string | null = null, summary: string | null = `cmd ${id}`): CommandQueueItem =>
  ({ request_id: id, line, summary, status, enqueued_at: enqueued, started_at: started })

function withQueue(rows: Partial<Record<CommandQueueItem['line'], CommandQueue>>): CommandLimitsStatus {
  const base = status()
  return { ...base, lines: base.lines.map((l) => ({ ...l, queue: rows[l.line] ?? emptyQueue() })) }
}

describe('queueRows — one list from the lines', () => {
  it('merges every line oldest first; no time goes last; a repeated request shows once', () => {
    const a = item('a', 'ai', 'queued', '2026-12-03T14:30:05+09:00')
    const b = item('b', 'card', 'running', '2026-12-03T14:30:01+09:00', '2026-12-03T14:30:02+09:00')
    const c = item('c', 'test', 'queued', null)
    const d = item('d', 'selfcheck', 'queued', '2026-12-03T14:29:59+09:00')
    const rows = queueRows([
      { queue: { waiting: [a], running: [] } },
      { queue: { waiting: [c], running: [b] } },
      { queue: { waiting: [d, a], running: [] } },
      {},
    ])
    expect(rows.map((r) => r.request_id)).toEqual(['d', 'b', 'a', 'c'])
  })
  it('a time is shown as month-day and clock; none is empty', () => {
    expect(queueTime(null)).toBe('')
    expect(queueTime('2026-12-03T14:30:05+09:00')).toMatch(/^12-0[23] \d\d:\d\d:05$/)
    expect(queueTime('not a time')).toBe('not a time')
  })
})

describe('명령 실행 screen — queue list (F127-7)', () => {
  it('the limit table has a 테스트카드 line with its own limits', async () => {
    const wrapper = await screen()
    const test = wrapper.get('tr[data-line="test"]')
    expect(test.text()).toContain('테스트카드')
    expect((test.get('[data-setting="command_test_cpu"] input').element as HTMLInputElement).value).toBe('2')
    expect((test.get('[data-setting="command_test_ram_mb"] input').element as HTMLInputElement).value).toBe('3')
    expect(test.get('[data-testid="concurrency-state"]').text()).toBe('한 번에 하나')
    wrapper.unmount()
  })

  it('an empty queue says so in one line', async () => {
    const wrapper = await screen()
    expect(wrapper.get('[data-testid="queue-empty"]').text()).toBe('대기·실행 중인 명령 없음')
    expect(wrapper.find('[data-testid="queue-table"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('lists waiting and running requests of every line, oldest first, from the status only', async () => {
    getStatus.mockResolvedValue(withQueue({
      ai: { running: [item('cr_1', 'ai', 'running', '2026-12-03T14:30:00+09:00', '2026-12-03T14:30:01+09:00', 'pytest -q tests/x.py')],
        waiting: [item('cr_3', 'ai', 'queued', '2026-12-03T14:30:20+09:00')] },
      test: { running: [], waiting: [item('cr_2', 'test', 'queued', '2026-12-03T14:30:10+09:00', null, null)] },
    }))
    const wrapper = await screen()
    const rows = wrapper.findAll('[data-testid="queue-table"] tbody tr')
    expect(rows.map((r) => r.attributes('data-request'))).toEqual(['cr_1', 'cr_2', 'cr_3'])
    expect(rows.map((r) => r.attributes('data-status'))).toEqual(['running', 'queued', 'queued'])
    expect(rows[0].findAll('td')[0].text()).toBe('AI 명령')
    expect(rows[0].get('[data-testid="queue-summary"]').text()).toBe('pytest -q tests/x.py')
    expect(rows[0].get('[data-testid="queue-status"]').text()).toBe('실행 중')
    expect(rows[0].get('[data-testid="queue-started"]').text()).not.toBe('—')
    expect(rows[1].findAll('td')[0].text()).toBe('테스트카드')
    expect(rows[1].get('[data-testid="queue-summary"]').text()).toBe('—')
    expect(rows[1].get('[data-testid="queue-status"]').text()).toBe('대기')
    expect(rows[1].get('[data-testid="queue-started"]').text()).toBe('—')
    expect(wrapper.find('[data-testid="queue-empty"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('a status without queue lists (an older server) reads as an empty queue', async () => {
    const base = status()
    getStatus.mockResolvedValue({ ...base, lines: base.lines.map(({ queue: _queue, ...rest }) => rest) })
    const wrapper = await screen()
    expect(wrapper.get('[data-testid="queue-empty"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('the list follows the next status read', async () => {
    vi.useFakeTimers()
    try {
      const wrapper = await screen()
      expect(wrapper.find('[data-testid="queue-empty"]').exists()).toBe(true)
      getStatus.mockResolvedValue(withQueue({ card: { running: [], waiting: [item('cr_9', 'card', 'queued', '2026-12-03T14:31:00+09:00')] } }))
      await vi.advanceTimersByTimeAsync(5000)
      await flushPromises()
      expect(wrapper.findAll('[data-testid="queue-table"] tbody tr')).toHaveLength(1)
      wrapper.unmount()
    } finally {
      vi.useRealTimers()
    }
  })

  it('[강제종료] ends the row at once, with no confirmation and no message', async () => {
    const stuck = withQueue({
      selfcheck: { running: [item('scr_1', 'selfcheck', 'running', '2026-11-28T10:00:00+09:00', '2026-11-28T10:00:01+09:00')], waiting: [] },
      ai: { running: [item('cr_1', 'ai', 'running', '2026-12-03T14:30:00+09:00', '2026-12-03T14:30:01+09:00')], waiting: [] },
    })
    getStatus.mockResolvedValue(stuck)
    const wrapper = await screen()
    const row = wrapper.get('tr[data-request="scr_1"]')
    expect(row.get('[data-testid="queue-force-end"]').text()).toBe('강제종료')
    getStatus.mockResolvedValue(withQueue({ ai: stuck.lines.find((l) => l.line === 'ai')!.queue! }))
    await row.get('[data-testid="queue-force-end"]').trigger('click')
    expect(wrapper.find('tr[data-request="scr_1"]').exists()).toBe(false)   // gone before the answer
    await flushPromises()
    expect(forceEnd).toHaveBeenCalledWith('selfcheck', 'scr_1')
    expect(wrapper.findAll('[data-testid="queue-table"] tbody tr').map((r) => r.attributes('data-request'))).toEqual(['cr_1'])
    expect(document.body.querySelector('[role="dialog"], [role="alert"], [role="status"]')).toBeNull()
    wrapper.unmount()
  })

  it('a refused [강제종료] shows the row again on the next read', async () => {
    getStatus.mockResolvedValue(withQueue({ ai: { running: [item('cr_1', 'ai', 'running', '2026-12-03T14:30:00+09:00')], waiting: [] } }))
    forceEnd.mockRejectedValue(new Error('refused'))
    const wrapper = await screen()
    await wrapper.get('tr[data-request="cr_1"] [data-testid="queue-force-end"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('tr[data-request="cr_1"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('the queue messages exist in ko, en and ja', () => {
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['title', 'summary', 'status', 'enqueued', 'started', 'queued', 'running', 'empty', 'force_end']) {
        expect(i18n.global.te(`gui.settings.commands.queue.${key}`, locale), `${locale} ${key}`).toBe(true)
      }
    }
  })
})
