import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { httpError } from '@testkit/network/httpErrors'
import ProjectCreateDialog from '@/features/project/ProjectCreateDialog.vue'
import {
  answerCreate,
  clickOn,
  duplicateRefused,
  switchLocale,
  typeInto,
  withServerWords,
} from '@testkit/seed/features/project/projectDialogFixtures'

const PRIMARY = '.pcd-actions .ui-btn--primary'
const alertText = (): string => document.querySelector('.ui-alert')?.textContent?.trim() ?? ''

describe('features/project/ProjectCreateDialog errors and words', () => {
  // The dialog's words, field errors, color names and its general failure follow the language; what the person typed
  // is sent as typed.
  it.each([
    ['ja', '新しいプロジェクト', '名前を入力してください。', '色 #2563eb', 'プロジェクトを作成できませんでした。'],
    ['en', 'New project', 'Enter a name.', 'Color #2563eb', 'Could not create the project.'],
  ] as const)('shows its words in %s and sends the input unchanged', async (locale, title, nameRequired, colorName, failed) => {
    fakeClock()
    const create = answerCreate(httpError(500, {}))
    await mountApp(ProjectCreateDialog, { props: { open: true }, locale })
    expect(document.querySelector('.pcd-title')?.textContent).toBe(title)
    expect(document.querySelector('.pcd-color')?.getAttribute('aria-label')).toBe(colorName)

    typeInto('#pcd-id', 'demo')
    clickOn(PRIMARY)
    await settle()
    expect(document.querySelector('.pcd-field-error')?.textContent).toBe(nameRequired)

    typeInto('#pcd-name', '  프로젝트 가  ')
    typeInto('#pcd-desc', '설명 원문')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toBe(failed))
    // No server words: the localized general failure, never an English default.
    expect(create.requests[0]?.body).toEqual({ project_name: '프로젝트 가', project_id: 'demo', description: '설명 원문', color: '#2563eb' })
  })

  it('re-renders a general failure in the new language and keeps a server diagnostic as sent', async () => {
    fakeClock()
    const create = answerCreate(httpError(500, {}), withServerWords(400, '같은 식별자의 프로젝트가 있습니다.'))
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toBe('프로젝트를 생성하지 못했습니다.'))

    switchLocale('en')
    await settle()
    expect(alertText()).toBe('Could not create the project.')
    // A language switch is not an edit: the input stays and nothing is sent again.
    expect((document.querySelector('#pcd-name') as HTMLInputElement).value).toBe('Demo')
    expect(create.requests).toHaveLength(1)

    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toBe('같은 식별자의 프로젝트가 있습니다.'))
  })

  it('names an archived project that already holds the name or id, in the current language', async () => {
    fakeClock()
    answerCreate(
      duplicateRefused('project_archived_conflict', 'project_name', 'test', 'test', 'server words'),
      duplicateRefused('project_archived_conflict', 'project_id', 'test', 'Old Test', 'server words'),
    )
    const { wrapper } = await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'test')
    typeInto('#pcd-id', 'test-new')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toContain('“test”(ID: test)'))
    expect(alertText()).toContain('보관(비활성)')
    expect(alertText()).not.toContain('server words')

    switchLocale('en')
    await settle()
    expect(alertText()).toContain('archived')

    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toContain('The ID “test” belongs to the archived project “Old Test”'))
    expect(wrapper.emitted('created')).toBeUndefined()
  })

  it('shows an active name or id conflict with the taken value', async () => {
    fakeClock()
    answerCreate(
      duplicateRefused('project_id_conflict', 'project_id', 'demo', 'Demo'),
      duplicateRefused('project_name_conflict', 'project_name', 'demo', 'Demo 2'),
    )
    await mountApp(ProjectCreateDialog, { props: { open: true } })
    typeInto('#pcd-name', 'Demo 2')
    typeInto('#pcd-id', 'demo')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toBe('같은 ID의 프로젝트가 이미 있습니다: demo'))

    clickOn(PRIMARY)
    await waitUntil(() => expect(alertText()).toBe('같은 이름의 프로젝트가 이미 있습니다: Demo 2'))
  })
})
