import { beforeEach, describe, expect, it } from 'vitest'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { flowTestCaseServer, type FlowTestCaseFake } from '@testkit/seed/features/designer/testCases/flowTestCaseServer'
import { testCaseScreen, type TestCaseScreen } from '@testkit/seed/features/designer/testCases/testCaseScreen'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let server: FlowTestCaseFake
let screen: TestCaseScreen
beforeEach(async () => { server = flowTestCaseServer(); screen = await testCaseScreen(); await screen.toggle() })

const edit = async (key: string) => { await screen.wrapper.get(`[data-key="${key}"] [data-test="test-case-edit"]`).trigger('click'); await settle(4) }
const isOff = (name: string) => screen.wrapper.get(`[data-test="${name}"]`).attributes('disabled') !== undefined
const isOpen = () => screen.wrapper.find('[data-test="test-case-edit-window"]').exists()
const write = async (field: string, value: string) => {
  await screen.click(`test-case-edit-${field}`)
  await screen.wrapper.get(`[data-test="test-case-text-${field}"]`).setValue(value)
}

describe('the edit window of a case', () => {
  it('sends only the changed fields with the revision read, and keeps the case checked under its new key', async () => {
    await screen.wrapper.get('[data-key="c1"] [data-test="test-case-check"]').trigger('click')
    await edit('c1')
    expect(screen.wrapper.get('[data-test="test-case-edit-group"]').text()).toBe('Rules')
    expect(isOff('test-case-edit-save')).toBe(true)
    await screen.wrapper.get('[data-test="test-case-edit-title"]').setValue('Sort again')
    await write('procedure', 'Press the header')
    await screen.click('test-case-edit-save')
    expect(server.writes()).toEqual([{ route: 'PATCH /test-cases/c1', body: { title: 'Sort again', procedure: 'Press the header', expected_revision: 3 } }])
    expect(isOpen()).toBe(false)
    expect(screen.titles()).toEqual(['Sort again', 'Filter', 'Export'])
    expect(screen.wrapper.get('[data-key="c1-new"] [data-test="test-case-check"]').attributes('aria-checked')).toBe('true')
  })

  it('keeps what was typed and shows one line when the case was changed meanwhile', async () => {
    await edit('c1')
    await screen.wrapper.get('[data-test="test-case-edit-title"]').setValue('Mine')
    server.refuse(409, 'flow_case_conflict')
    await screen.click('test-case-edit-save')
    expect(screen.wrapper.get('[data-test="test-case-edit-refusal"]').text()).toContain('flow_case_conflict')
    expect((screen.wrapper.get('[data-test="test-case-edit-title"]').element as HTMLInputElement).value).toBe('Mine')
  })

  it('deletes a case no card uses, and only that', async () => {
    await edit('c2')
    expect(isOff('test-case-edit-delete')).toBe(true)
    expect(screen.wrapper.get('[data-test="test-case-edit-delete"]').attributes('title')).toBe('쓰는 카드가 있음')
    await edit('c3')
    await screen.click('test-case-edit-delete')
    expect(server.writes().map((sent) => sent.route)).toEqual(['DELETE /test-cases/c3'])
    expect(screen.titles()).toEqual(['Sort', 'Filter'])
    expect(isOpen()).toBe(false)
  })

  it('adds a case to the shown group once its texts and command are written', async () => {
    await screen.click('test-case-view', '[data-view="g:g2"]')
    await screen.click('test-case-add')
    expect((screen.wrapper.get('[data-test="test-case-edit-title"]').element as HTMLInputElement).value).toBe('새 케이스')
    expect(screen.wrapper.find('[data-test="test-case-edit-delete"]').exists()).toBe(false)
    expect(isOff('test-case-edit-save')).toBe(true)
    await write('procedure', 'Do')
    await write('expected', 'Done')
    await screen.click('test-case-edit-save')
    expect(screen.wrapper.find('[data-test="test-case-edit-command-missing"]').exists()).toBe(true)
    await write('runCommand', 'pytest')
    await screen.click('test-case-edit-save')
    expect(server.writes()).toHaveLength(1)
    expect(server.writes()[0]).toMatchObject({ route: 'POST /test-cases', body: { title: '새 케이스', procedure: 'Do', expected: 'Done', check_method: 'code', run_command: 'pytest', group_id: 'g2' } })
    expect(screen.titles()).toEqual(['새 케이스'])
  })

  it('has a time limit for a code case only', async () => {
    await edit('c1')
    expect(screen.wrapper.find('[data-test="test-case-edit-timeout"]').exists()).toBe(true)
    await screen.wrapper.get('[data-test="test-case-edit-mode"]').findAll('button').find((button) => button.text() === '직접 확인')!.trigger('click')
    expect(screen.wrapper.find('[data-test="test-case-edit-timeout"]').exists()).toBe(false)
    expect(screen.wrapper.find('[data-test="test-case-edit-runCommand"]').exists()).toBe(false)
  })
})
