import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { closeAllDocumentWindows, documentAiWindowList } from '@/features/documentWindow'
import { apiFake } from '@testkit/network/apiFake'
import { CARD_SETTINGS_ROUTE, cardSettingsBody } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  docTestCardReport,
  docTestCardScenario,
  docTestCardServer,
  type DocTestCardServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/docTestCardServer'
import { decisionMountProvider, decisionProviderTarget } from '@testkit/seed/features/designer/inspector/parts/decisionProviders'
import { settle } from '@testkit/time/settle'

// The test card's scenario and report lines: the ✓ / ✕ at the end of each, which slot the scenario's goes to, and the case count that gates it.

const SLOTS = ['instruction', 'scenario', 'report']

let server: DocTestCardServer

beforeEach(() => {
  installInspectorFeatureMessages()
  closeAllDocumentWindows()
})

const mountCard = async (slots: string[] = SLOTS, preApproval = true) => {
  apiFake.on(CARD_SETTINGS_ROUTE, apiFake.ok(cardSettingsBody('omit', preApproval)))
  return decisionMountProvider(TestSpecTab, decisionProviderTarget('TS', slots))
}
const decisionOf = (wrapper: VueWrapper, slot: string) => wrapper.get(`[data-slot="${slot}"]`).get('[data-test="inspector-document-decision"]')

describe('the decisions of the test card lines', () => {
  it('shows ✓/✕ at the end of the scenario and report lines, with no instruction line, and sends each to its own slot', async () => {
    server = docTestCardServer(SLOTS, ['TC-1'])
    const wrapper = await mountCard()
    expect(wrapper.find('[data-slot="instruction"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="test-card-brief"]').exists()).toBe(false)
    const scenario = wrapper.get('[data-slot="scenario"]')
    const report = wrapper.get('[data-slot="report"]')
    expect(wrapper.findAll('[data-test="inspector-document-decision"]')).toHaveLength(2)
    expect(report.get('[data-test="test-spec-run"]').text()).toBe('▶')
    expect(report.get('[data-test="test-card-run-history"]').text()).toBe('↺')
    expect(scenario.find('[data-test="test-card-review-history"]').exists()).toBe(true)
    expect(scenario.find('[data-test="test-card-scenario-open"]').exists()).toBe(true)
    await scenario.get('[data-test="test-card-scenario-ai"]').trigger('click')
    await settle()
    expect(documentAiWindowList().map((win) => win.request.docId)).toEqual([docTestCardScenario])

    // The scenario line's ✓ goes to the server's instruction slot (the TS), the report line's to the report slot.
    for (const [slot, row] of [['instruction', scenario], ['report', report]] as const) {
      const button = row.get('[data-test="inspector-document-decision"]')
      expect(button.attributes('disabled')).toBeUndefined()
      expect(button.attributes('title')).toBe(button.attributes('aria-label'))
      expect(row.findAll('button').at(-1)!.attributes('data-test')).toBe('inspector-document-decision')
      await button.trigger('click')
      await settle()
      const sent = server.decisions.writes().at(-1)!
      expect(sent.path).toBe(`/api/v1/flows/f_provider/nodes/gn_provider/documents/${slot}/decision`)
      expect(sent.body).toMatchObject({ doc_id: `doc_${slot}` })
    }
  })

  it('without scenario pre-approval shows only the report decision and writes only its slot', async () => {
    server = docTestCardServer(SLOTS, ['TC-1'])
    const wrapper = await mountCard(SLOTS, false)
    expect(wrapper.find('[data-slot="scenario"] [data-test="inspector-document-decision"]').exists()).toBe(false)
    const button = decisionOf(wrapper, 'report')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click'); await settle()
    expect(server.decisions.writes().map(request => request.path)).toEqual(['/api/v1/flows/f_provider/nodes/gn_provider/documents/report/decision'])
  })

  it('starts a run from the report line and turns ▶ into ■ while it lives; the history and both decisions stay', async () => {
    server = docTestCardServer(SLOTS, ['TC-1'])
    const wrapper = await mountCard()
    const report = wrapper.get('[data-slot="report"]')
    await report.get('[data-test="test-spec-run"]').trigger('click')
    await settle()
    expect(server.runStarts().map((request) => request.path)).toEqual([`/api/v1/documents/${docTestCardScenario}/test-spec/runs`])
    expect(report.find('[data-test="test-spec-run"]').exists()).toBe(false)
    expect(report.get('[data-test="test-spec-cancel"]').text()).toBe('■')
    await report.get('[data-test="test-spec-cancel"]').trigger('click')
    await settle()
    expect(server.runCancels().map((request) => request.path)).toEqual(['/api/v1/documents/test-run/run-1/cancel'])
    expect(report.find('[data-test="test-card-run-history"]').exists()).toBe(true)
    expect(wrapper.get('[data-slot="scenario"]').find('[data-test="inspector-document-decision"]').exists()).toBe(true)
    expect(wrapper.get(`[data-slot="report"][data-doc="${docTestCardReport}"]`).exists()).toBe(true)
  })

  it('turns the scenario ✓ off with "no cases" when the scenario has no cases, and leaves the report ✓ alone', async () => {
    server = docTestCardServer(SLOTS, [])
    const wrapper = await mountCard()
    const button = decisionOf(wrapper, 'scenario')
    expect(button.attributes('data-action')).toBe('approve')
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.attributes('title')).toContain('케이스가 없어 승인할 수 없습니다')
    await button.trigger('click')
    await settle()
    expect(server.decisions.writes()).toEqual([])
    expect(decisionOf(wrapper, 'report').attributes('disabled')).toBeUndefined()
  })

  it('keeps the ✕ of an approved scenario available with no cases', async () => {
    server = docTestCardServer(SLOTS, [])
    server.decisions.review('approved', 'instruction')
    const wrapper = await mountCard()
    const button = decisionOf(wrapper, 'scenario')
    expect(button.attributes('data-action')).toBe('reject')
    expect(button.attributes('disabled')).toBeUndefined()
  })

  it("draws no sentence outside the lines for the server's refusal of an approval without cases", async () => {
    server = docTestCardServer(SLOTS, ['TC-1'])
    server.decisions.answerWrites(httpError(409, { error: { code: 'scenario_has_no_cases', message: '케이스가 없어 승인할 수 없습니다' } }))
    const wrapper = await mountCard()
    await decisionOf(wrapper, 'scenario').trigger('click')
    await settle()
    expect(server.decisions.writes()).toHaveLength(1)
    expect(wrapper.find('[data-test="document-decision-failure"]').exists()).toBe(false)
  })

  it("decides the scenario in the `scenario` slot once the server's decision read names it", async () => {
    server = docTestCardServer(['scenario', 'report'], ['TC-1'])
    server.decisions.body.documents.scenario = { doc_id: 'doc_instruction', revision_no: 2, doc_review_status: null }
    const wrapper = await mountCard(['scenario', 'report'])
    await decisionOf(wrapper, 'scenario').trigger('click')
    await settle()
    const sent = server.decisions.writes().at(-1)!
    expect(sent.path).toBe('/api/v1/flows/f_provider/nodes/gn_provider/documents/scenario/decision')
    expect(sent.body).toMatchObject({ doc_id: 'doc_instruction' })
  })
})
