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
  type AiGroupCreateInput,
  type AiGroupInput,
  type AiGroupType,
  type AiOwnerScope,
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
  // System AI the viewer may use. A shared (system) group offers only these.
  providers: ProviderItem[]
  // The viewer's own AI (My AI). Only the viewer's own groups offer them.
  ownProviders?: ProviderItem[]
  initialGroups: AiGroup[]
}

/** Whose group: missing owner_scope (an older answer) is an administrator's shared group. */
export function groupOwner(group: Pick<AiGroup, 'owner_scope'>): AiOwnerScope {
  return group.owner_scope === 'user' ? 'user' : 'system'
}

// A team: members (AI connections), user-defined roles mapped onto members, an optional
// Supervisor, a default flag and an ON/OFF switch. Every change is saved as it is made.
export function useAiGroupsPanel(props: AiGroupsPanelProps, emit: (event: 'changed') => void) {
  const { t } = useI18n()
  // F90-50: the list holds the administrator's shared groups and the viewer's own groups. Whether one group can be
  // changed is the server's per-group can_edit; an older answer without it falls back to "own group, or a shared group
  // for whoever may manage system settings". Only a manager may create a shared group.
  const isManager = computed(() => systemCan('system.settings.manage'))
  function canEditGroup(group: AiGroup): boolean {
    return group.can_edit ?? (groupOwner(group) === 'user' || isManager.value)
  }
  // A new group is shared for a manager (the dialog lets them pick My groups), the viewer's own otherwise.
  const defaultOwnerScope = computed<AiOwnerScope>(() => (isManager.value ? 'system' : 'user'))

  const groups = ref<AiGroup[]>([...props.initialGroups])
  const roleGroupOf = (items: AiGroup[], owner: AiOwnerScope) => items.find(g => g.group_type === 'role' && groupOwner(g) === owner)
  // First entry: my role group, then the shared role group, then the first group.
  const preferredId = (items: AiGroup[]) => (roleGroupOf(items, 'user') ?? roleGroupOf(items, 'system') ?? items[0])?.ai_group_id ?? null
  const selectedId = ref<string | null>(preferredId(groups.value))
  // Any role group at all (the "no role group" notice), and the one of each owner (one each at most).
  const roleGroup = computed(() => groups.value.find(g => g.group_type === 'role'))
  const myRoleGroup = computed(() => roleGroupOf(groups.value, 'user'))
  const sharedRoleGroup = computed(() => roleGroupOf(groups.value, 'system'))
  // Owners whose role group a 409 ai_role_group_exists proved, each kept until a read finds that owner's role group
  // (never POST again meanwhile). Kept per owner: a later conflict of the other owner must not release this one.
  const roleLookupOwners = ref<AiOwnerScope[]>([])
  const roleLookupRequired = computed(() => roleLookupOwners.value.length > 0)
  // Owners that already have a role group: the creation dialog disables the role type for them.
  const roleGroupOwners = computed<AiOwnerScope[]>(() => (['system', 'user'] as const).filter(owner =>
    !!roleGroupOf(groups.value, owner) || roleLookupOwners.value.includes(owner)))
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
  // Every edit control follows the selected group's own answer.
  const canEdit = computed(() => !!selected.value && canEditGroup(selected.value))

  // With both my role group and the shared one, say which one my cards use (the server copies mine first).
  const roleUsageNote = computed(() => {
    const group = selected.value
    if (!group || group.group_type !== 'role' || !myRoleGroup.value || !sharedRoleGroup.value) return ''
    return t(groupOwner(group) === 'user' ? 'gui.role_profiles.role_used_mine' : 'gui.role_profiles.role_not_used_mine')
  })

  function ownerLabel(group: AiGroup): string {
    return t(groupOwner(group) === 'user' ? 'gui.role_profiles.owner_user' : 'gui.role_profiles.owner_system')
  }

  const filteredGroups = computed(() => {
    const q = searchQuery.value.trim().toLowerCase()
    if (!q) return groups.value
    return groups.value.filter((g) => `${g.name} ${g.description || ''} ${t(g.group_type === 'role' ? 'gui.role_profiles.role_group' : 'gui.role_profiles.general_group')} ${ownerLabel(g)}`.toLowerCase().includes(q))
  })

  // Supervisor first, then the order the members were added in.
  const orderedMembers = computed(() => {
    const members = selected.value?.members ?? []
    return [...members.filter(isSupervisor), ...members.filter((m) => !isSupervisor(m))]
  })

  // A shared group takes system AI only; my own group takes system AI and my AI (the server refuses others).
  const addableProviders = computed(() => {
    const group = selected.value
    if (!group) return []
    const taken = new Set(group.members.map((m) => m.provider_id))
    const system = props.providers.filter((p) => p.owner_scope !== 'user')
    const systemIds = new Set(system.map((p) => p.id))
    const pool = groupOwner(group) === 'user'
      ? [...system, ...(props.ownProviders ?? []).filter((p) => !systemIds.has(p.id))]
      : system
    return pool.filter((p) => !taken.has(p.id))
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
    if (busy.value || (groupType === 'role' && roleGroupOwners.value.includes(defaultOwnerScope.value))) return
    groupDialog.defaultGroupType = groupType
    dialogError.value = null
    groupDialog.initial = null
    groupDialog.groupId = null
    groupDialog.open = true
  }

  function openEdit(): void {
    if (!selected.value || !canEdit.value) return
    dialogError.value = null
    groupDialog.groupId = selected.value.ai_group_id
    groupDialog.initial = { name: selected.value.name, group_type: selected.value.group_type ?? 'general' }
    groupDialog.open = true
  }

  async function onSaveGroup(input: AiGroupCreateInput): Promise<void> {
    if (busy.value) return
    const id = groupDialog.groupId
    if (groupDialog.initial && id) {
      const target = groups.value.find((g) => g.ai_group_id === id)
      if (!target || !canEditGroup(target)) return
      // The owner is fixed at creation; PUT refuses owner_scope.
      const changes: AiGroupCreateInput = { ...input }
      delete changes.owner_scope
      const ok = await run(() => inProfileQueue(id, () => updateAiGroup(id, changes)), 'dialog')
      if (ok) groupDialog.open = false
      return
    }
    const owner = input.owner_scope ?? defaultOwnerScope.value
    if (owner === 'system' && !isManager.value) return
    if (input.group_type === 'role' && roleLookupOwners.value.includes(owner)) return
    const stamp = selectionEpoch
    busy.value = true
    dialogError.value = null
    try {
      const created = await createAiGroup({ ...input, owner_scope: owner })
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
        if (!roleLookupOwners.value.includes(owner)) roleLookupOwners.value = [...roleLookupOwners.value, owner]
        groupDialog.open = false
        await findExistingRole(stamp, owner)
      } else {
        dialogError.value = err instanceof Error ? err.message : t('gui.ai.groups.save_failed')
      }
    } finally {
      busy.value = false
    }
  }

  // One read answers every pending owner: only the owners whose role group it holds are released, the rest stay
  // blocked (and the notice keeps offering a retry) until a later read finds theirs.
  async function findExistingRole(stamp: number, prefer: AiOwnerScope): Promise<void> {
    roleLookupError.value = ''
    try {
      const refreshed = await listAiGroups()
      if (!alive) return
      const found = roleLookupOwners.value.filter(owner => !!roleGroupOf(refreshed, owner))
      if (found.length) {
        acceptGroups(refreshed)
        roleLookupOwners.value = roleLookupOwners.value.filter(owner => !found.includes(owner))
        const existing = roleGroupOf(refreshed, found.includes(prefer) ? prefer : found[0])
        if (existing && stamp === selectionEpoch) selectGroup(existing.ai_group_id)
        emit('changed')
      }
      if (roleLookupOwners.value.length) throw new Error(t('gui.role_profiles.role_lookup_missing'))
    } catch (err: unknown) {
      if (alive) roleLookupError.value = err instanceof Error ? err.message : t('gui.ai.groups.load_failed')
    }
  }

  async function retryRoleLookup(): Promise<void> {
    const owner = roleLookupOwners.value[0]
    if (busy.value || !owner) return
    busy.value = true
    try { await findExistingRole(selectionEpoch, owner) }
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
    isManager,
    defaultOwnerScope,
    groups,
    selectedId,
    roleGroup,
    roleGroupOwners,
    roleUsageNote,
    groupOwner,
    ownerLabel,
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
