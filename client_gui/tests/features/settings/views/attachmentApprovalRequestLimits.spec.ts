import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake, type Hold } from '@testkit/network/apiFake'
import { unprocessable } from '@testkit/network/httpErrors'
import { serveGeneral } from '@testkit/seed/features/settings/views/generalServer'
import { beginSession, click, endSession, expectNoForeignWrites, open, type as typeInto } from '@testkit/seed/features/settings/views/systemSession'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const GENERAL = '/settings/system/general'
beforeEach(async () => {
  await beginSession()
  serveGeneral()
})
afterEach(() => {
  endSession()
  expectNoForeignWrites()
})

describe('the attachment approval request limit saves each line on its own (AutoSettingRow, no save button)', () => {
  const mib = 1024 * 1024
  const LIMITS: Record<string, [number, number, number]> = {
    max_file_bytes: [20 * mib, 1, 20 * mib], max_attachments_per_doc: [200, 1, 200], max_test_evidence_per_card: [200, 1, 1000],
    max_pending_per_target: [10, 1, 50], max_requests_per_run: [20, 1, 100],
    max_pending_bytes_per_project: [100 * mib, mib, 1024 * mib], max_filename_bytes: [200, 16, 200],
    request_retention_days: [7, 1, 30], backup_retention_days: [7, 1, 30],
  }
  const DEFAULTS: Record<string, unknown> = { ...Object.fromEntries(Object.entries(LIMITS).map(([key, [value]]) => [key, value])), blocked_extensions: [] }
  const BOUNDS = {
    ...Object.fromEntries(Object.entries(LIMITS).map(([key, [value, min, max]]) => [key, { default: value, min, max }])),
    blocked_extensions: { default: [], max_entries: 100 },
  }
  const SYSTEM = '/api/v1/settings/attachment-requests'
  const PROJECT = '/api/v1/projects/p1/attachment-request-settings'
  const row = (name: string) => `[data-setting="${name}"]`
  const field = (name: string) => `${row(name)} [data-testid="setting-input"]`
  const reset = (name: string) => `${row(name)} [data-testid="setting-reset"]`
  const puts = (path: string) => apiFake.requests.filter((r) => r.method === 'PUT' && r.path === path).map((r) => r.body)

  /**
   * The server keeps only the keys it is given (system) / drops a null override (project). With `held`, the first PUT waits
   * for `held.release(...)`: `keep(...)` stores what it sent and answers, a refusal stores nothing (a slow answer).
   */
  function serveSystem(stored: Record<string, unknown> = {}, held?: Hold) {
    let kept = { ...stored }
    let wait = held
    const view = () => ({ ok: true, values: { ...DEFAULTS, ...kept }, defaults: DEFAULTS, stored: kept, bounds: BOUNDS })
    apiFake.on(`GET ${SYSTEM}`, () => apiFake.ok(view()))
    apiFake.on(`PUT ${SYSTEM}`, (r) => {
      const sent = { ...(r.body as { values: Record<string, unknown> }).values }
      if (wait) {
        const reply = wait.reply
        wait = undefined
        return reply
      }
      kept = sent
      return apiFake.ok(view())
    })
    return {
      keep: (values: Record<string, unknown>) => { kept = { ...values }; return apiFake.ok(view()) },
      kept: () => kept,
    }
  }

  function serveProject(overrides: Record<string, unknown>, held?: Hold) {
    let own = { ...overrides }
    let wait = held
    const view = () => {
      const effective = { ...DEFAULTS, ...own }
      const sources = Object.fromEntries(Object.keys(DEFAULTS).map((key) => [key, key in own ? 'project' : 'default']))
      return { ok: true, project_id: 'p1', overrides: own, inherited: DEFAULTS, effective, sources, bounds: BOUNDS }
    }
    apiFake.on(`GET ${PROJECT}`, () => apiFake.ok(view()))
    apiFake.on(`PUT ${PROJECT}`, (r) => {
      const sent = (r.body as { overrides: Record<string, unknown> }).overrides
      if (wait) {
        const reply = wait.reply
        wait = undefined
        return reply
      }
      own = Object.fromEntries(Object.entries(sent).filter(([, value]) => value !== null))
      return apiFake.ok(view())
    })
    return {
      keep: (values: Record<string, unknown>) => { own = { ...values }; return apiFake.ok(view()) },
      kept: () => own,
    }
  }

  async function leave(w: Awaited<ReturnType<typeof open>>, selector: string, value: string) {
    await typeInto(w, selector, value)
    await w.get(selector).trigger('blur')
    await settle(5)
  }

  it('system: leaving a field saves that item with the stored ones; a broken rule is not saved; ↺ returns to the default', async () => {
    serveSystem()
    const w = await open(GENERAL)
    await click(w, '[data-testid="ar-settings-toggle"]')
    const card = w.get('[data-card="attachment-requests"]')
    expect(card.find('[data-testid="ar-settings-save"]').exists()).toBe(false)
    expect(card.findAll('[data-setting^="ar-system-"]').length).toBe(10)
    expect((w.get(field('ar-system-max_file_bytes')).element as HTMLInputElement).value).toBe('20')
    expect(w.find(reset('ar-system-max_pending_per_target')).exists()).toBe(false)

    await leave(w, field('ar-system-max_pending_per_target'), '3')
    expect(puts(SYSTEM)).toEqual([{ values: { max_pending_per_target: 3 } }])
    expect(w.find(reset('ar-system-max_pending_per_target')).exists()).toBe(true)

    await leave(w, field('ar-system-max_file_bytes'), '5')
    expect(puts(SYSTEM).at(-1)).toEqual({ values: { max_pending_per_target: 3, max_file_bytes: 5 * mib } })

    await leave(w, field('ar-system-max_requests_per_run'), '0')
    expect(w.get(`${row('ar-system-max_requests_per_run')} [data-testid="setting-problem"]`).text()).toBe('1 이상으로 입력하세요')
    await leave(w, field('ar-system-max_requests_per_run'), '')
    expect(w.get(`${row('ar-system-max_requests_per_run')} [data-testid="setting-problem"]`).text()).toBe('숫자만 입력하세요')
    expect(puts(SYSTEM).length).toBe(2)

    await click(w, reset('ar-system-max_pending_per_target'))
    expect(puts(SYSTEM).at(-1)).toEqual({ values: { max_file_bytes: 5 * mib } })
    expect((w.get(field('ar-system-max_pending_per_target')).element as HTMLInputElement).value).toBe('10')
    expect(w.find(reset('ar-system-max_pending_per_target')).exists()).toBe(false)

    await leave(w, field('ar-system-blocked_extensions'), '.EXE, bat')
    expect(puts(SYSTEM).at(-1)).toEqual({ values: { max_file_bytes: 5 * mib, blocked_extensions: ['exe', 'bat'] } })
    expect(w.find(reset('ar-system-blocked_extensions')).exists()).toBe(true)
  })

  it('project: an empty field saves inheritance, ↺ shows only for its own value; No blockers and Inherit all save at once', async () => {
    serveSystem()
    serveProject({ max_pending_per_target: 2 })
    const w = await open(GENERAL)
    // After the screen opened: only the card's own project list carries the project.
    apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [{ project_id: 'p1', project_name: 'Alpha', is_active: true }] }))
    await click(w, '[data-testid="ar-settings-toggle"]')
    await w.get('[data-testid="ar-settings-project"]').setValue('p1')
    await settle(5)
    const own = field('ar-project-max_pending_per_target')
    expect((w.get(own).element as HTMLInputElement).value).toBe('2')
    expect(w.find(reset('ar-project-max_pending_per_target')).exists()).toBe(true)
    expect(w.find(reset('ar-project-max_requests_per_run')).exists()).toBe(false)
    expect(w.get(field('ar-project-max_requests_per_run')).attributes('placeholder')).toBe('20')

    await leave(w, own, '')
    expect(puts(PROJECT)).toEqual([{ overrides: {} }])
    expect(w.find(`${row('ar-project-max_pending_per_target')} [data-testid="setting-problem"]`).exists()).toBe(false)
    expect(w.find(reset('ar-project-max_pending_per_target')).exists()).toBe(false)

    await leave(w, field('ar-project-max_requests_per_run'), '4')
    expect(puts(PROJECT).at(-1)).toEqual({ overrides: { max_requests_per_run: 4 } })
    await click(w, reset('ar-project-max_requests_per_run'))
    expect(puts(PROJECT).at(-1)).toEqual({ overrides: {} })
    expect((w.get(field('ar-project-max_requests_per_run')).element as HTMLInputElement).value).toBe('')

    await w.get('[data-testid="ar-settings-no-block"]').setValue(true)
    await settle(5)
    expect(puts(PROJECT).at(-1)).toEqual({ overrides: { blocked_extensions: [] } })
    expect(w.find(reset('ar-project-blocked_extensions')).exists()).toBe(true)

    await leave(w, field('ar-project-max_file_bytes'), '3')
    expect(puts(PROJECT).at(-1)).toEqual({ overrides: { blocked_extensions: [], max_file_bytes: 3 * mib } })
    await click(w, '[data-testid="ar-settings-inherit-all"]')
    expect(puts(PROJECT).at(-1)).toEqual({ overrides: {} })
    expect((w.get('[data-testid="ar-settings-no-block"]').element as HTMLInputElement).checked).toBe(false)
    expect(w.find(`[data-card="attachment-requests"] [data-testid="setting-reset"]`).exists()).toBe(false)
    expect(puts(PROJECT).length).toBe(6)
  })

  const inputValue = (w: Awaited<ReturnType<typeof open>>, selector: string) => (w.get(selector).element as HTMLInputElement).value

  it('system: typing the stored value back while the first save is out saves that last input (10 → 3 → 10, slow first answer)', async () => {
    const held = apiFake.hold()
    const ar = serveSystem({ max_requests_per_run: 10 }, held)
    const w = await open(GENERAL)
    await click(w, '[data-testid="ar-settings-toggle"]')
    const input = field('ar-system-max_requests_per_run')
    expect(inputValue(w, input)).toBe('10')

    await leave(w, input, '3')
    expect(puts(SYSTEM)).toEqual([{ values: { max_requests_per_run: 3 } }])
    // no answer yet: the line shows 3, so 10 typed back is a change of its own
    await leave(w, input, '10')
    expect(puts(SYSTEM).length).toBe(1)
    expect(inputValue(w, input)).toBe('10')

    held.release(ar.keep({ max_requests_per_run: 3 }))
    await waitUntil(() => puts(SYSTEM).length === 2)
    await settle(5)
    expect(puts(SYSTEM)[1]).toEqual({ values: { max_requests_per_run: 10 } })
    expect(ar.kept()).toEqual({ max_requests_per_run: 10 })
    expect(inputValue(w, input)).toBe('10')
    expect(w.find(`${row('ar-system-max_requests_per_run')} [data-testid="setting-problem"]`).exists()).toBe(false)
  })

  it('project: emptying a field and typing its value back while the first save is out keeps the value (2 → inherit → 2)', async () => {
    serveSystem()
    const held = apiFake.hold()
    const ar = serveProject({ max_pending_per_target: 2 }, held)
    const w = await open(GENERAL)
    apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [{ project_id: 'p1', project_name: 'Alpha', is_active: true }] }))
    await click(w, '[data-testid="ar-settings-toggle"]')
    await w.get('[data-testid="ar-settings-project"]').setValue('p1')
    await settle(5)
    const own = field('ar-project-max_pending_per_target')
    expect(inputValue(w, own)).toBe('2')

    await leave(w, own, '')
    expect(puts(PROJECT)).toEqual([{ overrides: {} }])
    await leave(w, own, '2')
    expect(puts(PROJECT).length).toBe(1)

    held.release(ar.keep({}))
    await waitUntil(() => puts(PROJECT).length === 2)
    await settle(5)
    expect(puts(PROJECT)[1]).toEqual({ overrides: { max_pending_per_target: 2 } })
    expect(ar.kept()).toEqual({ max_pending_per_target: 2 })
    expect(inputValue(w, own)).toBe('2')
    expect(w.find(reset('ar-project-max_pending_per_target')).exists()).toBe(true)
  })

  it('system: a refused save shows the stored value with the refusal, and the same input left again is sent again', async () => {
    const held = apiFake.hold()
    const ar = serveSystem({ max_requests_per_run: 10 }, held)
    const w = await open(GENERAL)
    await click(w, '[data-testid="ar-settings-toggle"]')
    const input = field('ar-system-max_requests_per_run')

    await leave(w, input, '3')
    expect(inputValue(w, input)).toBe('3')
    held.release(unprocessable())
    await waitUntil(() => w.find(`${row('ar-system-max_requests_per_run')} [data-testid="setting-problem"]`).exists())
    expect(w.get(`${row('ar-system-max_requests_per_run')} [data-testid="setting-problem"]`).text()).toBe('설정을 저장하지 못했습니다.')
    expect(inputValue(w, input)).toBe('10')
    expect(ar.kept()).toEqual({ max_requests_per_run: 10 })

    await leave(w, input, '3')
    expect(puts(SYSTEM)).toEqual([{ values: { max_requests_per_run: 3 } }, { values: { max_requests_per_run: 3 } }])
    expect(ar.kept()).toEqual({ max_requests_per_run: 3 })
    expect(inputValue(w, input)).toBe('3')
    expect(w.find(`${row('ar-system-max_requests_per_run')} [data-testid="setting-problem"]`).exists()).toBe(false)
  })
})
