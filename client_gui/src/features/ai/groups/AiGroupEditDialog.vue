<template>
  <ModalShell :open="open" size="md" @close="onClose">
    <template #header="{ titleId }">
      <div class="dialog-header">
        <h2 :id="titleId" class="dialog-title">{{ title }}</h2>
      </div>
    </template>

    <div class="dialog-form">
      <div v-if="error" class="form-error">{{ error }}</div>

      <div class="form-group">
        <label class="form-label" for="ai-group-edit-name">
          {{ kind === 'group' ? t('gui.ai.groups.field_name') : t('gui.ai.groups.field_role_name') }} *
        </label>
        <Input
          id="ai-group-edit-name"
          v-model="form.name"
          :maxlength="kind === 'group' ? 60 : 100"
          :placeholder="kind === 'group' ? t('gui.role_profiles.group_name_placeholder') : t('gui.ai.groups.placeholder_role_name')"
          :disabled="saving"
        />
      </div>

      <!-- only a manager picks whose group a new one is; everyone else makes their own (no field). -->
      <div v-if="kind === 'group' && ownerChoice && !isEdit" class="form-group">
        <span id="ai-group-edit-owner-label" class="form-label">{{ t('gui.role_profiles.owner_scope') }}</span>
        <div class="owner-choice" role="radiogroup" aria-labelledby="ai-group-edit-owner-label">
          <label v-for="owner in OWNER_SCOPES" :key="owner" class="owner-option" :class="{ on: form.owner_scope === owner }">
            <input v-model="form.owner_scope" type="radio" name="ai-group-edit-owner" :value="owner" :disabled="saving" />
            <AiIcon :name="owner === 'system' ? 'building' : 'person'" />
            {{ t(owner === 'system' ? 'gui.role_profiles.owner_system' : 'gui.role_profiles.owner_user') }}
          </label>
        </div>
      </div>

      <div v-if="kind === 'group'" class="form-group">
        <label class="form-label" for="ai-group-edit-type">{{ t('gui.role_profiles.group_type') }}</label>
        <select id="ai-group-edit-type" v-model="form.group_type" class="type-select" :disabled="saving || isEdit">
          <option value="general">{{ t('gui.role_profiles.general_group') }}</option>
          <option value="role" :disabled="!isEdit && roleTaken">{{ t('gui.role_profiles.role_group') }}</option>
        </select>
      </div>

      <div v-if="kind === 'role'" class="form-group">
        <label class="form-label" for="ai-group-edit-desc">{{ t('gui.ai.groups.field_desc') }}</label>
        <Textarea
          id="ai-group-edit-desc"
          v-model="form.description"
          :rows="3"
          maxlength="2000"
          :placeholder="t('gui.ai.groups.placeholder_role_desc')"
          :disabled="saving"
        />
      </div>

      <!-- Role only: criteria the role relies on; the member fit is computed from them. -->
      <div v-if="kind === 'role'" class="form-group">
        <span class="form-label">{{ t('gui.ai.groups.field_criteria') }}</span>
        <div class="criteria-chips">
          <label v-for="key in EVALUATION_CRITERIA" :key="key" class="criteria-chip" :class="{ on: form.criteria.includes(key) }">
            <input v-model="form.criteria" type="checkbox" :value="key" :disabled="saving" />
            {{ t(`gui.ai.evaluation.criteria.${key}`) }}
          </label>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="dialog-actions">
        <Button variant="secondary" :disabled="saving" @click="onClose">
          {{ t('gui.common.cancel') }}
        </Button>
        <Button variant="primary" :loading="saving" :disabled="!isValid" @click="onSave">
          {{ kind === 'group' ? t(isEdit ? 'gui.role_profiles.save_group' : 'gui.role_profiles.create_group') : t('gui.common.save') }}
        </Button>
      </div>
    </template>
  </ModalShell>
</template>

<script setup lang="ts">
// Name + optional description. Used for a team (AI Group) and for one of its custom roles
// (plus the criteria the role relies on). Members and roles are both optional.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import Input from '@/components/ui/Input.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import Textarea from '@/components/ui/Textarea.vue'
import AiIcon from '../AiIcon.vue'
import { EVALUATION_CRITERIA, type AiGroupRoleInput, type AiGroupType, type AiOwnerScope } from '../types'

const OWNER_SCOPES: readonly AiOwnerScope[] = ['system', 'user']
type GroupSave = AiGroupRoleInput & { group_type?: AiGroupType; owner_scope?: AiOwnerScope }

const props = withDefaults(
  defineProps<{
    open: boolean
    kind?: 'group' | 'role'
    initial?: (AiGroupRoleInput & { group_type?: AiGroupType }) | null
    roleGroupExists?: boolean
    // Owners that already have a role group (one per owner). When given, it decides instead of roleGroupExists.
    roleGroupOwners?: AiOwnerScope[] | null
    // A manager picks Shared groups / My groups for a new group; the first value is defaultOwnerScope.
    ownerChoice?: boolean
    defaultOwnerScope?: AiOwnerScope
    defaultGroupType?: AiGroupType
    saving?: boolean
    error?: string | null
  }>(),
  { kind: 'group', initial: null, roleGroupOwners: null, ownerChoice: false, defaultOwnerScope: 'system', defaultGroupType: 'general', saving: false, error: null },
)

const emit = defineEmits<{
  close: []
  save: [input: GroupSave]
}>()

const { t } = useI18n()

const isEdit = computed(() => !!props.initial)
const title = computed(() => {
  if (props.kind === 'role') return isEdit.value ? t('gui.ai.groups.role_edit_title') : t('gui.ai.groups.role_add_title')
  return isEdit.value ? t('gui.role_profiles.edit_group_title') : t('gui.ai.groups.add_title')
})

const form = ref<{ name: string; description: string; criteria: string[]; group_type: AiGroupType; owner_scope: AiOwnerScope }>({ name: '', description: '', criteria: [], group_type: 'general', owner_scope: 'system' })

watch(
  () => [props.open, props.initial, props.defaultGroupType, props.defaultOwnerScope] as const,
  ([open, initial]) => {
    if (!open) return
    form.value = { group_type: initial?.group_type ?? props.defaultGroupType, owner_scope: props.defaultOwnerScope, name: initial?.name ?? '', description: initial?.description ?? '', criteria: [...(initial?.criteria ?? [])] }
  },
  { immediate: true }
)

// The role type is taken when the chosen owner (Shared / My groups) already has a role group.
const roleTaken = computed(() => (props.roleGroupOwners ? props.roleGroupOwners.includes(form.value.owner_scope) : !!props.roleGroupExists))

const isValid = computed(() => !props.saving && form.value.name.trim().length > 0
  && !(props.kind === 'group' && !isEdit.value && form.value.group_type === 'role' && roleTaken.value))

function onClose() {
  if (props.saving) return
  emit('close')
}

function onSave() {
  if (!isValid.value) return
  const input: GroupSave = { name: form.value.name.trim() }
  if (props.kind === 'role') {
    input.description = form.value.description.trim() || null
    input.criteria = [...form.value.criteria]
  } else {
    input.group_type = form.value.group_type
    // Creation only: the owner never changes afterwards.
    if (!isEdit.value && props.ownerChoice) input.owner_scope = form.value.owner_scope
  }
  emit('save', input)
}
</script>

<style scoped>
.owner-choice { display: flex; flex-wrap: wrap; gap: 8px; }
.owner-option { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border: 1px solid var(--fg2-line); border-radius: 8px; color: var(--fg2-muted); font-size: 13px; cursor: pointer; }
.owner-option.on { border-color: var(--fg2-accent, rgba(40, 110, 201, 0.6)); color: var(--fg2-text); }
.owner-option input { margin: 0; }
.type-select { height: 37px; border: 1px solid var(--fg2-line); border-radius: 8px; background: var(--fg2-field, #0b192a); color: var(--fg2-text); padding: 0 12px; }
.dialog-header {
  padding: 16px 20px 12px;
  border-bottom: 1px solid var(--fg2-line);
}

.dialog-title {
  margin: 0;
  font-size: var(--fg2-theme-fs-title, 17px);
  font-weight: 800;
  color: var(--fg2-text);
}

.dialog-form {
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.criteria-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.criteria-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 9px;
  border-radius: 999px;
  border: 1px solid var(--fg2-line);
  font-size: 12px;
  color: var(--fg2-muted);
  cursor: pointer;
}

.criteria-chip.on {
  border-color: var(--fg2-accent, rgba(40, 110, 201, 0.6));
  color: var(--fg2-text);
}

.criteria-chip input {
  margin: 0;
}

.form-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.form-label {
  font-size: var(--fg2-theme-fs-body, 12.5px);
  font-weight: 650;
  color: var(--fg2-muted);
}

.form-error {
  padding: 8px 12px;
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-theme-danger-bg, rgba(239, 68, 68, 0.15));
  border: 1px solid var(--fg2-theme-danger-line, rgba(239, 68, 68, 0.3));
  color: var(--fg2-theme-danger, #fca5a5);
  font-size: 12px;
}

.dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 14px 20px;
  border-top: 1px solid var(--fg2-line);
}

/* FlowGate theme only (theme.css). */
:where(:root[data-flowgate-theme]) .owner-option.on,
:where(:root[data-flowgate-theme]) .criteria-chip.on { background: var(--fg2-selected); }
</style>
