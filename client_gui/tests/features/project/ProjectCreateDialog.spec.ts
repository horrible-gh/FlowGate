import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectCreateDialog from '@/features/project/ProjectCreateDialog.vue'
import { useProjectStore } from '@/features/project/store'
import {
  answerCreate,
  answerProjects,
  clickOn,
  createdAs,
  listOf,
  projectModel,
  rawProject,
  typeInto,
  withServerWords,
} from '@testkit/seed/features/project/projectDialogFixtures'

const PRIMARY = '.pcd-actions .ui-btn--primary'
const SECONDARY = '.pcd-actions .ui-btn--secondary'
const newRow = rawProject('demo', { project_name: 'New Project', description: '', color: '#2563eb' })

describe('features/project/ProjectCreateDialog', () => {
  // Rendered content lives behind ModalShell's Teleport to the body, so the assertions look at `document`.
  it('offers only the four real create fields, with no structure, storage or member inputs', async () => {
    fakeClock()
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    expect(document.querySelector('#pcd-name')).not.toBeNull()
    expect(document.querySelector('#pcd-id')).not.toBeNull()
    expect(document.querySelector('#pcd-desc')).not.toBeNull()
    expect(document.querySelector('.pcd-colors')).not.toBeNull()
    const bodyText = document.querySelector('.ui-modal-surface')?.textContent ?? ''
    expect(bodyText).not.toContain('구조')
    expect(bodyText).not.toContain('저장소')
    expect(bodyText).not.toContain('구성원')
  })

  it('requires a name before submitting, and never calls the create API for an empty name', async () => {
    fakeClock()
    const create = answerCreate(createdAs(newRow))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-id', 'demo')
    clickOn(PRIMARY)
    await settle()
    expect(document.querySelector('.pcd-field-error')?.textContent).toBe('이름을 입력하세요.')
    expect(create.requests).toHaveLength(0)
  })

  it('rejects an invalid id format and never calls the create API while it is invalid', async () => {
    fakeClock()
    const create = answerCreate(createdAs(newRow))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'Not Valid!')
    await settle()
    expect(document.querySelector('.pcd-field-error')?.textContent).toBe('영문 소문자, 숫자, -, _ 만 사용할 수 있습니다.')
    clickOn(PRIMARY)
    await settle()
    expect(create.requests).toHaveLength(0)
  })

  it('keeps a name without an id from submitting, and clicking create never calls the API', async () => {
    fakeClock()
    const create = answerCreate(createdAs(newRow))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    clickOn(PRIMARY)
    await settle()
    expect(create.requests).toHaveLength(0)
  })

  it('shows a required-id error only after a submit attempt, distinct from the format error', async () => {
    fakeClock()
    answerCreate(createdAs(newRow))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    // Not yet attempted, so no error shows for an empty id.
    expect(document.querySelector('.pcd-field-error')).toBeNull()
    clickOn(PRIMARY)
    await settle()
    expect(document.querySelector('.pcd-field-error')?.textContent).toBe('식별자를 입력하세요.')
  })

  it('submits once a valid id is typed in after an empty-id submit attempt', async () => {
    fakeClock()
    answerProjects(listOf())
    const create = answerCreate(createdAs(newRow))
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    await settle()
    clickOn(PRIMARY)
    await settle()
    expect(create.requests).toHaveLength(0)

    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(wrapper.emitted('created')?.[0]).toEqual([projectModel('demo', 'New Project')]))
    expect(create.requests).toHaveLength(1)
    expect(create.requests[0]?.body).toEqual({ project_name: 'Demo', project_id: 'demo', description: null, color: '#2563eb' })
  })

  it('prevents duplicate submits while a create is already in flight', async () => {
    fakeClock()
    const gate = apiFake.hold()
    const create = answerCreate(gate.reply)
    answerProjects(listOf())
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    clickOn(PRIMARY)
    clickOn(PRIMARY)
    await settle()
    expect(create.requests).toHaveLength(1)
    gate.release(createdAs(newRow))
    await settle()
  })

  it('on success emits created with the new Project and never emits close itself', async () => {
    fakeClock()
    answerProjects(listOf())
    answerCreate(createdAs(newRow))
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(wrapper.emitted('created')?.[0]).toEqual([projectModel('demo', 'New Project')]))
    expect(wrapper.emitted('close')).toBeUndefined()
  })

  it('does not emit created when the store reports the create as superseded', async () => {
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
    // The parent Dialog closes while the create is still in flight: the store drops that create.
    useProjectStore().closeDialog()
    gate.release(createdAs(newRow))
    await settle()
    expect(wrapper.emitted('created')).toBeUndefined()
  })

  it('on failure keeps the dialog open, keeps the input, and shows the server words in an Alert', async () => {
    fakeClock()
    answerCreate(withServerWords(400, 'name already exists'))
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(document.querySelector('.ui-alert')?.textContent).toContain('name already exists'))
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(wrapper.emitted('created')).toBeUndefined()
    expect((document.querySelector('#pcd-name') as HTMLInputElement).value).toBe('Demo')
  })
})
