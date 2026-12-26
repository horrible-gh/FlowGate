<template>
  <div class="ai-evaluation-panel" :class="{ 'is-compact': compact }">
    <div class="detail-head">
      <div>
        <div class="page-title">
          {{ t('gui.ai.evaluation.title') }}
          <IconButton
            class="title-help"
            :label="t('gui.ai.evaluation.method_title')"
            :title="t('gui.ai.evaluation.method_title')"
            size="sm"
            @click="methodOpen = !methodOpen"
          >
            <AiIcon name="help" />
          </IconButton>
        </div>
      </div>
      <!-- System AI is evaluated by an administrator; anyone with their own AI can evaluate it. -->
      <div v-if="canStart" class="detail-actions">
        <Button variant="primary" @click="openStart('new')">＋ {{ t('gui.ai.evaluation.new_evaluation') }}</Button>
      </div>
    </div>

    <div v-if="error" class="panel-error-alert">{{ error }}</div>

    <!-- Evaluations grouped by task -->
    <section class="detail-panel">
        <div class="detail-toolbar">
          <label class="detail-search">
            ⌕ <input v-model="searchQuery" :placeholder="t('gui.ai.evaluation.search_placeholder')" />
          </label>
          <div class="toolbar-filter">
            <Select v-model="filterTargetId" :options="filterOptions" />
          </div>
          <IconButton
            :class="{ 'is-spinning': loading }"
            :label="t('gui.common.refresh')"
            :title="t('gui.common.refresh')"
            size="sm"
            :disabled="loading"
            @click="reload()"
          >
            <AiIcon name="refresh" />
          </IconButton>
        </div>

        <div class="evaluation-table">
          <div v-if="loading && !groups.length" class="empty-row">{{ t('gui.common.loading') }}</div>
          <div v-else-if="!groups.length" class="empty-row">
            {{ searchQuery.trim() ? t('gui.ai.evaluation.no_match') : t('gui.ai.evaluation.history_empty') }}
          </div>
          <div v-for="group in groups" :key="groupKey(group)" class="task-group">
            <div class="group-head" :class="{ 'group-head--manage': canManageSystem }" @click="toggle(expanded, groupKey(group))">
              <span class="group-chev" :class="{ 'is-open': expanded.has(groupKey(group)) }">›</span>
              <div class="group-title">
                <b :title="groupTitle(group)">{{ groupTitle(group) }}</b>
                <small v-if="group.kind === 'adhoc'">{{ t('gui.ai.evaluation.adhoc_task') }}</small>
              </div>
              <span class="group-meta">{{ group.set ? t('gui.ai.evaluation.task_group_revision', { n: group.set.revision }) : '' }}</span>
              <span class="group-meta">{{ t('gui.ai.evaluation.task_group_ai_count', { n: aiCount(group) }) }}</span>
              <span class="date-cell">{{ formatDate(group.latest_at) }}</span>
              <span v-if="canManageSystem" class="row-actions" @click.stop>
                <template v-if="group.set">
                  <button type="button" class="action-btn" @click="openStart('edit', group.set.set_id)">
                    {{ t('gui.ai.evaluation.task_group_edit') }}
                  </button>
                  <button type="button" class="action-btn" @click="openStart('add_ai', group.set.set_id)">
                    {{ t('gui.ai.evaluation.task_group_add_ai') }}
                  </button>
                </template>
                <template v-else-if="canSaveAdhoc(group)">
                  <template v-if="naming.id === group.evaluations[0].evaluation_id">
                    <input
                      v-model="naming.name"
                      class="name-input"
                      :placeholder="t('gui.ai.evaluation.task_group_name_placeholder')"
                      @keydown.enter="saveNamed(group)"
                      @keydown.esc="closeNaming"
                    />
                    <button
                      type="button"
                      class="action-btn"
                      :disabled="!naming.name.trim() || naming.busy"
                      @click="saveNamed(group)"
                    >{{ t('gui.ai.evaluation.task_group_save') }}</button>
                  </template>
                  <button v-else type="button" class="action-btn" @click="openNaming(group)">
                    {{ t('gui.ai.evaluation.task_group_save_named') }}
                  </button>
                </template>
              </span>
              <span
                v-if="canManageSystem && naming.error && naming.id === group.evaluations[0]?.evaluation_id"
                class="group-error"
                role="alert"
                @click.stop
              >{{ naming.error }}</span>
            </div>

            <div v-if="expanded.has(groupKey(group))" class="group-body">
              <div class="eval-row eval-row--head">
                <span />
                <span>{{ t('gui.ai.evaluation.target_ai') }}</span>
                <span v-for="key in EVALUATION_CRITERIA" :key="key" class="num">{{ t(`gui.ai.evaluation.criteria_short.${key}`) }}</span>
                <span class="num">{{ t('gui.ai.evaluation.check_column') }}</span>
                <span class="num">{{ t('gui.ai.evaluation.total_score') }}</span>
                <span>{{ t('gui.ai.evaluation.lifecycle') }}</span>
              </div>
              <div
                v-for="item in groupRows(group)"
                :key="item.evaluation_id"
                class="eval-row"
                :class="{ 'is-stale': item.stale }"
                @click="openDetail(item)"
              >
                <span class="avatar-round" :class="getAvatarClass(partyName(item.target))">{{ getInitials(partyName(item.target)) }}</span>
                <div class="party-cell">
                  <b>{{ partyName(item.target) }}</b>
                  <small v-if="item.lifecycle === 'failed' && item.reason_code" class="failure-line" :title="failureReason(item)">
                    <template v-if="item.failure_stage">{{ t(`gui.ai.evaluation.lifecycle_${item.failure_stage}`) }} · </template>{{ failureReason(item) }}
                  </small>
                </div>
                <span v-for="key in EVALUATION_CRITERIA" :key="key" class="num">{{ formatScore(criterionScore(item, key)) }}</span>
                <span class="num" :class="checkClass(item)" :title="checkTitle(item)">
                  {{ checkCell(item) }}
                  <small v-if="item.target_rounds" class="rounds-note">· {{ t('gui.ai.evaluation.rounds_short', { n: item.target_rounds.count }) }}</small>
                </span>
                <strong class="num score" :class="item.final_score !== null ? scoreClass(item.final_score) : ''">
                  {{ formatScore(item.final_score) }}
                </strong>
                <span class="row-actions row-actions--start" @click.stop>
                  <Badge v-if="item.lifecycle !== 'completed'" :tone="lifecycleTone(item.lifecycle)" size="sm">
                    {{ t(`gui.ai.evaluation.lifecycle_${item.lifecycle}`) }}
                  </Badge>
                  <button v-if="!compact && canCancel(item)" type="button" class="action-btn action-btn--danger" @click="cancel(item)">
                    {{ t('gui.ai.evaluation.cancel') }}
                  </button>
                </span>
              </div>
              <button
                v-if="staleCount(group)"
                type="button"
                class="stale-toggle"
                @click="toggle(staleOpen, groupKey(group))"
              >{{ t('gui.ai.evaluation.stale_toggle', { n: staleCount(group) }) }}</button>
            </div>
          </div>
        </div>
        <div v-if="nextCursor" class="load-more">
          <Button variant="ghost" size="sm" :loading="loadingMore" @click="loadMore">{{ t('gui.ai.evaluation.load_more') }}</Button>
        </div>
    </section>

    <!-- How the evaluation works: on demand, modeless so the list stays usable. -->
    <ModelessShell kind-color="#a78bfa"
      :open="methodOpen"
      :title="t('gui.ai.evaluation.method_title')"
      :initial-x="methodX"
      :initial-y="120"
      :initial-width="340"
      :initial-height="400"
      @close="methodOpen = false"
    >
      <div class="method-body">
        <p>{{ t('gui.ai.evaluation.method_desc') }}</p>
        <div class="axis-chips">
          <span v-for="key in EVALUATION_CRITERIA" :key="key">{{ t(`gui.ai.evaluation.criteria.${key}`) }}</span>
        </div>
        <div class="scratch-preview">
          <b>scratch/eval_xxxx/</b>
          <div v-for="entry in scratchLayout" :key="entry.name" class="scratch-line">
            <span>{{ entry.branch }} {{ entry.name }}</span>
          </div>
        </div>
        <div class="eval-meta">
          <span>{{ t('gui.ai.evaluation.meta_result') }}</span><b>{{ t('gui.ai.evaluation.meta_result_value') }}</b>
          <span>{{ t('gui.ai.evaluation.meta_judge') }}</span><b>{{ t('gui.ai.evaluation.meta_judge_value') }}</b>
          <span>{{ t('gui.ai.evaluation.meta_history') }}</span><b>{{ t('gui.ai.evaluation.meta_history_value') }}</b>
        </div>
      </div>
    </ModelessShell>

    <AiEvaluationStartModal
      :open="startOpen"
      :providers="providers"
      :own-providers="ownChoices"
      :sets="sets"
      :can-manage="canManageSystem"
      :mode="startMode"
      :preset-set-id="startSetId"
      @close="startOpen = false"
      @started="onStarted"
      @saved="onSaved"
    />
    <AiEvaluationDetailModal
      :open="!!detailId"
      :evaluation-id="detailId"
      :can-review="canManageSystem"
      :cancellable="compact && !!detailItem && canCancel(detailItem)"
      @cancel="cancelFromDetail"
      @close="detailId = null"
      @changed="onDetailChanged"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Badge from '@/components/ui/Badge.vue'
import Button from '@/components/ui/Button.vue'
import IconButton from '@/components/ui/IconButton.vue'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import Select from '@/components/ui/Select.vue'
import { systemCan } from '@shared/permissions/capabilities'
import AiIcon from '../AiIcon.vue'
import { cancelEvaluation, fetchEvaluationGroups, listEvaluationSets, saveEvaluationAsSet } from '../api'
import {
  ACTIVE_EVALUATION_LIFECYCLES,
  EVALUATION_CRITERIA,
  formatScore,
  scoreClass,
  type AiEvaluation,
  type AiEvaluationBatchResult,
  type AiEvaluationGroup,
  type AiEvaluationParty,
  type AiEvaluationSet,
  type EvaluationLifecycle,
  type ProviderItem,
} from '../types'
import AiEvaluationDetailModal from './AiEvaluationDetailModal.vue'
import AiEvaluationStartModal from './AiEvaluationStartModal.vue'

const props = defineProps<{
  providers: ProviderItem[]
  ownProviders?: ProviderItem[]
  /** The phone: a row shows the AI, its score and its state; the other values and the cancel button are in the detail. */
  compact?: boolean
}>()

const emit = defineEmits<{ changed: [] }>()
const { t, te, locale } = useI18n()
// System AI evaluation is system-scope: the server's `system.settings.manage` (no `is_admin` here).
const canManageSystem = computed(() => systemCan('system.settings.manage'))
const ownChoices = computed(() =>
  (props.ownProviders ?? []).filter((p) => !props.providers.some((s) => s.id === p.id))
)
const canStart = computed(() => canManageSystem.value || ownChoices.value.length > 0)

const sets = ref<AiEvaluationSet[]>([])
const startOpen = ref(false)
const startMode = ref<'new' | 'edit' | 'add_ai'>('new')
const startSetId = ref<string | null>(null)
const error = ref('')
const loading = ref(false)
const loadingMore = ref(false)
const groups = ref<AiEvaluationGroup[]>([])
const nextCursor = ref<string | null>(null)
const filterTargetId = ref('')
const searchQuery = ref('')
const detailId = ref<string | null>(null)
const methodOpen = ref(false)
const methodX = Math.max(24, window.innerWidth - 380)
const expanded = ref(new Set<string>())
const staleOpen = ref(new Set<string>())
const naming = reactive({ id: null as string | null, name: '', error: '', busy: false })
let epoch = 0
let pollTimer: ReturnType<typeof setTimeout> | null = null
let searchTimer: ReturnType<typeof setTimeout> | null = null

const filterOptions = computed(() => [
  { value: '', label: t('gui.ai.evaluation.all_targets') },
  ...[...props.providers, ...ownChoices.value].map((p) => ({ value: p.id, label: p.name })),
])
// Mirrors the server layout in ai_evaluation_service (INSTRUCTION_FILE / SAMPLE_DIR / CONSTRAINTS_FILE / OUTPUT_DIR).
const scratchLayout = [
  { branch: '├', name: 'instruction.md' },
  { branch: '├', name: 'sample-project/' },
  { branch: '├', name: 'expected-constraints.json' },
  { branch: '└', name: 'output/' },
]

function groupKey(group: AiEvaluationGroup): string {
  return group.set ? `set:${group.set.set_id}` : `adhoc:${group.evaluations[0]?.evaluation_id ?? ''}`
}

function groupTitle(group: AiEvaluationGroup): string {
  return group.set?.name || group.title || group.evaluations[0]?.task.title || t('gui.ai.evaluation.task_pending')
}

function aiCount(group: AiEvaluationGroup): number {
  return new Set(group.evaluations.filter((item) => !item.stale).map((item) => item.target.provider_id)).size
}

function staleCount(group: AiEvaluationGroup): number {
  return group.evaluations.filter((item) => item.stale).length
}

function groupRows(group: AiEvaluationGroup): AiEvaluation[] {
  if (staleOpen.value.has(groupKey(group))) return group.evaluations
  return group.evaluations.filter((item) => !item.stale)
}

function toggle(target: Set<string>, key: string): void {
  if (target.has(key)) target.delete(key)
  else target.add(key)
}

function canSaveAdhoc(group: AiEvaluationGroup): boolean {
  return group.kind === 'adhoc' && group.evaluations[0]?.lifecycle === 'completed'
}

function criterionScore(item: AiEvaluation, key: string): number | null {
  return item.scores?.find((score) => score.key === key)?.score ?? null
}

function isActive(item: AiEvaluation): boolean {
  return ACTIVE_EVALUATION_LIFECYCLES.includes(item.lifecycle)
}

function canCancel(item: AiEvaluation): boolean {
  return (canManageSystem.value || !!item.can_cancel) && isActive(item)
}

function partyName(party: AiEvaluationParty): string {
  return party.provider_name || party.provider_id
}

function reasonLabel(code: string): string {
  const key = `gui.ai.evaluation.reason.${code}`
  return te(key) ? t(key) : code
}

// Time-outs carry their task-step limit: "Timed out · 30 min limit".
function failureReason(item: AiEvaluation): string {
  const label = reasonLabel(item.reason_code ?? '')
  if (item.reason_code !== 'timeout' || !item.target_timing) return label
  const n = Math.round(item.target_timing.limit_sec / 60)
  return `${label} · ${t('gui.ai.evaluation.limit_suffix', { n })}`
}

// "3 / 5" when the counts are known, otherwise passed / failed; "–" without a check run.
function checkCell(item: AiEvaluation): string {
  const run = item.check_run
  if (!run) return '–'
  if (run.passed != null && run.total != null) return `${run.passed} / ${run.total}`
  return t(`gui.ai.evaluation.check_status.${run.status === 'passed' ? 'passed' : 'failed'}`)
}

function checkTitle(item: AiEvaluation): string {
  const status = item.check_run?.status
  if (!status) return ''
  const key = `gui.ai.evaluation.check_status.${status}`
  return te(key) ? t(key) : status
}

function checkClass(item: AiEvaluation): string {
  const run = item.check_run
  if (!run) return ''
  return run.status === 'passed' ? 'score-high' : 'score-low'
}

function lifecycleTone(lifecycle: EvaluationLifecycle): 'neutral' | 'info' | 'success' | 'warning' | 'danger' {
  if (lifecycle === 'completed') return 'success'
  if (lifecycle === 'failed') return 'danger'
  if (lifecycle === 'cancelled') return 'neutral'
  return 'info'
}

// the app's language, not the browser's. Called from the template, so
// reading `locale` here makes an open list / detail re-render on a language switch; the stored
// timestamp itself is never changed.
function formatDate(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(locale.value)
}

function getInitials(name: string): string {
  if (!name) return 'AI'
  const parts = name.trim().split(/\s+/)
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
  return name.slice(0, 2).toUpperCase()
}

function getAvatarClass(name: string): string {
  const n = name.toLowerCase()
  if (n.includes('opus')) return 'av-co'
  if (n.includes('haiku')) return 'av-ch'
  if (n.includes('sonnet') || n.includes('claude')) return 'av-cs'
  if (n.includes('gpt') || n.includes('openai')) return 'av-og'
  if (n.includes('gemini')) return 'av-gp'
  if (n.includes('llama')) return 'av-l3'
  if (n.includes('terra')) return 'av-te'
  if (n.includes('luna')) return 'av-lu'
  return 'av-cs'
}

function hasActive(list: AiEvaluationGroup[]): boolean {
  return list.some((group) => group.evaluations.some(isActive))
}

function schedulePoll(): void {
  if (pollTimer) clearTimeout(pollTimer)
  pollTimer = null
  if (hasActive(groups.value)) pollTimer = setTimeout(() => void reload(true), 4000)
}

function pageQuery(cursor: string | null = null) {
  return {
    limit: 20,
    cursor,
    q: searchQuery.value.trim() || undefined,
    targetProviderId: filterTargetId.value || undefined,
  }
}

async function reload(silent = false): Promise<void> {
  const current = ++epoch
  if (!silent) loading.value = true
  try {
    const page = await fetchEvaluationGroups(pageQuery())
    if (current !== epoch) return
    const hadActive = hasActive(groups.value)
    groups.value = page.items
    nextCursor.value = page.next_cursor
    error.value = ''
    if (hadActive && !hasActive(page.items)) emit('changed')
  } catch (err: unknown) {
    if (current === epoch) error.value = err instanceof Error ? err.message : t('gui.ai.evaluation.load_failed')
  } finally {
    if (current === epoch) {
      loading.value = false
      schedulePoll()
    }
  }
}

async function loadMore(): Promise<void> {
  if (!nextCursor.value) return
  const current = epoch
  loadingMore.value = true
  try {
    const page = await fetchEvaluationGroups(pageQuery(nextCursor.value))
    if (current !== epoch) return
    groups.value = [...groups.value, ...page.items]
    nextCursor.value = page.next_cursor
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : t('gui.ai.evaluation.load_failed')
  } finally {
    loadingMore.value = false
  }
}

async function loadSets(): Promise<void> {
  try {
    sets.value = await listEvaluationSets()
  } catch {
    sets.value = []
  }
}

function openStart(mode: 'new' | 'edit' | 'add_ai', setId: string | null = null): void {
  if (!(mode === 'new' ? canStart.value : canManageSystem.value)) return
  startMode.value = mode
  startSetId.value = setId
  startOpen.value = true
  void loadSets()
}

// Keeps the modal open when some targets failed so it can show them.
function onStarted(result: AiEvaluationBatchResult): void {
  for (const item of result.started) {
    expanded.value.add(item.evaluation_set ? `set:${item.evaluation_set.set_id}` : `adhoc:${item.evaluation_id}`)
  }
  if (!result.failed.length) startOpen.value = false
  void reload(true)
  emit('changed')
}

function onSaved(): void {
  void loadSets()
  void reload(true)
}

function openNaming(group: AiEvaluationGroup): void {
  naming.id = group.evaluations[0]?.evaluation_id ?? null
  naming.name = ''
  naming.error = ''
}

function closeNaming(): void {
  naming.id = null
  naming.error = ''
}

async function saveNamed(group: AiEvaluationGroup): Promise<void> {
  const item = group.evaluations[0]
  const name = naming.name.trim()
  if (!item || !name || naming.busy) return
  naming.busy = true
  naming.error = ''
  try {
    const created = await saveEvaluationAsSet(item.evaluation_id, name)
    if (expanded.value.has(groupKey(group))) expanded.value.add(`set:${created.set_id}`)
    closeNaming()
    await reload(true)
  } catch (err: unknown) {
    naming.error = err instanceof Error ? err.message : t('gui.ai.request_failed.evaluation_set_save')
  } finally {
    naming.busy = false
  }
}

function onDetailChanged(): void {
  void reload(true)
  emit('changed')
}

async function cancel(item: AiEvaluation): Promise<void> {
  try {
    await cancelEvaluation(item.evaluation_id)
    await reload(true)
    emit('changed')
  } catch (err: unknown) {
    error.value = err instanceof Error ? err.message : t('gui.ai.evaluation.cancel_failed')
  }
}

function openDetail(item: AiEvaluation): void {
  detailId.value = item.evaluation_id
}

const detailItem = computed(() =>
  groups.value.flatMap((group) => group.evaluations).find((item) => item.evaluation_id === detailId.value) ?? null
)

// Back to the list, where the row's new state or the refusal shows.
function cancelFromDetail(): void {
  const item = detailItem.value
  detailId.value = null
  if (item) void cancel(item)
}

watch(filterTargetId, () => void reload(), { immediate: true })
watch(searchQuery, () => {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(() => void reload(), 300)
})

onBeforeUnmount(() => {
  epoch++
  if (pollTimer) clearTimeout(pollTimer)
  if (searchTimer) clearTimeout(searchTimer)
})
</script>

<style scoped>
.failure-line {
  color: var(--fg2-theme-danger, #fca5a5);
}

.ai-evaluation-panel {
  display: flex;
  flex-direction: column;
  min-height: 0;
}

.detail-head {
  display: flex;
  align-items: flex-start;
  gap: 20px;
  margin-bottom: 16px;
}

.detail-actions {
  margin-left: auto;
  display: flex;
  gap: 8px;
}

.page-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 21px;
  font-weight: 850;
  margin: 0 0 6px;
  color: var(--fg2-text, #edf3fa);
}

.detail-panel {
  border: 1px solid var(--fg2-line);
  border-radius: 12px;
  background: var(--fg2-theme-panel, linear-gradient(180deg, rgba(13, 26, 40, 0.94), rgba(10, 22, 35, 0.92)));
  overflow: hidden;
}

.detail-toolbar {
  height: 52px;
  padding: 0 16px;
  display: flex;
  align-items: center;
  gap: 14px;
  border-bottom: 1px solid var(--fg2-line);
}

.detail-search {
  height: 34px;
  min-width: 240px;
  flex: 1;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 11px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: 8px;
  background: var(--fg2-field, #0c1b2c);
  color: var(--fg2-theme-muted, #8399b0);
  font-size: 13px;
}

.detail-search input {
  min-width: 0;
  flex: 1;
  border: 0;
  outline: 0;
  background: transparent;
  color: var(--fg2-theme-text, #dce7f3);
  font-size: var(--fg2-theme-fs-body, 12.5px);
}

.toolbar-filter {
  width: 200px;
}

.group-head {
  display: grid;
  grid-template-columns: 14px minmax(0, 1fr) 64px 72px 160px;
  gap: 12px;
  align-items: center;
  min-height: 52px;
  padding: 8px 16px;
  border-bottom: 1px solid var(--fg2-theme-line, rgba(154, 181, 210, 0.08));
  font-size: var(--fg2-theme-fs-body, 12.5px);
  color: var(--fg2-theme-text, #dce7f3);
  cursor: pointer;
}

.group-head:hover {
  background: var(--fg2-hover, rgba(28, 101, 197, 0.08));
}

.group-chev {
  color: var(--fg2-theme-muted, #6f86a0);
  font-size: 16px;
  transition: transform 0.15s;
}

.group-chev.is-open {
  transform: rotate(90deg);
}

.group-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}

.group-title b {
  font-size: var(--fg2-theme-fs-body, 13.5px);
  color: var(--fg2-theme-text, #eaf1f8);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.group-title small,
.group-meta {
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-muted);
  white-space: nowrap;
}

.group-head--manage {
  grid-template-columns: 14px minmax(0, 1fr) 64px 72px 160px 240px;
}

.group-head .row-actions {
  min-width: 0;
}

.group-error {
  grid-column: 2 / -1;
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-theme-danger, #ff9aab);
}

.name-input {
  height: 28px;
  flex: 1 1 0;
  min-width: 0;
  padding: 0 8px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-field, #0c1b2c);
  color: var(--fg2-theme-text, #dce7f3);
  font-size: 12px;
  outline: 0;
}

.group-body {
  padding: 4px 0 8px;
  border-bottom: 1px solid var(--fg2-theme-line, rgba(154, 181, 210, 0.08));
  background: var(--fg2-side, rgba(9, 21, 34, 0.5));
}

.eval-row {
  display: grid;
  grid-template-columns: 30px minmax(0, 1fr) repeat(6, 44px) 56px 52px 150px;
  gap: 10px;
  align-items: center;
  min-height: 44px;
  padding: 6px 16px 6px 42px;
  font-size: var(--fg2-theme-fs-body, 12.5px);
  color: var(--fg2-theme-text, #dce7f3);
  cursor: pointer;
}

.eval-row:hover {
  background: var(--fg2-hover, rgba(28, 101, 197, 0.08));
}

.eval-row--head {
  min-height: 28px;
  font-size: 11px;
  color: var(--fg2-muted);
  cursor: default;
}

.eval-row--head:hover {
  background: transparent;
}

.eval-row.is-stale {
  opacity: 0.6;
}

:where(:root[data-flowgate-theme]) .eval-row.is-stale {
  opacity: 0.85;
}

.eval-row .avatar-round {
  width: 30px;
  height: 30px;
  font-size: 11px;
}

.num {
  text-align: center;
  white-space: nowrap;
}

.rounds-note {
  font-size: 11px;
  font-weight: 400;
  color: var(--fg2-muted);
}

.stale-toggle {
  margin: 4px 0 0 42px;
  padding: 2px 6px;
  border: 0;
  background: transparent;
  color: var(--fg2-accent, #8fb4dc);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  cursor: pointer;
}

.avatar-round {
  width: 38px;
  height: 38px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  font-size: 12px;
  font-weight: 800;
}

.av-cs, .av-co, .av-ch { background: linear-gradient(145deg, #d98466, #8d3f31); }
.av-og, .av-lu { background: linear-gradient(145deg, #67a2ff, #3667d7); }
.av-gp { background: linear-gradient(145deg, #9b79ff, #6f49d7); }
.av-l3 { background: linear-gradient(145deg, #58adff, #2e77c6); }
.av-te { background: linear-gradient(145deg, #e6b089, #b97851); }

.party-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.party-cell b {
  font-size: var(--fg2-theme-fs-body, 13.5px);
  color: var(--fg2-theme-text, #eaf1f8);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.party-cell small {
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.score {
  font-size: var(--fg2-theme-fs-body, 14px);
  font-weight: 850;
}

.score-high { color: var(--fg2-theme-ok, #72d6b6); }
.score-mid { color: var(--fg2-theme-warn, #f2c46d); }
.score-low { color: var(--fg2-theme-danger, #ff9aab); }

.date-cell {
  font-size: 12px;
  color: var(--fg2-muted);
  white-space: nowrap;
}

.row-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.row-actions--start {
  justify-content: flex-start;
}

.action-btn {
  height: 28px;
  padding: 0 9px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-theme-r, 6px);
  background: var(--fg2-btn, #102238);
  color: var(--fg2-theme-text-2, #b8cadc);
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.action-btn:hover {
  background: var(--fg2-hover, #16304d);
}

.action-btn--danger {
  color: var(--fg2-theme-danger, #fca5a5);
  border-color: var(--fg2-theme-danger-line, rgba(239, 68, 68, 0.25));
}

.empty-row {
  padding: 36px 16px;
  text-align: center;
  color: var(--fg2-muted);
  font-size: 13px;
}

.load-more {
  display: flex;
  justify-content: center;
  padding: 10px;
}

.title-help {
  color: var(--fg2-muted);
}

.is-spinning :deep(svg) {
  animation: ai-spin 0.9s linear infinite;
}

@keyframes ai-spin {
  to {
    transform: rotate(360deg);
  }
}

.method-body {
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.method-body p {
  margin: 0;
  color: var(--fg2-theme-text-2, #b9c8d8);
  font-size: var(--fg2-theme-fs-body, 12.5px);
  line-height: 1.55;
}

.axis-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.axis-chips span {
  height: 22px;
  padding: 0 8px;
  border-radius: var(--fg2-theme-r, 6px);
  border: 1px solid var(--fg2-field-line, rgba(112, 151, 193, 0.2));
  background: var(--fg2-btn, #11263c);
  color: var(--fg2-theme-text, #dce9f8);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  display: inline-flex;
  align-items: center;
}

.scratch-preview {
  padding: 10px 12px;
  border: 1px solid var(--fg2-line);
  border-radius: 8px;
  background: var(--fg2-field, #091522);
  font-family: var(--fg2-font-mono, monospace);
  font-size: var(--fg2-theme-fs-sub, 11.5px);
  color: var(--fg2-theme-text-2, #c8d7e7);
}

.scratch-line {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  margin-top: 3px;
}

.eval-meta {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 6px 12px;
  padding-top: 10px;
  border-top: 1px solid var(--fg2-line);
  font-size: 12px;
}

.eval-meta span {
  color: var(--fg2-muted);
}

.eval-meta b {
  color: var(--fg2-theme-text, #eaf1f8);
  text-align: right;
}

.panel-error-alert {
  padding: 10px 14px;
  border-radius: 8px;
  background: var(--fg2-theme-danger-bg, rgba(239, 68, 68, 0.15));
  border: 1px solid var(--fg2-theme-danger-line, rgba(239, 68, 68, 0.3));
  color: var(--fg2-theme-danger, #fca5a5);
  font-size: 12px;
  margin-bottom: 12px;
}

@media (max-width: 1200px) {
  .eval-row { grid-template-columns: 30px minmax(0, 1fr) repeat(6, 36px) 48px 44px 132px; gap: 8px; }
}
</style>
