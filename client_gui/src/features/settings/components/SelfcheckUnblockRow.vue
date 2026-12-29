<template>
  <div class="fgs-row sur" :data-setting="item.key">
    <div class="fgs-row-label">
      <label>{{ label }}</label>
      <small v-if="hint">{{ hint }}</small>
      <small v-if="problem" class="fgs-error" role="alert" data-testid="setting-problem">{{ problem }}</small>
    </div>
    <div class="fgs-row-ctrl sur-ctrl">
      <span class="sur-slot">
        <button
          v-if="picked.size"
          type="button"
          class="fgs-btn ghost sm sur-reset"
          :title="t('gui.settings.run.unblock.reset')"
          :aria-label="t('gui.settings.run.unblock.reset')"
          data-testid="unblock-reset"
          @click="set([])"
        >↺</button>
      </span>
      <button type="button" class="fgs-btn sm sur-open" data-testid="unblock-open" @click="show('all')">
        <span v-if="picked.size" class="sur-n">{{ t('gui.settings.run.unblock.count', { n: picked.size }) }}</span>
        <span v-else class="sur-none">{{ t('gui.settings.run.unblock.none') }}</span>
        <span v-if="fetching.length" class="sur-fetch" data-testid="unblock-fetch">· {{ t('gui.settings.run.unblock.fetch', { n: fetching.length }) }}</span>
        <span class="sur-pick">· {{ t('gui.settings.run.unblock.pick') }} ▸</span>
      </button>
    </div>

    <ModalShell :open="open" size="md" surface-class="sur-dialog" phone-full close-on-backdrop :aria-label="t('gui.settings.run.unblock.title')" @close="open = false">
      <template #header><h2 class="fgs-modal-title">{{ t('gui.settings.run.unblock.title') }}</h2></template>
      <div class="sur-body" data-testid="unblock-dialog">
        <p class="sur-lead" data-testid="unblock-not-listed">{{ t('gui.settings.run.unblock.not_listed') }}</p>
        <div class="sur-scope" data-testid="unblock-scope">
          <span v-for="place in APPLIES" :key="place" class="sur-chip on"><span aria-hidden="true">✓ </span>{{ t(`gui.settings.run.unblock.scope.${place}`) }}</span>
          <span class="sur-chip">{{ t('gui.settings.run.unblock.scope.edit') }}</span>
        </div>
        <p class="sur-sub">{{ t('gui.settings.run.unblock.applies') }}</p>
        <div class="sur-bar">
          <div class="sur-tabs" role="tablist">
            <button type="button" role="tab" class="sur-tab" :class="{ on: view === 'all' }" :aria-selected="view === 'all'"
              data-testid="unblock-view-all" @click="view = 'all'">{{ t('gui.settings.run.unblock.all', { n: total }) }}</button>
            <button type="button" role="tab" class="sur-tab" :class="{ on: view === 'open' }" :aria-selected="view === 'open'"
              data-testid="unblock-view-open" @click="view = 'open'">{{ t('gui.settings.run.unblock.open', { n: picked.size }) }}</button>
          </div>
          <input v-model="query" class="fgs-input sur-search" type="search" autocomplete="off" spellcheck="false"
            :placeholder="t('gui.settings.run.unblock.search')" :aria-label="t('gui.settings.run.unblock.search')" data-testid="unblock-search" />
        </div>
        <div class="sur-list">
          <section v-for="group in shown" :key="group.id" class="sur-group" :class="{ locked: group.locked }" :data-group="group.id">
            <header class="sur-ghead">
              <strong><span v-if="group.locked" aria-hidden="true">🔒 </span>{{ groupLabel(group.id) }}</strong>
              <span class="sur-gcount">{{ group.locked ? t('gui.settings.run.unblock.locked') : `${group.open} / ${group.all}` }}</span>
              <span v-if="group.mark" class="sur-mark" data-testid="unblock-group-mark">{{ t(`gui.settings.run.unblock.marks.${group.mark}`) }}</span>
              <button v-if="!group.locked && !needle" type="button" class="fgs-btn ghost sm sur-bulk" data-testid="unblock-bulk"
                @click="bulk(group.id, group.open < group.all)">
                {{ group.open < group.all ? t('gui.settings.run.unblock.open_all') : t('gui.settings.run.unblock.close_all') }}
              </button>
            </header>
            <div class="sur-names">
              <button
                v-for="name in group.names"
                :key="name"
                type="button"
                class="sur-name"
                :class="{ on: picked.has(name), fetch: picked.has(name) && fetchSet.has(name) }"
                :disabled="group.locked"
                :aria-pressed="group.locked ? undefined : picked.has(name)"
                :title="nameTitle(group.locked, name)"
                :data-name="name"
                @click="toggle(name)"
              ><span v-if="picked.has(name)" aria-hidden="true">✓ </span>{{ name }}<span v-if="!group.mark && marks[name]" class="sur-mark">{{ t(`gui.settings.run.unblock.marks.${marks[name]}`) }}</span></button>
            </div>
          </section>
          <p v-if="!shown.length" class="sur-empty" data-testid="unblock-empty">
            {{ needle ? t('gui.settings.run.unblock.empty_search') : t('gui.settings.run.unblock.empty_open') }}
          </p>
        </div>
      </div>
      <template #footer>
        <small v-if="problem" class="sur-problem sur-foot-problem" role="alert">{{ problem }}</small>
        <div class="fgs-modal-actions sur-actions">
          <button type="button" class="fgs-btn pri" data-testid="unblock-close" @click="open = false">{{ t('gui.common.close') }}</button>
        </div>
      </template>
    </ModalShell>
  </div>
</template>

<script setup lang="ts">
// System › Command execution › Blocked commands. Self-check, a Case's execution command and a chat in execute mode
// refuse the listed program names; this line unblocks some of them for this deployment without touching the server
// source. The line itself is one button whatever the number unblocked ("32unblocked · Run on demand 2 · Pick ▸"); the
// dialog lists the names by group — press a name to unblock it, press again to block it, [모두 풀기] for a whole group.
// Shells, privilege tools and programs that run another program are locked (🔒): the server refuses them as well. A
// program that is not in the list needs no registration, which the dialog says first. Every press is saved at once (the
// screen has no save button); presses made while a save is out are sent together when it returns, and a refused save
// puts the list back as the server has it.
// Execute mode has rules of its own: the server sends the names it alone refuses (two locked groups at the end) and
// the listed names it treats differently (marks). Neither is part of the deny list or of what is saved.
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import ModalShell from '@/components/ui/ModalShell.vue'
import type { DenyGroup, ExecuteMark, RuntimeItem } from '../systemRuntimeApi'

/** Where the list applies; a chat in edit mode keeps its own fixed list. */
const APPLIES = ['selfcheck', 'case', 'execute'] as const

const props = withDefaults(
  defineProps<{
    item: RuntimeItem
    label: string
    hint?: string
    /** A rule the server refused the last save for. */
    problem?: string
    /** Saves the names ("a,b,c", sorted); resolves false when the server refused. */
    save: (value: string) => Promise<boolean>
  }>(),
  { hint: '', problem: '' },
)

const { t, te } = useI18n()

const parse = (text: unknown) => new Set(String(text ?? '').split(',').map((name) => name.trim()).filter(Boolean))
const textOf = (names: Iterable<string>) => [...names].sort().join(',')

type ListedGroup = DenyGroup & { mark?: ExecuteMark | 'only' }

const marks = computed<Partial<Record<string, ExecuteMark>>>(() => props.item.execute_marks ?? {})
/** The mark every name of a group shares: shown once in its head instead of on each name. */
function sharedMark(names: string[]): ExecuteMark | undefined {
  const first = marks.value[names[0] ?? '']
  return names.every((name) => marks.value[name] === first) ? first : undefined
}
const groups = computed<ListedGroup[]>(() => [
  ...(props.item.groups ?? []).map((group) => ({ ...group, mark: sharedMark(group.names) })),
  ...(props.item.execute_groups ?? []).map((group) => ({ ...group, locked: true, mark: 'only' as const })),
])
const fetchSet = computed(() => new Set(props.item.fetch_and_run ?? []))
const lockedNames = computed(() => new Set(groups.value.filter((group) => group.locked).flatMap((group) => group.names)))
const total = computed(() => groups.value.reduce((sum, group) => sum + group.names.length, 0))

const picked = ref(new Set<string>())
let sending = false
watch(() => props.item.value, (value) => { if (!sending) picked.value = parse(value) }, { immediate: true })
const fetching = computed(() => [...picked.value].filter((name) => fetchSet.value.has(name)))

async function push() {
  if (sending) return
  sending = true
  try {
    for (;;) {
      const text = textOf(picked.value)
      if (text === textOf(parse(props.item.value))) break
      if (!(await props.save(text))) { picked.value = parse(props.item.value); break }
      if (textOf(picked.value) === text) break
    }
  } finally {
    sending = false
  }
}

function set(names: Iterable<string>) {
  picked.value = new Set([...names].filter((name) => !lockedNames.value.has(name)))
  void push()
}
function toggle(name: string) {
  const next = new Set(picked.value)
  if (!next.delete(name)) next.add(name)
  set(next)
}
function bulk(groupId: string, on: boolean) {
  const next = new Set(picked.value)
  for (const name of groups.value.find((group) => group.id === groupId)?.names ?? []) {
    if (on) next.add(name)
    else next.delete(name)
  }
  set(next)
}

const open = ref(false)
const view = ref<'all' | 'open'>('all')
const query = ref('')
const needle = computed(() => query.value.trim().toLowerCase())
function show(which: 'all' | 'open') {
  view.value = which
  query.value = ''
  open.value = true
}

const shown = computed(() => groups.value
  .map((group) => ({
    id: group.id,
    locked: group.locked,
    mark: group.mark,
    all: group.names.length,
    open: group.names.filter((name) => picked.value.has(name)).length,
    names: group.names.filter((name) =>
      (view.value === 'all' || picked.value.has(name)) && (!needle.value || name.includes(needle.value))),
  }))
  .filter((group) => group.names.length))

function groupLabel(id: string): string {
  const key = `gui.settings.run.unblock.groups.${id}`
  return te(key) ? t(key) : id
}
function nameTitle(locked: boolean, name: string): string | undefined {
  if (locked) return t('gui.settings.run.unblock.locked')
  return fetchSet.value.has(name) ? t('gui.settings.run.unblock.fetch_tip') : undefined
}
</script>

<style scoped>
.sur-ctrl { flex-wrap: nowrap; max-width: none; }
.sur-slot { width: 34px; display: inline-flex; justify-content: flex-end; flex: none; }
.sur-reset { min-width: 30px; padding: 5px 0; justify-content: center; font-size: var(--fg2-theme-fs-body, 14px); }
.sur-open { min-width: var(--asr-ctl, 188px); justify-content: flex-end; gap: 5px; white-space: nowrap; }
.sur-n { color: var(--fg2-theme-ok, #74e1c5); font-weight: 650; }
.sur-none, .sur-pick { color: var(--fg2-theme-muted, #94a8c0); }
.sur-fetch { color: var(--fg2-theme-warn, #ecc77e); }
.fgs-row-label small.fgs-error, .sur-problem { color: var(--fg2-status-danger-fg, #ff8c94); }

/* This dialog only: 560px wide, and the body's side space is the title's 22px instead of being added to the shell's. */
:global(.ui-modal-surface.ui-modal-surface--md.sur-dialog) { max-width: 560px; }
:global(.ui-modal-surface.sur-dialog > .ui-modal-body) { padding-inline: 0; }
.sur-body { display: flex; flex-direction: column; gap: 10px; padding: 12px 22px 0; }
.sur-lead { margin: 0; padding: 8px 11px; border: 1px solid var(--fg2-theme-info-line, #2b5a86); border-radius: 8px; background: var(--fg2-theme-panel, #10283f); color: var(--fg2-theme-text, #d5e8fb); font-size: 13px; }
.sur-sub { margin: 0; color: var(--fg2-theme-muted, #94a8c0); font-size: 12px; line-height: 1.45; }
.sur-scope { display: flex; flex-wrap: wrap; gap: 6px; }
.sur-chip { padding: 3px 10px; border: 1px var(--fg2-theme-solid, dashed) var(--fg2-theme-line-strong, #38516e); border-radius: 13px; color: var(--fg2-theme-muted, #94a8c0); font-size: 12px; line-height: 1.5; }
.sur-chip.on { border: 1px solid var(--fg2-theme-ok-line, #19665c); background: var(--fg2-theme-ok-bg, #0d3735); color: var(--fg2-theme-ok, #74e1c5); }
.sur-bar { display: flex; align-items: center; gap: 10px; }
.sur-tabs { display: inline-flex; border: 1px solid var(--fg2-theme-line-strong, #2b415a); border-radius: 8px; overflow: hidden; flex: none; }
.sur-tab { padding: 6px 12px; border: 0; background: transparent; color: var(--fg2-theme-muted, #94a8c0); font: inherit; font-size: var(--fg2-theme-fs-body, 12.5px); cursor: pointer; }
.sur-tab + .sur-tab { border-left: 1px solid var(--fg2-theme-line-strong, #2b415a); }
.sur-tab.on { background: var(--fg2-selected, #18426d); color: var(--fg2-theme-text, #fff); font-weight: 650; }
.sur-search { flex: 1 1 auto; min-width: 0; }
.sur-list { height: min(46vh, 420px); overflow-y: auto; padding-right: 4px; display: flex; flex-direction: column; gap: 9px; }
.sur-group { padding: 8px 10px 9px; border: 1px solid var(--fg2-theme-line-strong, #223850); border-radius: var(--fg2-theme-r, 9px); background: var(--fg2-theme-panel, #0b1c2e); }
.sur-ghead { display: flex; align-items: center; gap: 8px; min-height: 30px; margin-bottom: 6px; }
.sur-ghead strong { font-size: var(--fg2-theme-fs-body, 12.5px); color: var(--fg2-theme-text, #ebf3fe); }
.sur-gcount { color: var(--fg2-theme-muted, #7f95ad); font-size: 12px; }
.sur-mark { padding: 0 6px; border: 1px solid var(--fg2-theme-info-line, #2f5a9a); border-radius: 6px; color: var(--fg2-status-info-fg, #9cc0f5); font: 11px/1.5 system-ui, sans-serif; white-space: nowrap; }
.sur-name .sur-mark { margin-left: 5px; padding: 0; border: 0; }
.sur-bulk { margin-left: auto; min-height: 26px; padding: 3px 9px; }
.sur-names { display: flex; flex-wrap: wrap; gap: 5px; }
.sur-name { padding: 3px 9px; border: 1px solid var(--fg2-theme-line-strong, #2b415a); border-radius: 13px; background: var(--fg2-btn, #0d1d30); color: var(--fg2-theme-text-2, #c3d3e6); cursor: pointer;
  font: 12px/1.5 ui-monospace, SFMono-Regular, Consolas, 'Liberation Mono', monospace; }
.sur-name:hover:not(:disabled) { border-color: var(--fg2-field-line, #5681b1); background: var(--fg2-hover, #15304d); }
.sur-name.on { border-color: var(--fg2-theme-ok-line, #19665c); background: var(--fg2-theme-ok-bg, #0d3735); color: var(--fg2-theme-ok, #74e1c5); }
.sur-name.on.fetch { border-color: var(--fg2-theme-warn-line, #68512c); background: var(--fg2-theme-warn-bg, #382e1f); color: var(--fg2-theme-warn, #ecc77e); }
.sur-name:disabled { border-style: var(--fg2-theme-solid, dashed); background: transparent; color: var(--fg2-theme-muted, #6f839b); cursor: not-allowed; }
.sur-group.locked { border-style: var(--fg2-theme-solid, dashed); }
.sur-empty { margin: 24px 0; text-align: center; color: var(--fg2-theme-muted, #7f95ad); font-size: 13px; }
/* The footer is outside the padded body and lines up with it. */
.sur-foot-problem { padding: 6px 22px 0; }
.sur-actions { padding: 20px 22px 22px; }

/* On a phone the names scroll with the whole middle, not in a box of their own, above the footer that stays. */
.is-phone-full .sur-body { padding: 8px 0 12px; }
.is-phone-full .sur-bar { flex-wrap: wrap; }
.is-phone-full .sur-search { flex-basis: 160px; }
.is-phone-full .sur-list { height: auto; overflow: visible; padding-right: 0; }
.is-phone-full .sur-foot-problem { padding: 8px 16px 0; }
.is-phone-full .sur-actions { padding: 12px 16px; }

/* FlowGate theme only (theme.css). */
:where(:root[data-flowgate-theme]) .sur-tab.on { box-shadow: inset 0 -2px 0 var(--fg2-accent, #6eb4ff); }
</style>
