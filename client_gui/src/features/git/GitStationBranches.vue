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
      <section v-for="{ group, rows } in groups" :key="group" class="branch-group" :aria-label="word(`group.${group}`)" :data-group="group">
        <button type="button" class="branch-group-head" :aria-expanded="isOpen(group)" @click="toggle(group)">
          <span aria-hidden="true">{{ isOpen(group) ? '▾' : '▸' }}</span>
          <GitIcon class="branch-group-icon" :name="ICONS[group]" />{{ word(`group.${group}`) }}<small>{{ rows.length }}</small>
        </button>
        <template v-if="isOpen(group)">
          <div v-for="row in rows" :key="row.name" class="branch-row" :class="{ 'is-picked': isPicked(row) }" :data-branch="row.name">
            <button type="button" class="branch-pick" :title="row.name" :aria-current="isPicked(row) || undefined" @click="emit('choose', row)">
              <template v-if="row.flow"><span class="branch-flow">{{ flowNumber(row.flow) }}</span><span class="branch-name">{{ row.flow.title || row.name }}</span></template>
              <span v-else class="branch-name">{{ row.name }}</span>
              <span v-if="row.state" class="branch-state" role="img" :style="{ color: STATE_COLORS[row.state] }" :title="word(`state.${row.state}`)" :aria-label="word(`state.${row.state}`)"><GitIcon :name="row.state" /></span>
              <small v-if="row.ahead !== null">↑{{ row.ahead }}</small>
              <small v-if="row.behind !== null">↓{{ row.behind }}</small>
            </button>
            <button v-if="row.branch && hasMenu(row.branch)" type="button" class="branch-more" :disabled="busy" aria-haspopup="menu" :title="word('more')" :aria-label="word('more')" @click="emit('menu', row, $event.currentTarget as HTMLElement)"><GitIcon name="more" /></button>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
// The Git station's left column: the project's branches in four groups, with their distance and the states that need a look.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import GitIcon, { type GitIconName } from './GitIcon.vue'
import { branchGroups, type BranchGroup, type BranchRow } from './stationBranches'
import { flowNumber, STATE_COLORS, type StationPick } from './stationGraph'
import type { StationBranch, StationHistory, StationMerge } from './stationWire'

const props = defineProps<{
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  history: StationHistory | null
  pick: StationPick | null
  loading: boolean
  error: string
  canCreate: boolean
  /** An action of this project is running. */
  busy: boolean
  /** Something can be done with the branch. */
  hasMenu: (branch: StationBranch) => boolean
}>()
const emit = defineEmits<{
  choose: [row: BranchRow]
  menu: [row: BranchRow, button: HTMLElement]
  create: [button: HTMLElement]
}>()

const ICONS: Record<BranchGroup, GitIconName> = { base: 'star', local: 'git', remote: 'cloud', managed: 'flow' }

const { t } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const search = ref('')
const folded = ref<ReadonlySet<BranchGroup>>(new Set<BranchGroup>(['managed']))
const groups = computed(() => branchGroups(props.branches, props.merges, props.history, search.value))
/** A search shows what it found in every group. */
const isOpen = (group: BranchGroup): boolean => !!search.value.trim() || !folded.value.has(group)
function toggle(group: BranchGroup): void {
  const next = new Set(folded.value)
  if (!next.delete(group)) next.add(group)
  folded.value = next
}
function isPicked({ name, branch, flow }: BranchRow): boolean {
  const { pick } = props
  if (pick?.kind === 'flow') return flow?.groupId === pick.groupId
  return pick?.kind === 'branch' && pick.name === name && pick.remote === (branch?.kind === 'remote_only')
}
</script>

<style scoped>
.branches { display: flex; flex-direction: column; gap: 8px; min-width: 0; min-height: 0; padding: 10px; }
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
.branch-group-head { display: flex; align-items: center; gap: 7px; width: 100%; height: 28px; padding: 0 6px; border: 0; background: none; color: var(--fg2-muted); text-align: left; }
.branch-group-head small { margin-left: auto; }
.branch-group[data-group='base'] .branch-group-icon { color: var(--fg2-blue); }
.branch-group[data-group='local'] .branch-group-icon { color: var(--fg2-status-success-fg); }
.branch-group[data-group='remote'] .branch-group-icon { color: var(--fg2-text-2); }
.branch-group[data-group='managed'] .branch-group-icon { color: var(--fg2-purple); }
.branch-row { display: flex; align-items: center; margin-left: 16px; border-radius: 6px; color: var(--fg2-text-2); }
.branch-row:hover { background: var(--fg2-splitter-hover-bg); }
.branch-row.is-picked { background: var(--fg2-splitter-active-bg); color: var(--fg2-text); }
.branch-row button { height: 28px; border: 0; background: none; color: inherit; }
.branch-pick { display: flex; flex: 1; align-items: center; gap: 6px; min-width: 0; padding: 0 2px 0 7px; text-align: left; }
.branch-flow { flex: none; color: var(--fg2-muted); }
.branch-name { flex: 1; min-width: 0; overflow: hidden; font-weight: 400; text-overflow: ellipsis; white-space: nowrap; }
.branch-state { display: inline-flex; flex: none; }
.branch-pick small { flex: none; color: var(--fg2-muted); }
.branch-more { flex: none; width: 26px; padding: 0; opacity: 0; }
.branches .branch-row:hover .branch-more:not(:disabled),
.branches .branch-row:focus-within .branch-more:not(:disabled),
.branches .branch-row.is-picked .branch-more:not(:disabled) { opacity: 1; }
/* No pointer to rest on a row: the menu button is always there, dimmed. The input is 44px, a row 34px, the others 32px with a 44px area. */
html[data-device]:not([data-device='desktop']) .branch-more { width: 34px; opacity: 0.6; }
html[data-device]:not([data-device='desktop']) .branches input { min-height:44px; font-size:16px }
html[data-device]:not([data-device='desktop']) .branch-row button { min-height:34px }
html[data-device]:not([data-device='desktop']) .branch-group-head { min-height: 34px; }
html[data-device]:not([data-device='desktop']) .branches-new { position: relative; height: 32px; }
html[data-device]:not([data-device='desktop']) .branches-new::after { content: ''; position: absolute; inset: -6px 0; }
</style>
