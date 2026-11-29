import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import {
  AiRequestError,
  addAiGroupMember,
  createAiGroup,
  createAiGroupRole,
  deleteAiGroup,
  deleteAiGroupRole,
  listAiGroups,
  removeAiGroupMember,
  setAiGroupMemberRoles,
  setAiGroupState,
  updateAiGroup,
  updateAiGroupRole,
} from '../api'
import {
  formatScore,
  type AiGroup,
  type AiGroupInput,
  type AiGroupType,
  type AiGroupMember,
  type AiGroupRole,
  type AiGroupRoleInput,
  type AiGroupStateInput,
  type AiLatestEvaluation,
  type ProviderItem,
} from '../types'
import { systemCan } from '@shared/permissions/capabilities'
import { inProfileQueue } from './roleProfileValues'

export interface AiGroupsPanelProps {
  providers: ProviderItem[]
  initialGroups: AiGroup[]
}

// A team: members (AI connections), user-defined roles mapped onto members, an optional
// Supervisor, a default flag and an ON/OFF switch. Every change is saved as it is made.
export function useAiGroupsPanel(props: AiGroupsPanelProps, emit: (event: 'changed') => void) {
  const { t } = useI18n()
  // Every group holds system AI only (a user's own AI cannot join yet), so only whoever the server lets manage system settings edits.
  const canEdit = computed(() => systemCan('system.settings.manage'))

  const groups = ref<AiGroup[]>([...props.initialGroups])
  const preferredId = (items: AiGroup[]) => (items.find(g => g.group_type === 'role') ?? items[0])?.ai_group_id ?? null
  const selectedId = ref<string | null>(preferredId(groups.value))
  const roleGroup = computed(() => groups.value.find(g => g.group_type === 'role'))
  const roleLookupRequired = ref(false)
  const roleLookupError = ref('')
  let explicitSelection = false
  let alive = true
  const searchQuery = ref('')
  const error = ref('')
  const dialogError = ref<string | null>(null)
  const busy = ref(false)
  const deleting = ref<AiGroup | null>(null)
  const deletingRole = ref<AiGroupRole | null>(null)
  const groupDialog = reactive<{ open: boolean; groupId: string | null; initial: AiGroupInput | null; defaultGroupType: AiGroupType }>({ open: false, groupId: null, initial: null, defaultGroupType: 'general' })
  let selectionEpoch = 0
  watch(selectedId, () => { selectionEpoch++ }, { flush: 'sync' })
  onBeforeUnmount(() => { alive = false; selectionEpoch++ })
  const roleDialog = reactive<{ open: boolean; roleId: string | null; initial: AiGroupRoleInput | null }>({
    open: false,
    roleId: null,
    initial: null,
  })

  watch(
    () => props.initialGroups,
    (value) => acceptGroups(value),
    { deep: true }
  )

  // Automatic entry prefers the actual role type. A user's choice (even the already
  // selected item) wins over saves and delayed refreshes until that item disappears.
  function selectGroup(id: string): void {
    explicitSelection = true
    selectionEpoch++
    selectedId.value = id
  }

  function acceptGroups(items: AiGroup[]): void {
    groups.value = [...items]
    if (!items.some(g => g.ai_group_id === selectedId.value)) explicitSelection = false
    if (!explicitSelection) selectedId.value = preferredId(items)
  }

  const selected = computed(() => groups.value.find((g) => g.ai_group_id === selectedId.value) ?? null)

  const filteredGroups = computed(() => {
    const q = searchQuery.value.trim().toLowerCase()
    if (!q) return groups.value
    return groups.value.filter((g) => `${g.name} ${g.description || ''} ${t(g.group_type === 'role' ? 'gui.role_profiles.role_group' : 'gui.role_profiles.general_group')}`.toLowerCase().includes(q))
  })

  // Supervisor first, then the order the members were added in.
  const orderedMembers = computed(() => {
    const members = selected.value?.members ?? []
    return [...members.filter(isSupervisor), ...members.filter((m) => !isSupervisor(m))]
  })

  const addableProviders = computed(() => {
    const taken = new Set((selected.value?.members ?? []).map((m) => m.provider_id))
    return props.providers.filter((p) => !taken.has(p.id))
  })

  function isSupervisor(member: AiGroupMember): boolean {
    return selected.value?.supervisor?.member_id === member.member_id
  }

  function memberName(member: { provider_name: string | null; provider_id: string }): string {
    return member.provider_name || member.provider_id
  }

  function indexLine(group: AiGroup): string {
    const counts = t('gui.ai.groups.counts', { members: group.member_count, roles: group.role_count })
    return group.supervisor ? `${memberName(group.supervisor)} · ${counts}` : counts
  }

  function rolesOf(member: AiGroupMember): AiGroupRole[] {
    return (selected.value?.roles ?? []).filter((role) => member.role_ids.includes(role.role_id))
  }

  function roleMemberNames(role: AiGroupRole): string {
    const names = (selected.value?.members ?? []).filter((m) => role.member_ids.includes(m.member_id)).map(memberName)
    return names.length ? names.join(', ') : t('gui.ai.groups.role_unassigned')
  }

  function criteriaLabel(role: AiGroupRole): string {
    const keys = role.criteria?.length ? role.criteria : null
    return keys
      ? keys.map((key) => t(`gui.ai.evaluation.criteria_short.${key}`)).join(' · ')
      : t('gui.ai.groups.criteria_all')
  }

  // Latest completed evaluation of the member's AI connection, on the 10-point scale.
  function evaluationLabel(latest?: AiLatestEvaluation | null): string {
    return typeof latest?.total_score === 'number'
      ? t('gui.ai.groups.evaluation_score', { score: formatScore(latest.total_score) })
      : t('gui.ai.groups.not_evaluated')
  }

  function replaceGroup(updated: AiGroup, select: boolean): void {
    const index = groups.value.findIndex((g) => g.ai_group_id === updated.ai_group_id)
    if (index >= 0) groups.value.splice(index, 1, updated)
    else groups.value = [updated, ...groups.value]
    if (select) selectedId.value = updated.ai_group_id
  }

  async function run(action: () => Promise<AiGroup | void>, onError: 'panel' | 'dialog' = 'panel'): Promise<boolean> {
    if (busy.value) return false
    const stamp = selectionEpoch
    busy.value = true
    error.value = ''
    dialogError.value = null
    try {
      const result = await action()
      if (!alive) return false
      // A later selection must not discard a committed update or its notification.
      if (result) {
        replaceGroup(result, false)
        if (stamp === selectionEpoch) selectedId.value = result.ai_group_id
      }
      emit('changed')
      return true
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : t('gui.ai.groups.save_failed')
      if (stamp === selectionEpoch) {
        if (onError === 'dialog') dialogError.value = message
        else error.value = message
      }
      return false
    } finally {
      busy.value = false
    }
  }

  function openCreate(groupType: AiGroupType = 'general'): void {
    if (!canEdit.value || busy.value || (groupType === 'role' && (roleGroup.value || roleLookupRequired.value))) return
    groupDialog.defaultGroupType = groupType
    dialogError.value = null
    groupDialog.initial = null
    groupDialog.groupId = null
    groupDialog.open = true
  }

  function openEdit(): void {
    if (!selected.value) return
    dialogError.value = null
    groupDialog.groupId = selected.value.ai_group_id
    groupDialog.initial = { name: selected.value.name, group_type: selected.value.group_type ?? 'general' }
    groupDialog.open = true
  }

  async function onSaveGroup(input: AiGroupInput): Promise<void> {
    if (!canEdit.value || busy.value) return
    const id = groupDialog.groupId
    if (groupDialog.initial && id) {
      const ok = await run(() => inProfileQueue(id, () => updateAiGroup(id, input)), 'dialog')
      if (ok) groupDialog.open = false
      return
    }
    if (input.group_type === 'role' && roleLookupRequired.value) return
    const stamp = selectionEpoch
    busy.value = true
    dialogError.value = null
    try {
      const created = await createAiGroup(input)
      if (!alive) return
      replaceGroup(created, false)
      if (stamp === selectionEpoch) selectGroup(created.ai_group_id)
      groupDialog.open = false
      emit('changed')
    } catch (err: unknown) {
      if (!alive) return
      if (input.group_type === 'role' && err instanceof AiRequestError && err.code === 'ai_role_group_exists') {
        // This conflict proves a role already exists: retries must only read it,
        // never repeat POST, even when the follow-up GET fails.
        roleLookupRequired.value = true
        groupDialog.open = false
        await findExistingRole(stamp)
      } else {
        dialogError.value = err instanceof Error ? err.message : t('gui.ai.groups.save_failed')
      }
    } finally {
      busy.value = false
    }
  }

  async function findExistingRole(stamp: number): Promise<void> {
    roleLookupError.value = ''
    try {
      const refreshed = await listAiGroups()
      if (!alive) return
      const existing = refreshed.find(g => g.group_type === 'role')
      if (!existing) throw new Error(t('gui.role_profiles.role_lookup_missing'))
      acceptGroups(refreshed)
      if (stamp === selectionEpoch) selectGroup(existing.ai_group_id)
      roleLookupRequired.value = false
      emit('changed')
    } catch (err: unknown) {
      if (alive) roleLookupError.value = err instanceof Error ? err.message : t('gui.ai.groups.load_failed')
    }
  }

  async function retryRoleLookup(): Promise<void> {
    if (busy.value) return
    busy.value = true
    try { await findExistingRole(selectionEpoch) }
    finally { busy.value = false }
  }

  async function onDeleteGroup(): Promise<void> {
    const target = deleting.value
    deleting.value = null
    if (!target) return
    await run(async () => {
      await deleteAiGroup(target.ai_group_id)
      groups.value = groups.value.filter((g) => g.ai_group_id !== target.ai_group_id)
    })
    if (selectedId.value === target.ai_group_id && !groups.value.some(g => g.ai_group_id === target.ai_group_id)) {
      explicitSelection = false
      selectedId.value = preferredId(groups.value)
    }
  }

  async function setState(input: AiGroupStateInput): Promise<void> {
    const current = selected.value
    if (!current) return
    const saved = await run(() => setAiGroupState(current.ai_group_id, input))
    // Default changes can affect other groups; acceptGroups preserves a user's choice.
    if (saved && (input.is_default || input.enabled === false)) await reload()
  }

  async function setSupervisor(memberId: string): Promise<void> {
    const current = selected.value
    if (!current) return
    await run(() => updateAiGroup(current.ai_group_id, {
      name: current.name,
      description: current.description,
      supervisor_member_id: memberId || null,
    }))
  }

  async function addMember(providerId: string): Promise<void> {
    const current = selected.value
    if (!current || !providerId) return
    await run(() => addAiGroupMember(current.ai_group_id, providerId))
  }

  async function removeMember(memberId: string): Promise<void> {
    const current = selected.value
    if (!current) return
    await run(() => removeAiGroupMember(current.ai_group_id, memberId))
  }

  async function toggleMapping(member: AiGroupMember, roleId: string, checked: boolean): Promise<void> {
    const current = selected.value
    if (!current) return
    const next = checked ? [...new Set([...member.role_ids, roleId])] : member.role_ids.filter((id) => id !== roleId)
    await run(() => setAiGroupMemberRoles(current.ai_group_id, member.member_id, next))
  }

  function openRoleCreate(): void {
    dialogError.value = null
    roleDialog.roleId = null
    roleDialog.initial = null
    roleDialog.open = true
  }

  function openRoleEdit(role: AiGroupRole): void {
    dialogError.value = null
    roleDialog.roleId = role.role_id
    roleDialog.initial = { name: role.name, description: role.description, criteria: [...(role.criteria ?? [])] }
    roleDialog.open = true
  }

  async function onSaveRole(input: AiGroupRoleInput): Promise<void> {
    const current = selected.value
    if (!current) return
    const roleId = roleDialog.roleId
    const ok = await run(
      () => (roleId
        ? updateAiGroupRole(current.ai_group_id, roleId, input)
        : createAiGroupRole(current.ai_group_id, input)),
      'dialog',
    )
    if (ok) roleDialog.open = false
  }

  async function onDeleteRole(): Promise<void> {
    const role = deletingRole.value
    const current = selected.value
    deletingRole.value = null
    if (!role || !current) return
    await run(() => deleteAiGroupRole(current.ai_group_id, role.role_id))
  }

  async function reload(): Promise<void> {
    const stamp = selectionEpoch
    try {
      const refreshed = await listAiGroups()
      if (!alive) return
      acceptGroups(refreshed)
    } catch (err: unknown) {
      if (stamp === selectionEpoch) error.value = err instanceof Error ? err.message : t('gui.ai.groups.load_failed')
    }
  }

  function getInitials(name: string): string {
    if (!name) return 'AI'
    const parts = name.trim().split(/\s+/)
    if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
    return name.slice(0, 2).toUpperCase()
  }

  function getAvatarClass(name: string): string {
    const n = name.toLowerCase()
    if (n.includes('sonnet') || n.includes('claude') || n.includes('opus') || n.includes('haiku')) return 'av-cs'
    if (n.includes('gpt') || n.includes('openai') || n.includes('codex')) return 'av-og'
    if (n.includes('gemini')) return 'av-gp'
    if (n.includes('llama')) return 'av-l3'
    return 'av-cs'
  }

  return {
    canEdit,
    groups,
    selectedId,
    roleGroup,
    roleLookupRequired,
    roleLookupError,
    searchQuery,
    error,
    dialogError,
    busy,
    deleting,
    deletingRole,
    groupDialog,
    roleDialog,
    selected,
    filteredGroups,
    orderedMembers,
    addableProviders,
    selectGroup,
    isSupervisor,
    memberName,
    indexLine,
    rolesOf,
    roleMemberNames,
    criteriaLabel,
    evaluationLabel,
    openCreate,
    openEdit,
    onSaveGroup,
    retryRoleLookup,
    onDeleteGroup,
    setState,
    setSupervisor,
    addMember,
    removeMember,
    toggleMapping,
    openRoleCreate,
    openRoleEdit,
    onSaveRole,
    onDeleteRole,
    getInitials,
    getAvatarClass,
  }
}
