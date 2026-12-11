import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import ProjectCreateDialog from '@/features/project/ProjectCreateDialog.vue'
import {
  answerCreate,
  answerProjects,
  clickOn,
  createdAs,
  listOf,
  rawProject,
  typeInto,
  withServerWords,
} from '@testkit/seed/features/project/projectDialogFixtures'

const PRIMARY = '.pcd-actions .ui-btn--primary'
const SECONDARY = '.pcd-actions .ui-btn--secondary'
const nameValue = (): string => (document.querySelector('#pcd-name') as HTMLInputElement).value

describe('features/project/ProjectCreateDialog closing', () => {
  it('closes at once without a confirmation when the form is untouched', async () => {
    fakeClock()
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    clickOn(SECONDARY)
    await settle()
    expect(wrapper.emitted('close')).toHaveLength(1)
    expect(document.querySelector('.ui-confirm-title')).toBeNull()
  })

  it('asks for confirmation before closing a changed form, and cancelling keeps the input', async () => {
    fakeClock()
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    clickOn(SECONDARY)
    await settle()
    expect(wrapper.emitted('close')).toBeUndefined()
    const confirmButtons = document.querySelectorAll('.ui-confirm-actions .ui-btn')
    expect(confirmButtons).toHaveLength(2)

    ;(confirmButtons[0] as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await settle()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(nameValue()).toBe('Demo')
  })

  it('confirming the discard emits close', async () => {
    fakeClock()
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    clickOn(SECONDARY)
    await settle()
    const confirmButtons = document.querySelectorAll('.ui-confirm-actions .ui-btn')
    ;(confirmButtons[1] as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await settle()
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('Escape while the discard confirmation is open only dismisses that confirmation', async () => {
    fakeClock()
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    clickOn(SECONDARY)
    await settle()
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(nameValue()).toBe('Demo')
  })

  it('clears every field when the dialog is reopened', async () => {
    fakeClock()
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    await settle()
    expect(nameValue()).toBe('')
  })

  it('a create that resolves after reopening does not emit created for the new session', async () => {
    fakeClock()
    const gate = apiFake.hold()
    answerCreate(gate.reply)
    answerProjects(listOf())
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await settle()

    // A new create session starts before the first request answers.
    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    typeInto('#pcd-name', 'Second')
    await settle()

    gate.release(createdAs(rawProject('first', { project_name: 'First' })))
    await settle()
    expect(wrapper.emitted('created')).toBeUndefined()
    // The still-open, still-being-typed second session is left untouched.
    expect(nameValue()).toBe('Second')
  })

  it('a create that fails after reopening does not show its error in the new session', async () => {
    fakeClock()
    const gate = apiFake.hold()
    answerCreate(gate.reply)
    answerProjects(listOf())
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await settle()

    await wrapper.setProps({ open: false })
    await wrapper.setProps({ open: true })
    await settle()

    gate.release(withServerWords(500, 'stale failure'))
    await settle()
    expect(document.querySelector('.ui-alert')).toBeNull()
  })
})
