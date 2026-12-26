import { useCurrentUser } from '@/core/auth/currentUser'
import { allows, reportsCapabilities, useAccessLists } from '../capabilities'
import type { SettingsIconName } from '../icons'

// The screens of one project and which of them a project offers, read by the PC project settings and the phone's Projects.

export type ProjectSection = 'general' | 'paths' | 'git' | 'members'

export const PROJECT_SECTIONS: readonly { key: ProjectSection; icon: SettingsIconName; labelKey: string }[] = [
  { key: 'general', icon: 'folder', labelKey: 'gui.settings.project_nav.general' },
  { key: 'paths', icon: 'storage', labelKey: 'gui.settings.project_nav.paths' },
  { key: 'git', icon: 'code', labelKey: 'gui.settings.project_nav.git' },
  { key: 'members', icon: 'users', labelKey: 'gui.settings.project_nav.members' },
]

export function useProjectSections() {
  const { user } = useCurrentUser()
  const accessLists = useAccessLists()

  // the sections a project offers follow the capabilities the server sent for it — the
  // three settings pages need project.settings.read, Members needs project.member.read. A server that sends
  // none (older) offers the three settings pages and no Members, as before.
  function sectionShown(projectId: string, key: ProjectSection): boolean {
    if (!reportsCapabilities(user.value)) return key !== 'members'
    const caps = accessLists.projects.value.find((p) => p.project_id === projectId)?.capabilities
    return allows(caps, key === 'members' ? 'project.member.read' : 'project.settings.read')
  }

  function defaultSection(projectId: string): ProjectSection {
    return PROJECT_SECTIONS.find((s) => sectionShown(projectId, s.key))?.key ?? 'general'
  }

  return { sectionShown, defaultSection }
}
