import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { registerAppMessages } from '@/app/i18n'
import i18n from '@shared/i18n'
import SystemCommandSettingsView from '@/features/settings/views/SystemCommandSettingsView.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import {
  LIMITS_SAVE, limits, serveCommandLimits, status, unknownBudget,
} from '@testkit/seed/features/settings/views/commandLimitsReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// System > command execution draws the server's command limits. The table and the RAM budget bar show the server's
// values; a committed value is saved at once (PATCH). A limit total over the budget shows past the budget mark without
// blocking the save. A server that cannot put a RAM ceiling on a command says so next to RAM. Concurrency 0 is
// forbidden, 1 is one at a time.

const value = (w: { get(selector: string): { element: Element } }, selector: string) => (w.get(selector).element as HTMLInputElement).value
const saved = (route: { requests: { body: unknown }[] }) => route.requests.map((r) => r.body)

// The status card is drawn once the status read has answered.
async function screen(): Promise<VueWrapper> {
  const { wrapper } = await mountApp(SystemCommandSettingsView, {
    route: '/',
    stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsSubnav: true },
  })
  await waitUntil(() => wrapper.find('[data-card="queue"]').exists())
  return wrapper
}

async function commit(w: VueWrapper, selector: string, typed: string) {
  const input = w.get(selector)
  await input.setValue(typed)
  await input.trigger('blur')
}

describe('command execution screen', () => {
  it('draws the server values: four lines, peak, running and waiting, the footer line', async () => {
    const { read, live } = serveCommandLimits()
    const w = await screen()
    expect(read.requests).toHaveLength(1)
    expect(live.requests.length).toBeGreaterThan(0)
    expect(w.findAll('tbody tr[data-line]').map((r) => r.attributes('data-line'))).toEqual(['selfcheck', 'ai', 'card', 'test'])
    const selfcheck = w.get('tr[data-line="selfcheck"]')
    expect(selfcheck.text()).toContain('셀프체크')
    expect(value(selfcheck, '[data-setting="command_selfcheck_ram_mb"] input')).toBe('3')
    expect(selfcheck.get('[data-testid="peak"]').text()).toContain('2.6 GB')
    expect(selfcheck.get('[data-testid="live"]').text().replace(/\s+/g, ' ')).toContain('1 / 2 실행 · 대기 2')
    expect(w.get('tr[data-line="ai"] [data-testid="peak"]').text()).toBe('—')
    expect(w.get('[data-testid="outside"]').text()).toBe('AI CLI · llama-server · FlowGate 서버는 이 한도 밖')
    expect(w.find('[data-setting="selfcheck_host_limit"]').exists()).toBe(false)
    expect(w.find('[data-setting="selfcheck_serial_reserve"]').exists()).toBe(true)
    expect(w.find('[data-setting="selfcheck_queue_wait_sec"]').exists()).toBe(true)
    expect(w.find('[data-testid="ram-limit-off"]').exists()).toBe(false)
  })

  it('a committed value is saved at once and the bar follows; over the budget is not blocked', async () => {
    fakeClock()
    serveCommandLimits()
    const save = apiFake.on(LIMITS_SAVE, apiFake.ok(limits({ ai_ram: 5120 })))
    const w = await screen()
    await commit(w, '[data-setting="command_ai_ram_mb"] input', '5')
    await waitUntil(() => w.find('[data-testid="budget-over"]').exists())
    await waitUntil(() => w.get('[data-testid="autosave"]').text() === '저장됨')
    expect(saved(save)).toEqual([{ updates: { command_ai_ram_mb: 5120 } }])
    expect(w.get('[data-testid="autosave"]').text()).toBe('저장됨')
  })

  it('a value out of range is not sent', async () => {
    const { save } = serveCommandLimits()
    const w = await screen()
    await commit(w, '[data-setting="command_card_concurrency"] input', '65')
    await settle()
    expect(save.requests).toHaveLength(0)
    expect(w.get('[data-setting="command_card_concurrency"] [data-testid="setting-problem"]').text()).toBe('64 이하로 입력하세요')
  })

  it('concurrency 0 reads as forbidden and 1 reads as one at a time', async () => {
    serveCommandLimits(limits({ card_n: 0 }))
    const w = await screen()
    expect(w.get('tr[data-line="card"] [data-testid="concurrency-state"]').text()).toBe('금지')
    expect(w.get('tr[data-line="card"] [data-testid="live"]').text()).toBe('—')
    w.unmount()
    const one = limits()
    serveCommandLimits({ ...one, lines: one.lines.map((l) => l.line === 'ai' ? { ...l, concurrency: { ...l.concurrency, value: 1 } } : l) })
    const again = await screen()
    expect(again.get('tr[data-line="ai"] [data-testid="concurrency-state"]').text()).toBe('한 번에 하나')
  })

  it('a server without a RAM ceiling says so next to RAM', async () => {
    serveCommandLimits(limits({}, false), status(false))
    const w = await screen()
    const badge = w.get('[data-testid="ram-limit-off"]')
    expect(badge.text()).toBe('적용 안 됨')
    expect(badge.attributes('title')).toContain('cgroup_not_delegated')
    expect(w.find('[data-testid="budget-off"]').exists()).toBe(true)
  })

  it('every message of the screen exists in ko, en and ja', () => {
    registerAppMessages(i18n)
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['commands.budget.title', 'commands.limits.title', 'commands.limits.off', 'commands.limits.one',
        'commands.limits.ram_off', 'commands.lines.card', 'commands.wait.title', 'commands.outside', 'auto.units.gb']) {
        expect(i18n.global.te(`gui.settings.${key}`, locale), `${locale} ${key}`).toBe(true)
      }
    }
  })
})

describe('command execution screen review fixes', () => {
  it('the server could not read its RAM: budget unknown, no wait message, hint without a number', async () => {
    serveCommandLimits(unknownBudget(limits({ ai_ram: 20480 })), { ...status(), budget: { ...status().budget, value_mb: null, auto_mb: null, physical_mb: null } })
    const w = await screen()
    expect(w.find('[data-testid="budget-unknown"]').exists()).toBe(true)
    expect(w.find('[data-testid="budget-over-line"]').exists()).toBe(false)
    expect(w.find('[data-testid="budget-blocked-line"]').exists()).toBe(false)
    expect(w.find('[data-testid="ram-over-budget"]').exists()).toBe(false)
    expect(w.get('[data-card="budget"]').text()).toContain('0 = 자동 (계산 불가)')
  })

  it('saves go one after another, so a late first answer never puts back an older value', async () => {
    fakeClock()
    serveCommandLimits()
    const first = apiFake.hold()
    const second = apiFake.hold()
    const save = apiFake.on(LIMITS_SAVE, first.reply, second.reply)
    const w = await screen()
    await commit(w, '[data-setting="command_ai_ram_mb"] input', '4')
    await commit(w, '[data-setting="command_card_concurrency"] input', '3')
    await settle()
    // the second waits for the first answer
    expect(save.requests).toHaveLength(1)
    expect(w.get('[data-testid="autosave"]').text()).toBe('저장 중…')
    first.release(apiFake.ok(limits({ ai_ram: 4096 })))
    await waitUntil(() => expect(save.requests).toHaveLength(2))
    expect(saved(save)[1]).toEqual({ updates: { command_card_concurrency: 3 } })
    expect(w.get('[data-testid="autosave"]').text()).toBe('저장 중…')
    second.release(apiFake.ok(limits({ ai_ram: 4096, card_n: 3 })))
    await waitUntil(() => w.get('[data-testid="autosave"]').text() === '저장됨')
    expect(value(w, '[data-setting="command_card_concurrency"] input')).toBe('3')
    expect(value(w, '[data-setting="command_ai_ram_mb"] input')).toBe('4')
  })

  it('a refused save does not stop the next one', async () => {
    serveCommandLimits()
    const save = apiFake.on(LIMITS_SAVE, serverError(), apiFake.ok(limits({ card_n: 3 })))
    const w = await screen()
    await commit(w, '[data-setting="command_ai_ram_mb"] input', '4')
    await commit(w, '[data-setting="command_card_concurrency"] input', '3')
    await waitUntil(() => expect(save.requests).toHaveLength(2))
    await settle()
    expect(value(w, '[data-setting="command_card_concurrency"] input')).toBe('3')
  })

  it('choosing another RAM unit keeps the amount and saves nothing; the number is saved when committed', async () => {
    serveCommandLimits(limits({ ai_ram: 512 }))
    const save = apiFake.on(LIMITS_SAVE, apiFake.ok(limits({ ai_ram: 1024 })))
    const w = await screen()
    const cell = w.get('[data-setting="command_ai_ram_mb"]')
    expect((cell.get('input').element as HTMLInputElement).value).toBe('512')
    await cell.get('[data-testid="limit-unit"]').setValue('gb')
    await cell.get('input').trigger('blur')
    await settle()
    expect((cell.get('input').element as HTMLInputElement).value).toBe('0.5')
    expect(save.requests).toHaveLength(0)
    await cell.get('input').setValue('1')
    await cell.get('input').trigger('blur')
    await waitUntil(() => expect(save.requests).toHaveLength(1))
    expect(saved(save)).toEqual([{ updates: { command_ai_ram_mb: 1024 } }])
  })

  it('the budget row keeps its amount on a unit switch too', async () => {
    const view = limits()
    const { save } = serveCommandLimits({ ...view, budget: { ...view.budget, value: 512 } })
    const w = await screen()
    const row = w.get('[data-card="budget"]')
    await row.get('[data-testid="setting-unit"]').setValue('gb')
    await settle()
    expect((row.get('[data-testid="setting-input"]').element as HTMLInputElement).value).toBe('0.5')
    expect(save.requests).toHaveLength(0)
  })

  it('a line whose one command needs more than the budget is marked refused, apart from waiting', async () => {
    serveCommandLimits(limits({ ai_ram: 20480 }))
    const w = await screen()
    expect(w.get('tr[data-line="ai"] [data-testid="ram-over-budget"]').text()).toBe('예산 초과')
    expect(w.find('tr[data-line="card"] [data-testid="ram-over-budget"]').exists()).toBe(false)
    expect(w.get('[data-testid="budget-blocked-line"]').text()).toContain('AI 명령')
    // selfcheck 3 GB x 2 + card 2 GB x 2 = 10 GB fits the 16 GB budget: nobody waits
    expect(w.find('[data-testid="budget-over-line"]').exists()).toBe(false)
  })

  it('without a RAM ceiling no line is refused for its RAM', async () => {
    serveCommandLimits(limits({ ai_ram: 20480 }, false), status(false))
    const w = await screen()
    expect(w.find('[data-testid="ram-over-budget"]').exists()).toBe(false)
    expect(w.find('[data-testid="budget-off"]').exists()).toBe(true)
  })

  it('the new messages exist in ko, en and ja', () => {
    registerAppMessages(i18n)
    for (const locale of ['ko', 'en', 'ja']) {
      for (const key of ['budget.now_unknown', 'budget.budget_unknown', 'budget.unknown', 'budget.blocked',
        'budget.row_hint_unknown', 'limits.over_budget', 'limits.over_budget_tip']) {
        expect(i18n.global.te(`gui.settings.commands.${key}`, locale), `${locale} ${key}`).toBe(true)
      }
    }
  })
})

