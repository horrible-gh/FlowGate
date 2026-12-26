<template>
  <div class="role-profile-settings" :aria-busy="busy">
    <div v-if="error" class="matrix-error" role="alert">
      {{ error }}
      <button v-if="retryRead" type="button" :disabled="busy" @click="load">{{ t('gui.role_profiles.retry') }}</button>
    </div>
    <div class="role-grid-wrap">
      <div class="role-matrix" :class="{ 'is-compact': compact }">
        <div class="role-matrix-toolbar">
          <strong>{{ t('gui.role_profiles.title') }}</strong>
          <select class="add-kind-select" :value="''" :aria-label="t('gui.role_profiles.add_aria')"
            :disabled="!canEdit || busy || !loaded || !addable.length" @change="addType">
            <option value="">{{ t(loaded && !addable.length ? 'gui.role_profiles.all_added' : 'gui.role_profiles.add') }}</option>
            <option v-for="type in addable" :key="type.type_key" :value="type.type_key">{{ type.label }}</option>
          </select>
        </div>
        <!-- Phone: the rows as a list; a row opens its choices. -->
        <div v-if="compact" class="mline-list">
          <button v-for="row in rows" :key="row.type_key" type="button" class="mline" :data-type="row.type_key" @click="openKey = row.type_key">
            <span class="mline-main">
              <b>{{ typeLabel(row.type_key) }}</b>
              <small v-for="role in PROFILE_ROLES" :key="role">{{ t(`gui.role_profiles.${role}`) }} · {{ shownLabel(row, role) }}</small>
            </span>
            <span class="mline-chev" aria-hidden="true">›</span>
          </button>
        </div>
        <template v-else>
        <div class="role-matrix-head">
          <span>{{ t('gui.role_profiles.card_type') }}</span>
          <span v-for="role in PROFILE_ROLES" :key="role">{{ t(`gui.role_profiles.${role}`) }}</span>
          <span>{{ t('gui.role_profiles.review_count') }}</span>
        </div>
        <div v-for="row in rows" :key="row.type_key" class="role-matrix-row" :class="{ shared: row.type_key === 'common' }" :data-type="row.type_key">
          <div class="role-kind">
            <span v-if="row.type_key === 'common'" class="role-shared-icon" aria-hidden="true">✧</span>
            <strong>{{ typeLabel(row.type_key) }}</strong>
            <button v-if="row.type_key !== 'common' && canEdit" type="button" class="remove-kind"
              :title="t('gui.role_profiles.remove', { name: typeLabel(row.type_key) })"
              :aria-label="t('gui.role_profiles.remove', { name: typeLabel(row.type_key) })"
              :disabled="busy" @click="removeType(row.type_key)">×</button>
          </div>
          <select v-for="role in PROFILE_ROLES" :key="role" class="role-select ai-base-select"
            :class="{ 'role-inherited': row.roles[role].kind === 'inherit' }"
            :data-role="role" :value="profileValueKey(row.roles[role])" :disabled="!canEdit || busy"
            :aria-label="`${typeLabel(row.type_key)} · ${t(`gui.role_profiles.${role}`)}`"
            @change="changeCell($event, row, role)">
            <option v-for="choice in cellChoices(row, role)" :key="choice.value" :value="choice.value" :disabled="choice.disabled">{{ choice.label }}</option>
          </select>
          <select class="role-select ai-base-select" :class="{ 'role-inherited': storedCount(row.type_key) === null }"
            data-role="review_count" :value="countKey(row)" :disabled="!canEdit || busy || !loaded"
            :aria-label="`${typeLabel(row.type_key)} · ${t('gui.role_profiles.review_count')}`"
            @change="changeCount($event, row)">
            <option v-for="choice in countChoices(row)" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
          </select>
        </div>
        </template>
      </div>
    </div>

    <!-- Phone: one card type, opened from its row. -->
    <ModalShell v-if="compact" :open="!!opened" size="sm" :aria-label="opened ? typeLabel(opened.type_key) : undefined" @close="openKey = null">
      <template #header="{ titleId }"><h2 v-if="opened" :id="titleId" class="role-detail-title">{{ typeLabel(opened.type_key) }}</h2></template>
      <div v-if="opened" class="role-detail" data-test="role-detail">
        <div v-if="error" class="matrix-error" role="alert">{{ error }}</div>
        <label v-for="role in PROFILE_ROLES" :key="role">
          <span>{{ t(`gui.role_profiles.${role}`) }}</span>
          <select class="role-select ai-base-select" :data-role="role" :value="profileValueKey(opened.roles[role])" :disabled="!canEdit || busy" @change="changeCell($event, opened, role)">
            <option v-for="choice in cellChoices(opened, role)" :key="choice.value" :value="choice.value" :disabled="choice.disabled">{{ choice.label }}</option>
          </select>
        </label>
        <label>
          <span>{{ t('gui.role_profiles.review_count') }}</span>
          <select class="role-select ai-base-select" data-role="review_count" :value="countKey(opened)" :disabled="!canEdit || busy || !loaded" @change="changeCount($event, opened)">
            <option v-for="choice in countChoices(opened)" :key="choice.value" :value="choice.value">{{ choice.label }}</option>
          </select>
        </label>
      </div>
      <template #footer>
        <div class="role-detail-actions">
          <Button v-if="opened && opened.type_key !== 'common' && canEdit" variant="danger" :disabled="busy" data-test="role-detail-remove" @click="removeType(opened.type_key)">{{ t('gui.common.delete') }}</Button>
          <Button variant="secondary" @click="openKey = null">{{ t('gui.common.close') }}</Button>
        </div>
      </template>
    </ModalShell>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import { DEFAULT_PALETTE_ITEMS } from '@/features/palette/paletteCatalog'
import { reviewCountKind, reviewCountValues } from '@shared/utils/reviewCountChoices'
import { addAiRoleProfile, deleteAiRoleProfile, getAiRoleProfileOptions, getAiRoleProfiles, setAiRoleProfileCell, setAiRoleProfileReviewCount } from '../api'
import type { AiRoleProfile, AiRoleProfileOptions, AiRoleProfiles, RoleProfileReviewCount, RoleProfileRole, RoleProfileValue } from '../types'
import { inProfileQueue, PROFILE_ROLES, profileValue, profileValueKey, reviewCountKey, reviewCountValue } from './roleProfileValues'
import '../aiBaseSelect.css'

const EMPTY_OPTIONS: AiRoleProfileOptions = { types: [], providers: [], review_count_choices: [], review_count_default: 0 }

// `compact` (the phone): the table is a list and a row opens its choices.
const props = defineProps<{ groupId: string; canEdit: boolean; compact?: boolean }>()
const { t, locale } = useI18n()
const rows = ref<AiRoleProfile[]>([])
const options = ref<AiRoleProfileOptions>({ ...EMPTY_OPTIONS })
const counts = ref<Record<string, RoleProfileReviewCount>>({})
const loaded = ref(false)
const busy = ref(false)
const error = ref('')
const retryRead = ref(false)
let epoch = 0
const common = computed(() => rows.value.find(row => row.type_key === 'common'))
// The row opened on the phone; it closes with its row.
const openKey = ref<string | null>(null)
const opened = computed(() => rows.value.find(row => row.type_key === openKey.value) ?? null)
watch(opened, row => { if (!row) openKey.value = null })
const paletteTypes = computed(() => DEFAULT_PALETTE_ITEMS
  .filter(item => item.docType !== null && options.value.types.some(type => type.type_key === item.docType))
  .map(item => ({ type_key: item.docType!, label: t(`gui.designer.palette.items.${item.labelKey}`) })))
const addable = computed(() => paletteTypes.value.filter(type => !rows.value.some(row => row.type_key === type.type_key)))
function typeLabel(key: string): string {
  if (key === 'common') return t('gui.role_profiles.common')
  const item = DEFAULT_PALETTE_ITEMS.find(item => item.docType === key)
  return item ? t(`gui.designer.palette.items.${item.labelKey}`) : options.value.types.find(type => type.type_key === key)?.label ?? key
}
function unavailable(value: RoleProfileValue): boolean {
  return value.kind === 'assigned' && !options.value.providers.some(p => p.provider_id === value.provider_id)
}
function valueLabel(value?: RoleProfileValue): string {
  if (value?.kind === 'assigned') {
    const name = value.provider_name || options.value.providers.find(p => p.provider_id === value.provider_id)?.provider_name || value.provider_id
    return value.is_available === false ? t('gui.role_profiles.unavailable', { name }) : name
  }
  return t(value?.kind === 'not_used' ? 'gui.role_profiles.not_used' : 'gui.role_profiles.unset')
}
function current(id: string, stamp: number): boolean { return id === props.groupId && stamp === epoch }
function apply(data: AiRoleProfiles, id: string, stamp: number): void {
  if (!current(id, stamp) || data.ai_group_id !== id) return
  rows.value = data.items
  counts.value = data.review_counts ?? {}
}
function storedCount(key: string): number | null { return counts.value[key]?.review_count ?? null }
function effectiveCount(key: string): number { return counts.value[key]?.effective_review_count ?? options.value.review_count_default }
function countLabel(count: number): string { return t(`gui.role_profiles.count_${reviewCountKind(count)}`, { n: count }) }
// What the select shows for an own value: the server's effective value, so a stored value that is no longer a choice
// (e.g. 3 after the maximum dropped to 2) shows as what a new card really gets (0), not as the stale stored number.
function shownCount(key: string): number | null { return storedCount(key) === null ? null : effectiveCount(key) }
// The server's choices without "until it passes"; the shown value stays listed (-1 only while it is the shown one).
function countValues(key: string): number[] { return reviewCountValues(options.value.review_count_choices ?? [], shownCount(key)) }
function countKey(row: AiRoleProfile): string { return reviewCountKey(shownCount(row.type_key), row.type_key === 'common' ? 'unset' : 'inherit') }
interface Choice { value: string; label: string; disabled?: boolean }
function cellChoices(row: AiRoleProfile, role: RoleProfileRole): Choice[] {
  const value = row.roles[role]
  return [
    row.type_key === 'common'
      ? { value: 'unset', label: t('gui.role_profiles.unset') }
      : { value: 'inherit', label: t('gui.role_profiles.inherit', { value: valueLabel(common.value?.roles[role]) }) },
    { value: 'not_used', label: t('gui.role_profiles.not_used') },
    ...(unavailable(value) ? [{ value: profileValueKey(value), label: valueLabel(value), disabled: true }] : []),
    ...options.value.providers.map(provider => ({ value: `provider:${provider.provider_id}`, label: provider.provider_name })),
  ]
}
function countChoices(row: AiRoleProfile): Choice[] {
  return [
    row.type_key === 'common'
      ? { value: 'unset', label: t('gui.role_profiles.count_default') }
      : { value: 'inherit', label: t('gui.role_profiles.inherit', { value: countLabel(common.value ? effectiveCount(common.value.type_key) : options.value.review_count_default) }) },
    ...countValues(row.type_key).map(count => ({ value: `count:${count}`, label: countLabel(count) })),
  ]
}
/** The value a list row shows: the text of the choice its select would show. */
function shownLabel(row: AiRoleProfile, role: RoleProfileRole): string {
  const key = profileValueKey(row.roles[role])
  return cellChoices(row, role).find(choice => choice.value === key)?.label ?? valueLabel(row.roles[role])
}
function removeType(key: string): void { void mutate(id => deleteAiRoleProfile(id, key)) }
async function load(): Promise<void> {
  const id = props.groupId, stamp = epoch, language = locale.value
  busy.value = true
  await inProfileQueue(id, async () => {
    if (!current(id, stamp)) return
    try {
      const [data, choices] = await Promise.all([getAiRoleProfiles(id), getAiRoleProfileOptions(id, language)])
      if (!current(id, stamp)) return
      apply(data, id, stamp)
      options.value = choices
      loaded.value = true
      error.value = ''
      retryRead.value = false
    } catch (err) {
      if (current(id, stamp)) {
        error.value = err instanceof Error ? err.message : t('gui.role_profiles.load_failed')
        retryRead.value = true
      }
    } finally { if (current(id, stamp)) busy.value = false }
  })
}
async function mutate(action: (id: string) => Promise<AiRoleProfiles>): Promise<void> {
  if (!props.canEdit || busy.value || !loaded.value) return
  const id = props.groupId, stamp = epoch
  busy.value = true
  error.value = ''
  retryRead.value = false
  await inProfileQueue(id, async () => {
    if (!current(id, stamp)) return
    let committed = false
    try {
      const saved = await action(id)
      committed = true
      if (!current(id, stamp)) return
      apply(saved, id, stamp)
      // Only read after the successful write. A failed confirmation never replays a mutation.
      apply(await getAiRoleProfiles(id), id, stamp)
    } catch (err) {
      if (current(id, stamp)) {
        error.value = committed ? t('gui.role_profiles.confirm_failed') : (err instanceof Error ? err.message : t('gui.role_profiles.save_failed'))
        retryRead.value = true
      }
    } finally { if (current(id, stamp)) busy.value = false }
  })
}
function changeCell(event: Event, row: AiRoleProfile, role: RoleProfileRole): void {
  const element = event.target as HTMLSelectElement
  const next = profileValue(element.value)
  // Keep the last confirmed value visible until the server commits.
  element.value = profileValueKey(row.roles[role])
  void mutate(id => setAiRoleProfileCell(id, row.type_key, role, next))
}
function changeCount(event: Event, row: AiRoleProfile): void {
  const element = event.target as HTMLSelectElement
  const next = reviewCountValue(element.value)
  // Keep the last confirmed value visible until the server commits.
  element.value = countKey(row)
  void mutate(id => setAiRoleProfileReviewCount(id, row.type_key, next))
}
function addType(event: Event): void {
  const element = event.target as HTMLSelectElement, key = element.value
  element.value = ''
  if (key) void mutate(id => addAiRoleProfile(id, key))
}
watch(() => [props.groupId, locale.value], () => {
  epoch++
  rows.value = []
  counts.value = {}
  options.value = { ...EMPTY_OPTIONS }
  loaded.value = false
  error.value = ''
  retryRead.value = false
  void load()
}, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => { epoch++ })
</script>

<style scoped>
.role-profile-settings { min-width: 0; }
.role-grid-wrap { container-type: inline-size; border: 1px solid var(--fg2-theme-line-strong, #2a4863); border-radius: var(--fg2-theme-r-box, 10px); overflow-x: auto; background: var(--fg2-theme-panel, #0b1e31); }
.role-matrix { min-width: 880px; }
.role-matrix.is-compact { min-width: 0; }
.role-detail-title { margin: 0; padding: 18px 22px 8px; font-size: var(--fg2-theme-fs-title, 17px); }
.role-detail { display: grid; gap: 14px; padding: 8px 0 16px; }
.role-detail label { display: grid; gap: 6px; font-size: 12px; }
.role-detail-actions { display: flex; justify-content: flex-end; gap: 8px; padding: 14px 22px 18px; }
.role-matrix-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 14px; min-height: 56px; padding: 9px 16px; border-bottom: 1px solid var(--fg2-theme-line-strong, #2b4b67); background: var(--fg2-side, #0d2339); box-sizing: border-box; }
.role-matrix-toolbar strong { color: var(--fg2-theme-text, #d3e5f7); font-size: 12px; font-weight: 700; }
.role-matrix-head, .role-matrix-row { display: grid; grid-template-columns: 116px repeat(3, minmax(160px, 1fr)) minmax(120px, 0.7fr); gap: 11px; align-items: center; padding: 0 16px; box-sizing: border-box; }
.role-matrix-head { height: 42px; background: var(--fg2-side, #122b44); color: var(--fg2-theme-muted, #92afc9); font-size: var(--fg2-theme-fs-xs, 10.5px); font-weight: 720; border-bottom: 1px solid var(--fg2-theme-line-strong, #2b4b67); }
.role-matrix-row { height: 59px; border-bottom: 1px solid var(--fg2-theme-line, #203b53); }
.role-matrix-row:last-child { border-bottom: 0; }
.role-matrix-row.shared { background: var(--fg2-btn, linear-gradient(90deg, #173654, #122c44)); border-bottom: 1px solid var(--fg2-theme-line-strong, #37618a); }
.role-kind { display: flex; align-items: center; gap: 7px; white-space: nowrap; min-width: 0; }
.role-kind strong { font-size: 12px; font-weight: 670; overflow: hidden; text-overflow: ellipsis; }
.shared .role-kind { color: var(--fg2-theme-text-2, #a9d6ff); }
.role-shared-icon { font-size: var(--fg2-theme-fs-title, 18px); }
.role-select { width: 100%; min-width: 0; height: 36px; border: 1px solid var(--fg2-field-line, #35526c); border-radius: 8px; padding: 8px 10px; font-size: var(--fg2-theme-fs-sub, 11.4px); background: var(--fg2-field, #0b192a); color: var(--fg2-theme-text, #e4effa); }
.role-select.role-inherited { color: var(--fg2-theme-muted, #8ea6bf); border-color: var(--fg2-field-line, #29465e); background-color: var(--fg2-field, #0b2033); }
.shared .role-select { border-color: var(--fg2-field-line, #447199); background-color: var(--fg2-field, #102b45); color: var(--fg2-theme-text, #e7f4ff); }
.add-kind-select { width: 180px; height: 34px; border: 1px solid var(--fg2-field-line, #3a6082); border-radius: var(--fg2-theme-r, 7px); padding: 0 11px; background: var(--fg2-field, #14304c); color: var(--fg2-theme-text-2, #a9d8ff); font-size: 12px; }
select:disabled { opacity: .65; }
.remove-kind { margin-left: auto; width: 23px; height: 23px; border: 1px solid transparent; background: transparent; border-radius: var(--fg2-theme-r, 6px); color: var(--fg2-theme-muted, #6986a2); opacity: 0; padding: 0; cursor: pointer; }
.role-matrix-row:hover .remove-kind, .remove-kind:focus-visible { opacity: 1; }
.remove-kind:hover { background: var(--fg2-theme-danger-bg, #422839); border-color: var(--fg2-theme-danger, #9a4c5b); color: var(--fg2-theme-danger, #ffb0bb); }
/* Narrower than its columns ask for: they give way, so the add button and the last column stay in sight. */
@container (max-width: 880px) {
  .role-matrix:not(.is-compact) { min-width: 620px; }
  .role-matrix-head, .role-matrix-row { grid-template-columns: 104px repeat(3, minmax(0, 1fr)) minmax(92px, 0.7fr); gap: 8px; padding: 0 12px; }
}
.matrix-error { margin-bottom: 10px; color: var(--fg2-theme-danger, #fca5a5); font-size: 12px; }
.matrix-error button { margin-left: 8px; color: inherit; background: transparent; border: 1px solid currentColor; border-radius: var(--fg2-theme-r, 4px); }
@media (hover: none) { .remove-kind { opacity: 1; } }
</style>
