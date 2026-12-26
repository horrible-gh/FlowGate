<template>
  <div class="branches" data-test="station-branches">
    <div class="branches-head">
      <b>{{ word('branches') }}</b>
      <button v-if="canCreate" type="button" class="branches-new" :disabled="busy" data-test="station-new" @click="emit('create', $event.currentTarget as HTMLElement)"><GitIcon name="add" />{{ word('create') }}</button>
    </div>
    <input v-model="search" type="search" :placeholder="word('find')" :aria-label="word('find')" />
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="loading && !branches.length" role="status">{{ word('loading') }}</p>
    <div class="branches-list">
      <section v-for="{ group, count, parts } in groups" :key="group" class="branch-group" :aria-label="word(`group.${group}`)" :data-group="group">
        <button type="button" class="branch-group-head" :aria-expanded="isOpen(group)" @click="toggle(group)">
          <span aria-hidden="true">{{ isOpen(group) ? '▾' : '▸' }}</span>
          <GitIcon class="branch-group-icon" :name="GROUP_ICONS[group]" />{{ word(`group.${group}`) }}<small>{{ count }}</small>
        </button>
        <template v-if="isOpen(group)">
          <div v-for="part in parts.filter(({ within }) => !within || isOpen(within))" :key="part.key" class="branch-part" :role="part.kind === 'plain' ? undefined : 'group'" :aria-label="nameOf(part) || undefined" :data-part="part.kind">
            <button v-if="part.kind !== 'plain'" type="button" class="branch-group-head" :title="part.kind === 'parent' ? part.name : undefined" :aria-expanded="isOpen(part.key)" @click="toggle(part.key)">
              <span aria-hidden="true">{{ isOpen(part.key) ? '▾' : '▸' }}</span>
              <span class="branch-part-name">{{ nameOf(part) }}</span><small>{{ part.count }}</small>
            </button>
            <template v-if="part.kind === 'plain' || isOpen(part.key)">
              <div v-for="row in part.rows" :key="row.name" class="branch-row" :class="{ 'is-picked': isPicked(row) }" :data-branch="row.name" @contextmenu="onContextMenu(row, $event)">
                <button type="button" class="branch-pick" :title="row.name" :aria-current="isPicked(row) || undefined" @click="emit('choose', row)">
                  <template v-if="row.flow"><span class="branch-flow">{{ flowNumber(row.flow) }}</span><span class="branch-name">{{ row.flow.title || row.name }}</span></template>
                  <span v-else class="branch-name is-code"><i>{{ folderOf(row.name) }}</i>{{ row.name.slice(folderOf(row.name).length) }}</span>
                  <span v-if="row.state" class="branch-state" role="img" :style="{ color: STATE_COLORS[row.state] }" :title="word(`state.${row.state}`)" :aria-label="word(`state.${row.state}`)"><GitIcon :name="row.state" /></span>
                  <small v-else-if="row.distance && countsOf(row.distance)" :title="word(`against_${row.distance.against}`)">{{ countsOf(row.distance) }}</small>
                </button>
                <button v-if="hasActions(row)" type="button" class="branch-more" :disabled="busy" aria-haspopup="menu" :title="word('row_actions')" :aria-label="word('row_actions')" @click="openMenu(row, $event.currentTarget as HTMLElement)"><GitIcon name="more" /></button>
              </div>
            </template>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>

<script lang="ts">
/** The icon of each branch group, also on the badge of the right column. */
export const GROUP_ICONS: Record<BranchGroup, GitIconName> = { base: 'star', local: 'git', remote: 'cloud', managed: 'flow' }
</script>

<script setup lang="ts">
// The Git station's left column: the project's branches in four groups, the Flows by the branch each was started from,
// with their distance and the states that need a look.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import GitIcon, { type GitIconName } from './GitIcon.vue'
import { branchGroups, type BranchGroup, type BranchPart, type BranchRow, type Distance, type MenuPlace, type PickAction } from './stationBranches'
import { flowNumber, STATE_COLORS, type StationPick } from './stationGraph'
import type { StationBranch, StationHistory, StationMerge } from './stationWire'

const props = withDefaults(defineProps<{
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  history: StationHistory | null
  pick: StationPick | null
  loading: boolean
  error: string
  canCreate: boolean
  /** An action of this project is running. */
  busy: boolean
  /** What may be done with a row. */
  actionsOf?: (pick: StationPick) => PickAction[]
}>(), { actionsOf: () => [] })
const emit = defineEmits<{
  choose: [row: BranchRow]
  pickMenu: [pick: StationPick, at: MenuPlace]
  create: [button: HTMLElement]
}>()

const { t } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const search = ref('')
const groups = computed(() => branchGroups(props.branches, props.merges, props.history, search.value))
/** The groups and parts that were pressed: each is the other way round than at first. */
const turned = ref<ReadonlySet<string>>(new Set<string>())
/** What is done with is folded at first. */
const closedParts = computed(() => new Set(groups.value.flatMap(({ parts }) => parts.filter(({ kind }) => kind === 'merged' || kind === 'old').map(({ key }) => key))))
/** A search shows what it found in every group. */
const isOpen = (key: string): boolean => !!search.value.trim() || turned.value.has(key) === closedParts.value.has(key)
function toggle(key: string): void {
  const next = new Set(turned.value)
  if (!next.delete(key)) next.add(key)
  turned.value = next
}
const nameOf = ({ kind, name }: BranchPart): string => (kind === 'merged' || kind === 'old' ? word(`flows_${kind}`) : name)
function isPicked({ name, branch, flow }: BranchRow): boolean {
  const { pick } = props
  // A Flow picked on the merge it landed with is a place of the past, not this row.
  if (pick?.kind === 'flow') return !pick.sha && flow?.groupId === pick.groupId
  return pick?.kind === 'branch' && pick.name === name && pick.remote === (branch?.kind === 'remote_only')
}
const pickOf = ({ name, branch, flow }: BranchRow): StationPick => (flow ? { kind: 'flow', groupId: flow.groupId } : { kind: 'branch', name, remote: branch?.kind === 'remote_only' })
const hasActions = (row: BranchRow): boolean => props.actionsOf(pickOf(row)).length > 0
function openMenu(row: BranchRow, at: MenuPlace): void {
  emit('choose', row)
  emit('pickMenu', pickOf(row), at)
}
function onContextMenu(row: BranchRow, event: MouseEvent): void {
  if (props.busy || !hasActions(row)) return
  event.preventDefault()
  openMenu(row, { x: event.clientX, y: event.clientY })
}
/** `fix/` of `fix/login`. */
const folderOf = (name: string): string => name.slice(0, name.lastIndexOf('/') + 1)
/** Only the numbers above zero. */
const countsOf = ({ ahead, behind }: Distance): string => [ahead && `↑${ahead}`, behind && `↓${behind}`].filter(Boolean).join(' ')
</script>

<style scoped>
.branches { --indent: 17px; display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; padding: 10px; }
.branches p { margin: 0; color: var(--fg2-muted); }
.branches p[role='alert'] { color: var(--fg2-status-danger-fg); }
.branches button { font: inherit; cursor: pointer; }
.branches button:disabled { opacity: var(--fg2-control-disabled-opacity-strong); cursor: default; }
.branches button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: -2px; }
.branches-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; min-height: 28px; color: var(--fg2-text-2); }
.branches-new { display: inline-flex; align-items: center; gap: 5px; height: 28px; padding: 0 9px 0 6px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: none; color: var(--fg2-text-2); white-space: nowrap; }
.branches input { flex: none; min-width: 0; padding: 6px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: var(--fg2-control-surface-flat); color: var(--fg2-control-fg); font: inherit; }
.branches-list { flex: 1; min-height: 0; margin: 0 -4px; overflow: auto; }
.branch-group { padding-bottom: 4px; }
.branch-group + .branch-group { padding-top: 4px; border-top: 1px solid var(--fg2-line); }
.branches .branch-group-head { display: flex; align-items: center; gap: 8px; width: 100%; height: 30px; padding: 0 9px 0 7px; border: 0; border-radius: var(--fg2-theme-r, 7px); background: none; color: var(--fg2-muted); font-size: var(--fg2-theme-fs-sub, 12.5px); font-weight: 650; text-align: left; }
.branches .branch-group-head:hover { background: var(--fg2-splitter-hover-bg); }
.branch-group-head small { margin-left: auto; font-size: inherit; font-weight: 500; opacity: 0.8; }
.branch-group-icon { opacity: 0.7; }
.branch-group[data-group='base'] .branch-group-icon { color: var(--fg2-blue); }
.branch-group[data-group='local'] .branch-group-icon { color: var(--fg2-status-success-fg); }
.branch-group[data-group='remote'] .branch-group-icon { color: var(--fg2-text-2); }
.branch-group[data-group='managed'] .branch-group-icon { color: var(--fg2-purple); }
.branch-part { --depth: 5px; }
.branch-part[data-part='plain'] { --depth: 0px; }
.branch-part[data-part='merged'] { --depth: 10px; }
.branches .branch-part > .branch-group-head { width: calc(100% - var(--indent) - var(--depth) + 9px); height: 28px; margin-left: calc(var(--indent) + var(--depth) - 9px); padding-left: 4px; color: var(--fg2-text-2); }
.branch-part-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.branch-row { display: flex; align-items: center; margin-left: calc(var(--indent) + var(--depth)); border-radius: var(--fg2-theme-r, 6px); color: var(--fg2-text-2); }
.branch-row:hover { background: var(--fg2-splitter-hover-bg); }
.branch-row.is-picked { background: var(--fg2-selected, var(--fg2-splitter-active-bg)); color: var(--fg2-text); }
.branch-row button { height: 29px; border: 0; background: none; color: inherit; }
.branch-pick { display: flex; flex: 1; align-items: center; gap: 6px; min-width: 0; padding: 0 2px 0 7px; text-align: left; }
.branch-flow { flex: none; min-width: 28px; color: var(--fg2-purple); font: 700 var(--fg2-theme-fs-xs, 11.5px) ui-monospace, Consolas, 'Liberation Mono', monospace; }
.branch-name { flex: 1; min-width: 0; overflow: hidden; font-size: 13px; font-weight: 500; text-overflow: ellipsis; white-space: nowrap; }
.branch-name.is-code { font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; }
.branch-name i { color: var(--fg2-text-3); font-style: normal; font-weight: 400; }
.branch-row.is-picked .branch-name i { color: var(--fg2-text-2); }
.branch-state { display: inline-flex; flex: none; }
.branch-pick small { flex: none; color: var(--fg2-muted); font-size: var(--fg2-theme-fs-xs, 11.5px); white-space: nowrap; }
.branch-row.is-picked .branch-pick small { color: var(--fg2-theme-text-2, var(--fg2-muted)); }
.branch-row .branch-more { display: grid; flex: none; place-items: center; width: 24px; height: 24px; padding: 0; border-radius: var(--fg2-theme-r, 6px); opacity: 0; }
.branch-row .branch-more:hover:not(:disabled) { background: var(--fg2-splitter-active-bg); }
.branches .branch-row:hover .branch-more:not(:disabled),
.branches .branch-row:focus-within .branch-more:not(:disabled),
.branches .branch-row.is-picked .branch-more:not(:disabled) { opacity: 1; }
/* No pointer to rest on a row: the menu button is always there, dimmed. The input is 44px, a row 34px, the others 32px with a 44px area. */
html[data-device]:not([data-device='desktop']) .branch-row .branch-more { width: 34px; opacity: 0.6; }
html[data-device]:not([data-device='desktop']) .branches input { min-height:44px; font-size:16px }
html[data-device]:not([data-device='desktop']) .branch-row button { min-height:34px }
html[data-device]:not([data-device='desktop']) .branch-group-head { min-height: 34px; }
html[data-device]:not([data-device='desktop']) .branches-new { position: relative; height: 32px; }
html[data-device]:not([data-device='desktop']) .branches-new::after { content: ''; position: absolute; inset: -6px 0; }
/* A phone's: the search and the button are one line without a title, and the page scrolls instead of the list. Its sizes go over the touch sizes above. */
.branches.is-phone { --indent: 8px; flex-flow: row wrap; gap: 10px 8px; padding: 10px 10px 0; }
.branches.is-phone .branches-head { display: contents; }
.branches.is-phone .branches-head b { display: none; }
.branches.is-phone p, .branches.is-phone .branches-list { flex: 1 0 100%; min-width: 0; }
.branches.is-phone .branches-list { margin: 0 -2px; overflow: visible; }
html[data-device] .branches.is-phone input { box-sizing: border-box; flex: 1 1 0; order: -1; height: 40px; min-height: 0; padding: 0 11px; font-size: 16px; }
html[data-device] .branches.is-phone .branches-new { height: 40px; padding: 0 13px 0 10px; border-radius: var(--fg2-control-radius); font-weight: 650; }
.branches.is-phone .branch-group-head, .branches.is-phone .branch-part > .branch-group-head { height: 40px; font-size: var(--fg2-theme-fs-body, 13.5px); }
.branches.is-phone .branch-row button { height: 44px; }
.branches.is-phone .branch-pick { padding-right: 8px; }
.branches.is-phone .branch-name { font-size: var(--fg2-theme-fs-body, 14.5px); }
.branches.is-phone .branch-flow { min-width: 32px; font-size: 13px; }
.branches.is-phone .branch-pick small { font-size: 13px; }
</style>
