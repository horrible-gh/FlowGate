<template>
  <div class="ai-groups-panel">
    <div v-if="showIndex" class="detail-head">
      <div>
        <div class="page-title">{{ t('gui.ai.groups.title') }}</div>
      </div>
      <!-- everyone signed in makes groups: a manager a shared one or their own, anyone else their own. -->
      <div class="detail-actions">
        <Button variant="primary" :disabled="busy" @click="openCreate()">＋ {{ t('gui.ai.groups.add_title') }}</Button>
      </div>
    </div>

    <div v-if="error" class="panel-error-alert" role="alert">{{ error }}</div>

    <div v-if="showIndex && roleLookupRequired" class="role-entry" :role="roleLookupError ? 'alert' : 'status'">
      <p>{{ roleLookupError || t('gui.common.loading') }}</p>
      <Button variant="secondary" :disabled="busy" @click="retryRoleLookup">{{ t('gui.role_profiles.retry') }}</Button>
    </div>
    <div v-else-if="showIndex && !roleGroup" class="role-entry">
      <p>{{ t('gui.role_profiles.no_role_group') }}</p>
      <Button variant="primary" :disabled="busy" @click="openCreate('role')">{{ t('gui.role_profiles.create_role_group') }}</Button>
    </div>

    <div class="groups-layout" :class="{ 'is-compact': compact }">
      <!-- Team index -->
      <aside v-if="showIndex" class="group-index">
        <div class="group-index-head"><strong>{{ t('gui.role_profiles.group_list') }}</strong><small>{{ t('gui.role_profiles.group_count', { count: groups.length }) }}</small></div>
        <label class="detail-search">
          ⌕ <input v-model="searchQuery" :placeholder="t('gui.ai.groups.search_placeholder')" />
        </label>
        <div v-if="filteredGroups.length === 0" class="empty-index">{{ t('gui.ai.groups.empty_list') }}</div>
        <button
          v-for="g in filteredGroups"
          :key="g.ai_group_id"
          type="button"
          class="group-index-item"
          :class="{ active: !compact && selectedId === g.ai_group_id, off: !g.enabled }"
          @click="openGroup(g.ai_group_id)"
        >
          <span class="index-item-title">
            <span class="owner-mark" :class="groupOwner(g)" role="img" :aria-label="ownerLabel(g)" :title="ownerLabel(g)">
              <AiIcon :name="groupOwner(g) === 'system' ? 'building' : 'person'" />
            </span>
            <span v-if="g.is_default" class="star" :title="t('gui.ai.groups.default_team')">★</span>
            <b>{{ g.name }}</b>
            <span v-if="!g.enabled" class="off-tag">OFF</span>
            <span v-if="g.status === 'attention'" class="warn-dot" :title="t('gui.ai.groups.attention_hint')">!</span>
          </span>
          <small>{{ ownerLabel(g) }} · {{ t(g.group_type === 'role' ? 'gui.role_profiles.role_group' : 'gui.role_profiles.general_group') }}</small>
          <small v-if="g.group_type !== 'role'">{{ indexLine(g) }}</small>
        </button>
      </aside>

      <!-- Team detail -->
      <section v-if="selected && showDetail" class="group-detail" :class="{ 'role-group-detail': selected.group_type === 'role' }">
        <div class="group-detail-head">
          <div class="head-info">
            <h2>{{ selected.name }}</h2>
            <span class="owner-line" :class="groupOwner(selected)">
              <AiIcon :name="groupOwner(selected) === 'system' ? 'building' : 'person'" />{{ ownerLabel(selected) }}
            </span>
            <p v-if="selected.group_type !== 'role' && selected.description">{{ selected.description }}</p>
            <p v-if="roleUsageNote" class="role-usage-note">{{ roleUsageNote }}</p>
          </div>
          <div v-if="selected.group_type === 'role' && canEdit" class="role-head-actions">
            <Button size="sm" variant="secondary" :disabled="busy" @click="openEdit"><AiIcon name="edit" />{{ t('gui.role_profiles.edit_info') }}</Button>
            <IconButton
              class="danger-icon"
              :label="t('gui.common.delete')"
              :title="t('gui.common.delete')"
              size="sm"
              :disabled="busy"
              @click="deleting = selected"
            >
              <AiIcon name="trash" />
            </IconButton>
          </div>
          <div v-if="selected.group_type !== 'role'" class="head-actions">
            <span v-if="selected.is_default" class="team-badge">★ {{ t('gui.ai.groups.default_team') }}</span>
            <IconButton
              v-else-if="canEdit"
              :label="t('gui.ai.groups.make_default')"
              :title="t('gui.ai.groups.make_default')"
              size="sm"
              :disabled="busy || !selected.enabled"
              @click="setState({ is_default: true })"
            >
              <AiIcon name="star" />
            </IconButton>
            <Toggle
              v-if="canEdit"
              :model-value="selected.enabled"
              :disabled="busy"
              :aria-label="t('gui.ai.groups.enabled_aria', { name: selected.name })"
              @update:model-value="(value) => setState({ enabled: value })"
            />
            <IconButton v-if="canEdit" :label="t('gui.common.edit')" :title="t('gui.common.edit')" size="sm" :disabled="busy" @click="openEdit">
              <AiIcon name="edit" />
            </IconButton>
            <IconButton
              v-if="canEdit"
              class="danger-icon"
              :label="t('gui.common.delete')"
              :title="t('gui.common.delete')"
              size="sm"
              :disabled="busy"
              @click="deleting = selected"
            >
              <AiIcon name="trash" />
            </IconButton>
          </div>
        </div>

        <AiRoleMatrix v-if="selected.group_type === 'role'" :key="selected.ai_group_id" :group-id="selected.ai_group_id" :can-edit="canEdit" :compact="compact" />
        <template v-else>
        <!-- Members: roles and Supervisor are picked right on the member -->
        <div class="block">
          <div class="block-head">
            <span class="block-title">{{ t('gui.ai.groups.members') }}</span>
            <span class="block-count">{{ selected.member_count }}</span>
            <Dropdown v-if="canEdit">
              <template #trigger="{ toggle, triggerAttrs }">
                <Button
                  v-bind="triggerAttrs"
                  class="block-action"
                  variant="secondary"
                  size="sm"
                  :disabled="busy || !addableProviders.length"
                  :title="addableProviders.length ? undefined : t('gui.ai.groups.no_addable')"
                  @click="toggle"
                >
                  ＋ {{ t('gui.ai.groups.add_member') }}
                </Button>
              </template>
              <template #default="{ close }">
                <button
                  v-for="p in addableProviders"
                  :key="p.id"
                  type="button"
                  role="menuitem"
                  class="menu-item"
                  @click="close(); addMember(p.id)"
                >
                  <b>{{ p.name }}</b><small>{{ p.kind }}</small>
                </button>
              </template>
            </Dropdown>
          </div>

          <div v-if="!selected.members.length" class="block-empty">{{ t('gui.ai.groups.no_members') }}</div>
          <div
            v-for="member in orderedMembers"
            :key="member.member_id"
            class="member-row"
            :class="{ 'is-supervisor': isSupervisor(member) }"
          >
            <span class="avatar-round" :class="getAvatarClass(memberName(member))">{{ getInitials(memberName(member)) }}</span>
            <div class="member-info">
              <div class="name-line">
                <b>{{ memberName(member) }}</b>
                <span v-if="isSupervisor(member)" class="supervisor-tag">{{ t('gui.ai.groups.supervisor') }}</span>
                <Badge v-if="member.status !== 'available'" :tone="member.status === 'broken' ? 'danger' : 'warning'" size="sm">
                  {{ t(`gui.ai.groups.status_${member.status}`) }}
                </Badge>
              </div>
              <small class="muted">{{ evaluationLabel(member.latest_evaluation) }}</small>
            </div>

            <div class="role-tags">
              <button
                v-for="role in rolesOf(member)"
                :key="role.role_id"
                type="button"
                class="role indigo role-chip"
                :title="canEdit ? t('gui.ai.groups.unassign_role', { role: role.name }) : undefined"
                :disabled="busy || !canEdit"
                @click="toggleMapping(member, role.role_id, false)"
              >
                {{ role.name }}<span v-if="canEdit" aria-hidden="true">×</span>
              </button>
              <Dropdown v-if="canEdit">
                <template #trigger="{ toggle, open }">
                  <button
                    type="button"
                    aria-haspopup="menu"
                    :aria-expanded="open"
                    class="role role-add"
                    :aria-label="t('gui.ai.groups.assign_role_aria', { name: memberName(member) })"
                    :disabled="busy"
                    @click="toggle"
                  >
                    ＋ {{ t('gui.ai.groups.role_short') }}
                  </button>
                </template>
                <template #default="{ close }">
                  <label v-for="role in selected.roles" :key="role.role_id" class="menu-check" role="menuitemcheckbox" :aria-checked="member.role_ids.includes(role.role_id)">
                    <input
                      type="checkbox"
                      :checked="member.role_ids.includes(role.role_id)"
                      :disabled="busy"
                      @change="toggleMapping(member, role.role_id, ($event.target as HTMLInputElement).checked)"
                    />
                    {{ role.name }}
                  </label>
                  <button type="button" role="menuitem" class="menu-item menu-item--new" @click="close(); openRoleCreate()">
                    ＋ {{ t('gui.ai.groups.add_role') }}
                  </button>
                </template>
              </Dropdown>
            </div>

            <!-- Always rendered so the columns line up whether or not a fit exists. -->
            <strong class="fit" :title="typeof member.fit_score === 'number' ? t('gui.ai.groups.fit_hint') : undefined">
              {{ typeof member.fit_score === 'number' ? `${formatScore(member.fit_score)} fit` : '' }}
            </strong>
            <IconButton
              v-if="canEdit"
              class="crown"
              :class="{ on: isSupervisor(member) }"
              :label="isSupervisor(member) ? t('gui.ai.groups.unset_supervisor') : t('gui.ai.groups.set_supervisor')"
              :title="isSupervisor(member) ? t('gui.ai.groups.unset_supervisor') : t('gui.ai.groups.set_supervisor')"
              :aria-pressed="isSupervisor(member)"
              size="sm"
              :disabled="busy"
              @click="setSupervisor(isSupervisor(member) ? '' : member.member_id)"
            >
              <AiIcon name="crown" />
            </IconButton>
            <IconButton
              v-if="canEdit"
              class="danger-icon"
              :label="t('gui.ai.groups.remove_member')"
              :title="t('gui.ai.groups.remove_member')"
              size="sm"
              :disabled="busy"
              @click="removeMember(member.member_id)"
            >
              <AiIcon name="close" />
            </IconButton>
          </div>
        </div>

        <!-- Roles of this team -->
        <div class="block">
          <div class="block-head">
            <span class="block-title">{{ t('gui.ai.groups.roles') }}</span>
            <span class="block-count">{{ selected.role_count }}</span>
            <Button v-if="canEdit" class="block-action" variant="secondary" size="sm" :disabled="busy" @click="openRoleCreate">
              ＋ {{ t('gui.ai.groups.add_role') }}
            </Button>
          </div>
          <div v-if="!selected.roles.length" class="block-empty">{{ t('gui.ai.groups.no_roles') }}</div>
          <div v-else class="role-grid">
            <div v-for="role in selected.roles" :key="role.role_id" class="role-card">
              <div class="role-card-main">
                <b>{{ role.name }}</b>
                <small>{{ roleMemberNames(role) }}</small>
                <small class="criteria-line">{{ criteriaLabel(role) }}</small>
              </div>
              <div v-if="canEdit" class="role-card-actions">
                <IconButton :label="t('gui.common.edit')" :title="t('gui.common.edit')" size="sm" :disabled="busy" @click="openRoleEdit(role)">
                  <AiIcon name="edit" />
                </IconButton>
                <IconButton
                  class="danger-icon"
                  :label="t('gui.common.delete')"
                  :title="t('gui.common.delete')"
                  size="sm"
                  :disabled="busy"
                  @click="deletingRole = role"
                >
                  <AiIcon name="trash" />
                </IconButton>
              </div>
            </div>
          </div>
        </div>
        </template>
      </section>

      <section v-else-if="!compact" class="group-detail empty-detail">
        <p>{{ groups.length ? t('gui.ai.groups.select_group_prompt') : t('gui.ai.groups.create_first') }}</p>
      </section>
    </div>

    <AiGroupEditDialog
      :open="groupDialog.open"
      kind="group"
      :role-group-owners="roleGroupOwners"
      :owner-choice="isManager"
      :default-owner-scope="defaultOwnerScope"
      :default-group-type="groupDialog.defaultGroupType"
      :initial="groupDialog.initial"
      :saving="busy"
      :error="dialogError"
      @close="groupDialog.open = false"
      @save="saveGroup"
    />
    <AiGroupEditDialog
      :open="roleDialog.open"
      kind="role"
      :initial="roleDialog.initial"
      :saving="busy"
      :error="dialogError"
      @close="roleDialog.open = false"
      @save="onSaveRole"
    />

    <ConfirmDialog
      :open="!!deleting"
      :title="t('gui.ai.groups.delete_confirm_title')"
      :message="t('gui.ai.groups.delete_confirm_msg', { name: deleting?.name })"
      danger
      icon="trash"
      :confirm-label="t('gui.common.delete')"
      :cancel-label="t('gui.common.cancel')"
      @confirm="onDeleteGroup"
      @cancel="deleting = null"
    />
    <ConfirmDialog
      :open="!!deletingRole"
      :title="t('gui.ai.groups.role_delete_title')"
      :message="t('gui.ai.groups.role_delete_msg', { name: deletingRole?.name })"
      danger
      icon="trash"
      :confirm-label="t('gui.common.delete')"
      :cancel-label="t('gui.common.cancel')"
      @confirm="onDeleteRole"
      @cancel="deletingRole = null"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Badge from '@/components/ui/Badge.vue'
import Button from '@/components/ui/Button.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import Dropdown from '@/components/ui/Dropdown.vue'
import IconButton from '@/components/ui/IconButton.vue'
import Toggle from '@/components/ui/Toggle.vue'
import { formatScore, type AiGroup, type AiGroupCreateInput, type ProviderItem } from '../types'
import AiIcon from '../AiIcon.vue'
import AiGroupEditDialog from './AiGroupEditDialog.vue'
import AiRoleMatrix from './AiRoleMatrix.vue'
import { useAiGroupsPanel } from './useAiGroupsPanel'

const props = defineProps<{
  providers: ProviderItem[]
  ownProviders?: ProviderItem[]
  initialGroups: AiGroup[]
  /** The phone: the list or one group, never side by side; `v-model:detail` is the open group's name (null = the list). */
  compact?: boolean
}>()

const emit = defineEmits<{ changed: [] }>()
const detail = defineModel<string | null>('detail', { default: null })
const { t } = useI18n()

const {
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
} = useAiGroupsPanel(props, emit)

// The group opened on the phone. It is left when the screen goes back, or when the selection moves off it (deleted).
const openedId = ref<string | null>(null)
const opened = computed(() => (props.compact && selected.value?.ai_group_id === openedId.value ? selected.value : null))
const showIndex = computed(() => !props.compact || !opened.value)
const showDetail = computed(() => !props.compact || !!opened.value)

function openGroup(id: string): void {
  selectGroup(id)
  openedId.value = id
}

async function saveGroup(input: AiGroupCreateInput): Promise<void> {
  const before = selectedId.value
  const creating = groupDialog.groupId === null
  await onSaveGroup(input)
  // A new group is shown at once, as beside the list on the PC.
  if (creating && selectedId.value !== before) openedId.value = selectedId.value
}

watch(() => opened.value?.name ?? null, (name) => {
  detail.value = name
  if (name === null) openedId.value = null
})
watch(detail, (name) => { if (name === null) openedId.value = null })
</script>

<style scoped src="./AiGroupsPanel.css"></style>
