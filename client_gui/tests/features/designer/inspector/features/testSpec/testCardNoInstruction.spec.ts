import { afterEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { docTestCardServer, docTestCardView } from '@testkit/seed/features/designer/inspector/features/testSpec/docTestCardServer'
import { decisionProviderFlow, decisionProviderNode, decisionProviderTarget } from '@testkit/seed/features/designer/inspector/parts/decisionProviders'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { isTestCardLines, testScenarioStorageSlot } from '@/features/designer/center/graph/testCardLines'
import { cardDocumentContext } from '@/features/designer/inspector/openDocument'
import {
  requestTestCardScenario, testCardScenarioRequest, testCardScenarioRequested,
} from '@/features/designer/inspector/features/testSpec/testCardSession'
import TestCardWindowHost from '@/features/designer/inspector/features/testSpec/TestCardWindowHost.vue'
import ScenarioWindow from '@/features/designer/inspector/features/testSpec/windows/ScenarioWindow.vue'

const line = (slot: string, docId: string | null, docType: string | null = 'TS') => ({ slot, docId, docType })
const target = (nodeId: string, cardDocuments: object[] = [], flowId = 'f1') =>
  ({ projectId: 'p1', flowId, nodeId, nodeType: 'document', cardDocuments }) as never

describe('test card lines', () => {
  it('knows a test card by a scenario line or a TS / TSR document, and no other card', () => {
    expect(isTestCardLines([line('instruction', 'a'), line('report', 'b', 'TSR')])).toBe(true)
    expect(isTestCardLines([line('scenario', 'a', null)])).toBe(true)
    expect(isTestCardLines([line('report', 'b', 'tsr ')])).toBe(true)
    expect(isTestCardLines([line('instruction', 'a', 'T'), line('report', 'b', 'TR')])).toBe(false)
    expect(isTestCardLines([])).toBe(false)
    expect(isTestCardLines(null)).toBe(false)
  })
  it('names where the server keeps the TS: instruction while an instruction line carries it, else scenario', () => {
    expect(testScenarioStorageSlot([line('instruction', 'a'), line('scenario', 'a')], 'a')).toBe('instruction')
    expect(testScenarioStorageSlot([line('scenario', 'a')], 'a')).toBe('scenario')
    expect(testScenarioStorageSlot([line('instruction', 'other'), line('scenario', 'a')], 'a')).toBe('scenario')
    expect(testScenarioStorageSlot([line('instruction', 'a')], null)).toBe('scenario')
  })
  it('opens a TS from either line with the storage slot as the document API context (no screen owner mapping)', () => {
    const shared = target('gn_t', [line('instruction', 'ts'), line('scenario', 'ts'), line('report', 'tsr', 'TSR')])
    expect(cardDocumentContext(shared, 'ts', 'scenario')?.ownerSlot).toBe('instruction')
    expect(cardDocumentContext(shared, 'ts')?.ownerSlot).toBe('instruction')
    expect(cardDocumentContext(shared, 'tsr')?.ownerSlot).toBe('report')
    const scenarioOnly = target('gn_t', [line('scenario', 'ts'), line('report', 'tsr', 'TSR')])
    expect(cardDocumentContext(scenarioOnly, 'ts', 'instruction')?.ownerSlot).toBe('scenario')
    expect(cardDocumentContext(scenarioOnly, 'ts')?.ownerSlot).toBe('scenario')
    // Another card's instruction is left as it is.
    const task = target('gn_w', [line('instruction', 't', 'T'), line('report', 'tr', 'TR')])
    expect(cardDocumentContext(task, 't')?.ownerSlot).toBe('instruction')
  })
})

describe('the Canvas scenario button opens the scenario window', () => {
  const request = { projectId: 'p1', flowId: 'f1', nodeKey: 'gn_t' }
  const card = decisionProviderTarget('TS', ['instruction'])
  const requestOfCard = { projectId: 'p_provider', flowId: decisionProviderFlow, nodeKey: decisionProviderNode }

  afterEach(() => { testCardScenarioRequest.value = null })

  it('matches a request to its card only', () => {
    expect(testCardScenarioRequested(request, target('gn_t'))).toBe(true)
    expect(testCardScenarioRequested(request, target('gn_x'))).toBe(false)
    expect(testCardScenarioRequested(request, target('gn_t', [], 'f2'))).toBe(false)
    expect(testCardScenarioRequested(null, target('gn_t'))).toBe(false)
    expect(testCardScenarioRequested(request, null)).toBe(false)
  })

  it('opens the scenario window once the selected card is the requested one and its scenario can open', async () => {
    docTestCardServer(['instruction'], ['TC-1'])
    const gate = apiFake.hold()
    apiFake.on('GET /api/v1/documents/:doc/test-document', gate.reply)
    const { wrapper } = await mountApp(TestCardWindowHost, { props: { target: null } })
    requestTestCardScenario(requestOfCard)
    await wrapper.setProps({ target: card })
    await settle(2)
    expect(wrapper.findComponent(ScenarioWindow).exists()).toBe(false)
    gate.release(apiFake.ok(docTestCardView(['TC-1'])))
    await waitUntil(() => wrapper.findComponent(ScenarioWindow).exists())
    expect(testCardScenarioRequest.value).toBeNull()
    wrapper.unmount()
  })

  it('opens at once when the requested card is already selected', async () => {
    docTestCardServer(['instruction'], ['TC-1'])
    const { wrapper } = await mountApp(TestCardWindowHost, { props: { target: card } })
    requestTestCardScenario(requestOfCard)
    await waitUntil(() => wrapper.findComponent(ScenarioWindow).exists())
    expect(testCardScenarioRequest.value).toBeNull()
    wrapper.unmount()
  })

  it('drops the request when another card is selected', async () => {
    docTestCardServer(['instruction'], ['TC-1'])
    const { wrapper } = await mountApp(TestCardWindowHost, { props: { target: null } })
    requestTestCardScenario(requestOfCard)
    await wrapper.setProps({ target: { ...card, nodeId: 'gn_other' } })
    await settle(2)
    expect(testCardScenarioRequest.value).toBeNull()
    await wrapper.setProps({ target: card })
    await settle(2)
    expect(wrapper.findComponent(ScenarioWindow).exists()).toBe(false)
    wrapper.unmount()
  })
})
