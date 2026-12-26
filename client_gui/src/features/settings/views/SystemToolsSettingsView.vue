<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="tools" />
    </template>

    <section class="fgs-panel tx-panel" data-panel="system-tools">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="download" size="lg" /></span>
        <div class="fgs-ptitle"><h2>{{ t(k('title')) }}</h2></div>
      </div>

      <div class="fgs-panel-body">
        <div v-if="!view && !loadError" class="fgs-rows"><div class="fgs-row"><LoadingState inline size="sm" :label="t('gui.common.loading')" /></div></div>
        <div v-else-if="!view" class="fgs-rows">
          <div class="fgs-row">
            <ErrorState compact :title="t(k('load_failed'))" :message="toolErrorText(loadError)" data-testid="tools-load-error">
              <template #action>
                <Button variant="secondary" @click="load()">{{ t(k('retry')) }}</Button>
              </template>
            </ErrorState>
          </div>
        </div>
        <template v-else>
          <div v-if="view.startup_errors.length" class="fgs-note warn tx-top" role="alert" data-testid="tools-startup-errors">{{ startupText }}</div>
          <div v-if="loadError" class="fgs-note bad tx-top" role="alert" data-testid="tools-refresh-error">
            <span>{{ t(k('load_failed')) }} {{ toolErrorText(loadError) }}</span>
            <button type="button" class="fgs-btn sm" @click="load()">{{ t(k('retry')) }}</button>
          </div>

          <div class="tx-list">
            <div v-for="line in lines" :key="line.row.tool" class="tx-item" :class="{ 'is-open': line.open }" :data-tool="line.row.tool">
              <div class="tx-row" :class="{ opens: line.opens }">
                <component :is="line.opens ? 'button' : 'div'" class="tx-name" v-bind="line.opens ? { type: 'button', 'aria-expanded': line.open, 'data-testid': 'tool-toggle' } : {}" @click="toggle(line)">
                  <SettingsIcon v-if="line.opens" name="chev" size="sm" class="tx-chev" />
                  <span v-else></span>
                  <strong>{{ line.name }}</strong>
                  <span class="tx-version" data-testid="tool-version">{{ line.version }}</span>
                </component>
                <span class="fgs-state tx-state" :class="line.chip.tone" data-testid="tool-state">{{ line.chip.text }}</span>
                <span class="tx-act">
                  <button v-if="line.button === 'cancel'" type="button" class="fgs-btn sm ghost" :disabled="!job?.cancellable || busy" data-testid="tool-cancel" @click="cancel(line.row.tool)">{{ t(k('cancel')) }}</button>
                  <button v-else-if="line.button === 'install'" type="button" class="fgs-btn sm pri" :disabled="locked" data-testid="tool-install" @click="install(line.row.tool)">
                    {{ t(k(line.failed ? 'reinstall' : 'install')) }}
                  </button>
                  <button v-else-if="line.button === 'guide'" type="button" class="fgs-btn sm" :aria-expanded="guideTool === line.row.tool" data-testid="tool-guide" @click="toggleGuide(line.row.tool)">{{ t(k('guide.open')) }}</button>
                  <template v-else-if="line.login">
                    <button v-if="line.button === 'show'" type="button" class="fgs-btn sm ghost" data-testid="tool-show-login" @click="showToolLogin(line.login)">{{ t(k('login.show')) }}</button>
                    <button v-else-if="line.button === 'login'" type="button" class="fgs-btn sm pri" :disabled="locked" data-testid="tool-login" @click="startToolLogin(line.login, line.row.provider ?? null)">{{ t(k('login.start')) }}</button>
                    <button v-else type="button" class="fgs-btn sm" :disabled="locked || !line.row.provider || connectionTests[line.login]?.status === 'testing'" data-testid="tool-test" @click="test(line.login, line.row)">{{ t(k('connection_test')) }}</button>
                  </template>
                </span>
              </div>
              <div v-if="line.percent !== null" class="tx-bar" data-testid="tool-progress"><i :style="{ width: `${line.percent}%` }"></i></div>

              <div v-if="line.open || line.problem || line.unregistered" class="tx-more">
                <p v-if="line.unregistered" class="tx-line fgs-muted" data-testid="tool-unregistered">{{ t(k('no_provider')) }}</p>
                <dl v-if="line.open || line.problem" class="tx-kv">
                  <template v-if="line.problem">
                    <dt :class="{ 'tx-unseen': !line.open }">{{ t(k('error')) }}</dt>
                    <dd>
                      <span v-if="line.error" class="fgs-error" role="alert" data-testid="tool-error">{{ line.error }}</span>
                      <button v-if="line.log.length" type="button" class="fgs-link" :aria-expanded="openLog === line.row.tool" data-testid="tool-details" @click="openLog = openLog === line.row.tool ? null : line.row.tool">{{ t(k('details')) }}</button>
                      <small v-if="line.output"><code class="fgs-mono" data-testid="tool-output">{{ line.output }}</code></small>
                      <pre v-if="line.log.length && openLog === line.row.tool" class="tx-log" data-testid="tool-log">{{ line.log.join('\n') }}</pre>
                    </dd>
                  </template>
                  <template v-if="line.open">
                    <dt>{{ t(k('path')) }}</dt>
                    <dd><code class="fgs-mono" data-testid="tool-path">{{ line.row.path }}</code></dd>
                    <template v-if="line.login">
                      <dt>{{ t(k('permission')) }}</dt>
                      <dd data-testid="tool-permission">{{ t(k('permission_note')) }}</dd>
                    </template>
                  </template>
                </dl>
                <div v-if="line.open && (line.offersLogin || line.managed)" class="tx-foot">
                  <button v-if="line.login && line.offersLogin" type="button" class="fgs-btn sm" :disabled="locked" data-testid="tool-login" @click="startToolLogin(line.login, line.row.provider ?? null)">{{ t(k('login.start')) }}</button>
                  <template v-if="line.managed">
                    <button v-if="line.row.update_version" type="button" class="fgs-btn sm" :disabled="locked" data-testid="tool-update" @click="install(line.row.tool)">{{ t(k('update')) }} {{ line.row.update_version }}</button>
                    <button type="button" class="fgs-btn sm" :disabled="locked" data-testid="tool-reinstall" @click="install(line.row.tool, true)">{{ t(k('reinstall')) }}</button>
                    <button type="button" class="fgs-btn sm danger" :disabled="locked || !line.row.can_remove" :title="line.row.can_remove ? undefined : toolErrorText('needed_by_ai_tools')" data-testid="tool-remove" @click="removing = line.row.tool">{{ t(k('remove')) }}</button>
                  </template>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>
    </section>

    <ToolGuideWindow v-if="guideRow?.guide" :key="guideRow.tool" :tool="guideRow.tool" :guide="guideRow.guide" :checking="busy" @close="closeGuide" @recheck="recheck" />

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
// System › Tool installation: installs, updates, reinstalls and deletes the tools of the server, and logs the AI CLIs in
// and tests their connection. A tool that cannot be installed from here has a guide in a window of its own. The server runs one install at a time and goes on when the
// page closes; this screen follows the running one, also one started elsewhere. Logins and connection tests belong to
// the app (toolLogin.ts) and go on in their own windows; this screen starts them and shows how they stand. Whether a CLI
// is logged in is known only from a connection test, so nothing is claimed about the login before one ran.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import ToolGuideWindow from '../ToolGuideWindow.vue'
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
  type LoginTool,
  type ToolInstall,
  type ToolInstallItem,
  type ToolName,
  type ToolRow,
  type ToolsView,
} from '../systemToolsApi'
import {
  LOGIN_TOOLS, connectionTests, forgetTool, loginPhase, showToolLogin, startToolLogin, testConnection, testReasonText, toolErrorText,
} from '../toolLogin'

type Tone = 'ok' | 'warn' | 'bad' | 'off' | 'info'
/** What the one button of a row does. */
type RowButton = 'cancel' | 'install' | 'guide' | 'show' | 'login' | 'test' | null

const ORDER: readonly ToolName[] = ['git', 'node', 'claude', 'codex', 'gemini', 'excel', 'libreoffice', 'browser']
/** Tools whose version says nothing to a person. */
const UNVERSIONED: readonly ToolName[] = ['excel', 'browser']

const { t, te } = useI18n({ useScope: 'global' })
const systemNav = useSystemNav()
const k = (key: string) => `gui.settings.tools.${key}`

const view = ref<ToolsView | null>(null)
const loadError = ref<string | null>(null)
const job = ref<ToolInstall | null>(null)
const busy = ref(false)
const refused = ref<{ tool: ToolName; code: string } | null>(null)
const removing = ref<ToolName | null>(null)
const openLog = ref<ToolName | null>(null)
const opened = reactive(new Set<ToolName>())

const installing = computed(() => job.value?.state === 'running')
/** One change at a time: every other tool waits for the running install. */
const locked = computed(() => installing.value || busy.value)

const nameOf = (tool: ToolName) => t(k(`names.${tool}`))
const startupText = computed(() => t(k('startup_failed'), {
  steps: (view.value?.startup_errors ?? []).map((code) => (te(k(`startup.${code}`)) ? t(k(`startup.${code}`)) : code)).join(', '),
}))

// ── What one tool shows ────────────────────────────────────────────────────────────────
const isLive = (item: ToolInstallItem) => item.state === 'waiting' || item.state === 'running'

const loginToolOf = (tool: ToolName): LoginTool | null => LOGIN_TOOLS.find((name) => name === tool) ?? null

/** The part of the download that arrived; null while the size is not known and in every other stage. */
const percentOf = (item: ToolInstallItem | null): number | null =>
  item?.stage === 'download' && item.total ? Math.min(100, Math.floor(((item.received ?? 0) / item.total) * 100)) : null

function installChip(item: ToolInstallItem): { tone: Tone; text: string } {
  const stage = t(k(`stage.${item.stage}`))
  const percent = percentOf(item)
  return { tone: 'info', text: percent === null ? stage : t(k('progress'), { stage, percent }) }
}

/** An installed AI CLI: its login while a window shows one, else what the last connection test said. */
function loginChip(tool: LoginTool): { tone: Tone; text: string } {
  const phase = loginPhase(tool)
  if (phase === 'starting' || phase === 'waiting') return { tone: 'info', text: t(k('login.running')) }
  if (phase === 'checking') return { tone: 'info', text: t(k('connection.testing')) }
  if (phase === 'failed') return { tone: 'bad', text: t(k('login.failed')) }
  switch (connectionTests[tool]?.status) {
    case 'testing': return { tone: 'info', text: t(k('connection.testing')) }
    case 'connected': return { tone: 'ok', text: t(k('connection.connected')) }
    case 'required': return { tone: 'warn', text: t(k('connection.required')) }
    case 'failed': return { tone: 'bad', text: t(k('connection.failed')) }
    default: return { tone: 'ok', text: t(k('state.installed')) }
  }
}

const isAbsent = (row: ToolRow) => row.state === 'missing' || row.state === 'failed'

/** The guide of a tool that nothing can be done about here takes the place of an earlier failure. */
const failureOf = (row: ToolRow): string | null =>
  row.guide?.reason === 'needs_node' || row.guide?.reason === 'unsupported' ? null : row.error

function stateChip(row: ToolRow): { tone: Tone; text: string } {
  if (!isAbsent(row)) return { tone: 'ok', text: t(k('state.installed')) }
  if (row.guide?.reason === 'needs_node' || row.guide?.reason === 'unsupported') return { tone: 'off', text: t(k(`state.${row.guide.reason}`)) }
  if (failureOf(row)) return { tone: 'bad', text: t(k('state.failed')) }
  return { tone: 'off', text: t(k(row.skipped && !row.guide ? 'state.skipped' : 'state.missing')) }
}

function loginButton(tool: LoginTool): RowButton {
  const phase = loginPhase(tool)
  const status = connectionTests[tool]?.status
  if (phase && (phase !== 'done' || status === 'testing')) return 'show'
  return status === 'required' ? 'login' : 'test'
}

function lineOf(row: ToolRow) {
  const inJob = job.value?.items.find((item) => item.tool === row.tool) ?? null
  const item = installing.value && inJob && isLive(inJob) ? inJob : null
  const usable = !item && (row.state === 'installed' || row.state === 'system')
  const login = usable ? loginToolOf(row.tool) : null
  const failure = failureOf(row)
  let button: RowButton = null
  // The tool the job is at: the one line that offers Cancel.
  if (item) button = job.value?.items.find(isLive) === inJob ? 'cancel' : null
  else if (isAbsent(row) && row.guide) button = row.guide.reason === 'needs_node' ? null : 'guide'
  else if (isAbsent(row) && row.can_install) button = 'install'
  else if (login) button = loginButton(login)
  // While a login is under way the result of an earlier test does not matter.
  const tested = login && button !== 'show' ? connectionTests[login] : undefined
  const reasons = [
    refused.value?.tool === row.tool ? toolErrorText(refused.value.code) : '',
    failure && !item ? toolErrorText(failure) : '',
    testReasonText(tested),
  ]
  const error = reasons.filter(Boolean).join(' ')
  const log = failure && !item ? inJob?.log_tail ?? [] : []
  return {
    row,
    login,
    button,
    error,
    log,
    opens: usable,
    failed: row.state === 'failed' && !!failure,
    name: nameOf(row.tool),
    // The browser is large: its size stands there until it is installed.
    version: button === 'install' && row.tool === 'browser' ? t(k('browser_size')) : UNVERSIONED.includes(row.tool) ? '' : row.version ?? '',
    chip: item ? installChip(item) : login ? loginChip(login) : stateChip(row),
    percent: percentOf(item),
    open: usable && opened.has(row.tool),
    output: tested?.output ?? '',
    problem: !!error || log.length > 0,
    unregistered: !!login && !row.provider,
    offersLogin: button === 'test',
    /** While a login is under way its window comes first. */
    managed: row.state === 'installed' && button !== 'show',
  }
}

const lines = computed(() => ORDER.flatMap((tool) => view.value?.tools.filter((row) => row.tool === tool) ?? []).map(lineOf))

function toggle(line: { row: ToolRow; opens: boolean }): void {
  if (!line.opens) return
  if (!opened.delete(line.row.tool)) opened.add(line.row.tool)
}

// ── The guide window ──────────────────────────────────────────────────────────────────
const guideTool = ref<ToolName | null>(null)
const guideRow = computed(() => lines.value.find((line) => line.row.tool === guideTool.value && line.button === 'guide')?.row ?? null)

function toggleGuide(tool: ToolName): void {
  guideTool.value = guideTool.value === tool ? null : tool
}

/** The focus that was in the window goes back to the row. */
async function closeGuide(): Promise<void> {
  const tool = guideTool.value
  guideTool.value = null
  await nextTick()
  if (tool && document.activeElement === document.body) {
    document.querySelector<HTMLElement>(`[data-panel="system-tools"] [data-tool="${tool}"] button:enabled`)?.focus({ preventScroll: true })
  }
}

// The tool is there now, or can be installed from here.
watch(guideRow, (row) => { if (!row && guideTool.value) void closeGuide() })

// ── Reading and following ──────────────────────────────────────────────────────────────
let disposed = false
let reads = 0
let timer: ReturnType<typeof setTimeout> | null = null

function follow(id: string): void {
  if (timer) clearTimeout(timer)
  timer = disposed ? null : setTimeout(() => { void poll(id) }, TOOLS_POLL_MS)
}

async function load(recheck = false): Promise<void> {
  const read = ++reads
  try {
    const next = await fetchTools(recheck)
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

/** A replaced or deleted tool: its login window closes and its connection test no longer counts. */
function forget(tool: ToolName): void {
  const login = loginToolOf(tool)
  if (login) forgetTool(login)
}

const install = (tool: ToolName, reinstall = false) => change(tool, async () => {
  const started = await startToolInstall(tool, reinstall)
  for (const item of started.items) forget(item.tool)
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
    forget(tool)
    await load()
  })
}

async function recheck(): Promise<void> {
  if (busy.value) return
  busy.value = true
  refused.value = null
  try { await load(true) } finally { busy.value = false }
}

function test(tool: LoginTool, row: ToolRow): void {
  if (row.provider) void testConnection(tool, row.provider)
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

/* The rows follow the width of the panel, not of the window. */
.tx-panel {
  container-type: inline-size;
}

.tx-list {
  border: 1px solid var(--fg2-theme-line-strong, #263d57);
  border-radius: 12px;
  background: var(--fg2-theme-panel, #0d2035);
  overflow: hidden;
}

.tx-item + .tx-item {
  border-top: 1px solid var(--fg2-theme-line, #22364d);
}

.tx-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 190px 132px;
  align-items: center;
  gap: 0 14px;
  min-height: 58px;
  padding-right: 16px;
}

.tx-row.opens:hover {
  background: var(--fg2-hover, #12283f);
}

.tx-name {
  display: grid;
  grid-template-columns: 16px auto minmax(0, 1fr);
  align-items: center;
  gap: 10px;
  min-width: 0;
  min-height: 58px;
  padding: 0 0 0 16px;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
}

button.tx-name {
  cursor: pointer;
}

.tx-name:focus-visible {
  outline: 2px solid var(--fg2-accent, #54a2ff);
  outline-offset: -3px;
  border-radius: var(--fg2-theme-r-box, 10px);
}

.tx-name strong {
  color: var(--fg2-theme-text, #ebf3fe);
  font-size: var(--fg2-theme-fs-body, 14px);
  font-weight: 700;
}

.tx-chev {
  color: var(--fg2-theme-muted, #6f86a0);
  transition: transform 0.15s;
}

.is-open .tx-chev {
  transform: rotate(90deg);
}

.tx-version {
  color: var(--fg2-theme-muted, #8ea4bc);
  font-size: var(--fg2-theme-fs-body, 12.5px);
  overflow-wrap: anywhere;
}

.tx-state {
  font-size: 13px;
}

.tx-act {
  display: flex;
  justify-content: flex-end;
}

.tx-bar {
  height: 3px;
  background: var(--fg2-theme-line-strong, #22384f);
}

.tx-bar i {
  display: block;
  height: 100%;
  background: var(--fg2-accent, #2b9af5);
  transition: width 0.3s;
}

.tx-more {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  padding: 0 16px 14px 42px;
}

.is-open .tx-more {
  padding: 4px 16px 16px 42px;
}

.tx-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  min-width: 0;
  margin: 0;
}

.tx-kv {
  margin: 0;
  font-size: var(--fg2-theme-fs-body, 12.5px);
}

.is-open .tx-kv {
  display: grid;
  grid-template-columns: minmax(72px, auto) minmax(0, 1fr);
  gap: 9px 14px;
}

.tx-kv dt {
  color: var(--fg2-theme-muted, #8ea4bc);
}

.tx-kv dd {
  min-width: 0;
  margin: 0;
  color: var(--fg2-theme-text, #d5e3f2);
}

.tx-kv small {
  display: block;
  margin-top: 4px;
  color: var(--fg2-theme-muted, #8ea4bc);
}

.tx-unseen {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}

.tx-foot {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}

.tx-log {
  max-height: 260px;
  margin: 8px 0 0;
  padding: 10px;
  overflow: auto;
  border-radius: 8px;
  background: var(--fg2-field, #08131f);
  color: var(--fg2-theme-text, #d5e3f2);
  font-size: 12px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

/* A phone: the state goes under the name, the button stays at the right. */
@container (max-width: 560px) {
  .fgs-phead {
    flex-direction: row;
    align-items: center;
    padding: 18px;
  }

  .fgs-panel-body {
    padding: 18px 14px 22px;
  }

  .tx-row {
    grid-template-columns: minmax(0, 1fr) auto;
    min-height: 66px;
    padding-right: 12px;
  }

  .tx-name {
    grid-row: 1 / 3;
    grid-column: 1;
    min-height: 66px;
    padding: 11px 0 31px 12px;
  }

  .tx-state {
    grid-row: 1 / 3;
    grid-column: 1;
    align-self: end;
    padding: 0 0 11px 38px;
    font-size: var(--fg2-theme-fs-body, 12.5px);
    pointer-events: none;
  }

  .tx-act {
    grid-row: 1 / 3;
    grid-column: 2;
  }

  .tx-more {
    padding: 0 12px 14px 38px;
  }

  .is-open .tx-more {
    padding: 2px 12px 14px 38px;
  }

  .is-open .tx-kv {
    grid-template-columns: minmax(0, 1fr);
    gap: 2px;
  }

  .is-open .tx-kv dd {
    margin-bottom: 9px;
  }
}
</style>
