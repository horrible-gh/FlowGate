<template>
  <div class="cbb" data-testid="budget-bar" :class="{ off: !applied || budgetMb === null }">
    <div class="cbb-head">
      <b data-testid="budget-now">{{ budgetMb === null
        ? t('gui.settings.commands.budget.now_unknown', { held: gb(heldMb) })
        : t('gui.settings.commands.budget.now', { held: gb(heldMb), budget: gb(budgetMb) }) }}</b>
      <span class="cbb-src">{{ t(`gui.settings.commands.budget.${source}`) }}</span>
    </div>
    <div class="cbb-meter" role="img" :aria-label="summary">
      <i class="cbb-fit" :style="{ width: `${bar.fitPct}%` }" />
      <i v-if="bar.overPct" class="cbb-over" data-testid="budget-over" :style="{ left: `${bar.fitPct}%`, width: `${bar.overPct}%` }" />
      <i class="cbb-held" :style="{ width: `${bar.heldPct}%` }" />
      <i v-if="bar.budgetPct !== null" class="cbb-mark" data-testid="budget-mark" :style="{ left: `${bar.budgetPct}%` }" />
    </div>
    <div class="cbb-legend">
      <span class="lg held">{{ t('gui.settings.commands.budget.held') }}</span>
      <span class="lg fit">{{ t('gui.settings.commands.budget.total', { total: gb(totalMb) }) }}</span>
      <span v-if="bar.overPct" class="lg over">{{ t('gui.settings.commands.budget.over_legend') }}</span>
      <span class="cbb-end">{{ budgetText }}</span>
    </div>
    <div v-if="!applied" class="cbb-line dim" data-testid="budget-off">{{ t('gui.settings.commands.budget.not_applied') }}</div>
    <div v-else-if="budgetMb === null" class="cbb-line dim" data-testid="budget-unknown">{{ t('gui.settings.commands.budget.unknown') }}</div>
    <template v-else>
      <div
        v-for="line in blocked"
        :key="line.name"
        class="cbb-line bad"
        data-testid="budget-blocked-line"
      >{{ t('gui.settings.commands.budget.blocked', { line: line.name, ram: gb(line.ramMb), budget: gb(budgetMb ?? 0) }) }}</div>
      <div v-if="waitOverMb > 0" class="cbb-line warn" data-testid="budget-over-line">{{ t('gui.settings.commands.budget.over', { over: gb(waitOverMb) }) }}</div>
      <div v-else-if="!blocked.length" class="cbb-line ok" data-testid="budget-fits">{{ t('gui.settings.commands.budget.fits', { total: gb(totalMb) }) }}</div>
    </template>
  </div>
</template>

<script setup lang="ts">
// Command RAM Budget: the limit total (RAM × concurrency of every line) against the server's
// command RAM budget on one bar, with what is held right now. A total over the budget shows past the
// budget mark in amber; saving is never blocked for it -- commands wait for the budget instead.
// Two cases the server treats differently are told apart (command_limits.acquire):
//  - one command of a line needs more RAM than the whole budget → refused at once (ram_over_budget),
//    it never waits; named per line in red.
//  - the lines that can run, all full, need more than the budget → they wait; the amber line.
// A budget the server cannot work out (its RAM unreadable, nothing saved: null) means no budget wait,
// so neither is said then.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { budgetBar, gb, type BlockedLine } from './commandBudget'

const props = withDefaults(defineProps<{
  /** null = unknown (the server could not read its RAM): no budget applies */
  budgetMb: number | null
  totalMb: number
  /** Σ RAM × concurrency of the lines that can be admitted at all (blocked ones left out) */
  waitTotalMb?: number
  heldMb: number
  source: 'auto' | 'saved'
  /** false = no RAM ceiling on this server, so the budget is not used */
  applied: boolean
  /** lines whose one command needs more than the whole budget */
  blocked?: BlockedLine[]
}>(), { waitTotalMb: undefined, blocked: () => [] })

const { t } = useI18n()
const bar = computed(() => budgetBar(props.budgetMb, props.totalMb, props.heldMb))
const waitOverMb = computed(() => (props.budgetMb === null ? 0
  : Math.max(0, (props.waitTotalMb ?? props.totalMb) - props.budgetMb)))
const budgetText = computed(() => (props.budgetMb === null
  ? t('gui.settings.commands.budget.budget_unknown')
  : t('gui.settings.commands.budget.budget', { budget: gb(props.budgetMb) })))
const summary = computed(() => t('gui.settings.commands.budget.total', { total: gb(props.totalMb) }) + ' · ' + budgetText.value)
</script>

<style scoped>
.cbb { padding: 14px 17px; }
.cbb-head { display: flex; justify-content: space-between; align-items: baseline; gap: 10px; font-size: var(--fg2-theme-fs-body, 13.5px); }
.cbb-src { font-size: 12px; color: var(--fg2-theme-muted, #94a8c0); }
.cbb-meter { position: relative; height: 12px; margin: 10px 0 8px; border-radius: 6px; background: var(--fg2-theme-line-strong, #12283f); overflow: hidden; }
.cbb-meter i { position: absolute; top: 0; bottom: 0; left: 0; }
.cbb-fit { background: var(--fg2-theme-info-line, #1f4f86); }
.cbb-over { background: var(--fg2-theme-warn, #b08a3e); }
.cbb-held { background: var(--fg2-accent, #3f8ae0); }
.cbb-mark { width: 2px; margin-left: -1px; background: var(--fg2-theme-text, #d5e3f2); }
.cbb-legend { display: flex; flex-wrap: wrap; gap: 14px; font-size: 12px; color: var(--fg2-theme-muted, #94a8c0); }
.cbb-legend .lg::before { content: ''; display: inline-block; width: 9px; height: 9px; margin-right: 5px; border-radius: 2px; background: var(--c); }
.lg.held { --c: var(--fg2-accent, #3f8ae0); }
.lg.fit { --c: var(--fg2-theme-info-line, #1f4f86); }
.lg.over { --c: var(--fg2-theme-warn, #b08a3e); }
.cbb-end { margin-left: auto; }
.cbb-line { margin-top: 10px; font-size: var(--fg2-theme-fs-body, 12.5px); }
.cbb-line.warn { color: var(--fg2-theme-warn, #ecc77e); }
.cbb-line.bad { color: var(--fg2-theme-danger, #f0a2ad); }
.cbb-line.ok { color: var(--fg2-theme-ok, #74e1c5); }
.cbb-line.dim { color: var(--fg2-theme-muted, #7f95ad); }
.cbb.off .cbb-meter { opacity: 0.5; }
</style>
