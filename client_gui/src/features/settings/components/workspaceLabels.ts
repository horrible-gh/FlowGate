// Icons and classes for roles, states and access levels on the workspace settings screen (views/WorkspaceDetailView.vue
// and its parts, components/WorkspaceProjectAccess.vue and components/WorkspaceAddMemberDialog.vue).
import type { SettingsIconName } from '../icons'
import type { ProjectAccess, UserState, WorkspaceRole } from '../types'

export const roleIcon = (role: WorkspaceRole): SettingsIconName => (role === 'owner' ? 'crown' : role === 'admin' ? 'star' : 'user')
export const rolePillClass = (role: WorkspaceRole) => (role === 'member' ? '' : role)
export const stateDot = (state: UserState) => (state === 'active' ? 'fgs-c-ok' : state === 'invited' ? 'fgs-c-warn' : 'fgs-c-off')
export const accessIcon = (level: ProjectAccess): SettingsIconName =>
  level === 'admin' ? 'key' : level === 'dev' ? 'code' : level === 'review' ? 'eye' : 'ban'
/** An older server sends 0 / 1 for a flag. */
export const isOn = (value: boolean | number | undefined) => value === true || value === 1
