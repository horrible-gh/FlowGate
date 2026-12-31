import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { scenarioFixture } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { settle } from '@testkit/time/settle'

type Raw = Record<string, unknown>
/** The fixture with some cases' current state replaced (by case id). */
export const withCurrent = (states: Record<string, Raw>) => {
  const base = scenarioFixture()
  base.cases = base.cases.map(row => (states[String(row.case_id)] ? { ...row, current: { ...(row.current as Raw), ...states[String(row.case_id)] } } : row))
  return base
}
export const row = (w: VueWrapper, label: string) => w.get(`[data-test="test-scenario-row"][data-case="${label}"]`)
export const cell = (w: VueWrapper, label: string, name: string) => row(w, label).get(`[data-test="test-scenario-${name}"]`)
export const click = async (w: VueWrapper, selector: string) => { await w.get(selector).trigger('click'); await settle(4) }
export const openCase = async (w: VueWrapper, label: string) => { await row(w, label).get('[data-test="test-scenario-title"]').trigger('click'); await settle(4) }
export const pick = async (w: VueWrapper, name: string, label: string) => {
  await w.get(`[data-test="${name}"]`).findAll('button').find(button => button.text() === label)!.trigger('click'); await settle(4)
}
export const option = (w: VueWrapper, name: string, label: string) => w.get(`[data-test="${name}"]`).findAll('button').find(button => button.text() === label)!
export async function fillText(w: VueWrapper, field: string, value: string) {
  if (!w.find(`[data-test="case-${field}"]`).exists()) { await w.get(`[data-test="case-edit-${field}"]`).trigger('click'); await settle(2) }
  await w.get(`[data-test="case-${field}"]`).setValue(value)
}
/**
 * Every call of the document era's TS document API: any write of a document, and any request (reads too) of its case
 * routes — `/documents/{ts}/test-spec/…` (case reviews, remarks, evidence, runs) and `/documents/test-results`. The
 * card session's own reads are counted too; a card on the scenario API sends none (its TS answers 409 scenario_is_api_only).
 */
export const documentCalls = () => apiFake.requests.filter(request => (request.method !== 'GET' && /\/documents?\//.test(request.path))
  || /\/api\/v1\/documents\/[^/]+\/test-spec\/|\/documents\/test-results/.test(request.path))
export const caseReviewCalls = () => apiFake.requests.filter(request => /\/test-spec\/case-reviews/.test(request.path))
