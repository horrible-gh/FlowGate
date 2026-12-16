// The server's refusal of the card's document permissions for a viewer, and the sentences it shows in each language.
import { PROJECT_ID } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { grantProject } from '@testkit/seed/shared/permissions/capabilities'

/** What the server refuses a viewer: the lowest role that may change documents is the developer. */
const DEVELOPER_ONLY = { reason: 'role_limit', minimum_role: 'role_developer' }
const REFUSED_DOCUMENT = {
  'project.document.update': DEVELOPER_ONLY,
  'project.document.create': DEVELOPER_ONLY,
  'project.document.delete': DEVELOPER_ONLY,
}

/** The sentence a viewer's refused action shows, per language (the shared denial wording). */
export const VIEWER_SENTENCE = {
  ko: '이 프로젝트에서 보기 전용 역할이라 할 수 없습니다(개발자 이상 필요).',
  en: 'Not allowed: your role in this project is View only (Developer or higher is required).',
  ja: 'このプロジェクトでは閲覧のみのため操作できません(開発者以上が必要)。',
} as const

/** The project answers a viewer (create, update and delete refused) or a developer (nothing refused) of the shown project. */
export const grantViewer = (): void => grantProject(PROJECT_ID, 'role_viewer', REFUSED_DOCUMENT)
export const grantDeveloper = (): void => grantProject(PROJECT_ID, 'role_developer')

