<template>
  <FlowTerminalWindow v-for="(win, i) in windows" :key="win.key" :ref="el => setWindow(win.id, el)"
    :flow-id="win.id" :title="titleOf(win.id)" :session="win.session" :position="i"
    :visible="win.id === flowId" :focused="win.id === focusedId" :z-index="win.z" :quiet="win.quiet"
    :designer="designerNow(win.id)" :fill-target="fillTarget ?? null"
    @focus="focus(win.id)" @close="close(win.id)" @reopen="reopen(win.id)" @designer="on => setDesigner(win.id, on)" />
  <FlowTerminalLimitDialog v-if="limit" :max="limit.max_sessions" :sessions="limit.sessions" @cancel="limit = null" @open="openAfterLimit" />
  <ToastHost v-if="toasts.length" :toasts="toasts" :dismiss-label="w.dismiss" @dismiss="dismissToast" />
</template>

<script setup lang="ts">
// The Flow terminal windows: one window = one server session per Flow, opened by
// the toolbar's [Terminal] button. Only the open Flow's window is shown; moving to another Flow tab hides it and its
// shell keeps running, opening that Flow again shows it. A shell outlives its window: closing a Flow tab, a reload
// or leaving the Designer only takes the window away, and opening a Flow whose shell is running (status
// `flow_session_id`) brings the window back by itself — unless another screen is connected to that shell, and
// without taking the keyboard. Pressing [Terminal] does take the shell over from another screen. Only [✕] (and [End]
// of the three-shell list) ends a shell.
// The button is decided by GET /terminal/status of the open Flow. A login token that is not an admin's never asks
// (the server answers not_admin anyway): the button is not drawn. There is no on/off setting: an administrator
// always gets the button.
// Modeless ↔ Designer. A terminal can fill the whole Designer area under the Flow tab strip (`fillTarget`,
// given by the Center column) and go back to its floating window, without ending the shell. Which Flow's terminal fills
// the Designer is kept here per Flow (dock.ts); the Center column asks `designerActive` to show the fill place.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { allocateOverlayZIndex } from '@/core/overlay/zIndex'
import ToastHost, { type ToastHostItem } from '@/components/ui/ToastHost.vue'
import { systemCan } from '@shared/permissions/capabilities'
import FlowTerminalWindow from './FlowTerminalWindow.vue'
import FlowTerminalLimitDialog from './FlowTerminalLimitDialog.vue'
import {
  listTerminalSessions, openFailureOf, openTerminalSession, readTerminalStatus,
  type OpenFailure, type TerminalSession, type TerminalSessionList, type TerminalStatus,
} from './api'
import { terminalClientId } from './clientId'
import { flowTerminalUi } from './state'
import { createTerminalPlaceState, forgetFlow, isDesignerNow, toDesigner, toModeless } from './dock'
import { wordsFor } from './words'

/** The first size the server starts the shell with; the window sends its real size as soon as it is drawn. */
const FIRST_COLS = 100
const FIRST_ROWS = 28

const props = defineProps<{
  flowId: string | null; tabs: readonly { flowId: string; name: string }[]
  /** The Designer area under the Flow tab strip; null / absent = Designer mode is unavailable. */
  fillTarget?: HTMLElement | null
}>()
const { locale } = useI18n()
const w = computed(() => wordsFor(locale.value))

interface TerminalWindowItem { id: string; key: string; session: TerminalSession; z: number; quiet: boolean }
const windows = ref<TerminalWindowItem[]>([])
const focusedId = ref<string | null>(null)
const refs = new Map<string, InstanceType<typeof FlowTerminalWindow>>()
function setWindow(id: string, el: unknown) { if (el) refs.set(id, el as InstanceType<typeof FlowTerminalWindow>); else refs.delete(id) }
const titleOf = (id: string) => props.tabs.find(tab => tab.flowId === id)?.name || id
let alive = true

function focus(id: string) {
  const win = windows.value.find(x => x.id === id)
  if (!win) return
  focusedId.value = id
  win.z = allocateOverlayZIndex()
}

/* ── Modeless ↔ Designer ── */
const place = createTerminalPlaceState()
const hasWindow = (id: string) => windows.value.some(x => x.id === id)
const designerNow = (id: string) => isDesignerNow(place, id, hasWindow(id), !!props.fillTarget)
/** The open Flow's terminal fills the Designer area: the Center column shows the fill place over the Canvas,
 *  the Inspector and the Minimap (they stay mounted under it and come back as they were). */
function designerActive(flowId: string | null): boolean {
  return !!flowId && designerNow(flowId)
}
/** [⇲ To Designer] (true) / [⇱ To modeless window] (false) of a Flow's terminal. */
async function setDesigner(id: string, on: boolean) {
  if (on && !props.fillTarget) return
  if (on) toDesigner(place, id); else toModeless(place, id)
  await bringUp(id)
}

/* ── status of the open Flow (the toolbar button) ── */
let statusSeq = 0
async function refreshStatus(): Promise<TerminalStatus | null> {
  const id = props.flowId
  const seq = ++statusSeq
  if (!id || !systemCan('system.settings.manage')) { flowTerminalUi.status = null; return null }
  try {
    const status = await readTerminalStatus(id)
    if (alive && seq === statusSeq) flowTerminalUi.status = status
    return status
  } catch {
    if (alive && seq === statusSeq) flowTerminalUi.status = null
    return null
  }
}
/** A Flow was opened: its running shell, if any, gets its window back. */
async function enterFlow(id: string | null) {
  const status = await refreshStatus()
  if (!alive || !id || props.flowId !== id || hasWindow(id)) return
  if (status?.flow_session_id) await openFor(id, true)
}

/* ── open / close ── */
const opening = new Map<string, { quiet: boolean; done: Promise<void> }>()
/** Opens the open Flow's terminal, or brings it up: the floating window to the front (and back from minimized), the
 *  Designer-filling one gets the keyboard. */
async function open() {
  const id = props.flowId
  if (!id) return
  if (windows.value.some(x => x.id === id)) { await bringUp(id); return }
  await openFor(id)
}
async function bringUp(id: string) {
  focus(id)
  await nextTick()
  refs.get(id)?.reveal()
}
/** quiet = the window comes back by itself: the shell is not taken from another screen, the keyboard stays where it is
 *  and a refusal says nothing. */
async function openFor(id: string, quiet = false): Promise<void> {
  const pending = opening.get(id)
  if (pending) {
    // [Terminal] pressed while the quiet request is still out: wait for it, then do what the person asked.
    if (quiet || !pending.quiet) return
    await pending.done
    if (!alive) return
    if (hasWindow(id)) await bringUp(id)
    else await openFor(id)
    return
  }
  const done = requestWindow(id, quiet)
  opening.set(id, { quiet, done })
  try { await done } finally { opening.delete(id) }
}
async function requestWindow(id: string, quiet: boolean) {
  try {
    const session = await openTerminalSession(id, FIRST_COLS, FIRST_ROWS, { clientId: terminalClientId(), takeOver: !quiet })
    // The Flow tab was closed meanwhile: the shell goes on without a window.
    if (!alive || !props.tabs.some(tab => tab.flowId === id)) return
    windows.value.push({ id, key: session.session_id, session, quiet, z: allocateOverlayZIndex() })
    if (!quiet) await bringUp(id)
  } catch (error) {
    if (alive && !quiet) await openRefused(id, openFailureOf(error))
  } finally {
    if (alive) void refreshStatus()
  }
}

/* ── three shells already ── */
const limit = ref<(TerminalSessionList & { flowId: string }) | null>(null)
async function showLimit(flowId: string) {
  try {
    const list = await listTerminalSessions()
    if (alive) limit.value = { ...list, flowId }
  } catch {
    if (alive) notify('failed')
  }
}
async function openAfterLimit() {
  const id = limit.value?.flowId
  limit.value = null
  if (id) await openFor(id)
}
function drop(id: string) {
  windows.value = windows.value.filter(x => x.id !== id)
  forgetFlow(place, id)
  if (focusedId.value === id) focusedId.value = windows.value.at(-1)?.id ?? null
}
/** A window goes away: [✕] (the shell has ended), a shell that moved to another screen or a closed Flow tab (the shell
 *  goes on). The Canvas · Inspector · Minimap come back; the next window opens floating. */
function close(id: string) {
  drop(id)
  void refreshStatus()
}
/** [Open again] of an ended terminal: a new session for the same Flow, in the same place (floating / Designer). */
async function reopen(id: string) {
  windows.value = windows.value.filter(x => x.id !== id)
  await nextTick()
  await openFor(id)
}

// The permission is watched too: after a reload its answer may arrive after the Flow is already open.
watch([() => props.flowId, () => systemCan('system.settings.manage')], ([id], [before]) => {
  if (id && id !== before && hasWindow(id)) focus(id)
  void enterFlow(id)
}, { immediate: true })
// A closed Flow tab takes its window with it; the shell goes on.
watch(() => props.tabs.map(tab => tab.flowId).join('\n'), () => {
  const open = new Set(props.tabs.map(tab => tab.flowId))
  for (const win of windows.value.filter(x => !open.has(x.id))) close(win.id)
  for (const id of Object.keys(place.designer)) if (!open.has(id)) forgetFlow(place, id)
})
watch(() => windows.value.map(x => x.id), ids => {
  flowTerminalUi.openFlows = Object.fromEntries(ids.map(id => [id, true]))
}, { immediate: true })
watch(() => !!props.flowId && windows.value.some(x => x.id === props.flowId), on => { flowTerminalUi.currentOpen = on }, { immediate: true })

/* ── notices ── */
const toasts = ref<ToastHostItem[]>([])
let toastSeq = 0
type ToldFailure = 'not_admin' | 'no_cwd' | 'failed'
const FAILURE_WORD: Record<ToldFailure, 'notAdmin' | 'noCwd' | 'failed'> = { not_admin: 'notAdmin', no_cwd: 'noCwd', failed: 'failed' }
function notify(failure: ToldFailure) {
  const tone = failure === 'failed' ? 'danger' : 'warning'
  toasts.value = [...toasts.value, { id: ++toastSeq, tone, message: w.value[FAILURE_WORD[failure]] }]
}
async function openRefused(id: string, failure: OpenFailure) {
  if (failure === 'limit') await showLimit(id)
  // `in_use` / `ended` answer only requests that leave a shell elsewhere or name one: nothing to tell.
  else if (failure !== 'in_use' && failure !== 'ended') notify(failure)
}
function dismissToast(id: string | number) { toasts.value = toasts.value.filter(item => item.id !== id) }

onMounted(() => { flowTerminalUi.open = () => { void open() } })
onBeforeUnmount(() => {
  alive = false
  flowTerminalUi.open = null
  flowTerminalUi.status = null
  flowTerminalUi.openFlows = {}
  flowTerminalUi.currentOpen = false
})
defineExpose({ open, close, refreshStatus, designerActive, setDesigner })
</script>
