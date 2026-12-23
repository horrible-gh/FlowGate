<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="tools" />
    </template>

    <section class="fgs-panel" data-panel="system-tools">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="download" size="lg" /></span>
        <div class="fgs-ptitle"><h2>{{ t(k('title')) }}</h2></div>
      </div>

      <div class="fgs-panel-body">
        <div v-if="!view && !loadError" class="fgs-rows"><div class="fgs-row"><LoadingState inline size="sm" :label="t('gui.common.loading')" /></div></div>
        <div v-else-if="!view" class="fgs-rows">
          <div class="fgs-row">
            <ErrorState compact :title="t(k('load_failed'))" :message="errorText(loadError)" data-testid="tools-load-error">
              <template #action>
                <Button variant="secondary" @click="load">{{ t(k('retry')) }}</Button>
              </template>
            </ErrorState>
          </div>
        </div>
        <template v-else>
          <div v-if="view.startup_errors.length" class="fgs-note warn tx-top" role="alert" data-testid="tools-startup-errors">{{ startupText }}</div>
          <div v-if="loadError" class="fgs-note bad tx-top" role="alert" data-testid="tools-refresh-error">
            <span>{{ t(k('load_failed')) }} {{ errorText(loadError) }}</span>
            <button type="button" class="fgs-btn sm" @click="load">{{ t(k('retry')) }}</button>
          </div>

          <div v-for="group in groups" :key="group.key" class="fgs-sec" :data-group="group.key">
            <div class="fgs-sec-head"><h3>{{ t(k(`groups.${group.key}`)) }}</h3></div>
            <div v-if="group.key === 'ai'" class="tx-notes">
              <p class="fgs-hintline" data-testid="tools-permission-note">{{ t(k('permission_note')) }}</p>
              <p v-if="view.in_container" class="fgs-hintline" data-testid="tools-container-note">{{ t(k('container_note')) }}</p>
            </div>
            <div class="fgs-table-wrap tx-wrap">
              <table class="fgs-t tx-table">
                <thead>
                  <tr>
                    <th>{{ t(k('cols.tool')) }}</th>
                    <th>{{ t(k('cols.state')) }}</th>
                    <th>{{ t(k('cols.version')) }}</th>
                    <th>{{ t(k('cols.path')) }}</th>
                    <th class="r"></th>
                  </tr>
                </thead>
                <tbody v-for="line in group.lines" :key="line.row.tool" :data-tool="line.row.tool">
                  <tr>
                    <td><strong>{{ line.name }}</strong></td>
                    <td><span class="fgs-state" :class="line.chip.tone" data-testid="tool-state">{{ line.chip.text }}</span></td>
                    <td data-testid="tool-version">{{ line.row.version ?? '' }}</td>
                    <td>
                      <span v-if="line.row.path" class="fgs-mono" data-testid="tool-path">{{ line.row.path }}</span>
                      <span v-if="line.origin" class="fgs-muted" data-testid="tool-origin"> · {{ line.origin }}</span>
                    </td>
                    <td class="r">
                      <span class="tx-actions">
                        <button v-if="line.active" type="button" class="fgs-btn sm ghost" :disabled="!job?.cancellable || busy" data-testid="tool-cancel" @click="cancel(line.row.tool)">{{ t(k('cancel')) }}</button>
                        <template v-if="!line.item">
                          <button v-if="line.installs" type="button" class="fgs-btn sm pri" :disabled="locked" data-testid="tool-install" @click="install(line.row.tool)">
                            {{ t(k(line.row.state === 'failed' ? 'reinstall' : 'install')) }}
                          </button>
                          <button v-if="line.byHand" type="button" class="fgs-btn sm" :disabled="locked" data-testid="tool-recheck" @click="recheck">{{ t(k('recheck')) }}</button>
                          <button v-if="line.testable" type="button" class="fgs-btn sm" :disabled="locked || !line.row.provider || tests[line.row.tool]?.status === 'testing'" data-testid="tool-test" @click="testConnection(line.row)">
                            {{ t(k('connection_test')) }}
                          </button>
                          <Dropdown v-if="line.row.state === 'installed'">
                            <template #trigger="{ toggle, triggerAttrs }">
                              <button type="button" class="fgs-iconbtn" :aria-haspopup="triggerAttrs['aria-haspopup']" :aria-expanded="triggerAttrs['aria-expanded'] === 'true'" :disabled="locked" :aria-label="t(k('more'), { tool: line.name })" data-testid="tool-more" @click="toggle">
                                <SettingsIcon name="more" size="sm" />
                              </button>
                            </template>
                            <template #default="{ close }">
                              <button v-if="line.row.update_version" type="button" role="menuitem" class="tx-menu-item" :disabled="locked" data-testid="tool-update" @click="close(); install(line.row.tool)">
                                {{ t(k('update')) }}<small>{{ line.row.update_version }}</small>
                              </button>
                              <button type="button" role="menuitem" class="tx-menu-item" :disabled="locked" data-testid="tool-reinstall" @click="close(); install(line.row.tool, true)">{{ t(k('reinstall')) }}</button>
                              <button type="button" role="menuitem" class="tx-menu-item danger" :disabled="locked || !line.row.can_remove" :title="line.row.can_remove ? undefined : errorText('needed_by_ai_tools')" data-testid="tool-remove" @click="close(); removing = line.row.tool">
                                {{ t(k('remove')) }}
                              </button>
                            </template>
                          </Dropdown>
                        </template>
                      </span>
                    </td>
                  </tr>
                  <tr v-if="line.item" data-testid="tool-progress">
                    <td colspan="5">
                      <div v-if="line.item.total" class="tx-bytes">{{ t(k('progress'), { received: formatBytes(line.item.received ?? 0), total: formatBytes(line.item.total) }) }}</div>
                      <div v-if="line.item.total" class="tx-prog"><i :style="{ width: `${percentOf(line.item)}%` }"></i></div>
                      <div class="tx-steps">
                        <span v-for="step in stepsOf(line.item)" :key="step.stage" :class="step.mark">{{ step.mark === 'done' ? '✓ ' : '' }}{{ t(k(`stage.${step.stage}`)) }}</span>
                      </div>
                    </td>
                  </tr>
                  <tr v-if="line.error || line.log.length">
                    <td colspan="5">
                      <div class="tx-line">
                        <span v-if="line.error" class="fgs-error" role="alert" data-testid="tool-error">{{ line.error }}</span>
                        <button v-if="line.log.length" type="button" class="fgs-link" :aria-expanded="openLog === line.row.tool" data-testid="tool-details" @click="openLog = openLog === line.row.tool ? null : line.row.tool">{{ t(k('details')) }}</button>
                      </div>
                      <pre v-if="line.log.length && openLog === line.row.tool" class="tx-log" data-testid="tool-log">{{ line.log.join('\n') }}</pre>
                    </td>
                  </tr>
                  <template v-if="!line.item">
                    <tr v-if="line.byHand" data-testid="tool-by-hand">
                      <td colspan="5">
                        <div v-if="line.row.manual_command" class="tx-line">
                          <code class="fgs-mono" data-testid="tool-manual-command">{{ line.row.manual_command }}</code>
                          <CopyButton v-bind="copyWords" :text="line.row.manual_command" />
                        </div>
                        <span v-else class="fgs-muted">{{ t(k('git_manual')) }}</span>
                      </td>
                    </tr>
                    <tr v-if="line.row.login_command" data-testid="tool-login">
                      <td colspan="5">
                        <div class="tx-line">
                          <code class="fgs-mono" data-testid="tool-login-command">{{ line.row.login_command }}</code>
                          <CopyButton v-bind="copyWords" :text="line.row.login_command" />
                          <span class="fgs-muted">{{ t(k('login.account')) }}</span>
                        </div>
                      </td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
          </div>
        </template>
      </div>
    </section>

    <ConfirmDialog
      :open="removing !== null"
      danger
      :title="t(k('remove_title'), { tool: removing ? nameOf(removing) : '' })"
      :confirm-label="t(k('remove'))"
      :cancel-label="t('gui.common.cancel')"
      @confirm="remove"
      @cancel="removing = null"
    />
  </SettingsShell>
</template>

<script setup lang="ts">
// System › Tool installation: installs, updates, reinstalls and deletes Git, Node.js, Claude and Codex on the server,
// and tests the connection of the AI CLIs. The server runs one install at a time and goes on when the page closes;
// this screen follows the running one, also one started elsewhere. Whether a CLI is logged in is known only from a
// connection test, so nothing is claimed about the login before one ran.
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import CopyButton from '@/components/ui/CopyButton.vue'
import Dropdown from '@/components/ui/Dropdown.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import { probeSystemAi } from '@/features/ai'
import { formatBytes } from '@/features/conversation/voice/messages'
import SettingsIcon from '../SettingsIcon.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSystemNav } from '../components/systemNav'
import {
  TOOLS_POLL_MS,
  cancelToolInstall,
  fetchToolInstall,
  fetchTools,
  removeTool,
  startToolInstall,
  toolsErrorCode,
  type ToolInstall,
  type ToolInstallItem,
  type ToolName,
  type ToolRow,
  type ToolStage,
  type ToolsView,
} from '../systemToolsApi'

type Tone = 'ok' | 'warn' | 'bad' | 'off' | 'info'
interface ConnectionTest {
  status: 'testing' | 'connected' | 'required' | 'unknown' | 'failed'
  /** Why it did not pass. */
  reason: string
}

const GROUPS: ReadonlyArray<{ key: 'required' | 'ai'; tools: readonly ToolName[] }> = [
  { key: 'required', tools: ['git'] },
  { key: 'ai', tools: ['node', 'claude', 'codex', 'gemini'] },
]
const TEST_TONES: Record<ConnectionTest['status'], Tone> = { testing: 'info', connected: 'ok', required: 'warn', unknown: 'off', failed: 'bad' }
const ARCHIVE_STAGES: readonly ToolStage[] = ['waiting', 'download', 'verify', 'extract', 'test', 'done']
const PACKAGE_STAGES: readonly ToolStage[] = ['waiting', 'install', 'test', 'done']
const OUTPUT_CHARS = 160

const { t, te } = useI18n({ useScope: 'global' })
const systemNav = useSystemNav()
const k = (key: string) => `gui.settings.tools.${key}`

const view = ref<ToolsView | null>(null)
const loadError = ref<string | null>(null)
const job = ref<ToolInstall | null>(null)
const busy = ref(false)
const refused = ref<{ tool: ToolName; code: string } | null>(null)
const tests = reactive<Partial<Record<ToolName, ConnectionTest>>>({})
const removing = ref<ToolName | null>(null)
const openLog = ref<ToolName | null>(null)

const installing = computed(() => job.value?.state === 'running')
/** One change at a time: every other tool waits for the running install. */
const locked = computed(() => installing.value || busy.value)
const copyWords = computed(() => ({ label: t(k('copy')), doneLabel: t(k('copied')), failedLabel: t(k('copy_failed')) }))

const nameOf = (tool: ToolName) => t(k(`names.${tool}`))
const errorText = (code: string | null) => t(k(code && te(k(`errors.${code}`)) ? `errors.${code}` : 'errors.failed'))
const startupText = computed(() => t(k('startup_failed'), {
  steps: (view.value?.startup_errors ?? []).map((code) => (te(k(`startup.${code}`)) ? t(k(`startup.${code}`)) : code)).join(', '),
}))

// ── What one tool shows ────────────────────────────────────────────────────────────────
const isLive = (item: ToolInstallItem) => item.state === 'waiting' || item.state === 'running'

function chipOf(row: ToolRow, item: ToolInstallItem | null, testable: boolean): { tone: Tone; text: string } {
  if (item) return { tone: 'info', text: t(k('state.installing')) }
  if (row.tool === 'gemini') return row.state === 'system' ? { tone: 'ok', text: t(k('state.present')) } : { tone: 'off', text: t(k('state.manual')) }
  if (testable) {
    const status = tests[row.tool]?.status ?? 'unknown'
    return { tone: TEST_TONES[status], text: t(k(`login.${status}`)) }
  }
  if (row.state === 'failed') return { tone: 'bad', text: t(k('state.failed')) }
  if (row.state === 'missing' || row.state === 'manual') return { tone: 'off', text: t(k(row.skipped ? 'state.skipped' : 'state.missing')) }
  return { tone: 'ok', text: t(k(`state.${row.state}`)) }
}

function lineOf(row: ToolRow) {
  const inJob = job.value?.items.find((item) => item.tool === row.tool) ?? null
  const item = installing.value && inJob && isLive(inJob) ? inJob : null
  const usable = row.state === 'installed' || row.state === 'system'
  const testable = usable && (row.tool === 'claude' || row.tool === 'codex')
  const absent = row.state === 'missing' || row.state === 'failed'
  const blocked = absent && !row.can_install
  const reasons = [
    refused.value?.tool === row.tool ? errorText(refused.value.code) : '',
    item ? '' : row.error ? errorText(row.error) : blocked && row.tool !== 'git' ? errorText('unsupported_platform') : '',
    testable ? tests[row.tool]?.reason ?? '' : '',
  ]
  const origin = testable
    ? [row.state === 'system' ? t(k('state.system')) : '', row.provider ? '' : t(k('login.no_provider'))]
    : []
  return {
    row,
    item,
    testable,
    name: nameOf(row.tool),
    chip: chipOf(row, item, testable),
    origin: origin.filter(Boolean).join(' · '),
    /** The tool the job is at: the one line that offers Cancel. */
    active: !!item && job.value?.items.find(isLive) === inJob,
    installs: absent && row.can_install,
    byHand: blocked && row.tool === 'git',
    error: reasons.filter(Boolean).join(' '),
    log: row.error && !item ? inJob?.log_tail ?? [] : [],
  }
}

const groups = computed(() => GROUPS.map(({ key, tools }) => ({
  key,
  lines: tools.flatMap((tool) => view.value?.tools.filter((row) => row.tool === tool) ?? []).map(lineOf),
})))

/** An archive is downloaded and unpacked; npm and the package manager only install. */
function stepsOf(item: ToolInstallItem): { stage: ToolStage; mark: '' | 'done' | 'now' }[] {
  const stages = item.tool === 'node' || item.total ? ARCHIVE_STAGES : PACKAGE_STAGES
  const at = stages.indexOf(item.stage)
  return stages.map((stage, index) => ({ stage, mark: index < at ? 'done' : index === at ? 'now' : '' }))
}

const percentOf = (item: ToolInstallItem) => Math.min(100, Math.floor(((item.received ?? 0) / (item.total || 1)) * 100))

// ── Reading and following ──────────────────────────────────────────────────────────────
let disposed = false
let reads = 0
let timer: ReturnType<typeof setTimeout> | null = null

function follow(id: string): void {
  if (timer) clearTimeout(timer)
  timer = disposed ? null : setTimeout(() => { void poll(id) }, TOOLS_POLL_MS)
}

async function load(): Promise<void> {
  const read = ++reads
  try {
    const next = await fetchTools()
    if (disposed || read !== reads) return
    view.value = next
    job.value = next.install
    loadError.value = null
  } catch (error) {
    if (disposed || read !== reads) return
    loadError.value = toolsErrorCode(error)
  }
  if (job.value?.state === 'running') follow(job.value.id)
}

async function poll(id: string): Promise<void> {
  const live = job.value?.items.filter(isLive).length
  try {
    const next = await fetchToolInstall(id)
    if (disposed || job.value?.id !== id) return
    job.value = next
    // A tool that ended has a new state, version and path in the list.
    if (next.state === 'running' && next.items.filter(isLive).length === live) follow(id)
    else {
      if (next.state !== 'running') refused.value = null
      await load()
    }
  } catch (error) {
    if (disposed || job.value?.id !== id) return
    if (toolsErrorCode(error) === 'install_not_found') await load()
    else follow(id)                     // the server may be restarting: it then reports the install as interrupted
  }
}

// ── Actions ────────────────────────────────────────────────────────────────────────────
async function change(tool: ToolName, work: () => Promise<void>): Promise<void> {
  if (busy.value) return
  busy.value = true
  refused.value = null
  try {
    await work()
  } catch (error) {
    refused.value = { tool, code: toolsErrorCode(error) }
    await load()                        // e.g. an install another person started
  } finally {
    busy.value = false
  }
}

const install = (tool: ToolName, reinstall = false) => change(tool, async () => {
  const started = await startToolInstall(tool, reinstall)
  for (const item of started.items) delete tests[item.tool]
  openLog.value = null
  reads += 1                            // a list read before the start no longer counts
  job.value = started
  if (started.state === 'running') follow(started.id)
  else await load()
})

const cancel = (tool: ToolName) => change(tool, async () => {
  const id = job.value?.id
  if (!id) return
  const next = await cancelToolInstall(id)
  if (job.value?.id === id && job.value.state === 'running') job.value = next
})

async function remove(): Promise<void> {
  const tool = removing.value
  removing.value = null
  if (!tool) return
  await change(tool, async () => {
    await removeTool(tool)
    delete tests[tool]
    await load()
  })
}

async function recheck(): Promise<void> {
  busy.value = true
  refused.value = null
  try { await load() } finally { busy.value = false }
}

async function testConnection(row: ToolRow): Promise<void> {
  if (!row.provider) return
  tests[row.tool] = { status: 'testing', reason: '' }
  const started = tests[row.tool]
  const result = await runTest(row.provider)
  // A reinstall or a deletion meanwhile dropped this test.
  if (tests[row.tool] === started) tests[row.tool] = result
}

async function runTest(provider: NonNullable<ToolRow['provider']>): Promise<ConnectionTest> {
  try {
    const result = await probeSystemAi({ ...provider, enabled: true })
    if (result.status === 'ok') return { status: 'connected', reason: '' }
    if (result.status === 'login_required') return { status: 'required', reason: '' }
    // Still running when the server stopped it: it started, but nothing says that the AI answers.
    if (result.status === 'launched') return { status: 'unknown', reason: t(k('test_error.no_answer_in_time')) }
    const key = k(`test_error.${result.reason}`)
    const output = (result.stderr_tail ?? '').trim().slice(-OUTPUT_CHARS)
    return { status: 'failed', reason: [t(te(key) ? key : k('test_error.failed')), output].filter(Boolean).join(' ') }
  } catch (error) {
    return { status: 'failed', reason: error instanceof Error ? error.message : t(k('test_error.failed')) }
  }
}

onMounted(() => { void load() })

onBeforeUnmount(() => {
  disposed = true
  if (timer) clearTimeout(timer)
})
</script>

<style scoped>
.tx-top {
  margin-bottom: 16px;
}

/* One tool is one group of lines: a border only between the tools. */
.tx-table td {
  border-bottom: 0;
}

.tx-table tbody + tbody > tr:first-child > td {
  border-top: 1px solid #22384f;
}

.tx-notes {
  margin: 0 0 10px;
}

.tx-notes p {
  margin: 0;
}

.tx-actions,
.tx-line {
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.tx-bytes {
  font-size: 12px;
  color: #90a7bf;
}

.tx-prog {
  height: 6px;
  margin-top: 6px;
  border-radius: 3px;
  background: #22384f;
  overflow: hidden;
}

.tx-prog i {
  display: block;
  height: 100%;
  background: #2b9af5;
  transition: width 0.3s;
}

.tx-steps {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 8px;
  font-size: 12px;
  color: #6f86a0;
}

.tx-steps .done {
  color: #74e1c5;
}

.tx-steps .now {
  color: #d6e8fb;
  font-weight: 700;
}

.tx-log {
  max-height: 260px;
  margin: 8px 0 0;
  padding: 10px;
  overflow: auto;
  border-radius: 8px;
  background: #08131f;
  color: #d5e3f2;
  font-size: 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.tx-menu-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 10px;
  border: 0;
  border-radius: 6px;
  background: none;
  color: #dce7f3;
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
}

.tx-menu-item small {
  margin-left: auto;
  color: var(--fg2-muted);
}

.tx-menu-item:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.06);
}

.tx-menu-item:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.tx-menu-item.danger {
  color: #ffb4b9;
}

/* Too narrow for five columns: a tool becomes a small block. Name, state, version and buttons share the first line,
   the path and the login command get lines of their own, so nothing has to be scrolled sideways. */
.tx-wrap {
  container-type: inline-size;
}

@container (max-width: 680px) {
  .tx-table,
  .tx-table tbody {
    display: block;
  }

  .tx-table thead,
  .tx-table td:empty {
    display: none;
  }

  .tx-table tr {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 12px;
    padding: 12px 14px;
  }

  .tx-table tr + tr {
    padding-top: 0;
  }

  .tx-table td {
    min-width: 0;
    padding: 0;
  }

  .tx-table td:nth-child(4),
  .tx-table td[colspan] {
    order: 1;
    flex: 0 0 100%;
  }

  .tx-table td.r {
    margin-left: auto;
  }

  .tx-table tbody + tbody {
    border-top: 1px solid #22384f;
  }

  .tx-table tbody + tbody > tr:first-child > td {
    border-top: 0;
  }
}
</style>
