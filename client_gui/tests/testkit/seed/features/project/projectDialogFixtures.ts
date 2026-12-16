// Project dialog specs: server answers for the project list, create, slug suggestion and workspaces, plus DOM helpers.
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import i18n from '@shared/i18n'

// The debounce of the auto-suggest in ProjectCreateDialog.vue. The source keeps it as a literal, not an export.
export const SUGGEST_DEBOUNCE_MS = 400

/** A project row as the server sends it (GET and POST /api/v1/projects). */
export function rawProject(id: string, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    project_id: id,
    project_name: id,
    description: `desc-${id}`,
    color: null,
    is_active: true,
    created_at: null,
    updated_at: null,
    modules: [],
    ...overrides,
  }
}

/** The Project a screen holds for a row of `rawProject` with the given name, description and color. */
export function projectModel(id: string, name: string, description = '', color: string | null = '#2563eb') {
  return { id, name, description, color, isActive: true, createdAt: null, updatedAt: null, modules: [] }
}

export function listOf(...rows: Record<string, unknown>[]): Reply {
  return apiFake.ok(rows)
}

export function createdAs(row: Record<string, unknown>): Reply {
  return apiFake.ok(row, 201)
}

export function suggestedAs(text: string | null): Reply {
  return apiFake.ok({ suggested: text })
}

/** A failed request whose body carries the server's own words. */
export function withServerWords(status: number, message: string): Reply {
  return httpError(status, { detail: { message } })
}

/** A name or id refused as taken, with the code and the holder the dialog names. */
export function duplicateRefused(
  code: 'project_archived_conflict' | 'project_name_conflict' | 'project_id_conflict',
  field: 'project_name' | 'project_id',
  projectId: string,
  projectName: string,
  message = '',
): Reply {
  return httpError(422, { detail: { code, field, archived: code === 'project_archived_conflict', project_id: projectId, project_name: projectName, message } })
}

/** Replies to GET /api/v1/projects in turn; the last one repeats. */
export function answerProjects(...replies: Reply[]): RouteHandle {
  return apiFake.on('GET /api/v1/projects', ...replies)
}

export function answerCreate(...replies: Reply[]): RouteHandle {
  return apiFake.on('POST /api/v1/projects', ...replies)
}

export function answerSuggest(...replies: Reply[]): RouteHandle {
  return apiFake.on('POST /api/v1/slug/romanize', ...replies)
}

export function answerWorkspaces(...replies: Reply[]): RouteHandle {
  return apiFake.on('GET /api/v1/workspaces', ...replies)
}

export function typeInto(selector: string, value: string): void {
  const el = document.querySelector(selector) as HTMLInputElement | HTMLTextAreaElement
  el.value = value
  el.dispatchEvent(new Event('input'))
}

export function clickOn(selector: string): void {
  ;(document.querySelector(selector) as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

/** The 「새 프로젝트」 entry point of the project dialog. */
export function clickNewProjectButton(): void {
  const button = Array.from(document.querySelectorAll<HTMLElement>('.pd-intro .ui-btn'))
    .find((el) => el.textContent?.includes('새 프로젝트'))
  button?.dispatchEvent(new MouseEvent('click', { bubbles: true }))
}

/** The project id of the row the person picked in the dialog, if any. */
export function selectedRowProjectId(): string | undefined {
  const row = Array.from(document.querySelectorAll('.project-row'))
    .find((el) => el.querySelector('.project-row-main')?.getAttribute('aria-pressed') === 'true')
  return row?.getAttribute('data-project-id') ?? undefined
}

/** Switches the language of a mounted screen, the way the app's language setting does. */
export function switchLocale(locale: 'ko' | 'en' | 'ja'): void {
  ;(i18n.global.locale as unknown as { value: string }).value = locale
}
