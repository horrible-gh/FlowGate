<template>
  <ModelessShell
    v-for="item in windows"
    :key="item.tool"
    :ref="(el: unknown) => { shells[item.tool] = el as Shell | null }"
    :open="item.login.open"
    :minimized="item.login.minimized"
    :title="t(k('login.window_title'), { tool: t(k(`names.${item.tool}`)) })"
    kind="settings"
    kind-color="#94a3b8"
    :fill-screen="fillsScreen"
    :initial-width="WIDTH"
    :min-width="300"
    :min-height="100"
    :close-on-escape="false"
    @update:minimized="setToolLoginMinimized(item.tool, $event)"
    @close="closeToolLogin(item.tool)"
  >
    <div :ref="(el: unknown) => setContent(item.tool, el as HTMLElement | null)" class="tl" :data-login="item.tool" :data-content="item.content.kind">
      <LoadingState v-if="item.content.kind === 'starting'" inline size="sm" :label="t('gui.common.loading')" />

      <template v-else-if="item.content.kind === 'waiting'">
        <ol class="tl-steps">
          <li>
            <p>{{ t(k('login.step_open')) }}</p>
            <a class="fgs-btn sm pri tl-link" :href="item.login.view?.url ?? undefined" target="_blank" rel="noopener noreferrer" data-testid="login-page">{{ t(k('login.open_page')) }}</a>
          </li>
          <li v-if="item.tool === 'codex'">
            <p>{{ t(k('login.step_enter')) }}</p>
            <div class="tl-do">
              <code class="tl-code" data-testid="login-user-code">{{ item.login.view?.user_code }}</code>
              <CopyButton :text="item.login.view?.user_code ?? ''" :label="t(k('copy'))" :done-label="t(k('copied'))" :failed-label="t(k('copy_failed'))" />
            </div>
          </li>
          <li v-else>
            <p>{{ t(k('login.step_paste')) }}</p>
            <form class="tl-do" @submit.prevent="send(item.tool, $event)">
              <input
                v-model="code"
                class="fgs-input"
                type="text"
                autocomplete="off"
                autocapitalize="off"
                spellcheck="false"
                :aria-label="t(k('login.code'))"
                :placeholder="t(k('login.code'))"
                :aria-invalid="item.content.reason ? true : undefined"
                data-testid="login-code"
              />
              <button type="submit" class="fgs-btn sm" data-testid="login-send">{{ t(k('login.send')) }}</button>
            </form>
            <p v-if="item.content.reason" class="fgs-error tl-refused" role="alert" data-testid="login-code-error">{{ item.content.reason }}</p>
          </li>
        </ol>
        <p v-if="item.tool === 'codex'" class="tl-wait"><span class="fgs-state info">{{ t(k('login.waiting')) }}</span></p>
      </template>

      <div v-else class="tl-result">
        <span class="fgs-state" :class="item.content.tone" :role="item.content.kind === 'failed' ? 'alert' : 'status'" data-testid="login-result">{{ item.content.reason }}</span>
        <button v-if="item.content.kind === 'failed'" type="button" class="fgs-btn sm pri" data-testid="login-retry" @click="retryToolLogin(item.tool)">{{ t(k('retry')) }}</button>
        <button v-else-if="item.content.kind === 'done'" type="button" class="fgs-btn sm" data-testid="login-close" @click="closeToolLogin(item.tool)">{{ t('gui.common.close') }}</button>
      </div>
    </div>
  </ModelessShell>
</template>

<script setup lang="ts">
// The login windows of Claude and Codex, one per tool. App.vue mounts this once, outside of the screens, so a window and its
// login stay while the person moves on. The state and every request are in toolLogin.ts; only the typed code is kept
// here, until it is sent. Esc does not close a window: that would cancel the login of someone who is typing the code.
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import CopyButton from '@/components/ui/CopyButton.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModelessShell from '@/components/ui/ModelessShell.vue'
import { useDevice } from '@/core/device'
import { uiZoom } from '@/core/display/fontScale'
import { modelessTaskbarHeight } from '@/core/overlay/modelessRegistry'
import {
  LOGIN_TOOLS, closeToolLogin, connectionTests, dropToolLoginWindows, loginPhase, retryToolLogin, sendToolLoginCode,
  setToolLoginMinimized, testReasonText, toolErrorText, toolLogins,
} from './toolLogin'
import type { LoginTool } from './systemToolsApi'
import './settings.css'

interface Content {
  kind: 'starting' | 'waiting' | 'checking' | 'done' | 'failed'
  tone?: 'ok' | 'info' | 'bad' | 'warn'
  reason?: string
}

const { t } = useI18n({ useScope: 'global' })
const k = (key: string) => `gui.settings.tools.${key}`

function contentOf(tool: LoginTool): Content {
  const login = toolLogins[tool]
  const phase = loginPhase(tool)
  const checking: Content = { kind: 'checking', tone: 'info', reason: t(k('connection.testing')) }
  if (phase === 'failed') return { kind: 'failed', tone: 'bad', reason: toolErrorText(login.failure) }
  if (phase === 'checking') return checking
  if (phase === 'waiting') {
    const refusal = login.codeError ?? login.view?.error
    return { kind: 'waiting', reason: refusal ? toolErrorText(refusal) : '' }
  }
  if (phase !== 'done') return { kind: 'starting' }
  // Logged in: from here on the window says what the connection test says.
  const test = connectionTests[tool]
  if (!test) return { kind: 'done', tone: 'ok', reason: t(k('login.done')) }
  if (test.status === 'testing') return checking
  if (test.status === 'connected') return { kind: 'done', tone: 'ok', reason: t(k('login.done_connected')) }
  if (test.status === 'required') return { kind: 'failed', tone: 'warn', reason: t(k('connection.required')) }
  return { kind: 'failed', tone: 'bad', reason: testReasonText(test) }
}

const windows = computed(() => LOGIN_TOOLS.map((tool) => ({ tool, login: toolLogins[tool], content: contentOf(tool) })))

type Shell = InstanceType<typeof ModelessShell>
const shells: Partial<Record<LoginTool, Shell | null>> = {}
for (const tool of LOGIN_TOOLS) {
  watch(() => toolLogins[tool].raise, () => { void nextTick(() => shells[tool]?.bringToFront()) })
}

// ── Place and size ─────────────────────────────────────────────────────────────────────
// A window opens right under the row of its tool, at the row's right edge, and is as high as its content. A moved window
// stays where the person put it, a resized one keeps its size. It never sticks out of the screen.
const WIDTH = 392
const UNDER_ROW = 10
/** Kept free between a window and the edge of the screen. */
const EDGE = 8
/** Up to this width the screen has its phone layout, and a window fills it. */
const NARROW = 560

interface Spot {
  x: number
  y: number
  /** What was last given to the shell; anything else there is the work of the person. */
  given: ReturnType<Shell['geometry']>
  resized: boolean
}

const { detected } = useDevice()
const screenWidth = ref(window.innerWidth)
// The shell fills the screen by itself only in the mobile view, but the Tool installation screen is part of the PC view.
const fillsScreen = computed(() => screenWidth.value <= NARROW || detected.value.startsWith('phone'))

const contents: Partial<Record<LoginTool, HTMLElement | null>> = {}
const spots: Partial<Record<LoginTool, Spot>> = {}
const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => LOGIN_TOOLS.forEach(fit))

/** Another element is a window that was opened anew. */
function setContent(tool: LoginTool, el: HTMLElement | null): void {
  const before = contents[tool]
  if (el === before) return
  if (before) observer?.unobserve(before)
  contents[tool] = el
  delete spots[tool]
  if (!el) return
  observer?.observe(el)
  void nextTick(() => fit(tool))
}

function openSpot(tool: LoginTool, shell: Shell): Spot {
  const row = document.querySelector(`[data-panel="system-tools"] [data-tool="${tool}"]`)?.getBoundingClientRect()
  const x = (row?.right ?? window.innerWidth - EDGE) - WIDTH
  const y = (row?.bottom ?? 0) + UNDER_ROW
  // The height follows from the content once that has the width of the window.
  shell.setGeometry({ x, y, width: WIDTH, height: shell.geometry().height })
  void nextTick(() => fit(tool))
  return { x, y, given: shell.geometry(), resized: false }
}

const within = (value: number, room: number) => Math.max(EDGE, Math.min(value, room - EDGE))

function fit(tool: LoginTool): void {
  const shell = shells[tool]
  const content = contents[tool]
  const body = content?.parentElement
  const panel = content?.closest('.ui-modeless-panel')
  // Without a height the window is minimized.
  if (!shell || !content || !body || !panel || fillsScreen.value || content.offsetHeight === 0) return
  const spot = spots[tool]
  if (!spot) {
    spots[tool] = openSpot(tool, shell)
    return
  }
  const now = shell.geometry()
  if (now.x !== spot.given.x || now.y !== spot.given.y) Object.assign(spot, { x: now.x, y: now.y })
  if (now.width !== spot.given.width || now.height !== spot.given.height) spot.resized = true
  const { paddingTop, paddingBottom } = window.getComputedStyle(body)
  const padding = ((parseFloat(paddingTop) || 0) + (parseFloat(paddingBottom) || 0)) * uiZoom.value
  const frame = panel.getBoundingClientRect().height - body.getBoundingClientRect().height
  const room = window.innerHeight - modelessTaskbarHeight.value
  const height = spot.resized ? now.height : Math.min(room - 2 * EDGE, Math.ceil(frame + padding + content.getBoundingClientRect().height))
  shell.setGeometry({ x: within(spot.x, window.innerWidth - now.width), y: within(spot.y, room - height), width: now.width, height })
  spot.given = shell.geometry()
}

const refit = () => { void nextTick(() => LOGIN_TOOLS.forEach(fit)) }
watch([modelessTaskbarHeight, uiZoom], refit)

function onScreenResize(): void {
  screenWidth.value = window.innerWidth
  refit()
}
window.addEventListener('resize', onScreenResize)

// ── The code Claude asks for ───────────────────────────────────────────────────────────
const code = ref('')

function send(tool: LoginTool, event: Event): void {
  const typed = code.value.trim()
  code.value = ''
  if (typed) void sendToolLoginCode(tool, typed)
  else (event.currentTarget as HTMLFormElement).querySelector('input')?.focus()
}

// A code typed for a login that ended does not stay for the next one.
watch(() => toolLogins.claude.view?.id, () => { code.value = '' })

onBeforeUnmount(() => {
  window.removeEventListener('resize', onScreenResize)
  observer?.disconnect()
  dropToolLoginWindows()
})
</script>

<style scoped>
.tl {
  padding: 4px;
  color: var(--fg2-text);
  font-family: var(--fg2-font);
  font-size: 13px;
  line-height: 1.5;
}

.tl-steps {
  margin: 0;
  padding: 0;
  list-style: none;
  counter-reset: step;
}

.tl-steps li {
  position: relative;
  padding: 0 0 16px 32px;
  counter-increment: step;
}

.tl-steps li:last-child {
  padding-bottom: 0;
}

.tl-steps li::before {
  content: counter(step);
  position: absolute;
  top: 0;
  left: 0;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #1f3b5a;
  color: #cfe3fa;
  font-size: 11.5px;
  font-weight: 700;
  line-height: 20px;
  text-align: center;
}

.tl-steps p {
  margin: 0 0 8px;
  color: #d0dfee;
}

.tl-steps p.tl-refused {
  margin: 8px 0 0;
  color: #ff9aa1;
}

.tl-link {
  text-decoration: none;
}

.tl-do {
  display: flex;
  align-items: center;
  gap: 8px;
}

.tl-do .fgs-input {
  flex: 1;
  min-height: 32px;
  padding: 5px 11px;
}

.tl-code {
  display: inline-flex;
  align-items: center;
  min-height: 32px;
  padding: 0 12px;
  border: 1px solid #263d57;
  border-radius: 8px;
  background: #08131f;
  color: #ebf3fe;
  font: 700 14px/1 ui-monospace, Consolas, 'Liberation Mono', monospace;
  letter-spacing: 1px;
}

.tl-wait {
  margin: 16px 0 0;
  padding-top: 12px;
  border-top: 1px solid #22364d;
}

.tl-wait .fgs-state {
  color: #9fb3c8;
  font-weight: 500;
}

.tl-result {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 32px;
}

.tl-result .fgs-btn {
  flex: none;
}

.tl-result .fgs-state {
  min-width: 0;
  font-size: 13px;
  white-space: normal;
}

.tl .fgs-btn:focus-visible {
  outline: 2px solid #54a2ff;
  outline-offset: 2px;
}
</style>
