<template>
  <section class="detail" :aria-label="word('picked')" data-test="station-detail">
    <template v-if="flow">
      <h3>{{ flowTitle(flow) }}</h3>
      <button type="button" class="detail-open" data-test="open-flow" @click="emit('openFlow', flow)">{{ word('open_flow') }}</button>
      <dl>
        <template v-if="flow.state">
          <dt>{{ word('status') }}</dt>
          <dd class="detail-state" :style="{ color: STATE_COLORS[flow.state] }"><GitIcon :name="flow.state" />{{ word(`state.${flow.state}`) }}</dd>
        </template>
        <template v-if="flow.branch">
          <dt>{{ word('branch') }}</dt>
          <dd class="detail-code">{{ flow.branch }}</dd>
        </template>
      </dl>
    </template>
    <template v-else-if="commit">
      <h3>{{ commit.subject }}</h3>
      <dl>
        <dt>{{ word('commit') }}</dt>
        <dd class="detail-code">{{ commit.sha }}</dd>
        <dd><CopyButton :text="commit.sha" :label="word('copy')" :done-label="word('copied')" :failed-label="word('copy_failed')" /></dd>
        <dt>{{ word('author') }}</dt>
        <dd>{{ commit.author }}</dd>
        <dt>{{ word('time') }}</dt>
        <dd>{{ timeOf(commit.committedAt) }}</dd>
      </dl>
    </template>
    <template v-else-if="branch">
      <h3 class="detail-code">{{ branch.name }}</h3>
      <p v-if="branch.ahead !== null || branch.behind !== null" class="detail-counts"><span v-if="branch.ahead !== null">↑ {{ branch.ahead }}</span><span v-if="branch.behind !== null">↓ {{ branch.behind }}</span></p>
      <p v-if="branch.merging" class="detail-state" :style="{ color: STATE_COLORS.merging }"><GitIcon name="merging" />{{ word('state.merging') }}</p>
      <div v-if="branch.row && branch.actions.length" class="detail-actions">
        <template v-for="{ op, blocked } in branch.actions" :key="op">
          <button type="button" :class="{ 'is-danger': op === 'delete' }" :disabled="busy || blocked !== null" :data-op="op" @click="emit('act', op, branch.row, $event.currentTarget as HTMLElement)"><GitIcon :name="OP_ICONS[op]" />{{ word(op) }}</button>
          <small v-if="blocked" :data-blocked="op">{{ t(blockedKey(blocked, te)) }}</small>
        </template>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
// The Git station's right column: the commit, Flow or branch picked on the graph or in the branch list.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import CopyButton from '../../components/ui/CopyButton.vue'
import GitIcon from './GitIcon.vue'
import { blockedKey, branchActions, isMerging, OP_ICONS, type BranchOp, type StationRights } from './stationBranches'
import { flowTitle, STATE_COLORS, type StationPick } from './stationGraph'
import type { StationBranch, StationFlow, StationHistory, StationMerge } from './stationWire'

const props = defineProps<{
  pick: StationPick | null
  history: StationHistory | null
  branches: readonly StationBranch[]
  merges: readonly StationMerge[]
  rights: StationRights
  /** An action of this project is running. */
  busy: boolean
}>()
const emit = defineEmits<{ openFlow: [flow: StationFlow]; act: [op: BranchOp, branch: StationBranch, button: HTMLElement] }>()

const { t, te, locale } = useI18n({ useScope: 'global' })
const word = (key: string): string => t(`gui.git.station.${key}`)

const flow = computed(() => {
  const { pick, history } = props
  return pick?.kind === 'flow' ? history?.flows.find((item) => item.groupId === pick.groupId) ?? null : null
})
const commit = computed(() => {
  const { pick, history } = props
  return pick?.kind === 'commit' ? history?.commits.find((item) => item.sha === pick.sha) ?? null : null
})
const branch = computed(() => {
  const { pick, history } = props
  if (pick?.kind !== 'branch') return null
  const row = props.branches.find((item) => item.name === pick.name && (item.kind === 'remote_only') === pick.remote) ?? null
  // The base is counted against origin, every other branch against the base.
  const counts = !pick.remote && history?.base.branch === pick.name ? history.base : row
  return {
    name: pick.remote ? `origin/${pick.name}` : pick.name,
    ahead: counts?.ahead ?? null,
    behind: counts?.behind ?? null,
    merging: !pick.remote && isMerging(props.merges, pick.name),
    row,
    actions: row ? branchActions(row, props.rights) : [],
  }
})

function timeOf(value: string | null): string {
  const date = new Date(value ?? '')
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleString(locale.value)
}
</script>

<style scoped>
.detail { display: flex; flex-direction: column; gap: 10px; min-width: 0; padding: 12px; overflow: auto; }
.detail h3 { margin: 0; color: var(--fg2-text); font-size: 14px; overflow-wrap: anywhere; }
.detail dl { display: grid; gap: 4px; margin: 0; }
.detail dt { margin-top: 6px; color: var(--fg2-muted); }
.detail dd { margin: 0; overflow-wrap: anywhere; }
.detail-state { display: flex; align-items: center; gap: 6px; font-weight: 600; }
.detail-code { font-family: ui-monospace, Consolas, 'Liberation Mono', monospace; }
.detail-counts { display: flex; gap: 12px; margin: 0; font-weight: 600; }
.detail-open { align-self: flex-start; height: 30px; padding: 0 12px; border: 1px solid var(--fg2-status-info-border); border-radius: var(--fg2-control-radius-sm); background: var(--fg2-status-info-bg); color: var(--fg2-status-info-fg); font: inherit; cursor: pointer; }
html[data-device]:not([data-device='desktop']) .detail-actions button { position: relative; min-height: 32px; }
html[data-device]:not([data-device='desktop']) .detail-actions button::after { content: ''; position: absolute; inset: -6px 0; }
.detail p { margin: 0; }
.detail-actions { display: grid; justify-items: start; gap: 12px; }
.detail-actions button { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 11px 0 8px; border: 1px solid var(--fg2-line-strong); border-radius: var(--fg2-control-radius-sm); background: none; color: var(--fg2-text-2); font: inherit; cursor: pointer; }
.detail-actions button.is-danger { border-color: var(--fg2-status-danger-border); background: var(--fg2-status-danger-bg); color: var(--fg2-status-danger-fg); }
.detail-actions button:disabled { opacity: var(--fg2-control-disabled-opacity-strong); cursor: default; }
.detail-actions button:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 1px; }
.detail-actions small { margin-top: -6px; color: var(--fg2-muted); }
.detail-open:focus-visible { outline: 2px solid var(--fg2-focus); outline-offset: 2px; }
</style>
