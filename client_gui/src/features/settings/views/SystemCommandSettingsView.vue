<template>
  <SettingsShell scope="system">
    <template #nav>
      <SettingsSubnav :items="systemNav" active="commands" />
    </template>

    <section class="fgs-panel" data-panel="system-commands">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="server" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.system_nav.commands') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_commands') }}</p>
        </div>
        <div class="fgs-push">
          <span class="fgs-autosave" :class="auto.state.value" data-testid="autosave"><span class="fgs-dot" />{{ auto.label.value }}</span>
        </div>
      </div>

      <div class="fgs-panel-body cmd-body">
        <LoadingState v-if="loading" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="loadError || !view" :title="t('gui.settings.errors.load_failed')" :message="loadError">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>
        <template v-else>
          <div class="fgs-sec" data-card="budget">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.commands.budget.title') }}</h3></div>
            <div class="fgs-rows">
              <CommandBudgetBar
                :budget-mb="budgetMb"
                :total-mb="total"
                :wait-total-mb="waitTotal"
                :held-mb="status?.budget.reserved_mb ?? 0"
                :source="view.budget.source"
                :applied="ramLimit.enforced"
                :blocked="blocked"
              />
              <AutoSettingRow
                name="command_ram_budget_mb"
                kind="number"
                :label="t('gui.settings.commands.budget.row')"
                :hint="view.budget.auto_mb === null
                  ? t('gui.settings.commands.budget.row_hint_unknown')
                  : t('gui.settings.commands.budget.row_hint', { auto: gb(view.budget.auto_mb) })"
                :model-value="view.budget.value"
                :default-value="view.budget.default"
                :min="view.budget.min"
                :max="view.budget.max"
                :units="UNITS.ram"
                keep-amount
                :server-problem="auto.problems.value[view.budget.key] ?? ''"
                @commit="(value) => commit(view!.budget.key, value)"
              />
            </div>
          </div>

          <div class="fgs-sec" data-card="limits">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.commands.limits.title') }}</h3></div>
            <template v-if="phone">
              <PhoneList :items="view.lines" :item-key="(line) => line.line" :name="(line) => t(`gui.settings.commands.lines.${line.line}`)" :sub="limitsText" :value="liveText" :dim="(line) => line.concurrency.value === 0">
                <template #detail="{ item: line }">
                  <div class="fgs-actlist" :data-line="line.line">
                    <div class="fgs-actrow">
                      <b>{{ t('gui.settings.commands.limits.cpu') }}</b><span class="fgs-spacer" />
                      <CommandLimitCell :item="line.cpu" :label="cellLabel(line.line, 'cpu')" :units="UNITS.cpu" :server-problem="auto.problems.value[line.cpu.key] ?? ''" @commit="(value) => commit(line.cpu.key, value)" />
                    </div>
                    <div class="fgs-actrow">
                      <b>{{ t('gui.settings.commands.limits.ram') }}</b>
                      <span v-if="!ramLimit.enforced" class="fgs-badge amber" data-testid="ram-limit-off">{{ t('gui.settings.commands.limits.ram_off') }}</span>
                      <span class="fgs-spacer" />
                      <CommandLimitCell :item="line.ram_mb" :label="cellLabel(line.line, 'ram')" :units="UNITS.ram" :server-problem="auto.problems.value[line.ram_mb.key] ?? ''" @commit="(value) => commit(line.ram_mb.key, value)">
                        <span v-if="isBlocked(line)" class="fgs-badge red" data-testid="ram-over-budget">{{ t('gui.settings.commands.limits.over_budget') }}</span>
                      </CommandLimitCell>
                    </div>
                    <div class="fgs-actrow">
                      <b>{{ t('gui.settings.commands.limits.concurrency') }}</b><span class="fgs-spacer" />
                      <CommandLimitCell :item="line.concurrency" :label="cellLabel(line.line, 'concurrency')" :server-problem="auto.problems.value[line.concurrency.key] ?? ''" @commit="(value) => commit(line.concurrency.key, value)">
                        <span v-if="stateOf(line)" class="fgs-badge" :class="stateOf(line) === 'off' ? 'red' : 'dim'" data-testid="concurrency-state">{{ t(`gui.settings.commands.limits.${stateOf(line)}`) }}</span>
                      </CommandLimitCell>
                    </div>
                    <div class="fgs-actrow">
                      <b>{{ t('gui.settings.commands.limits.peak') }}</b><span class="fgs-spacer" />
                      <span data-testid="peak">{{ peakOf(line.line) === null ? '—' : `${gb(peakOf(line.line)!)} GB` }}</span>
                    </div>
                    <div class="fgs-actrow">
                      <b>{{ t('gui.settings.commands.limits.now') }}</b><span class="fgs-spacer" />
                      <span data-testid="live">{{ liveText(line) || '—' }}</span>
                    </div>
                  </div>
                </template>
              </PhoneList>
            </template>
            <div v-else class="fgs-table-wrap">
              <table class="fgs-t cmd-t">
                <thead>
                  <tr>
                    <th>{{ t('gui.settings.commands.limits.place') }}</th>
                    <th>{{ t('gui.settings.commands.limits.cpu') }}</th>
                    <th>
                      {{ t('gui.settings.commands.limits.ram') }}
                      <span
                        v-if="!ramLimit.enforced"
                        class="fgs-badge amber cmd-ram-off"
                        data-testid="ram-limit-off"
                        :title="t('gui.settings.commands.limits.ram_off_tip', { reason: ramLimit.reason ?? '-' })"
                      >{{ t('gui.settings.commands.limits.ram_off') }}</span>
                    </th>
                    <th>{{ t('gui.settings.commands.limits.concurrency') }}</th>
                    <th>{{ t('gui.settings.commands.limits.peak') }}</th>
                    <th>{{ t('gui.settings.commands.limits.now') }}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="line in view.lines" :key="line.line" :data-line="line.line" :class="{ ban: line.concurrency.value === 0 }">
                    <td class="cmd-kind">
                      <b>{{ t(`gui.settings.commands.lines.${line.line}`) }}</b>
                      <small>{{ t(`gui.settings.commands.line_hints.${line.line}`) }}</small>
                    </td>
                    <td>
                      <CommandLimitCell
                        :item="line.cpu"
                        :label="cellLabel(line.line, 'cpu')"
                        :units="UNITS.cpu"
                        :server-problem="auto.problems.value[line.cpu.key] ?? ''"
                        @commit="(value) => commit(line.cpu.key, value)"
                      />
                    </td>
                    <td>
                      <CommandLimitCell
                        :item="line.ram_mb"
                        :label="cellLabel(line.line, 'ram')"
                        :units="UNITS.ram"
                        :server-problem="auto.problems.value[line.ram_mb.key] ?? ''"
                        @commit="(value) => commit(line.ram_mb.key, value)"
                      >
                        <span
                          v-if="isBlocked(line)"
                          class="fgs-badge red"
                          data-testid="ram-over-budget"
                          :title="t('gui.settings.commands.limits.over_budget_tip', { budget: gb(budgetMb ?? 0) })"
                        >{{ t('gui.settings.commands.limits.over_budget') }}</span>
                      </CommandLimitCell>
                    </td>
                    <td>
                      <CommandLimitCell
                        :item="line.concurrency"
                        :label="cellLabel(line.line, 'concurrency')"
                        :server-problem="auto.problems.value[line.concurrency.key] ?? ''"
                        @commit="(value) => commit(line.concurrency.key, value)"
                      >
                        <span
                          v-if="stateOf(line)"
                          class="fgs-badge"
                          :class="stateOf(line) === 'off' ? 'red' : 'dim'"
                          data-testid="concurrency-state"
                        >{{ t(`gui.settings.commands.limits.${stateOf(line)}`) }}</span>
                      </CommandLimitCell>
                    </td>
                    <td class="cmd-peak" data-testid="peak">
                      <template v-if="peakOf(line.line) !== null">
                        {{ gb(peakOf(line.line)!) }} GB
                        <small>{{ t('gui.settings.commands.limits.peak_of', { ram: gb(Number(line.ram_mb.value)) }) }}</small>
                      </template>
                      <span v-else class="cmd-dim">—</span>
                    </td>
                    <td class="cmd-live" data-testid="live">
                      <template v-if="liveOf(line.line) && line.concurrency.value !== 0">
                        <b>{{ liveOf(line.line)!.running }}</b> / {{ line.concurrency.value }} {{ t('gui.settings.commands.limits.running') }}
                        <span v-if="liveOf(line.line)!.waiting" class="cmd-wait">· {{ t('gui.settings.commands.limits.waiting', { n: liveOf(line.line)!.waiting }) }}</span>
                      </template>
                      <span v-else class="cmd-dim">—</span>
                    </td>
                  </tr>
                </tbody>
              </table>
              <div class="cmd-scope">{{ t('gui.settings.commands.limits.scope') }}</div>
            </div>
          </div>

          <div v-if="status" class="fgs-sec" data-card="queue">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.commands.queue.title') }}</h3></div>
            <PhoneList
              v-if="phone && queue.length"
              :items="queue"
              :item-key="(item) => item.request_id"
              :name="(item) => item.summary ?? '—'"
              :sub="(item) => t(`gui.settings.commands.lines.${item.line}`)"
              :value="(item) => t(`gui.settings.commands.queue.${item.status}`)"
            >
              <template #detail="{ item }">
                <dl class="fgs-kv" :data-request="item.request_id">
                  <div><dt>{{ t('gui.settings.commands.limits.place') }}</dt><dd>{{ t(`gui.settings.commands.lines.${item.line}`) }}</dd></div>
                  <div><dt>{{ t('gui.settings.commands.queue.status') }}</dt><dd>{{ t(`gui.settings.commands.queue.${item.status}`) }}</dd></div>
                  <div><dt>{{ t('gui.settings.commands.queue.enqueued') }}</dt><dd>{{ queueTime(item.enqueued_at) || '—' }}</dd></div>
                  <div><dt>{{ t('gui.settings.commands.queue.started') }}</dt><dd>{{ queueTime(item.started_at) || '—' }}</dd></div>
                </dl>
                <div><Button variant="danger" data-testid="queue-force-end" @click="forceEnd(item)">{{ t('gui.settings.commands.queue.force_end') }}</Button></div>
              </template>
            </PhoneList>
            <div v-else-if="queue.length" class="fgs-table-wrap cmd-q-wrap">
              <table class="fgs-t cmd-t cmd-q" data-testid="queue-table">
                <thead>
                  <tr>
                    <th>{{ t('gui.settings.commands.limits.place') }}</th>
                    <th>{{ t('gui.settings.commands.queue.summary') }}</th>
                    <th>{{ t('gui.settings.commands.queue.status') }}</th>
                    <th>{{ t('gui.settings.commands.queue.enqueued') }}</th>
                    <th>{{ t('gui.settings.commands.queue.started') }}</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in queue" :key="item.request_id" :data-request="item.request_id" :data-status="item.status">
                    <td>{{ t(`gui.settings.commands.lines.${item.line}`) }}</td>
                    <td class="cmd-q-sum" data-testid="queue-summary" :title="item.summary ?? ''">{{ item.summary ?? '—' }}</td>
                    <td>
                      <span class="fgs-badge" :class="item.status === 'running' ? 'teal' : 'dim'" data-testid="queue-status">{{ t(`gui.settings.commands.queue.${item.status}`) }}</span>
                    </td>
                    <td class="cmd-q-time" data-testid="queue-enqueued">{{ queueTime(item.enqueued_at) || '—' }}</td>
                    <td class="cmd-q-time" data-testid="queue-started">{{ queueTime(item.started_at) || '—' }}</td>
                    <td class="cmd-q-act">
                      <Button variant="danger" size="sm" data-testid="queue-force-end" @click="forceEnd(item)">{{ t('gui.settings.commands.queue.force_end') }}</Button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else class="cmd-q-empty" data-testid="queue-empty">{{ t('gui.settings.commands.queue.empty') }}</p>
          </div>

          <div class="fgs-sec" data-card="selfcheck">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.commands.wait.title') }}</h3></div>
            <div class="fgs-rows">
              <AutoSettingRow
                v-for="row in waitRows"
                :key="row.item.key"
                :name="row.item.key"
                kind="number"
                :label="t(`gui.settings.run.rows.${row.item.key}`)"
                :hint="row.hint"
                :model-value="row.item.value"
                :default-value="row.item.default"
                :min="row.item.min"
                :max="row.item.max"
                :units="row.units"
                :server-problem="auto.problems.value[row.item.key] ?? ''"
                @commit="(value) => commit(row.item.key, value)"
              />
            </div>
          </div>

          <div class="fgs-sec" data-card="deny">
            <div class="fgs-sec-head"><h3>{{ t('gui.settings.run.rows.selfcheck_unblocked') }}</h3></div>
            <div class="fgs-rows">
              <SelfcheckUnblockRow
                :item="view.selfcheck.unblocked"
                :label="t('gui.settings.commands.deny_row')"
                :hint="t('gui.settings.run.hints.selfcheck_unblocked')"
                :problem="auto.problems.value[DENY_KEY] ?? ''"
                :save="(value) => commit(DENY_KEY, value)"
              />
            </div>
          </div>

          <p class="cmd-foot" data-testid="outside">{{ t('gui.settings.commands.outside') }}</p>
        </template>
      </div>
    </section>
  </SettingsShell>
</template>

<script setup lang="ts">
// System › AI · Command execution › Command execution.
// Reads /system/command-limits: the command RAM budget bar, the per-command limit table (CPU, RAM,
// concurrency per line where the command was started, with the 7-day peak and what runs / waits
// now), the Self-check wait values (Standby CPU, longest wait) and the Blocked commands. Every value is
// saved the moment it is committed, like the other System screens. The old "Concurrent self-check runs"
// line is gone: it is the concurrency of the Self-check line of the table now.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import SettingsIcon from '../SettingsIcon.vue'
import AutoSettingRow, { type SettingUnit } from '../components/AutoSettingRow.vue'
import CommandBudgetBar from '../components/CommandBudgetBar.vue'
import CommandLimitCell from '../components/CommandLimitCell.vue'
import PhoneList from '../components/PhoneList.vue'
import { usePhoneFrame } from '../components/phoneFrame'
import SelfcheckUnblockRow from '../components/SelfcheckUnblockRow.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { concurrencyState, gb, limitTotal, overBudget, queueRows, queueTime, type BlockedLine } from '../components/commandBudget'
import { useSystemNav } from '../components/systemNav'
import { useAutoSettings } from '../components/useAutoSettings'
import {
  forceEndCommand,
  getCommandLimits,
  getCommandLimitsStatus,
  saveCommandLimits,
  type CommandLimitsStatus,
  type CommandLimitsView,
  type CommandLine,
  type CommandLineLimits,
  type CommandQueueItem,
  type RuntimeValue,
} from '../systemRuntimeApi'

/** How often the running / waiting counts are read again while the screen is open. */
const STATUS_EVERY_MS = 5000
const DENY_KEY = 'selfcheck_unblocked'

const { t } = useI18n()
const systemNav = useSystemNav()
const phone = usePhoneFrame() !== null
const auto = useAutoSettings()

const unit = (id: string, factor: number): SettingUnit => ({ id, factor, label: t(`gui.settings.auto.units.${id}`) })
const UNITS = computed(() => ({
  cpu: [unit('cpu', 1)],
  ram: [unit('mb', 1), unit('gb', 1024)],
  time: [unit('sec', 1), unit('min', 60), unit('hour', 3600)],
}))

const view = ref<CommandLimitsView | null>(null)
const status = ref<CommandLimitsStatus | null>(null)
const loading = ref(true)
const loadError = ref('')
let timer: ReturnType<typeof setInterval> | undefined
let alive = true

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    view.value = await getCommandLimits()
    void refreshStatus()
  } catch (err) {
    loadError.value = auto.message(err)
  } finally {
    loading.value = false
  }
}

/** The live part only; a failed read keeps what was shown and tries again on the next tick.
 *  Reads may overlap (the 5-second tick and one after a save); only the latest one asked is shown. */
let statusAsked = 0
async function refreshStatus() {
  const asked = ++statusAsked
  try {
    const next = await getCommandLimitsStatus()
    if (alive && asked === statusAsked) status.value = next
  } catch {
    // shown as before; the table still works without it
  }
}

/** The status answers whether a RAM ceiling applies right now; until it arrives, the settings do. */
const ramLimit = computed(() => status.value?.ram_limit ?? view.value!.ram_limit)

/** The budget that applies; null = the server could not read its RAM and nothing is saved, so
 *  commands do not wait for a budget at all (command_limits.budget_mb). */
const budgetMb = computed(() => view.value?.budget.effective_mb ?? null)

const numbers = (line: CommandLineLimits) => ({ ram_mb: Number(line.ram_mb.value), concurrency: Number(line.concurrency.value) })

/** One command of this line needs more RAM than the whole budget: the server refuses it at once
 *  (ram_over_budget) instead of letting it wait. Only where a RAM ceiling applies, as on the server. */
const isBlocked = (line: CommandLineLimits) => ramLimit.value.enforced && overBudget(numbers(line), budgetMb.value)

/** From the values on screen, so the bar follows a change at once. */
const total = computed(() => limitTotal((view.value?.lines ?? []).map(numbers)))
/** The lines that can be admitted at all; only these wait for the budget. */
const waitTotal = computed(() => limitTotal((view.value?.lines ?? []).filter((line) => !isBlocked(line)).map(numbers)))
const blocked = computed<BlockedLine[]>(() => (view.value?.lines ?? []).filter(isBlocked)
  .map((line) => ({ name: t(`gui.settings.commands.lines.${line.line}`), ramMb: Number(line.ram_mb.value) })))

const waitRows = computed(() => {
  const selfcheck = view.value!.selfcheck
  return [
    { item: selfcheck.serial_reserve, units: UNITS.value.cpu, hint: t('gui.settings.run.hints.selfcheck_serial_reserve') },
    { item: selfcheck.queue_wait_sec, units: UNITS.value.time, hint: t('gui.settings.commands.wait.wait_hint') },
  ]
})

/** The waiting and running requests of every line, oldest first: the status API's queue lists only.
 *  A row whose [강제종료] was pressed is left out at once. */
const forceEnded = ref(new Set<string>())
const queue = computed(() => queueRows(status.value?.lines ?? []).filter((item) => !forceEnded.value.has(item.request_id)))

/** [강제종료]: no confirmation and no message -- the row just goes. A refused request shows the
 *  row again on the next read. */
async function forceEnd(item: CommandQueueItem) {
  forceEnded.value = new Set(forceEnded.value).add(item.request_id)
  try {
    await forceEndCommand(item.line, item.request_id)
  } catch {
    const next = new Set(forceEnded.value)
    next.delete(item.request_id)
    forceEnded.value = next
  }
  void refreshStatus()
}

const stateOf = (line: CommandLineLimits) => concurrencyState(Number(line.concurrency.value))
const liveOf = (line: CommandLine) => status.value?.lines.find((row) => row.line === line) ?? null
const peakOf = (line: CommandLine) => liveOf(line)?.peak_7d_mb ?? null
/** The phone's row of a line: its limits, and what runs of it now. */
const limitsText = (line: CommandLineLimits) =>
  `${t('gui.settings.commands.limits.cpu')} ${line.cpu.value} · ${t('gui.settings.commands.limits.ram')} ${gb(Number(line.ram_mb.value))} GB`
function liveText(line: CommandLineLimits): string {
  const live = liveOf(line.line)
  if (!live || line.concurrency.value === 0) return ''
  const waiting = live.waiting ? ` · ${t('gui.settings.commands.limits.waiting', { n: live.waiting })}` : ''
  return `${live.running} / ${line.concurrency.value} ${t('gui.settings.commands.limits.running')}${waiting}`
}
const cellLabel = (line: CommandLine, field: 'cpu' | 'ram' | 'concurrency') =>
  `${t(`gui.settings.commands.lines.${line}`)} · ${t(`gui.settings.commands.limits.${field}`)}`

/** Saves run one after another: each PATCH answers the whole settings, so an answer that came
 *  back late would put an older snapshot over a newer one. In order, the last answer is the newest.
 *  Resolves true when the value was saved. */
let saving: Promise<unknown> = Promise.resolve()
function commit(key: string, value: RuntimeValue): Promise<boolean> {
  return auto.save(key, () => {
    const run = saving.then(async () => {
      const next = await saveCommandLimits({ [key]: value })
      if (alive) view.value = next
      void refreshStatus()
    })
    saving = run.catch(() => undefined) // a refused save does not stop the ones after it
    return run
  })
}

onMounted(() => {
  void load()
  timer = setInterval(() => { if (view.value) void refreshStatus() }, STATUS_EVERY_MS)
})
onBeforeUnmount(() => {
  alive = false
  clearInterval(timer)
})
</script>

<style scoped>
.cmd-body { --asr-ctl: 188px; }
.cmd-t td { vertical-align: top; }
.cmd-kind b { display: block; }
.cmd-kind small, .cmd-peak small { color: var(--fg2-theme-muted, #7f95ad); font-size: var(--fg2-theme-fs-sub, 11.5px); }
.cmd-t tr.ban .cmd-kind b { color: var(--fg2-theme-danger, #f0a2ad); }
.cmd-ram-off { margin-left: 6px; cursor: help; }
.cmd-live .cmd-wait { color: var(--fg2-theme-warn, #ecc77e); }
.cmd-dim { color: var(--fg2-theme-muted, #7f95ad); }
.cmd-scope { padding: 10px 14px; border-top: 1px solid var(--fg2-theme-line, #22384f); font-size: 12px; color: var(--fg2-theme-muted, #7f95ad); }
.cmd-foot { margin: 4px 0 0; font-size: var(--fg2-theme-fs-body, 12.5px); color: var(--fg2-theme-muted, #7f95ad); }
.cmd-q-wrap { max-height: 320px; overflow: auto; }
.cmd-q-sum { max-width: 360px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-family: ui-monospace, monospace; font-size: 12px; }
.cmd-q-time { white-space: nowrap; font-variant-numeric: tabular-nums; }
.cmd-q-act { text-align: right; white-space: nowrap; }
.cmd-q-empty { margin: 0; padding: 12px 17px; font-size: var(--fg2-theme-fs-body, 12.5px); color: var(--fg2-theme-muted, #7f95ad); }
</style>
