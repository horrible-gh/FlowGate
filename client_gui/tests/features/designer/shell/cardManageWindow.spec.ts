import { DOMWrapper, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { graphCanvasBody } from '@testkit/seed/features/designer/center/canvas/approvalCanvasReplies'
import { aiTabServer, settingsRaw } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { activateCanvas, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { basePrefs, defaults } from '@testkit/seed/features/settings/cardManage'
import { settle } from '@testkit/time/settle'
import i18n from '@shared/i18n'
import DesignerTaskbar from '@/features/designer/shell/DesignerTaskbar.vue'

/** A test card's settings: the work card's, without the maximum verification count. */
function testCardRaw() {
  const raw = settingsRaw('run')
  raw.card_kind = 'test'
  delete raw.fields.verify_max_runs
  return raw
}

const body = () => new DOMWrapper(document.body)
const windowSelector = '[data-test="card-manage-window"]'
const defaultsPath = '/api/v1/me/card-run-defaults'
const prefsPath = '/api/v1/me/ai-preferences'

beforeEach(() => {
  prepareShell()
  apiFake.on('GET ' + defaultsPath, apiFake.ok(defaults))
  apiFake.on('GET ' + prefsPath, apiFake.ok(basePrefs))
})

function expectTab(tab: string, field: string) {
  expect(body().findAll(windowSelector)).toHaveLength(1)
  const panel = body().get(windowSelector)
  expect(panel.get('[role="tab"][aria-selected="true"]').attributes('data-tab')).toBe(tab)
  expect(panel.get('[data-test="card-defaults-panel"]').attributes('data-tab')).toBe(tab)
  expect(panel.find(`[data-field="${field}"]`).exists()).toBe(true)
}

describe('card management in the Designer shell', () => {
  it('opens one window from its menu item and brings it back on the tab it was last on', async () => {
    await mountDesignerShell()
    // The workspace draws the taskbar under the Shell.
    const bar = mount(DesignerTaskbar, { global: { plugins: [i18n] }, attachTo: document.body })
    const item = () => bar.get('[data-card="cards"]')
    async function openFromMenu(state: string) {
      await bar.get('.menu-trigger').trigger('click')
      expect(item().attributes('data-card-state')).toBe(state)
      await item().trigger('click')
      await settle(3)
    }
    await openFromMenu('closed')
    expectTab('basic', 'review_count')
    const original = body().get(windowSelector).element
    await body().get(`${windowSelector} [role="tab"][data-tab="work"]`).trigger('click')
    await settle(3)
    expectTab('work', 'restart')
    const panel = new DOMWrapper(original.closest<HTMLElement>('.ui-modeless-panel')!)
    await panel.get('[data-modeless-action="minimize"]').trigger('click')
    await settle(2)
    expect(panel.classes()).toContain('is-minimized')
    await openFromMenu('minimized')
    expectTab('work', 'restart')
    expect(panel.classes()).not.toContain('is-minimized')
    expect(body().get(windowSelector).element).toBe(original)
    for (const path of [defaultsPath, prefsPath]) {
      expect(apiFake.requests.filter((request) => request.path === path).map((request) => request.method)).toEqual(['GET'])
    }

    await panel.get('[data-modeless-action="close"]').trigger('click')
    await settle(2)
    await openFromMenu('closed')
    expectTab('work', 'restart')
  })

  it.each([
    ['run', 'T', 'work', 'time_limit_sec'],
    ['test', 'TS', 'test', 'ai_judge_run_sec'],
  ] as const)('opens the defaults for a %s card from the execution gear without changing that card', async (kind, docType, tab, field) => {
    const canvas = graphCanvasBody('p.ui.0002', {
      node_key: 'gn_task', identity_source: 'graph_node', origin: 'graph_revision', kind: kind === 'test' ? 'test' : 'task', doc_type: docType,
      graph_node: { node_type: 'document', label: 'Task', palette_item_id: 'doc_' + docType.toLowerCase(), assignee: null, root_bound: false },
    })
    apiFake.on('GET /api/v1/flows/p.ui.0002/canvas', apiFake.ok(canvas))
    apiFake.on('GET /api/v1/flows/p.ui.0002/runs/current', apiFake.ok({ ok: true, run: null }))
    const card = aiTabServer(kind === 'test' ? testCardRaw() : settingsRaw(kind))
    const shell = await mountDesignerShell()
    await activateCanvas(shell)
    await shell.get('[data-test="designer-canvas-node"][data-node-id="gn_task"]').trigger('click')
    await settle(3)
    await shell.get('[data-test="designer-inspector-tabs"] [data-tab="ai"]').trigger('click')
    await settle(3)
    await shell.get('[data-gear="execution"]').trigger('click')
    await settle(2)
    await body().get('[data-test="inspector-duration-defaults"]').trigger('click')
    await settle(3)
    expectTab(tab, field)
    expect(card.writes()).toHaveLength(0)
    expect(shell.get('[data-test="designer-canvas"]').attributes('data-selected-node-id')).toBe('gn_task')
  })
})
