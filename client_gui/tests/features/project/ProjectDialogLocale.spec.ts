import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { grantNewProject } from '@testkit/seed/shared/permissions/capabilities'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'
import {
  answerCreate,
  answerProjects,
  answerSuggest,
  clickOn,
  createdAs,
  listOf,
  rawProject,
  suggestedAs,
  switchLocale,
  typeInto,
} from '@testkit/seed/features/project/projectDialogFixtures'

const toast = (): Element | null => document.querySelector('.ui-toast')

describe('features/project/ProjectDialog words', () => {
  // The dialog's words and accessible names follow the language; the created-Project toast is built in the current
  // language whenever it renders, with the Project name only interpolated, and its close button is named by the common close word.
  it('shows its words in ja and keeps a created toast in the language of the moment', async () => {
    fakeClock()
    grantNewProject(true)
    answerProjects(listOf(), listOf(rawProject('np', { project_name: '새 프로젝트 가' })))
    answerSuggest(suggestedAs(null))
    answerCreate(createdAs(rawProject('np', { project_name: '새 프로젝트 가' })))
    await mountApp(ProjectDialog, { locale: 'ja' })
    useProjectStore().openDialog()
    await settle()

    expect(document.querySelector('.pd-head-title')?.textContent).toBe('プロジェクトを開く')
    expect(document.querySelector('.pd-search-input')?.getAttribute('aria-label')).toBe('プロジェクトを検索')
    expect(document.querySelector('.pd-head .ui-icon-btn')?.getAttribute('aria-label')).toBe('閉じる')
    expect(document.querySelector('.pd-foot')?.textContent).toContain('選択 / 開く')

    clickOn('.pd-intro .ui-btn')
    await settle()
    typeInto('#pcd-name', '새 프로젝트 가')
    typeInto('#pcd-id', 'np')
    await settle()
    clickOn('.pcd-actions .ui-btn--primary')
    await waitUntil(() => expect(toast()).not.toBeNull())

    expect(toast()?.querySelector('.ui-toast-content')?.textContent?.trim()).toBe('プロジェクト「새 프로젝트 가」を作成しました。')
    expect(toast()?.querySelector('.ui-toast-close')?.getAttribute('aria-label')).toBe('閉じる')

    switchLocale('en')
    await settle()
    expect(toast()?.querySelector('.ui-toast-content')?.textContent?.trim()).toBe('Created project 새 프로젝트 가.')
    expect(toast()?.querySelector('.ui-toast-close')?.getAttribute('aria-label')).toBe('Close')
    expect(document.querySelector('.pd-head-title')?.textContent).toBe('Open project')
  })
})
