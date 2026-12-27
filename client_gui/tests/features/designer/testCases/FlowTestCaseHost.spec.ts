import { beforeEach, describe, expect, it } from 'vitest'
import { testCardScenarioRequest } from '@/features/designer/inspector/features/testSpec/testCardSession'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { flowTestCaseServer, type FlowTestCaseFake } from '@testkit/seed/features/designer/testCases/flowTestCaseServer'
import { testCaseScreen } from '@testkit/seed/features/designer/testCases/testCaseScreen'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let server: FlowTestCaseFake
beforeEach(() => { server = flowTestCaseServer(); testCardScenarioRequest.value = null })

const opened = async (options: Parameters<typeof testCaseScreen>[0] = {}) => {
  const screen = await testCaseScreen(options)
  await screen.toggle()
  return screen
}
const at = (key: string, name: string) => `[data-test="test-case-row"][data-key="${key}"] [data-test="${name}"]`
const disabled = (screen: Awaited<ReturnType<typeof testCaseScreen>>, selector: string) => screen.wrapper.get(selector).attributes('disabled') !== undefined

describe('the test case window', () => {
  it('lists the groups with their counts and the cases, and closes on the second press', async () => {
    const screen = await opened()
    expect(screen.wrapper.get('.ui-modeless-title').text()).toBe('테스트 케이스F27')
    expect(screen.views()).toEqual(['전체3', 'Rules1', 'Modes0', '그룹 없음2'])
    expect(screen.titles()).toEqual(['Sort', 'Filter', 'Export'])
    await screen.click('test-case-view', '[data-view="none"]')
    expect(screen.titles()).toEqual(['Filter', 'Export'])
    expect(screen.wrapper.find('[data-test="test-case-put"]').exists()).toBe(false)
    await screen.toggle()
    expect(screen.wrapper.find('[data-test="test-case-window"]').exists()).toBe(false)
  })

  it('shows the card numbers of a case and opens the scenario of the pressed one', async () => {
    const screen = await opened()
    expect(screen.wrapper.get(at('c1', 'test-case-cards')).text()).toBe('2')
    expect(disabled(screen, at('c3', 'test-case-cards'))).toBe(true)
    await screen.wrapper.get(at('c1', 'test-case-cards')).trigger('click')
    const numbers = screen.wrapper.findAll('[data-test="test-case-card"]')
    expect(numbers.map((button) => [button.text(), button.attributes('title')])).toEqual([['#5', 'Test card 5'], ['#3', 'Test card 3']])
    await numbers[1].trigger('click')
    await settle(3)
    expect(screen.shownCards).toEqual(['gn_3'])
    expect(testCardScenarioRequest.value).toEqual({ projectId: 'demo', flowId: 'flowgate.demo.0027', nodeKey: 'gn_3' })
    expect(screen.wrapper.find('[data-test="test-case-window"]').exists()).toBe(false)
  })

  it('moves one case by its group button and the checked ones by the bottom button', async () => {
    const screen = await opened()
    expect(disabled(screen, '[data-test="test-case-group-picks"]')).toBe(true)
    await screen.wrapper.get(at('c1', 'test-case-group')).trigger('click')
    expect(screen.wrapper.findAll('[data-test="test-case-group-menu"] button').map((item) => item.text())).toEqual(['Rules', 'Modes', '그룹 없음', '＋ 새 그룹'])
    await screen.wrapper.findAll('[data-test="test-case-group-item"]')[1].trigger('click')
    await settle(6)
    await screen.wrapper.get(at('c2', 'test-case-check')).trigger('click')
    await screen.wrapper.get(at('c3', 'test-case-check')).trigger('click')
    await screen.click('test-case-group-picks')
    await screen.wrapper.findAll('[data-test="test-case-group-item"]')[0].trigger('click')
    await settle(6)
    expect(server.writes()).toEqual([
      { route: 'POST /test-case-groups/assign', body: { keys: ['c1'], group_id: 'g2' } },
      { route: 'POST /test-case-groups/assign', body: { keys: ['c2', 'c3'], group_id: 'g1' } },
    ])
    expect(screen.views()).toEqual(['전체3', 'Rules2', 'Modes1', '그룹 없음0'])
    expect(screen.titles()).toEqual(['Filter', 'Export'])
  })

  it('makes a group, opens its name at once and saves it with Enter, not while a character is composed', async () => {
    const screen = await opened()
    await screen.click('test-case-group-add')
    const name = screen.wrapper.get('[data-test="test-case-group-name"]')
    expect((name.element as HTMLInputElement).value).toBe('새 그룹')
    expect(document.activeElement).toBe(name.element)
    await name.setValue('Buttons')
    await name.trigger('keydown', { key: 'Enter', isComposing: true })
    await settle(4)
    expect(server.writes()).toHaveLength(1)
    await name.trigger('keydown', { key: 'Enter' })
    await settle(6)
    expect(server.writes()[1]).toEqual({ route: 'PATCH /test-case-groups/g3', body: { name: 'Buttons' } })
    expect(screen.views()).toEqual(['전체3', 'Rules1', 'Modes0', 'Buttons0', '그룹 없음2'])
  })

  it('puts a case in a new group from its group button, and deletes a group leaving its cases', async () => {
    const screen = await opened()
    await screen.wrapper.get(at('c2', 'test-case-group')).trigger('click')
    await screen.click('test-case-group-new')
    expect(server.writes().map((write) => write.route)).toEqual(['POST /test-case-groups', 'POST /test-case-groups/assign'])
    expect(screen.titles()).toEqual(['Sort', 'Filter', 'Export'])
    await screen.click('test-case-group-delete')
    expect(screen.views()).toEqual(['전체3', 'Rules1', 'Modes0', '그룹 없음2'])
  })

  it('keeps the name open and shows one line when the server refuses it', async () => {
    const screen = await opened()
    await screen.click('test-case-group-edit')
    await screen.wrapper.get('[data-test="test-case-group-name"]').setValue('Modes')
    server.refuse(409, 'flow_case_group_name_taken')
    await screen.click('test-case-group-save')
    expect(screen.wrapper.get('[data-test="test-case-refusal"]').text()).toContain('flow_case_group_name_taken')
    expect(screen.wrapper.find('[data-test="test-case-group-name"]').exists()).toBe(true)
  })

  it('only shows a Flow that is read only', async () => {
    const screen = await opened({ readOnly: true })
    for (const name of ['test-case-group-add', 'test-case-add', 'test-case-group-edit', 'test-case-group-picks', 'test-case-check-all']) {
      expect(disabled(screen, `[data-test="${name}"]`)).toBe(true)
    }
    expect([disabled(screen, at('c1', 'test-case-group')), disabled(screen, at('c1', 'test-case-cards'))]).toEqual([true, false])
    await screen.wrapper.get(at('c3', 'test-case-edit')).trigger('click')
    await settle(4)
    expect(['title', 'save', 'delete'].map((name) => disabled(screen, `[data-test="test-case-edit-${name}"]`))).toEqual([true, true, true])
  })
})

describe('the test case window of a card', () => {
  it('shows the cases the card has as checked and leaves them alone', async () => {
    const screen = await testCaseScreen()
    await screen.openForCard({ nodeKey: 'gn_5', label: '#5' })
    expect(disabled(screen, at('c1', 'test-case-check'))).toBe(true)
    expect(screen.wrapper.get(at('c1', 'test-case-check')).attributes('aria-checked')).toBe('true')
    expect(disabled(screen, at('c3', 'test-case-check'))).toBe(false)
  })

  it('names the card and the number of checked cases on the button', async () => {
    const screen = await testCaseScreen()
    await screen.openForCard()
    expect(screen.wrapper.get('[data-test="test-case-put"]').text()).toBe('#6에 넣기')
    expect(disabled(screen, '[data-test="test-case-put"]')).toBe(true)
    await screen.click('test-case-check-all')
    expect(screen.wrapper.get('[data-test="test-case-put"]').text()).toBe('#6에 넣기 3')
    await screen.click('test-case-put')
    expect(server.writes()).toEqual([{ route: 'POST /nodes/gn_6/test-cases', body: { keys: ['c1', 'c2', 'c3'] } }])
    expect(screen.wrapper.find('[data-test="test-case-window"]').exists()).toBe(false)
  })

  it('cannot put cases or open a card while a case is being saved', async () => {
    const screen = await testCaseScreen()
    await screen.openForCard()
    await screen.click('test-case-check-all')
    const held = apiFake.hold()
    apiFake.on('PATCH /api/v1/flows/:flow/test-cases/:key', held.reply)
    await screen.wrapper.get(at('c1', 'test-case-edit')).trigger('click')
    await settle(4)
    await screen.wrapper.get('[data-test="test-case-edit-title"]').setValue('Sort again')
    await screen.click('test-case-edit-save')
    await screen.wrapper.get(at('c1', 'test-case-cards')).trigger('click')
    expect(['test-case-put', 'test-case-card'].map((name) => disabled(screen, `[data-test="${name}"]`))).toEqual([true, true])
    held.release(apiFake.ok({ ok: true, case: server.cases[0] }))
    await settle(6)
    expect(disabled(screen, '[data-test="test-case-put"]')).toBe(false)
  })

  it.each([['the card has ended', { ended: () => true }], ['a case cannot be added to the scenario', { addable: () => false }]])('cannot put a case when %s', async (_why, card) => {
    const screen = await testCaseScreen()
    await screen.openForCard(card)
    await screen.click('test-case-check-all')
    expect(disabled(screen, '[data-test="test-case-put"]')).toBe(true)
  })
})
