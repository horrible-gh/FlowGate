<template>
  <Teleport to="body">
    <section v-show="visible && !designer && !onTaskbar" ref="root" class="ft-window" :class="{ focused, minimized }" :style="[placeStyle, designerHidden() ? HIDDEN_PANE_STYLE : undefined]"
      :inert="designerHidden() || undefined" tabindex="-1" role="dialog" :aria-label="`${w.title} · ${title}`" data-test="flow-terminal-window" :data-flow-id="flowId"
      :data-minimized="minimized ? 'true' : undefined" @pointerdown="emit('focus')">
      <header class="ft-head" :style="chromeZoom" @pointerdown="startDrag" @dblclick="toggleMinimize">
        <span class="ft-head-square" aria-hidden="true">&gt;_</span>
        <span class="ft-title">{{ w.title }}</span>
        <span class="ft-flow" :title="title">{{ title }}</span>
        <!-- the working folder is always in the title bar (a long path is cut at its start, the tooltip has all). -->
        <span class="ft-cwd" :title="`${w.cwd}: ${session.cwd}`" data-test="flow-terminal-cwd"><bdi dir="ltr">{{ session.cwd }}</bdi></span>
        <span class="ft-spacer" />
        <!-- [⇲ To Designer] — the same shell fills the Designer area under the Flow tabs. -->
        <Button variant="ghost" size="sm" class="ft-head-btn ft-mode-btn" :title="w.toDesigner" :aria-label="w.toDesigner" :disabled="!canFill"
          data-test="flow-terminal-to-designer" @pointerdown.stop @dblclick.stop @click="emit('designer', true)">
          <span aria-hidden="true">⇲</span>{{ w.toDesigner }}
        </Button>
        <Button variant="ghost" size="sm" class="ft-head-btn" :title="minimized ? w.restore : w.minimize" :aria-label="minimized ? w.restore : w.minimize"
          data-test="flow-terminal-minimize" @pointerdown.stop @dblclick.stop @click="toggleMinimize">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path v-if="minimized" d="M3.5 3.5h9v9h-9z" /><path v-else d="M3.5 11.5h9" /></svg>
        </Button>
        <Button variant="ghost" size="sm" class="ft-head-btn ft-close" :title="w.close" :aria-label="w.close" data-test="flow-terminal-close"
          @pointerdown.stop @dblclick.stop @click="requestClose">
          <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg>
        </Button>
      </header>

      <div v-show="!minimized" class="ft-main">
        <!-- in Designer mode this part (the xterm.js screen, its overlays and the band) is moved into the
             Designer area under the Flow tabs by the Teleport — the same DOM, Terminal, WebSocket and session; nothing is
             made again. Its title bar: the folder, [⇱ To modeless window], [✕]. No split, no height bar. -->
        <Teleport :to="fillTarget ?? 'body'" :disabled="!designer || !fillTarget">
        <div v-show="!designer || visible" class="ft-body" :class="{ 'is-designer': designer }" data-test="flow-terminal-body"
          :data-flow-id="flowId" :data-designer="designer ? 'true' : undefined" @pointerdown="designer && emit('focus')">
        <header v-if="designer" class="ft-fill-head" :style="chromeZoom" data-test="flow-terminal-designer-head">
          <span class="ft-head-square" aria-hidden="true">&gt;_</span>
          <span class="ft-title">{{ w.title }}</span>
          <span class="ft-fill-label">{{ w.cwd }}</span>
          <span class="ft-cwd" :title="`${w.cwd}: ${session.cwd}`" data-test="flow-terminal-designer-cwd"><bdi dir="ltr">{{ session.cwd }}</bdi></span>
          <span class="ft-spacer" />
          <Button variant="ghost" size="sm" class="ft-fill-btn" :title="w.toModeless" :aria-label="w.toModeless" data-test="flow-terminal-to-modeless"
            @click="emit('designer', false)"><span aria-hidden="true">⇱</span>{{ w.toModeless }}</Button>
          <Button variant="ghost" size="sm" class="ft-fill-btn ft-fill-x ft-close" :title="w.endShell" :aria-label="w.endShell"
            data-test="flow-terminal-designer-close" @click="requestClose">
            <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" /></svg>
          </Button>
        </header>
        <p v-if="cardRunning && !ended" class="ft-band" :style="chromeZoom" role="status" data-test="flow-terminal-card-running">{{ w.cardRunning }}</p>
        <div class="ft-screen-wrap">
          <div ref="screen" class="ft-screen" :class="{ 'is-lost': lost && !ended }" data-test="flow-terminal-screen" />
          <p v-if="!connected && !lost && !ended" class="ft-connecting" :style="chromeZoom" data-test="flow-terminal-connecting">{{ w.connecting }}</p>
          <div v-if="ended && !closing" class="ft-ended" :style="chromeZoom" role="status" data-test="flow-terminal-ended" :data-reason="ended.reason">
            <strong>{{ endedLine }}</strong>
            <small v-if="ended.message" class="ft-ended-message" data-test="flow-terminal-ended-message">{{ ended.message }}</small>
            <Button variant="primary" size="sm" data-test="flow-terminal-reopen" @click="emit('reopen')">{{ w.reopen }}</Button>
          </div>
          <div v-if="confirming" class="ft-confirm" :style="chromeZoom" role="alertdialog" :aria-label="w.confirmTitle" data-test="flow-terminal-confirm">
            <div class="ft-confirm-card">
              <h3>{{ w.confirmTitle }}</h3>
              <div class="ft-confirm-actions">
                <Button variant="secondary" size="sm" data-test="flow-terminal-confirm-cancel" @click="confirming = false">{{ w.cancel }}</Button>
                <Button variant="danger" size="sm" data-test="flow-terminal-confirm-close" @click="closeNow">{{ w.confirmClose }}</Button>
              </div>
            </div>
          </div>
        </div>
        </div>
        </Teleport>
      </div>
    </section>
  </Teleport>
</template>

<script setup lang="ts">
// One floating terminal window = one server session. The window connects
// to WS /terminal/ws with the one-time ticket at once (it is valid for 30 s), draws the shell with xterm.js (loaded
// only when a terminal opens) and sends its rows / columns whenever its size changes. Only [✕] ends the session
// (DELETE /sessions/{id}); a running command (busy) asks once first, and a DELETE that fails keeps the window.
// Unmounting (a closed Flow tab, a reload, leaving the Designer, sign-out) only closes the socket. Hidden (another
// Flow tab) the session goes on.
// A socket that closes without an `exit` or `detached` frame is a lost connection, not an end: the screen is dimmed,
// typed keys are dropped, and the window asks POST /sessions for the same shell (at once, after 1 · 2 · 4 s, then
// every 5 s; at once when the browser goes online or the page is shown again) until it is back. Each connection
// starts with a `replay` frame that redraws the screen. A shell that moved to another screen closes this window.
// Copy: Ctrl+Shift+C, or Ctrl+C while text is selected (Ctrl+C without a selection is the shell's interrupt).
// Paste: Ctrl+V / Ctrl+Shift+V go to the browser's paste, which xterm.js sends as input. Korean input uses the IME.
// `designer` draws the screen filling the Designer area under the Flow tabs (`fillTarget`) instead of the
// window — [⇲ To Designer] / [⇱ To modeless window] ask the Host (`designer` event). The window keeps its place and size meanwhile,
// so [⇱ To modeless window] brings it back where it was. After each move the screen is fitted again and its rows / columns are
// sent to the shell (the same resize frame); the area's size is followed by the same ResizeObserver as the window's.
// there is no on/off setting any more, so no "turned off" close. A shell that is over shows one line and [Open again];
// when it could not start, the exit frame's `message` (e.g. `pip install -r server/requirements.txt` for a Windows
// server without pywinpty) is shown under that line.
// the floating window is one of the Designer taskbar's windows (the same list ModelessShell windows are in).
// Minimized, it leaves the screen and stays as a taskbar item; pressing that item, the pinned [터미널] button or the
// toolbar's [터미널] brings it back where it was, at the size it had. The shell goes on meanwhile. Without a taskbar
// (no Designer taskbar on the page) minimizing keeps the title bar, as before. A terminal that fills the Designer or
// belongs to another Flow tab is not a floating window, so it has no taskbar item.
// xterm.js sizes its scroll area from the screen's height. While the screen is not shown (on the taskbar,
// another Flow tab, on its way into / out of the Designer area) that height reads 0, so output that arrives meanwhile
// leaves the area one screen short and its scroll position unset — back on screen, scrolling to the end stopped above
// the last lines until the window was resized. Every time the screen is shown again it is fitted and `showAgain`
// has xterm.js measure the area and draw the rows once more; the same once the terminal font has loaded.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import type { Terminal } from '@xterm/xterm'
import type { FitAddon } from '@xterm/addon-fit'
import Button from '@/components/ui/Button.vue'
import { modelessTaskbarHeight, registerModeless, unregisterModeless } from '@/core/overlay/modelessRegistry'
import { designerHidden, HIDDEN_PANE_STYLE } from '@/core/overlay/panes'
import { closeTerminalSession, endedShellOf, openFailureOf, openTerminalSession, terminalSocketUrl, type TerminalSession } from './api'
import { terminalClientId } from './clientId'
import { inputFrame, parseServerMessage, resizeFrame, type EndReason, type ServerMessage } from './protocol'
import { initialTerminalRect } from './placement'
import { TERMINAL_FONT, TERMINAL_THEME } from './theme'
import { wordsFor } from './words'
import { terminalFontSize, uiZoom, zoomStyle } from '@/core/display/fontScale'

const props = defineProps<{
  flowId: string; title: string; session: TerminalSession; position: number
  visible: boolean; focused: boolean; zIndex: number
  /** Fills the Designer area under the Flow tabs. */
  designer?: boolean
  /** That area; null = nothing to fill ([⇲ To Designer] is unavailable). */
  fillTarget?: HTMLElement | null
  /** The window came back by itself: it does not take the keyboard when its screen is ready. */
  quiet?: boolean
}>()
const emit = defineEmits<{ close: []; focus: []; reopen: []; designer: [on: boolean] }>()
const { locale } = useI18n()
const w = computed(() => wordsFor(locale.value))
const canFill = computed(() => !!props.fillTarget)

/* ── place: dragged by the header, resized by the corner (CSS resize), minimized to the header ── */
const root = ref<HTMLElement | null>(null)
const screen = ref<HTMLElement | null>(null)
const place = reactive({ x: 0, y: 0 })
const placeStyle = computed(() => ({ left: `${place.x}px`, top: `${place.y}px`, zIndex: props.zIndex }))
// the title bars, the band and the overlays (connecting / ended / close confirmation) carry the Designer's All
// font size zoom, in the window and in the Designer area alike (that area undoes the Designer's zoom for the xterm screen,
// whose text follows `terminalFontSize`). The window box itself is not zoomed, so dragging and resizing stay in viewport px.
const chromeZoom = computed(() => zoomStyle(uiZoom.value))
const first = initialTerminalRect(innerWidth, innerHeight, props.position)
place.x = first.x; place.y = first.y
const minimized = ref(false)
/** Minimized with a taskbar on the page: the window is hidden and its taskbar item stands for it. */
const onTaskbar = computed(() => minimized.value && modelessTaskbarHeight.value > 0)
const TASKBAR_COLOR = '#34c7a5'
const registryId = Symbol('flow-terminal')
let drag: { sx: number; sy: number; x: number; y: number } | null = null
function startDrag(event: PointerEvent) {
  if ((event.target as Element).closest('button')) return
  drag = { sx: event.clientX, sy: event.clientY, x: place.x, y: place.y }
  document.addEventListener('pointermove', moveDrag)
  document.addEventListener('pointerup', endDrag)
}
function moveDrag(event: PointerEvent) {
  if (!drag || !root.value) return
  place.x = Math.max(0, Math.min(innerWidth - root.value.offsetWidth, drag.x + event.clientX - drag.sx))
  place.y = Math.max(0, Math.min(innerHeight - 45, drag.y + event.clientY - drag.sy))
}
function endDrag() {
  drag = null
  document.removeEventListener('pointermove', moveDrag)
  document.removeEventListener('pointerup', endDrag)
}
function keepInView() {
  if (!root.value) return
  place.x = Math.min(place.x, Math.max(0, innerWidth - root.value.offsetWidth))
  place.y = Math.min(place.y, Math.max(0, innerHeight - 45))
}
function toggleMinimize() {
  minimized.value = !minimized.value
  if (!minimized.value) void nextTick(() => { fitNow(true); term?.focus() })
}
/** Brings the window back (from minimized too) and puts the keyboard in the shell. */
function reveal() {
  takeKeyboard = true
  if (minimized.value && !props.designer) toggleMinimize()
  if (term && !ended.value) term.focus()
  else root.value?.focus({ preventScroll: true })
}

watchEffect(() => {
  if (!props.visible || props.designer) { unregisterModeless(registryId); return }
  registerModeless({ id: registryId, title: `${w.value.title} · ${props.title}`, color: TASKBAR_COLOR, kind: 'terminal',
    minimized: minimized.value, hidden: designerHidden(), restore: () => { emit('focus'); reveal() } })
})

/* ── the session ── */
const connected = ref(false) // a socket has opened at least once ("Connecting…" is for the first opening only)
const lost = ref(false) // the connection dropped and the next `replay` has not arrived yet
const busy = ref(false)
const cardRunning = ref(false)
const confirming = ref(false)
const closing = ref(false) // [✕] is waiting for its DELETE
const ended = ref<{ reason: EndReason; code: number | null; message?: string } | null>(null)
const endedLine = computed(() => {
  const end = ended.value
  if (!end) return ''
  const line = w.value.exit[end.reason]
  return end.reason === 'shell_exit' && end.code !== null ? `${line} · ${w.value.exitCode(end.code)}` : line
})
let socket: WebSocket | null = null
let term: Terminal | null = null
let fit: FitAddon | null = null
let observer: ResizeObserver | null = null
let disposed = false
let takeKeyboard = !props.quiet
/** What came before the screen was ready. */
const early: { data: string; replay: boolean }[] = []
/** `replay` frames that xterm.js has not finished writing. */
let replaying = 0

function send(frame: string) {
  if (socket && socket.readyState === WebSocket.OPEN) socket.send(frame)
}
function connect(ticket: string) {
  let ws: WebSocket
  try {
    ws = new WebSocket(terminalSocketUrl(ticket))
  } catch {
    finish('error', null)
    return
  }
  socket = ws
  ws.onopen = () => {
    connected.value = true
    if (term) send(resizeFrame(term.cols, term.rows))
  }
  ws.onmessage = event => { if (socket === ws) handle(parseServerMessage(event.data)) }
  ws.onclose = () => {
    // A socket this window closed itself is no longer `socket`.
    if (socket !== ws) return
    socket = null
    if (disposed || ended.value) return
    lost.value = true
    scheduleReconnect()
  }
}
function handle(message: ServerMessage | null) {
  if (!message || ended.value) return
  if (message.type === 'output') { if (term) term.write(message.data); else early.push({ data: message.data, replay: false }) }
  else if (message.type === 'replay') restore(message.data)
  else if (message.type === 'busy') busy.value = message.value
  else if (message.type === 'card_running') cardRunning.value = message.value
  else if (message.type === 'detached') leave()
  else finish(message.reason, message.code, message.message)
}
function finish(reason: EndReason, code: number | null, message?: string) {
  if (ended.value) return
  ended.value = message ? { reason, code, message } : { reason, code }
  busy.value = false
  confirming.value = false
  stopRetrying()
  const ws = socket
  socket = null
  ws?.close()
}
/** The shell is on another screen now: this window goes away without ending it. */
function leave() {
  shutdown()
  emit('close')
}

/* ── replay ── */
/** The start of a connection: the server says again what is running, and the screen is redrawn from its output. */
function restore(data: string) {
  lost.value = false
  retries = 0
  busy.value = false
  cardRunning.value = false
  if (term) writeReplay(term, data)
  else early.splice(0, early.length, { data, replay: true })
}
/** While the old output is written, what xterm.js "types" is its answer to terminal queries found in that output; the
 *  shell must not get it (onData is held until the write has finished). The reset is part of the same write, so output
 *  still queued from before cannot land after it. */
function writeReplay(target: Terminal, data: string) {
  replaying += 1
  target.write(`\x1bc${data}`, () => {
    replaying -= 1
    if (!disposed) send(resizeFrame(target.cols, target.rows))
  })
}

/* ── reconnect ── */
const RETRY_DELAYS_MS = [0, 1000, 2000, 4000]
const RETRY_EVERY_MS = 5000
let retries = 0 // attempts since the last `replay`
let retryTimer: ReturnType<typeof setTimeout> | null = null
let asking = false // POST /sessions is out
let askAgain = false // the browser came back while it was out

function stopRetrying() {
  if (retryTimer !== null) clearTimeout(retryTimer)
  retryTimer = null
}
function scheduleReconnect() {
  if (disposed || ended.value || closing.value || asking || retryTimer !== null) return
  const delay = RETRY_DELAYS_MS[retries] ?? RETRY_EVERY_MS
  retries += 1
  if (delay === 0) void reconnect()
  else retryTimer = setTimeout(() => { void reconnect() }, delay)
}
async function reconnect() {
  stopRetrying()
  if (disposed || ended.value || closing.value || asking || socket) return
  asking = true
  let next: TerminalSession | null = null
  let failure: unknown
  try {
    next = await openTerminalSession(props.flowId, term?.cols ?? 80, term?.rows ?? 24,
      { clientId: terminalClientId(), takeOver: false, sessionId: props.session.session_id })
  } catch (error) {
    failure = error
  }
  asking = false
  const again = askAgain
  askAgain = false
  if (disposed || ended.value) return
  if (next) {
    if (!closing.value) connect(next.ticket)
    return
  }
  const refusal = openFailureOf(failure)
  if (refusal === 'in_use') { leave(); return }
  if (refusal === 'ended') {
    const end = endedShellOf(failure)
    finish(end.reason, end.code)
    return
  }
  if (again) void reconnect()
  else scheduleReconnect()
}
/** The browser is online again or the page is shown again: no need to wait. */
function retryNow() {
  if (!lost.value || disposed || ended.value || socket) return
  if (asking) askAgain = true
  else void reconnect()
}
function onVisibility() {
  if (document.visibilityState === 'visible') retryNow()
}

async function loadScreen() {
  const [{ Terminal: TerminalClass }, { FitAddon: FitClass }] = await Promise.all([
    import('@xterm/xterm'), import('@xterm/addon-fit'), import('@xterm/xterm/css/xterm.css'),
  ])
  if (disposed || !screen.value) return
  const created = new TerminalClass({
    cursorBlink: true, fontFamily: TERMINAL_FONT, fontSize: terminalFontSize.value, lineHeight: 1.15, scrollback: 5000,
    theme: TERMINAL_THEME, allowProposedApi: false,
  })
  fit = new FitClass()
  created.loadAddon(fit)
  created.open(screen.value)
  term = created
  measureGlyphsFinely()
  created.attachCustomKeyEventHandler(keyEvent)
  created.onData(data => { if (!lost.value && !replaying) send(inputFrame(data)) })
  created.onResize(({ cols, rows }) => send(resizeFrame(cols, rows)))
  fitNow()
  for (const chunk of early.splice(0)) {
    if (chunk.replay) writeReplay(created, chunk.data)
    else created.write(chunk.data)
  }
  send(resizeFrame(created.cols, created.rows))
  if (typeof ResizeObserver === 'function') {
    observer = new ResizeObserver(() => fitNow())
    observer.observe(screen.value)
  }
  if (takeKeyboard && props.visible && props.focused) created.focus()
  // A font that loads after the first measure changes the cell size: measure and fit once more.
  void document.fonts?.ready?.then(() => { if (!disposed && term === created) { xtermCore()?._charSizeService?.measure?.(); measureGlyphsFinely(); fitNow(true) } })
    .catch(() => {})
}
/** True once the screen was found not shown; the next fit that can measure also runs `showAgain`. */
let stale = false
function fitNow(shownAgain = false) {
  if (shownAgain) stale = true
  if (!fit || (minimized.value && !props.designer) || !props.visible || !screen.value?.offsetWidth) { stale = true; return }
  try { fit.fit() } catch { /* not measurable yet (hidden) — the next resize fits */ }
  if (stale) { stale = false; showAgain() }
}
/** xterm.js has no public call for "measure the scroll area again" (a resize to the same rows / columns does nothing). */
function xtermCore() {
  return (term as unknown as { _core?: {
    viewport?: { syncScrollArea?: (immediate?: boolean) => void }
    _charSizeService?: { measure?: () => void }
    _renderService?: { _renderer?: { value?: {
      _widthCache?: { _measure?: (text: string, variant: number) => number; _measureElements?: HTMLElement[]; clear?: () => void }
      _setDefaultSpacing?: () => void
    } } }
  } } | null)?._core
}
/** xterm.js (5.5.0, DOM renderer) measures a glyph as the whole-pixel width of 32 copies, so a width is off by up to
 *  1/64 px. Every cell then draws that much too wide or narrow and the error adds up along the line: about 3.4 px at 240
 *  columns, which cut the last letter (a row is clipped at its own width). The same 32 copies read as a fractional width
 *  keep a whole line within a fraction of a pixel at the stock cost (more copies were as exact, but the first draw of a
 *  screen of new Hangul took about 8 times longer). There is no option for this, so the renderer's own measure is
 *  replaced; when these private names are not there (another xterm.js version) nothing is changed and the terminal works
 *  as it did. */
const GLYPH_MEASURE_COPIES = 32
function measureGlyphsFinely() {
  try {
    const renderer = xtermCore()?._renderService?._renderer?.value
    const cache = renderer?._widthCache
    const spans = cache?._measureElements
    if (!renderer || !cache || !Array.isArray(spans) || typeof cache._measure !== 'function' || typeof cache.clear !== 'function'
      || typeof renderer._setDefaultSpacing !== 'function') return
    cache._measure = (text, variant) => {
      const span = spans[variant]
      if (!span) return 0
      span.textContent = text.repeat(GLYPH_MEASURE_COPIES)
      const whole = span.offsetWidth
      const exact = span.getBoundingClientRect().width
      // The two differ by rounding only. A scaled page (transform) scales `exact` alone: the stock whole-pixel width stays.
      return (Math.abs(exact - whole) <= 1 ? exact : whole) / GLYPH_MEASURE_COPIES
    }
    cache.clear()
    renderer._setDefaultSpacing()
  } catch { /* the stock measure stays */ }
}
/** The screen is on the page again: the scroll area gets its real height and position, every row is drawn. */
function showAgain() {
  if (!term) return
  try {
    xtermCore()?.viewport?.syncScrollArea?.(true)
    term.refresh(0, term.rows - 1)
  } catch { /* a screen that cannot be drawn yet is drawn by the next fit */ }
}
function keyEvent(event: KeyboardEvent): boolean {
  if (event.type !== 'keydown') return true
  const key = event.key.toLowerCase()
  const mod = event.ctrlKey || event.metaKey
  if (mod && key === 'c' && (event.shiftKey || event.metaKey || term?.hasSelection())) {
    const text = term?.getSelection() ?? ''
    if (text) void navigator.clipboard?.writeText(text).catch(() => {})
    if (!event.metaKey) term?.clearSelection()
    event.preventDefault()
    return false
  }
  // Leave Ctrl+V to the browser: its paste event reaches xterm.js, which sends the text (bracketed paste aware).
  if (mod && key === 'v') return false
  return true
}

/* ── close ── */
function requestClose() {
  if (closing.value) return
  if (busy.value && !ended.value) { confirming.value = true; return }
  void closeNow()
}
/** [✕]: ends the shell, then the window. A DELETE that fails leaves both as they are. */
async function closeNow() {
  if (closing.value || disposed) return
  confirming.value = false
  if (!ended.value) {
    closing.value = true
    stopRetrying()
    try {
      await closeTerminalSession(props.session.session_id)
    } catch {
      closing.value = false
      if (lost.value && !socket) scheduleReconnect()
      return
    }
    if (disposed) return
  }
  leave()
}
/** Lets go of the socket and the screen; the shell is not touched. */
function shutdown() {
  if (disposed) return
  disposed = true
  stopRetrying()
  removeEventListener('online', retryNow)
  document.removeEventListener('visibilitychange', onVisibility)
  const ws = socket
  socket = null
  ws?.close()
  observer?.disconnect()
  observer = null
  term?.dispose()
  term = null
  fit = null
}

watch(() => props.visible, shown => { if (shown) void nextTick(() => fitNow(true)) })
// the Designer font size (13 × All × Terminal) reaches an open terminal too: new cell size, fitted again, and the
// shell gets the new rows / columns.
watch(terminalFontSize, (size) => {
  if (!term || term.options.fontSize === size) return
  term.options.fontSize = size
  void nextTick(() => {
    fitNow(true)
    if (term) send(resizeFrame(term.cols, term.rows))
  })
})
// Moved into / out of the Designer area: the window comes back unminimized, the screen is fitted to its new place and
// the shell gets the rows / columns (sent again even when they happen to be the same).
watch(() => props.designer && !!props.fillTarget, async () => {
  if (props.designer) minimized.value = false
  await nextTick()
  fitNow(true)
  if (term) send(resizeFrame(term.cols, term.rows))
})
onMounted(() => {
  const el = root.value
  if (el) { el.style.width = `${first.width}px`; el.style.height = `${first.height}px` }
  addEventListener('online', retryNow)
  document.addEventListener('visibilitychange', onVisibility)
  connect(props.session.ticket)
  void loadScreen().catch(() => finish('error', null))
  addEventListener('resize', keepInView)
})
onBeforeUnmount(() => {
  endDrag()
  removeEventListener('resize', keepInView)
  unregisterModeless(registryId)
  shutdown()
})
defineExpose({ reveal, requestClose })
</script>

<style scoped>
.ft-window { position: fixed; min-width: 420px; min-height: 240px; max-width: calc(100vw - 18px); max-height: calc(100vh - 12px);
  display: flex; flex-direction: column; overflow: hidden; resize: both; box-sizing: border-box; outline: none;
  border: 1px solid var(--fg2-theme-line-strong, #4a88bf); border-radius: var(--fg2-theme-r-box, 9px); background: #0a1626; color: var(--fg2-theme-text, #d8e8f5); font-size: 12px;
  box-shadow: 0 18px 58px rgba(0, 0, 0, .62), 0 0 0 1px rgba(12, 33, 49, .6); transition: box-shadow .18s; }
.ft-window.focused { border-color: var(--fg2-field-line, #66b6fc); box-shadow: 0 21px 65px rgba(0, 0, 0, .75), 0 0 0 1px var(--fg2-theme-line, #265a85); }
/* Minimized without a taskbar: only the title bar stays (the size it had comes back on restore). With a taskbar the
   window is hidden instead and its taskbar item brings it back. */
.ft-window.minimized { height: auto !important; min-height: 0; resize: none; }
.ft-window button { font-family: inherit; }

.ft-head { position: relative; z-index: 6; height: 40px; flex-shrink: 0; display: flex; align-items: center; gap: 9px; padding: 0 9px 0 11px;
  user-select: none; cursor: grab; background: var(--fg2-theme-panel, linear-gradient(180deg, #18334e, #10273e)); border-bottom: 1px solid var(--fg2-theme-line-strong, #355876); }
.ft-head:active { cursor: grabbing; }
.ft-head-square { display: grid; place-items: center; width: 25px; height: 25px; border-radius: var(--fg2-theme-r, 6px); background: var(--fg2-theme-ok-bg, #1d4f45); color: var(--fg2-theme-ok, #8ff0d8);
  font: 700 11px/1 ui-monospace, 'Cascadia Mono', Consolas, monospace; }
.ft-title { font-size: 13px; font-weight: 750; color: var(--fg2-theme-text, #f0f7ff); white-space: nowrap; }
.ft-flow { max-width: 170px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--fg2-theme-fs-xs, 10px); padding: 3px 8px;
  border: 1px solid var(--fg2-theme-line-strong, #3980b9); border-radius: 13px; background: var(--fg2-btn, #163f63); color: var(--fg2-theme-text-2, #c5e9ff); }
.ft-cwd { min-width: 0; flex: 0 1 auto; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; direction: rtl; text-align: left;
  font: 11px/1.2 ui-monospace, 'Cascadia Mono', Consolas, monospace; color: var(--fg2-theme-text-2, #9fc0db); }
.ft-spacer { flex: 1 1 0; min-width: 4px; }
.ft-window .ft-head-btn { width: 27px; height: 25px; padding: 0; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-theme-r, 5px); color: var(--fg2-control-fg); }
.ft-window .ft-head-btn svg { width: 13px; height: 13px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; }
.ft-window .ft-close:hover { background: var(--fg2-status-danger-bg); border-color: var(--fg2-status-danger-border); color: var(--fg2-text); }

.ft-main { flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column; }
.ft-body { flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column; }
.ft-window .ft-mode-btn { width: auto; display: inline-flex; align-items: center; gap: 4px; padding: 0 8px; font-size: 11px; white-space: nowrap; }
/* Designer: fills the whole area under the Flow tabs (its own colors, as in the window). */
.ft-body.is-designer { position: absolute; inset: 0; background: #0a1626; color: var(--fg2-theme-text, #d8e8f5); font-size: 12px; }
.ft-body button { font-family: inherit; }
.ft-fill-head { flex-shrink: 0; height: 36px; display: flex; align-items: center; gap: 9px; padding: 0 9px 0 11px;
  user-select: none; border-bottom: 1px solid var(--fg2-theme-line-strong, #355876); background: var(--fg2-bar, linear-gradient(180deg, #18334e, #10273e)); }
.ft-fill-label { flex-shrink: 0; font-size: 11px; color: var(--fg2-theme-muted, #7f9db6); white-space: nowrap; }
.ft-body .ft-fill-btn { height: 25px; display: inline-flex; align-items: center; gap: 4px; padding: 0 9px; border: 1px solid var(--fg2-line-strong);
  border-radius: var(--fg2-theme-r, 5px); color: var(--fg2-control-fg); font-size: 11px; white-space: nowrap; }
.ft-body .ft-fill-x { width: 27px; padding: 0; justify-content: center; }
.ft-body .ft-fill-x svg { width: 13px; height: 13px; fill: none; stroke: currentColor; stroke-width: 1.6; stroke-linecap: round; }
.ft-body .ft-close:hover { background: var(--fg2-status-danger-bg); border-color: var(--fg2-status-danger-border); color: var(--fg2-text); }
.ft-band { flex-shrink: 0; margin: 0; padding: 6px 12px; border-bottom: 1px solid var(--fg2-status-warning-border, #8a6a24);
  background: var(--fg2-status-warning-bg, #3a2f12); color: var(--fg2-status-warning-fg, #ffd98a); font-size: 12px; }
.ft-screen-wrap { position: relative; flex: 1 1 auto; min-height: 0; }
/* the app's body letter-spacing (-0.02em) must not reach xterm.js. It measures glyph widths with the inherited
   spacing and then sets its own spacing on the rows, so every cell drew ~0.3px too wide and line ends were cut. */
.ft-screen { position: absolute; inset: 6px 4px 4px 10px; letter-spacing: 0; transition: opacity .2s; }
.ft-screen.is-lost { opacity: .4; }
.ft-connecting { position: absolute; left: 12px; top: 8px; margin: 0; color: var(--fg2-theme-muted, #7f9db6); font-size: 12px; pointer-events: none; }
.ft-ended, .ft-confirm { position: absolute; inset: 0; z-index: 5; display: grid; place-items: center; background: rgba(5, 14, 25, .78); }
.ft-ended { align-content: center; gap: 8px; text-align: center; }
.ft-ended strong { font-size: var(--fg2-theme-fs-title, 15px); color: var(--fg2-theme-text, #f0f7ff); }
.ft-ended small { color: var(--fg2-theme-muted, #9fb8cc); font-size: 12px; }
.ft-ended .ft-ended-message { max-width: 52ch; color: var(--fg2-theme-warn, #ffd28a); white-space: pre-wrap; word-break: break-word; }
.ft-confirm-card { width: min(360px, calc(100% - 40px)); padding: 18px 20px; border: 1px solid var(--fg2-theme-line-strong, #5a7fa3); border-radius: var(--fg2-theme-r-box, 10px); background: var(--fg2-theme-panel, #10253b);
  box-shadow: 0 14px 40px #0009; }
.ft-confirm-card h3 { margin: 0 0 14px; font-size: var(--fg2-theme-fs-body, 14px); color: var(--fg2-theme-text, #f0f7ff); }
.ft-confirm-actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
