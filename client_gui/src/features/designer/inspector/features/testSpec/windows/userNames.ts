// F172-17: a person recorded by internal id (a `usr_…` id, or a UUID, stored where a name belongs) is shown by name.
// The name is looked up from the project's member list (the same read the project members screen makes), once per
// project; an id that cannot be resolved (no such member, or the list may not be read) shows no name — never the id.
import { reactive } from 'vue'
import { listProjectMembers } from '@/features/settings/api'

const INTERNAL_ID = /^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|usr_[0-9a-z]+)$/i
/** user id -> the name the member list gives. */
const names = reactive<Record<string, string>>({})
const asked = new Set<string>()

export const isInternalId = (value: string): boolean => INTERNAL_ID.test(value.trim())

/** Reads a project's members once (a failed read is tried again the next time the project is asked for). */
export async function loadUserNames(projectId: string | null | undefined): Promise<void> {
  if (!projectId || asked.has(projectId)) return
  asked.add(projectId)
  try {
    for (const member of await listProjectMembers(projectId)) {
      if (member.user_id && member.username?.trim()) names[member.user_id] = member.username.trim()
    }
  } catch { asked.delete(projectId) }
}

/** The name to show for what a record holds: a name as it is; an internal id as the member's name, else ''. */
export function personName(recorded: string | null | undefined): string {
  const value = recorded?.trim() ?? ''
  if (!value) return ''
  return isInternalId(value) ? names[value] ?? '' : value
}
