import { afterEach, describe, expect, it } from 'vitest'
import { testCaseWindowBusy, testCaseWindowOpener, type TestCasePutCard } from '@/features/designer/inspector/features/testSpec/testCardSession'
import { reloadFlowScenarios } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'
import { apiFake } from '@testkit/network/apiFake'
import { phaseRunReplies } from '@testkit/seed/features/designer/center/run/phaseRunReplies'
import { testCardWindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { windowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { testScenarioServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { activateCanvas, byTest, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { flowTestCaseServer } from '@testkit/seed/features/designer/testCases/flowTestCaseServer'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()
afterEach(() => { testCaseWindowOpener.value = null; testCaseWindowBusy.value = false })

describe('the two test case buttons', () => {
  it('opens the window of the open Flow from the toolbar and closes it again', async () => {
    prepareShell()
    phaseRunReplies()
    flowTestCaseServer()
    const wrapper = await mountDesignerShell()
    expect(byTest(wrapper, 'flow-test-cases-open').attributes('disabled')).toBeDefined()
    await activateCanvas(wrapper)
    await byTest(wrapper, 'flow-test-cases-open').trigger('click')
    await settle(6)
    expect(document.querySelectorAll('[data-test="test-case-row"]')).toHaveLength(3)
    expect(byTest(wrapper, 'flow-test-cases-open').attributes('data-state')).toBe('on')
    expect(apiFake.requests.filter((request) => request.path.endsWith('/test-cases')).map((request) => request.path)).toEqual(['/api/v1/flows/p.ui.0002/test-cases'])
    await byTest(wrapper, 'flow-test-cases-open').trigger('click')
    await settle(2)
    expect(document.querySelector('[data-test="test-case-window"]')).toBeNull()
  })

  it('names the card of a scenario window, left of its add button, and that window is read again after a change', async () => {
    testCardWindowServer()
    testScenarioServer()
    const asked: TestCasePutCard[] = []
    testCaseWindowOpener.value = (card) => { asked.push(card) }
    const ui = windowsUi()
    const wrapper = await ui.render(['scenario'], null)
    expect(wrapper.findAll('.window-actions button').map((button) => button.text())).toEqual(['테스트', '＋ 케이스 추가'])
    expect(wrapper.find('[data-test="scenario-test-cases"] svg').exists()).toBe(true)
    testCaseWindowBusy.value = true
    await settle(1)
    expect(wrapper.get('[data-test="scenario-test-cases"]').attributes('disabled')).toBeDefined()
    testCaseWindowBusy.value = false
    await settle(1)
    await wrapper.get('[data-test="scenario-test-cases"]').trigger('click')
    const { flowId, nodeId, projectId } = ui.target.value
    expect(asked[0]).toMatchObject({ projectId, flowId, nodeKey: nodeId })
    expect([asked[0].open(), asked[0].addable()]).toEqual([true, true])
    const reads = () => apiFake.requests.filter((request) => request.method === 'GET' && request.path.endsWith('/test-scenario')).length
    const before = reads()
    await reloadFlowScenarios('another.flow.0001')
    expect(reads()).toBe(before)
    await reloadFlowScenarios(flowId)
    expect(reads()).toBe(before + 1)
    ui.dispose()
  })

  it('keeps the scenario window open while a test case is being saved, and lets it close afterwards', async () => {
    testCardWindowServer()
    testScenarioServer()
    const ui = windowsUi()
    const wrapper = await ui.render(['scenario'], null)
    const closeButton = () => wrapper.get('[data-modeless-action="close"]')
    testCaseWindowBusy.value = true
    await settle(1)
    expect(closeButton().attributes('disabled')).toBeDefined()
    await closeButton().trigger('click')
    await settle(1)
    expect(wrapper.find('[data-test="scenario-window"]').exists()).toBe(true)
    testCaseWindowBusy.value = false
    await settle(1)
    expect(closeButton().attributes('disabled')).toBeUndefined()
    await closeButton().trigger('click')
    await settle(1)
    expect(wrapper.find('[data-test="scenario-window"]').exists()).toBe(false)
    ui.dispose()
  })
})
