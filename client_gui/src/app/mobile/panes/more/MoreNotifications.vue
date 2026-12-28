<template>
  <div class="mnoti" data-test="mobile-notifications">
    <div class="mnoti-bar">
      <div class="mnoti-seg" role="tablist" :aria-label="t('title')">
        <button
          v-for="name in TABS"
          :key="name"
          type="button"
          role="tab"
          class="mnoti-tab"
          :class="{ 'is-on': tab === name }"
          :aria-selected="tab === name"
          :data-tab="name"
          @click="tab = name"
        >
          {{ t(name) }}<span v-if="name === 'questions' && countLabel(questions.length)" class="mnoti-count" data-test="notification-tab-count">{{ countLabel(questions.length) }}</span>
        </button>
      </div>
      <button
        type="button"
        class="mnoti-refresh"
        :disabled="loading"
        :aria-label="d('refresh')"
        :title="d('refresh')"
        data-test="notification-refresh"
        @click="refreshAll"
      >
        <LineIcon name="restore" />
      </button>
    </div>

    <div class="mnoti-body" role="tabpanel" :aria-busy="loading">
      <p v-if="initial" class="mnoti-note" role="status">{{ d('loading') }}</p>
      <p v-if="tab === 'alerts' ? alertsFailed : questionsFailed" class="mnoti-note is-alert" role="alert">{{ d('load_error') }}</p>

      <template v-if="tab === 'alerts' && !initial">
        <h2 class="mnoti-head">{{ t('section_runs') }}</h2>
        <p v-if="!runRows.length && !alertsFailed" class="mnoti-note">{{ d('empty_runs') }}</p>
        <ul v-if="runRows.length" class="mnoti-list" data-test="notification-runs">
          <li v-for="run in runRows" :key="run.key">
            <button type="button" class="mnoti-row" :disabled="!run.known" data-test="notification-run" :data-phase="run.phase" @click="openFlow(run)">
              <span class="mnoti-icon" :class="phaseTone(run.phase)" aria-hidden="true"><LineIcon :name="phaseIcon(run.phase)" /></span>
              <span class="mnoti-main">
                <strong class="mnoti-title">{{ run.flowName }}</strong>
                <span class="mnoti-meta"><b class="mnoti-project">{{ run.projectName }}</b> · {{ runMeta(run) }}</span>
                <span v-if="run.reason" class="mnoti-meta">{{ run.reason }}</span>
              </span>
            </button>
          </li>
        </ul>

        <h2 class="mnoti-head">{{ t('section_ai') }}</h2>
        <p v-if="!aiRows.length && !alertsFailed" class="mnoti-note">{{ d('empty_ai') }}</p>
        <p v-if="aiTruncated" class="mnoti-note" data-test="notification-truncated">{{ d('truncated', { shown: aiRows.length, total: aiTotal ?? '—' }) }}</p>
        <ul v-if="aiShown.length" class="mnoti-list" data-test="notification-ai-list">
          <li v-for="{ item, ...row } in aiShown" :key="item.run_id">
            <button type="button" class="mnoti-row" :disabled="!row.known" data-test="notification-ai" @click="openFlow(row)">
              <span class="mnoti-icon" :class="AI_TONES[aiNotificationState(item)]" aria-hidden="true"><LineIcon :name="AI_ICONS[aiNotificationState(item)]" /></span>
              <span class="mnoti-main">
                <strong class="mnoti-title">{{ aiNotificationTitle(item) }}</strong>
                <span class="mnoti-meta"><b class="mnoti-project">{{ row.projectName }}</b> · {{ aiNotificationSummary(item) || tk(aiKey(item)) }}</span>
              </span>
              <time v-if="item.finished_at" class="mnoti-time" :datetime="item.finished_at">{{ relativeNotificationTime(item.finished_at, locale) }}</time>
            </button>
          </li>
        </ul>
        <!-- Like the Designer's AI tab: the newest rows first, the rest of what was loaded (up to 50) opens in place. -->
        <button v-if="aiRows.length > AI_SHORT_COUNT" type="button" class="mnoti-more" data-test="notification-ai-more" :aria-expanded="aiExpanded" @click="aiExpanded = !aiExpanded">{{ aiExpanded ? d('show_less') : d('show_more', { count: aiRows.length - AI_SHORT_COUNT }) }}</button>
      </template>

      <template v-if="tab === 'questions' && !initial">
        <p v-if="!questionRows.length && !questionsFailed" class="mnoti-note" data-test="notification-empty-questions">{{ d('empty_questions') }}</p>
        <ul v-if="questionRows.length" class="mnoti-list" data-test="notification-questions">
          <li v-for="row in questionRows" :key="row.key" class="mnoti-qrow">
            <button type="button" class="mnoti-row" :disabled="!row.known" data-test="notification-question" @click="openFlow(row)">
              <span class="mnoti-icon" :class="row.answered ? 'is-ok' : 'is-wait'" aria-hidden="true"><LineIcon :name="row.answered ? 'check-circle' : 'help-circle'" /></span>
              <span class="mnoti-main">
                <strong class="mnoti-title mnoti-clamp"><span class="mnoti-seq">Q{{ row.seq }}</span>{{ ' ' + (row.title || row.body || '') }}</strong>
                <span class="mnoti-meta"><b class="mnoti-project">{{ row.projectName }}</b> · {{ typeLabel(row.type_code) }} · {{ row.flowName }}</span>
              </span>
            </button>
            <span v-if="row.answered" class="mnoti-done" data-test="notification-answered">{{ t('answered') }}</span>
            <button v-else type="button" class="mnoti-answer" :disabled="answering === row.key" data-test="notification-answer" @click="answer(row)">{{ t('answer') }}</button>
            <p v-if="answerFailed === row.key" class="mnoti-note is-alert mnoti-qnote" role="alert">{{ t('answer_failed') }}</p>
          </li>
        </ul>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
// More › Notifications: the running work and AI results the signed-in person started and the open questions they may read,
// over every project, as one screen with two tabs. Each row names its project and opens the Flow's chat in that project;
// a question can be answered here (its Q&A window is full screen on a phone).
// Card merges are card-mode work and are not listed. Reads go through the notification and Q&A parts as they are.
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import LineIcon, { type LineIconName } from '@/components/ui/LineIcon.vue'
import { documentContentRead, documentRead, qaOpenItems, qaRead, type QaOpenItem } from '@/features/document'
import { fetchAccountNotificationFeed, fetchActiveRuns, type AccountNotificationFeed, type AiNotification, type InvokeRun } from '@/features/notifications/notificationApi'
import { aiNotificationState, aiNotificationSummary, aiNotificationTitle, relativeNotificationTime } from '@/features/notifications/notificationAiModel'
import { countLabel } from '@/features/notifications/notificationCounts'
import { useProjectStore, type GroupTreeNode } from '@/features/project'
import { buildExplorerProject, projectNodeId } from '@/features/project/explorer/projectExplorerTree'
import { subscribeProjectEvents } from '@/features/project/projectEvents'
import { installQnaMessages } from '@/features/qna/messages'
import { openQnaWindow } from '@/features/qna/useQnaWindows'
import { useMobileContext } from '../../mobileContext'
import { useMobileMessages } from '../../mobileMessages'

const TABS = ['alerts', 'questions'] as const
/** AI results drawn before "show more" (the Designer's AI tab opens with the same count). */
const AI_SHORT_COUNT = 6

const t = useMobileMessages('notifications', {
  ko: { title: '알림', alerts: '알림', questions: '질의응답', section_runs: '진행 중', section_ai: 'AI 결과', answer: '답하기', answered: '답변 완료', answer_failed: '질문을 열지 못했습니다. 새로고침한 뒤 다시 시도하세요.' },
  en: { title: 'Notifications', alerts: 'Alerts', questions: 'Q&A', section_runs: 'In progress', section_ai: 'AI results', answer: 'Answer', answered: 'Answered', answer_failed: 'Could not open the question. Refresh and try again.' },
  ja: { title: '通知', alerts: '通知', questions: '質疑応答', section_runs: '進行中', section_ai: 'AI の結果', answer: '回答する', answered: '回答済み', answer_failed: '質問を開けませんでした。更新してもう一度お試しください。' },
})

const { t: gt, te: gte, locale } = useI18n({ useScope: 'global' })
installQnaMessages(useI18n({ useScope: 'global' }))
const d = (key: string, params?: Record<string, unknown>) => gt(`gui.designer.top.notifications.${key}`, params ?? {})
const tk = (key: string) => gt(key)

const ctx = useMobileContext()
const projectStore = useProjectStore()
const projectId = computed(() => projectStore.currentProjectId)

interface ProjectTree {
  nodes: readonly GroupTreeNode[]
  flows: ReadonlyMap<string, { groupId: string; name: string }>
}

const tab = ref<(typeof TABS)[number]>('alerts')
/** The Flows of each listed project, by project id: the last tree read of the project that succeeded. */
const trees = shallowRef<ReadonlyMap<string, ProjectTree>>(new Map())
const runs = ref<InvokeRun[]>([])
const feed = ref<AccountNotificationFeed | null>(null)
const questions = ref<QaOpenItem[]>([])
// Questions answered since the last read: shown once more, as done, like the Designer's window (an answered question is no longer open).
const answeredQuestions = ref<QaOpenItem[]>([])
const aiExpanded = ref(false)
const loading = ref(false)
const initial = ref(true)
const alertsFailed = ref(false)
const questionsFailed = ref(false)
const answering = ref<string | null>(null)
const answerFailed = ref<string | null>(null)

let queued = false
// When a project's tree was last read for a Flow it does not have, or could not be read: such a read is not repeated every
// five seconds.
const lastUnknownFlowRead = new Map<string, number>()
const UNKNOWN_FLOW_RETRY_MS = 30_000
let disposed = false

const runRows = computed(() =>
  runs.value.map((run) => {
    const place = placeOf(run.projectId, run.projectName, run.groupId)
    // A run of the project itself (a branch merge) has no Flow: it goes by the project's name.
    return { ...run, ...place, flowName: run.flowTitle || place.flowName || place.projectName }
  }),
)
// Every AI result the notification API returned (up to 50), each with the Flow its document belongs to. The Flow is looked
// up in the full tree (completed and archived Flows included), so a result whose Flow left the default tree still opens its chat.
const aiRows = computed(() =>
  (feed.value?.ai_invoke_runs?.items ?? []).map((item: AiNotification) => ({
    item,
    ...placeOf(item.project_id, item.project_name, flowOfDoc(item.doc_ref)),
  })),
)
const aiShown = computed(() => (aiExpanded.value ? aiRows.value : aiRows.value.slice(0, AI_SHORT_COUNT)))
// Only what the server did not send (more than the 50 it returns) counts as cut; the rest opens with "show more".
const aiTotal = computed(() => feed.value?.ai_invoke_runs?.total)
const aiTruncated = computed(() => !!feed.value?.ai_invoke_runs?.has_more || (aiTotal.value != null && aiTotal.value > aiRows.value.length))
const questionKey = (row: QaOpenItem) => `${row.doc_id}:${row.seq}`
const questionRows = computed(() =>
  [
    ...questions.value.map((row) => ({ row, answered: false })),
    ...answeredQuestions.value.map((row) => ({ row, answered: true })),
  ].map(({ row, answered }) => {
    const place = placeOf(row.project_id, row.project_name, flowOfDoc(row.doc_id))
    return { ...row, ...place, answered, key: questionKey(row), flowName: row.flow_title || place.flowName || place.flowId }
  }),
)

/** A document id is its Flow's id plus the document's own part (`<flow>.<number>-<type>`). */
function flowOfDoc(docId: string | null | undefined): string {
  return docId ? docId.split('.').slice(0, -1).join('.') : ''
}

/** Where a row belongs. `known`: the project's tree has the Flow, so the row can open it. */
function placeOf(namedProjectId: string | null | undefined, namedProject: string | null | undefined, flowId: string) {
  // A Flow id starts with its project's id.
  const projectId = namedProjectId || flowId.split('.')[0]!
  const flow = trees.value.get(projectId)?.flows.get(flowId)
  return {
    projectId,
    projectName: namedProject || projectStore.projectNameOf(projectId) || projectId,
    flowId,
    flowName: flow?.name ?? '',
    known: !!flow,
  }
}
type FlowPlace = ReturnType<typeof placeOf>

const places = (): FlowPlace[] => [...runRows.value, ...aiRows.value, ...questionRows.value]
const listedProjects = () => [...new Set(places().map((row) => row.projectId))].filter(Boolean)
const hasUnknownFlow = (pid: string) => places().some((row) => row.projectId === pid && row.flowId && !row.known)

/** Reads the running work, the AI results and the open questions again, then the trees of the projects they name. */
async function refresh(): Promise<void> {
  if (disposed) return
  if (loading.value) {
    queued = true
    return
  }
  queued = false
  loading.value = true
  const [active, notifications, open] = await Promise.allSettled([fetchActiveRuns(), fetchAccountNotificationFeed(), qaOpenItems(null)])
  if (disposed) return
  // A question answered since the last read is no longer open: keep it once more, marked done (the Designer's window does the same).
  let answered: QaOpenItem[] = []
  if (open.status === 'fulfilled') {
    const current = new Set(open.value.map(questionKey))
    const missing = questions.value.filter((row) => !current.has(questionKey(row)))
    if (missing.length) {
      const threads = await Promise.allSettled([...new Set(missing.map((row) => row.doc_id))].map((docId) => qaRead(docId)))
      if (disposed) return
      answered = missing.filter((row) =>
        threads.some(
          (result) =>
            result.status === 'fulfilled' &&
            result.value.docId === row.doc_id &&
            result.value.items.some((item) => item.seq === row.seq && (item.answerCount > 0 || item.answers.length > 0)),
        ),
      )
    }
  }
  runs.value = active.status === 'fulfilled' ? active.value : []
  feed.value = notifications.status === 'fulfilled' ? notifications.value : null
  questions.value = open.status === 'fulfilled' ? open.value : []
  answeredQuestions.value = answered
  alertsFailed.value = active.status === 'rejected' || notifications.status === 'rejected' || !!feed.value?.degraded_sections?.includes('ai_runs')
  questionsFailed.value = open.status === 'rejected'
  loading.value = false
  initial.value = false
  // Not waited for: a slow or failing tree of one project holds back neither the lists nor the other projects.
  for (const pid of listedProjects()) void syncTree(pid)
  if (queued) await refresh()
}

/**
 * Brings the Flow lookup of one listed project up to date from the project store's cached tree. The cache is dropped only by
 * this session's own Flow changes, so a Flow made in another session is not in it: when a row names a Flow the tree does not
 * have, the tree is read from the server again, at most every 30 seconds per project. `force` (the manual refresh, a tree
 * change event, a stream reconnect) always asks the server.
 */
async function syncTree(pid: string, force = false): Promise<void> {
  const due = Date.now() - (lastUnknownFlowRead.get(pid) ?? -Infinity) >= UNKNOWN_FLOW_RETRY_MS
  const cached = !!projectStore.getCachedGroupTree(pid, true, true)
  if (!force && !cached && !due) return
  const read = await readTree(pid, force)
  if (disposed || (read && (force || !cached || !due || !hasUnknownFlow(pid)))) return
  lastUnknownFlowRead.set(pid, Date.now())
  if (read) await readTree(pid, true)
}

/** Whether the tree could be read; a failed read keeps the last good lookup. */
async function readTree(pid: string, force: boolean): Promise<boolean> {
  try {
    // Full tree: the rows are read apart from the tree and can belong to completed or archived Flows.
    const read = await projectStore.fetchGroupTree(pid, { includeTerminal: true, includeArchived: true, force })
    if (disposed) return true
    // A slow read answers with its own nodes; the cache has the newest ones.
    const nodes = projectStore.getCachedGroupTree(pid, true, true) ?? read
    if (trees.value.get(pid)?.nodes === nodes) return true
    const project = buildExplorerProject(nodes, projectNodeId(pid), pid)
    const flows = new Map(project?.groups.flatMap((group) => group.flows.map((flow) => [flow.id, { groupId: group.id, name: flow.name }] as const)) ?? [])
    trees.value = new Map(trees.value).set(pid, { nodes, flows })
    return true
  } catch {
    return false
  }
}

function refreshAll(): void {
  for (const pid of listedProjects()) void syncTree(pid, true)
  void refresh()
}

// The event stream follows the open project only; the other projects are covered by the five-second read below.
let unsubscribe: (() => void) | undefined
watch(
  projectId,
  (pid) => {
    unsubscribe?.()
    unsubscribe = undefined
    if (!pid) return
    // A tree change event and a reconnect (events may have been missed) read the Flow tree from the server again.
    const treeChanged = () => {
      if (listedProjects().includes(pid)) void syncTree(pid, true)
      void refresh()
    }
    unsubscribe = subscribeProjectEvents(pid, {
      events: ['group_view_refresh', 'ai_invoke_started', 'ai_invoke_finished', 'qna_q_registered', 'qna_answer_registered'],
      event: (frame) => (frame.type === 'group_view_refresh' ? treeChanged() : void refresh()),
      resync: treeChanged,
    })
  },
  { immediate: true },
)

// The lists have no complete event stream: they are read again every five seconds while this screen is open.
const timer = setInterval(() => void refresh(), 5000)
void refresh()

onBeforeUnmount(() => {
  disposed = true
  unsubscribe?.()
  clearInterval(timer)
})

// The row's project becomes the open one first, as Home's "continue" does, so the chat and the Flow list agree.
function openFlow(row: FlowPlace): void {
  const flow = trees.value.get(row.projectId)?.flows.get(row.flowId)
  if (!flow) return
  const { projectId: pid, flowId, flowName } = row
  if (pid !== projectId.value) projectStore.openRecentProject({ id: pid, name: row.projectName })
  projectStore.recordRecentFlow({ id: flowId, name: flowName, projectId: pid, groupId: flow.groupId })
  ctx.openFlow({ projectId: pid, moduleId: flow.groupId, flowId, flowName })
}

// A question is answered in its Q&A window, opened for the question's document as the Designer's row does.
async function answer(row: (typeof questionRows.value)[number]): Promise<void> {
  if (answering.value) return
  answering.value = row.key
  answerFailed.value = null
  try {
    const [thread, content, meta] = await Promise.allSettled([qaRead(row.doc_id), documentContentRead(row.doc_id), documentRead(row.doc_id)])
    if (thread.status !== 'fulfilled') throw new Error('thread')
    const item = thread.value.items.find((entry) => entry.seq === row.seq)
    if (!item) throw new Error('item')
    const title = meta.status === 'fulfilled' ? meta.value.title || row.doc_id : row.doc_id
    const body = content.status === 'fulfilled' ? content.value : null
    // Built as a value first, as the Designer's NotificationQuestionDocument does: the card line carries the same
    // fields as there, which QnaTargetLine does not declare, so casting the literal fails vue-tsc (TS2352).
    const target = {
      projectId: row.projectId,
      flowId: row.flowId,
      docId: row.doc_id,
      cardDocuments: [
        {
          slot: 'notification',
          docId: row.doc_id,
          docType: row.type_code ?? null,
          author: null,
          title,
          status: null,
          docReviewStatus: null,
          hasBody: !!body && body.missing === false && !!body.content.trim(),
          bodyState: body?.reason ?? null,
        },
      ],
      readOnly: null,
      title,
    }
    openQnaWindow(target, item.id, null, { flowName: row.flowName, projectName: row.projectName })
  } catch {
    answerFailed.value = row.key
  } finally {
    answering.value = null
  }
}

const AI_ICONS: Record<string, LineIconName> = { success: 'check-circle', failure: 'x-circle', stopped: 'stop-circle', unknown: 'help-circle' }
const AI_TONES: Record<string, string> = { success: 'is-ok', failure: 'is-fail', stopped: 'is-wait', unknown: '' }
const aiKey = (item: AiNotification) => `gui.notification_ai.${aiNotificationState(item)}`

function label(group: 'phases' | 'modes', value: string): string {
  const key = `gui.designer.top.notifications.${group}.${value}`
  return gte(key) ? gt(key) : gt(`gui.designer.top.notifications.${group}.unknown`)
}

function runMeta(run: InvokeRun): string {
  const parts = [label('phases', run.phase)]
  if (run.mode === 'continuous' || run.target > 1) parts.push(`${run.reached} / ${run.target || '—'}`)
  parts.push(`${label('modes', run.mode)} · ${run.provider || '—'}`)
  return parts.join(' · ')
}

function phaseTone(phase: string): string {
  if (phase === 'running' || phase === 'starting') return 'is-run'
  if (['queued', 'queued_capacity', 'retrieving', 'settling', 'paused', 'pause_requested'].includes(phase)) return 'is-wait'
  return phase === 'cancelling' ? 'is-fail' : ''
}

function phaseIcon(phase: string): LineIconName {
  if (phase === 'running' || phase === 'starting' || phase === 'retrieving' || phase === 'settling') return 'loader'
  if (phase === 'paused' || phase === 'pause_requested') return 'pause-circle'
  if (phase === 'cancelling') return 'stop-circle'
  if (phase === 'queued' || phase === 'queued_capacity') return 'play'
  return 'help-circle'
}

function typeLabel(code: string): string {
  const key = `gui.document_window.types.${code?.toUpperCase()}`
  return gte(key) ? gt(key) : gt('gui.document_window.types.other')
}
</script>

<style scoped>
.mnoti {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.mnoti-bar {
  flex: none;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px;
  border-bottom: 1px solid var(--fg2-line);
}

.mnoti-seg {
  flex: 1;
  min-width: 0;
  display: flex;
  gap: 2px;
  padding: 2px;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface-flat);
}

/* PC-like sizes with 44px ::after touch areas; the touching tabs grow up and down only. */
.mnoti-tab {
  position: relative;
  flex: 1 1 0;
  min-width: 0;
  min-height: 32px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 0 8px;
  border: 0;
  border-radius: var(--fg2-control-radius-sm);
  background: transparent;
  color: var(--fg2-muted);
  font: inherit;
  font-size: var(--fg2-fs-body);
  cursor: pointer;
}

.mnoti-tab::after {
  content: '';
  position: absolute;
  inset: -6px 0;
}

.mnoti-tab.is-on {
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font-weight: 700;
}

.mnoti-count {
  padding: 0 6px;
  border-radius: 9px;
  background: var(--fg2-status-warning-bg);
  color: var(--fg2-status-warning-fg);
  font-size: var(--fg2-fs-xs);
  font-weight: 700;
  line-height: 18px;
}

.mnoti-refresh {
  position: relative;
  flex: none;
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: var(--fg2-control-radius);
  background: transparent;
  color: var(--fg2-text);
  cursor: pointer;
}

.mnoti-refresh::after {
  content: '';
  position: absolute;
  inset: -6px;
}

.mnoti-refresh:disabled {
  opacity: 0.45;
  cursor: default;
}

.mnoti-refresh :deep(svg) {
  width: 20px;
  height: 20px;
}

.mnoti-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 8px 12px 16px;
}

.mnoti-head {
  margin: 12px 0 6px;
  color: var(--fg2-muted);
  font-size: var(--fg2-fs-sub);
  font-weight: 700;
}

.mnoti-note {
  margin: 8px 4px;
  color: var(--fg2-muted);
  font-size: var(--fg2-fs-sub);
}

.mnoti-note.is-alert {
  color: var(--fg2-status-danger-fg);
}

.mnoti-list {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 6px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.mnoti-row {
  width: 100%;
  min-height: 56px;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface);
  color: var(--fg2-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.mnoti-row:disabled {
  cursor: default;
}

.mnoti-icon {
  flex: none;
  width: 32px;
  height: 32px;
  display: grid;
  place-items: center;
  border-radius: 9px;
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-muted);
}

.mnoti-icon :deep(svg) {
  width: 16px;
  height: 16px;
}

.mnoti-icon.is-ok {
  color: var(--fg2-status-success-fg);
}

.mnoti-icon.is-run {
  color: var(--fg2-status-info-fg);
}

.mnoti-icon.is-wait {
  color: var(--fg2-status-warning-fg);
}

.mnoti-icon.is-fail {
  color: var(--fg2-status-danger-fg);
}

.mnoti-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.mnoti-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fg2-fs-body);
  font-weight: 650;
}

.mnoti-clamp {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  white-space: normal;
  overflow-wrap: anywhere;
}

.mnoti-seq {
  color: var(--fg2-status-warning-fg);
}

.mnoti-meta {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--fg2-muted);
  font-size: var(--fg2-fs-sub);
}

.mnoti-project {
  color: var(--fg2-text-2);
  font-weight: 700;
}

.mnoti-time {
  flex: none;
  color: var(--fg2-muted);
  font-size: var(--fg2-fs-xs);
  white-space: nowrap;
}

.mnoti-more {
  position: relative;
  width: 100%;
  min-height: 36px;
  margin-top: 6px;
  border: 1px solid var(--fg2-line);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-control-surface-flat);
  color: var(--fg2-text);
  font: inherit;
  font-size: var(--fg2-fs-body);
  cursor: pointer;
}

.mnoti-more::after,
.mnoti-answer::after {
  content: '';
  position: absolute;
  inset: -5px -1px; /* 1px border: 44px high */
}

.mnoti-qrow {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 6px;
  align-items: stretch;
}

.mnoti-qnote {
  grid-column: 1 / -1;
  margin: 0 4px;
}

.mnoti-answer {
  position: relative;
  min-width: 64px;
  min-height: 36px;
  padding: 0 14px;
  align-self: center;
  border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-control-radius);
  background: var(--fg2-status-info-bg);
  color: var(--fg2-status-info-fg);
  font: inherit;
  font-size: var(--fg2-fs-body);
  font-weight: 700;
  cursor: pointer;
}

.mnoti-done {
  align-self: center;
  padding: 0 4px;
  color: var(--fg2-status-success-fg);
  font-size: var(--fg2-fs-sub);
  font-weight: 700;
  white-space: nowrap;
}

.mnoti-answer:disabled {
  opacity: 0.45;
  cursor: default;
}

.mnoti-tab:focus-visible,
.mnoti-refresh:focus-visible,
.mnoti-more:focus-visible,
.mnoti-row:focus-visible,
.mnoti-answer:focus-visible {
  outline: 2px solid var(--fg2-focus);
  outline-offset: -2px;
}
</style>
