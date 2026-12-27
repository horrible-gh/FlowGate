import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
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
const isRed = (name: string) => screen.wrapper.get(`[data-test="${name}"]`).classes().includes('ui-btn--danger')
/** Whether × is off, of the list's window and then of the edit window. */
const closesOff = () => screen.wrapper.findAll('[data-modeless-action="close"]').map((button) => button.attributes('disabled') !== undefined)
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

  it('turns the save button red when the case was changed meanwhile, and the next save writes only the changed field over it', async () => {
    await edit('c1')
    await screen.wrapper.get('[data-test="test-case-edit-title"]').setValue('Mine')
    server.cases = server.cases.map((item) => (item.key === 'c1' ? { ...item, title: 'Theirs', expected: 'Theirs', revision: 8 } : item))
    server.refuse(409, 'flow_case_conflict')
    await screen.click('test-case-edit-save')
    expect([isRed('test-case-edit-save'), isRed('test-case-edit-delete')]).toEqual([true, false])
    expect((screen.wrapper.get('[data-test="test-case-edit-title"]').element as HTMLInputElement).value).toBe('Mine')
    expect(closesOff()).toEqual([false, false])
    await screen.click('test-case-edit-save')
    expect(server.writes().map((sent) => sent.body)).toEqual([{ title: 'Mine', expected_revision: 3 }, { title: 'Mine', expected_revision: 8 }])
    expect(isOpen()).toBe(false)
    expect(server.cases[0]).toMatchObject({ title: 'Mine', expected: 'Theirs' })
  })

  it('marks the title too when another case has it, until the title is changed', async () => {
    await edit('c1')
    const title = screen.wrapper.get('[data-test="test-case-edit-title"]')
    await title.setValue('Filter')
    server.refuse(409, 'flow_case_title_taken')
    await screen.click('test-case-edit-save')
    expect([isRed('test-case-edit-save'), title.attributes('aria-invalid')]).toEqual([true, 'true'])
    await title.setValue('Filter 2')
    expect(title.attributes('aria-invalid')).toBeUndefined()
  })

  it('turns only the delete button red when a delete is refused', async () => {
    await edit('c3')
    server.refuse(409, 'flow_case_in_use')
    await screen.click('test-case-edit-delete')
    expect([isRed('test-case-edit-save'), isRed('test-case-edit-delete')]).toEqual([false, true])
    expect(isOpen()).toBe(true)
  })

  it('deletes a case no card uses, and only that', async () => {
    await edit('c2')
    expect(isOff('test-case-edit-delete')).toBe(true)
    expect(screen.wrapper.get('[data-test="test-case-edit-delete"]').attributes('title')).toBeUndefined()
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
    expect(screen.wrapper.get('[data-test="test-case-edit-save"]').attributes('title')).toBeUndefined()
    await write('procedure', 'Do')
    await write('expected', 'Done')
    await screen.click('test-case-edit-save')
    expect(isRed('test-case-edit-save')).toBe(true)
    expect(server.writes()).toEqual([])
    await write('runCommand', 'pytest')
    expect(isRed('test-case-edit-save')).toBe(false)
    await screen.click('test-case-edit-save')
    expect(server.writes()).toHaveLength(1)
    expect(server.writes()[0]).toMatchObject({ route: 'POST /test-cases', body: { title: '새 케이스', procedure: 'Do', expected: 'Done', check_method: 'code', run_command: 'pytest', group_id: 'g2' } })
    expect(screen.titles()).toEqual(['새 케이스'])
  })

  it('cannot be closed or left while a save runs, and closes by itself once it is done', async () => {
    const held = apiFake.hold()
    apiFake.on('PATCH /api/v1/flows/:flow/test-cases/:key', held.reply)
    await edit('c1')
    await screen.wrapper.get('[data-test="test-case-edit-title"]').setValue('Sort again')
    await screen.click('test-case-edit-save')
    expect(closesOff()).toEqual([true, true])
    expect(['test-case-edit-close', 'test-case-edit', 'test-case-add'].map(isOff)).toEqual([true, true, true])
    await screen.toggle()
    expect(isOpen()).toBe(true)
    server.cases = server.cases.map((item) => (item.key === 'c1' ? { ...item, title: 'Sort again' } : item))
    held.release(apiFake.ok({ ok: true, case: server.cases[0] }))
    await settle(6)
    expect(isOpen()).toBe(false)
    expect(screen.titles()).toEqual(['Sort again', 'Filter', 'Export'])
    expect(closesOff()).toEqual([false])
    expect(['test-case-edit', 'test-case-add'].map(isOff)).toEqual([false, false])
  })

  it('cannot be closed while a delete runs, and can be again once it is refused', async () => {
    const held = apiFake.hold()
    apiFake.on('DELETE /api/v1/flows/:flow/test-cases/:key', held.reply)
    await edit('c3')
    await screen.click('test-case-edit-delete')
    expect([...closesOff(), isOff('test-case-edit-close')]).toEqual([true, true, true])
    held.release(httpError(409, { ok: false, error: 'flow_case_in_use' }))
    await settle(6)
    expect([...closesOff(), isOff('test-case-edit-close')]).toEqual([false, false, false])
    await screen.click('test-case-edit-close')
    expect(isOpen()).toBe(false)
  })

  it('shows no example text in the empty content and command', async () => {
    await screen.click('test-case-add')
    for (const field of ['content', 'runCommand']) {
      await screen.click(`test-case-edit-${field}`)
      expect(screen.wrapper.get(`[data-test="test-case-text-${field}"]`).attributes('placeholder')).toBeUndefined()
    }
  })

  it('has a time limit for a code case only', async () => {
    await edit('c1')
    expect(screen.wrapper.find('[data-test="test-case-edit-timeout"]').exists()).toBe(true)
    await screen.wrapper.get('[data-test="test-case-edit-mode"]').findAll('button').find((button) => button.text() === '직접 확인')!.trigger('click')
    expect(screen.wrapper.find('[data-test="test-case-edit-timeout"]').exists()).toBe(false)
    expect(screen.wrapper.find('[data-test="test-case-edit-runCommand"]').exists()).toBe(false)
  })
})
