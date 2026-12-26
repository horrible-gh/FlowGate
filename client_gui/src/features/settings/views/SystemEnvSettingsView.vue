<template>
  <SettingsShell scope="system">
    <template #nav><SettingsSubnav :items="systemNav" active="env" /></template>

    <section class="fgs-panel" data-panel="system-env">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="code" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.env.title') }}</h2>
          <p>{{ t('gui.settings.env.sub') }}</p>
        </div>
      </div>

      <div class="fgs-panel-body">
        <!-- the three tabs answer `is_admin` only; someone with system.settings.manage alone gets the AI CLI line below. -->
        <p v-if="!isAdmin" class="env-lead" data-testid="env-admin-only">{{ t('gui.settings.env.admin_only') }}</p>
        <template v-else>
        <div class="fgs-segment env-tabs" role="tablist" :aria-label="t('gui.settings.env.tabs_aria')">
          <button v-for="key in TABS" :key="key" type="button" role="tab" :class="{ on: tab === key }" :aria-selected="tab === key" :data-tab="key" @click="tab = key">
            {{ t(`gui.settings.env.tabs.${key}`) }}
          </button>
        </div>

        <!-- Variables -->
        <div v-if="tab === 'vars'" role="tabpanel" data-testid="env-vars">
          <div class="env-headrow">
            <p class="env-lead">{{ varsLead[0] }}<span class="fgs-mono">{{ varRef }}</span>{{ varsLead[1] }}</p>
            <button type="button" class="fgs-btn pri" :disabled="busy || !vars" data-testid="env-var-add" @click="openVarCreate">+ {{ t('gui.settings.env.vars.add') }}</button>
          </div>
          <LoadingState v-if="!vars && !varsError" :label="t('gui.common.loading')" />
          <ErrorState v-else-if="!vars" compact :title="t('gui.settings.errors.load_failed')" :message="varsError" data-testid="env-vars-error">
            <template #action><Button variant="secondary" @click="loadVars">{{ t('gui.common.retry') }}</Button></template>
          </ErrorState>
          <template v-else>
            <PhoneList v-if="phone" :items="vars.env_vars" :item-key="(row) => row.var_id" :name="(row) => row.name" :sub="(row) => (row.is_secret ? SECRET_MASK : row.value ?? '')" :empty="t('gui.settings.env.vars.empty')">
              <template #detail="{ item: row }">
                <dl class="fgs-kv" :data-var="row.var_id">
                  <div class="span2"><dt>{{ t('gui.settings.env.vars.value') }}</dt><dd class="fgs-mono">{{ row.is_secret ? revealed[row.var_id] ?? SECRET_MASK : row.value }}</dd></div>
                </dl>
                <div class="env-phone-act">
                  <button v-if="row.is_secret" type="button" class="fgs-btn" :disabled="revealing === row.var_id" :data-reveal="row.var_id" @click="toggleReveal(row)">
                    {{ revealed[row.var_id] !== undefined ? t('gui.settings.env.vars.hide') : t('gui.settings.env.vars.reveal') }}
                  </button>
                  <button type="button" class="fgs-btn" :disabled="busy" :data-edit-var="row.var_id" @click="openVarEdit(row)">{{ t('gui.settings.env.edit') }}</button>
                  <button type="button" class="fgs-btn danger" :disabled="busy" :data-delete-var="row.var_id" @click="askDeleteVar(row)">{{ t('gui.settings.env.delete') }}</button>
                </div>
              </template>
            </PhoneList>
            <div v-else class="fgs-table-wrap">
              <table class="fgs-t">
                <thead>
                  <tr><th>{{ t('gui.settings.env.vars.name') }}</th><th>{{ t('gui.settings.env.vars.value') }}</th><th></th></tr>
                </thead>
                <tbody>
                  <tr v-for="row in vars.env_vars" :key="row.var_id" :data-var="row.var_id">
                    <td class="env-name fgs-mono">{{ row.name }}</td>
                    <td class="env-val">
                      <template v-if="row.is_secret">
                        <span class="fgs-mono">{{ revealed[row.var_id] ?? SECRET_MASK }}</span>
                        <button type="button" class="fgs-btn sm ghost env-inline" :disabled="revealing === row.var_id" :data-reveal="row.var_id" @click="toggleReveal(row)">
                          {{ revealed[row.var_id] !== undefined ? t('gui.settings.env.vars.hide') : t('gui.settings.env.vars.reveal') }}
                        </button>
                      </template>
                      <span v-else class="fgs-mono">{{ row.value }}</span>
                    </td>
                    <td class="env-act">
                      <button type="button" class="fgs-btn sm" :disabled="busy" :data-edit-var="row.var_id" @click="openVarEdit(row)">{{ t('gui.settings.env.edit') }}</button>
                      <button type="button" class="fgs-btn sm danger" :disabled="busy" :data-delete-var="row.var_id" @click="askDeleteVar(row)">{{ t('gui.settings.env.delete') }}</button>
                    </td>
                  </tr>
                  <tr v-if="!vars.env_vars.length"><td colspan="3" class="fgs-empty">{{ t('gui.settings.env.vars.empty') }}</td></tr>
                </tbody>
              </table>
            </div>
            <p class="env-quiet" data-testid="env-builtin">
              <b>{{ t('gui.settings.env.vars.builtin') }}</b>
              <span v-for="name in vars.builtin" :key="name" class="fgs-mono">{{ name }}</span>
            </p>
          </template>
        </div>

        <!-- PATH -->
        <div v-else-if="tab === 'path'" role="tabpanel" data-testid="env-path">
          <div class="env-headrow">
            <p class="env-lead">{{ t('gui.settings.env.path.lead') }}</p>
            <button type="button" class="fgs-btn pri" :disabled="busy || !paths" data-testid="env-path-add" @click="openPathAdd">+ {{ t('gui.settings.env.path.add') }}</button>
          </div>
          <LoadingState v-if="!paths && !pathsError" :label="t('gui.common.loading')" />
          <ErrorState v-else-if="!paths" compact :title="t('gui.settings.errors.load_failed')" :message="pathsError" data-testid="env-path-error">
            <template #action><Button variant="secondary" @click="loadPaths">{{ t('gui.common.retry') }}</Button></template>
          </ErrorState>
          <template v-else>
            <PhoneList
              v-if="phone"
              :items="paths.paths"
              :item-key="(row) => row.path_id"
              :name="(row) => row.dir"
              :sub="(row) => (row.exists ? '' : t('gui.settings.env.path.missing'))"
              :value="(row) => String(placeOf(row) + 1)"
              :empty="t('gui.settings.env.path.empty')"
            >
              <template #detail="{ item: row }">
                <p v-if="!row.exists" class="env-lead env-miss" data-testid="env-path-missing">{{ t('gui.settings.env.path.missing') }}</p>
                <div class="env-phone-act" :data-path="row.path_id">
                  <button type="button" class="fgs-btn" :disabled="busy || placeOf(row) === 0" :aria-label="t('gui.settings.env.path.up')" :data-up="row.path_id" @click="movePath(placeOf(row), -1)">↑</button>
                  <span>{{ placeOf(row) + 1 }} / {{ paths.paths.length }}</span>
                  <button type="button" class="fgs-btn" :disabled="busy || placeOf(row) === paths.paths.length - 1" :aria-label="t('gui.settings.env.path.down')" :data-down="row.path_id" @click="movePath(placeOf(row), 1)">↓</button>
                  <button type="button" class="fgs-btn danger" :disabled="busy" :data-remove-path="row.path_id" @click="askRemovePath(row)">{{ t('gui.settings.env.path.remove') }}</button>
                </div>
              </template>
            </PhoneList>
            <div v-else class="fgs-table-wrap env-paths">
              <div v-for="(row, index) in paths.paths" :key="row.path_id" class="env-pl" :data-path="row.path_id">
                <span class="env-no">{{ index + 1 }}</span>
                <span class="env-dir fgs-mono">{{ row.dir }}</span>
                <span v-if="!row.exists" class="env-miss" data-testid="env-path-missing">{{ t('gui.settings.env.path.missing') }}</span>
                <span class="env-mv">
                  <button type="button" class="fgs-btn sm ghost" :disabled="busy || index === 0" :aria-label="t('gui.settings.env.path.up')" :data-up="row.path_id" @click="movePath(index, -1)">↑</button>
                  <button type="button" class="fgs-btn sm ghost" :disabled="busy || index === paths.paths.length - 1" :aria-label="t('gui.settings.env.path.down')" :data-down="row.path_id" @click="movePath(index, 1)">↓</button>
                </span>
                <button type="button" class="fgs-btn sm danger" :disabled="busy" :data-remove-path="row.path_id" @click="askRemovePath(row)">{{ t('gui.settings.env.path.remove') }}</button>
              </div>
              <div v-if="!paths.paths.length" class="fgs-empty">{{ t('gui.settings.env.path.empty') }}</div>
            </div>
            <p class="env-quiet" data-testid="env-server-path">
              <b>{{ t('gui.settings.env.path.server_path') }}</b>
              <span v-for="(dir, i) in paths.server_path" :key="`${i}:${dir}`" class="fgs-mono">{{ dir }}</span>
            </p>
          </template>
        </div>

        <!-- Registered commands -->
        <div v-else role="tabpanel" data-testid="env-commands">
          <div class="env-headrow">
            <p class="env-lead">{{ t('gui.settings.env.commands.lead') }}</p>
            <button type="button" class="fgs-btn pri" :disabled="busy || !commands" data-testid="env-command-add" @click="openCommandCreate">+ {{ t('gui.settings.env.commands.add') }}</button>
          </div>
          <LoadingState v-if="!commands && !commandsError" :label="t('gui.common.loading')" />
          <ErrorState v-else-if="!commands" compact :title="t('gui.settings.errors.load_failed')" :message="commandsError" data-testid="env-commands-error">
            <template #action><Button variant="secondary" @click="loadCommands">{{ t('gui.common.retry') }}</Button></template>
          </ErrorState>
          <PhoneList v-else-if="phone" :items="commands" :item-key="(row) => row.command_id" :name="(row) => row.name" :sub="(row) => row.template" :empty="t('gui.settings.env.commands.empty')">
            <template #detail="{ item: row }">
              <dl class="fgs-kv" :data-command="row.command_id">
                <div class="span2"><dt>{{ t('gui.settings.env.commands.template') }}</dt><dd class="fgs-mono">{{ row.template }}</dd></div>
              </dl>
              <div class="env-phone-act">
                <button type="button" class="fgs-btn" :disabled="busy" :data-edit-command="row.command_id" @click="openCommandEdit(row)">{{ t('gui.settings.env.edit') }}</button>
                <button type="button" class="fgs-btn danger" :disabled="busy" :data-delete-command="row.command_id" @click="askDeleteCommand(row)">{{ t('gui.settings.env.delete') }}</button>
              </div>
            </template>
          </PhoneList>
          <div v-else class="fgs-table-wrap">
            <table class="fgs-t">
              <thead>
                <tr><th>{{ t('gui.settings.env.commands.name') }}</th><th>{{ t('gui.settings.env.commands.template') }}</th><th></th></tr>
              </thead>
              <tbody>
                <tr v-for="row in commands" :key="row.command_id" :data-command="row.command_id">
                  <td class="env-name fgs-mono">{{ row.name }}</td>
                  <td class="env-val fgs-mono">{{ row.template }}</td>
                  <td class="env-act">
                    <button type="button" class="fgs-btn sm" :disabled="busy" :data-edit-command="row.command_id" @click="openCommandEdit(row)">{{ t('gui.settings.env.edit') }}</button>
                    <button type="button" class="fgs-btn sm danger" :disabled="busy" :data-delete-command="row.command_id" @click="askDeleteCommand(row)">{{ t('gui.settings.env.delete') }}</button>
                  </td>
                </tr>
                <tr v-if="!commands.length"><td colspan="3" class="fgs-empty">{{ t('gui.settings.env.commands.empty') }}</td></tr>
              </tbody>
            </table>
          </div>
        </div>
        </template>
        <!-- what an AI CLI inherits (a start-time value) moved here from Server startup settings. Its read is reported
             on its own (StartupLoadState), apart from the three tabs. -->
        <StartupLoadState :keys="CLI_KEYS" :auto="auto" />
        <div v-if="startup.item('cli_env_passthrough')" class="fgs-sec" data-card="cli-passthrough">
          <div class="fgs-rows env-cli"><StartupSettingRows :keys="CLI_KEYS" :auto="auto" /></div>
        </div>
      </div>
    </section>

    <!-- Add variable / Modify: Name · Value · Secret value -->
    <ModalShell :open="!!varForm" size="sm" phone-full :aria-label="varTitle" @close="closeVarForm">
      <template #header><h2 class="fgs-modal-title">{{ varTitle }}</h2></template>
      <div v-if="varForm" class="env-form" data-testid="env-var-form">
        <div class="fgs-formfield">
          <label for="env-var-name">{{ t('gui.settings.env.vars.name') }}</label>
          <input id="env-var-name" v-model="varForm.name" class="fgs-input mono" autocomplete="off" data-testid="env-var-name" @input="varForm.nameError = ''" />
          <p v-if="varForm.nameError" class="fgs-error" role="alert" data-testid="env-var-name-error">{{ varForm.nameError }}</p>
        </div>
        <div class="fgs-formfield">
          <label for="env-var-value">{{ t('gui.settings.env.vars.value') }}</label>
          <input id="env-var-value" v-model="varForm.value" class="fgs-input mono" autocomplete="off" :type="varForm.isSecret ? 'password' : 'text'"
            :placeholder="varForm.id && varForm.wasSecret ? t('gui.settings.env.vars.secret_keep') : ''" data-testid="env-var-value" />
        </div>
        <label class="env-check">
          <input v-model="varForm.isSecret" type="checkbox" data-testid="env-var-secret" />
          {{ t('gui.settings.env.vars.secret') }}
        </label>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" :disabled="busy" @click="closeVarForm">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="busy || !varForm?.name.trim()" data-testid="env-var-save" @click="submitVar">{{ t('gui.common.save') }}</button>
        </div>
      </template>
    </ModalShell>

    <!-- Add folder -->
    <ModalShell :open="!!pathForm" size="sm" phone-full :aria-label="t('gui.settings.env.path.add_title')" @close="closePathForm">
      <template #header><h2 class="fgs-modal-title">{{ t('gui.settings.env.path.add_title') }}</h2></template>
      <div v-if="pathForm" class="fgs-formfield" data-testid="env-path-form">
        <label for="env-path-dir">{{ t('gui.settings.env.path.dir') }}</label>
        <input id="env-path-dir" v-model="pathForm.dir" class="fgs-input mono" autocomplete="off" placeholder="/opt/tools/bin" data-testid="env-path-dir" @input="pathForm.error = ''" @keydown.enter="submitPath" />
        <p v-if="pathForm.error" class="fgs-error" role="alert" data-testid="env-path-dir-error">{{ pathForm.error }}</p>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" :disabled="busy" @click="closePathForm">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="busy || !pathForm?.dir.trim()" data-testid="env-path-save" @click="submitPath">{{ t('gui.common.save') }}</button>
        </div>
      </template>
    </ModalShell>

    <!-- Add command / Modify -->
    <ModalShell :open="!!commandForm" size="sm" phone-full :aria-label="commandTitle" @close="closeCommandForm">
      <template #header><h2 class="fgs-modal-title">{{ commandTitle }}</h2></template>
      <div v-if="commandForm" class="env-form" data-testid="env-command-form">
        <div class="fgs-formfield">
          <label for="env-command-name">{{ t('gui.settings.env.commands.name') }}</label>
          <input id="env-command-name" v-model="commandForm.name" class="fgs-input mono" autocomplete="off" data-testid="env-command-name" @input="commandForm.nameError = ''" />
          <p v-if="commandForm.nameError" class="fgs-error" role="alert" data-testid="env-command-name-error">{{ commandForm.nameError }}</p>
        </div>
        <div class="fgs-formfield">
          <label for="env-command-template">{{ t('gui.settings.env.commands.template') }}</label>
          <input id="env-command-template" v-model="commandForm.template" class="fgs-input mono" autocomplete="off" data-testid="env-command-template" />
        </div>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" :disabled="busy" @click="closeCommandForm">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="busy || !commandForm?.name.trim() || !commandForm?.template.trim()" data-testid="env-command-save" @click="submitCommand">{{ t('gui.common.save') }}</button>
        </div>
      </template>
    </ModalShell>

    <!-- Delete · Confirm removal (Once) -->
    <ModalShell :open="!!pending" size="sm" :aria-label="pending?.message" @close="closePending">
      <div v-if="pending" class="env-confirm" data-testid="env-confirm">
        <div class="env-conf-ico"><SettingsIcon name="trash" size="xl" /></div>
        <p>{{ pending.message }}</p>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" :disabled="busy" data-testid="env-confirm-cancel" @click="closePending">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn danger" :disabled="busy" data-testid="env-confirm-ok" @click="runPending">{{ pending?.label }}</button>
        </div>
      </template>
    </ModalShell>

    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </SettingsShell>
</template>

<script setup lang="ts">
// Settings › System › AI · Command execution › Environment variables · PATH.
// Three tabs on the common contract of cards 1~4: Variables (/env-vars), PATH (/system-paths) and
// Registered commands (/commands). Administrators only (the server answers 403 to anyone else). No
// substitution preview and no "which executable runs" lookup — both were dropped from the mockup.
// below the tabs, the environment variables an AI CLI inherits (a start-time value, Restart required) — the
// value system.settings.manage changed on the former Server startup settings screen. So the screen also opens for that action
// (access.ts, settingsMenu); without `is_admin` the three tabs are not shown and their lists are not requested.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useCurrentUser } from '@/core/auth/currentUser'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import SettingsIcon from '../SettingsIcon.vue'
import PhoneList from '../components/PhoneList.vue'
import { usePhoneFrame } from '../components/phoneFrame'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSettingsToasts } from '../components/useSettingsToasts'
import StartupLoadState from '../components/StartupLoadState.vue'
import StartupSettingRows from '../components/StartupSettingRows.vue'
import { useSystemNav } from '../components/systemNav'
import { useSystemStartup } from '../components/systemStartup'
import { useAutoSettings } from '../components/useAutoSettings'
import {
  SettingsRequestError,
  addSystemPath, createCommand, createEnvVar, deleteCommand, deleteEnvVar, deleteSystemPath, getEnvVarValue,
  listCommands, listEnvVars, listSystemPaths, reorderSystemPaths, updateCommand, updateEnvVar,
} from '../api'
import type { EnvVar, EnvVarChanges, EnvVarsResponse, RegisteredCommand, RegisteredCommandChanges, SystemPath, SystemPathsResponse } from '../types'

type TabKey = 'vars' | 'path' | 'commands'
const TABS: readonly TabKey[] = ['vars', 'path', 'commands']
const SECRET_MASK = '••••••••'
const COMMAND_NAME = /^[A-Za-z_][A-Za-z0-9_-]*$/
const CLI_KEYS = ['cli_env_passthrough'] as const

const { t } = useI18n()
const systemNav = useSystemNav()
const phone = usePhoneFrame() !== null
const startup = useSystemStartup()
const auto = useAutoSettings()
const { user } = useCurrentUser()
/** The /env-vars · /system-paths · /commands API answers a system administrator only. */
const isAdmin = computed(() => user.value?.isAdmin === true)
const { toasts, pushToast, dismissToast } = useSettingsToasts()
const message = (err: unknown) => (err instanceof Error ? err.message : String(err))
const codeOf = (err: unknown) => (err instanceof SettingsRequestError ? err.code : null)
const statusOf = (err: unknown) => (err instanceof SettingsRequestError ? err.status : null)

const tab = ref<TabKey>('vars')
/** A write is out: every change control is off until it settles. */
const busy = ref(false)

// "Once registered, it can be used in commands as ${Name}." — the ${…} part is drawn in the monospace font.
const varRef = computed(() => `\${${t('gui.settings.env.vars.ref_name')}}`)
const varsLead = computed(() => {
  const marker = '\uE000'
  const parts = t('gui.settings.env.vars.lead', { ref: marker }).split(marker)
  return [parts[0] ?? '', parts.slice(1).join('')]
})

// ── lists ──
const vars = ref<EnvVarsResponse | null>(null)
const varsError = ref('')
const paths = ref<SystemPathsResponse | null>(null)
const pathsError = ref('')
const commands = ref<RegisteredCommand[] | null>(null)
const commandsError = ref('')

async function loadVars() {
  varsError.value = ''
  try {
    const answer = await listEnvVars()
    vars.value = { env_vars: answer?.env_vars ?? [], builtin: answer?.builtin ?? [] }
    // A revealed value belongs to the row it was read for; rows that are gone or no longer secret drop it.
    const secretIds = new Set(vars.value.env_vars.filter((row) => row.is_secret).map((row) => row.var_id))
    revealed.value = Object.fromEntries(Object.entries(revealed.value).filter(([id]) => secretIds.has(id)))
  } catch (err) {
    varsError.value = message(err)
    if (vars.value) pushToast(message(err), 'danger')
  }
}

async function loadPaths() {
  pathsError.value = ''
  try {
    const answer = await listSystemPaths()
    paths.value = { paths: sortPaths(answer?.paths ?? []), server_path: answer?.server_path ?? [] }
  } catch (err) {
    pathsError.value = message(err)
    if (paths.value) pushToast(message(err), 'danger')
  }
}

async function loadCommands() {
  commandsError.value = ''
  try {
    commands.value = await listCommands()
  } catch (err) {
    commandsError.value = message(err)
    if (commands.value) pushToast(message(err), 'danger')
  }
}

const sortPaths = (rows: SystemPath[]) => [...rows].sort((a, b) => a.position - b.position)
const placeOf = (row: SystemPath) => paths.value?.paths.findIndex((item) => item.path_id === row.path_id) ?? -1

onMounted(() => {
  if (!isAdmin.value) return
  void loadVars()
  void loadPaths()
  void loadCommands()
})

/** Run one write with the controls off; a failure is a toast, like the other settings screens. */
async function write(task: () => Promise<void>): Promise<boolean> {
  busy.value = true
  try {
    await task()
    return true
  } catch (err) {
    pushToast(message(err), 'danger')
    return false
  } finally {
    busy.value = false
  }
}

// ── Variables: secret [View] ──
const revealed = ref<Record<string, string>>({})
const revealing = ref<string | null>(null)
// Bumped whenever a row's revealed value stops being valid, so a value read before that is dropped.
const revealEpoch = new Map<string, number>()

/** Hide a row's value and ignore any value request for it that is still on its way. */
function forgetReveal(id: string) {
  revealEpoch.set(id, (revealEpoch.get(id) ?? 0) + 1)
  if (revealed.value[id] === undefined) return
  const rest = { ...revealed.value }
  delete rest[id]
  revealed.value = rest
}

async function toggleReveal(row: EnvVar) {
  if (revealed.value[row.var_id] !== undefined) {
    forgetReveal(row.var_id)
    return
  }
  const epoch = revealEpoch.get(row.var_id) ?? 0
  revealing.value = row.var_id
  try {
    const value = await getEnvVarValue(row.var_id)
    // The row was edited, deleted or hidden while the value was being read: that value is stale.
    if ((revealEpoch.get(row.var_id) ?? 0) !== epoch) return
    revealed.value = { ...revealed.value, [row.var_id]: value ?? '' }
  } catch (err) {
    if ((revealEpoch.get(row.var_id) ?? 0) === epoch) pushToast(message(err), 'danger')
  } finally {
    if (revealing.value === row.var_id) revealing.value = null
  }
}

// ── Add variable / Modify ──
interface VarForm { id: string | null; name: string; value: string; isSecret: boolean; wasSecret: boolean; original: EnvVar | null; nameError: string }
const varForm = ref<VarForm | null>(null)
const varTitle = computed(() => t(varForm.value?.id ? 'gui.settings.env.vars.edit_title' : 'gui.settings.env.vars.add_title'))

function openVarCreate() {
  varForm.value = { id: null, name: '', value: '', isSecret: false, wasSecret: false, original: null, nameError: '' }
}

function openVarEdit(row: EnvVar) {
  // A secret's value is never filled in: left empty, it is kept as it is.
  varForm.value = { id: row.var_id, name: row.name, value: row.is_secret ? '' : row.value ?? '', isSecret: row.is_secret, wasSecret: row.is_secret, original: row, nameError: '' }
}

function closeVarForm() {
  if (!busy.value) varForm.value = null
}

/** The name problems the server reports are shown under the name field; anything else is a toast. */
function nameProblem(err: unknown): string {
  if (codeOf(err) === 'env_var_name_reserved') return t('gui.settings.env.vars.reserved')
  if (statusOf(err) === 409) return t('gui.settings.env.duplicate_name')
  return ''
}

/** Put one saved row into the shown list (replace by var_id, or append). A secret row never keeps a value. */
function putVarRow(saved: EnvVar) {
  const list = vars.value
  if (!list) return
  const row: EnvVar = saved.is_secret ? { ...saved, value: null } : { ...saved }
  const at = list.env_vars.findIndex((item) => item.var_id === row.var_id)
  const envVars = at < 0 ? [...list.env_vars, row] : list.env_vars.map((item, i) => (i === at ? row : item))
  vars.value = { ...list, env_vars: envVars }
}

async function submitVar() {
  const form = varForm.value
  if (!form || busy.value) return
  const name = form.name.trim()
  if (!name) return
  busy.value = true
  try {
    if (!form.id) {
      const saved = await createEnvVar({ name, value: form.value, is_secret: form.isSecret })
      if (saved?.var_id) putVarRow(saved)
      pushToast(t('gui.settings.env.vars.created', { name }))
    } else {
      const original = form.original
      const changes: EnvVarChanges = {}
      if (name !== original?.name) changes.name = name
      if (form.isSecret !== original?.is_secret) changes.is_secret = form.isSecret
      // A secret edited with an empty value keeps its value: `value` is not sent.
      if (form.wasSecret ? form.value !== '' : form.value !== (original?.value ?? '')) changes.value = form.value
      if (Object.keys(changes).length) {
        const saved = await updateEnvVar(form.id, changes)
        // The saved row goes into the list right away, so a row made secret is masked even if the
        // reload below fails; without a usable answer the sent changes are applied to the shown row.
        const shown = vars.value?.env_vars.find((row) => row.var_id === form.id) ?? original
        if (saved?.var_id === form.id) putVarRow(saved)
        else if (shown) putVarRow({ ...shown, ...changes })
      }
      // The value shown by [보기] was read before this edit; the row goes back to the mask.
      forgetReveal(form.id)
      pushToast(t('gui.settings.env.saved', { name }))
    }
    varForm.value = null
    await loadVars()
  } catch (err) {
    const problem = nameProblem(err)
    if (problem) form.nameError = problem
    else pushToast(message(err), 'danger')
  } finally {
    busy.value = false
  }
}

// ── PATH ──
interface PathForm { dir: string; error: string }
const pathForm = ref<PathForm | null>(null)

function openPathAdd() {
  pathForm.value = { dir: '', error: '' }
}

function closePathForm() {
  if (!busy.value) pathForm.value = null
}

async function submitPath() {
  const form = pathForm.value
  if (!form || busy.value) return
  const dir = form.dir.trim()
  if (!dir) return
  busy.value = true
  try {
    await addSystemPath(dir)
    pushToast(t('gui.settings.env.path.added', { dir }))
    pathForm.value = null
    await loadPaths()
  } catch (err) {
    if (codeOf(err) === 'system_path_invalid') form.error = t('gui.settings.env.path.invalid')
    else if (statusOf(err) === 409) form.error = t('gui.settings.env.path.duplicate')
    else pushToast(message(err), 'danger')
  } finally {
    busy.value = false
  }
}

async function movePath(index: number, delta: -1 | 1) {
  const current = paths.value
  if (!current || busy.value) return
  const target = index + delta
  if (target < 0 || target >= current.paths.length) return
  const ids = current.paths.map((row) => row.path_id)
  ;[ids[index], ids[target]] = [ids[target], ids[index]]
  const ok = await write(async () => {
    const reordered = await reorderSystemPaths(ids)
    paths.value = { ...current, paths: sortPaths(reordered ?? []) }
  })
  if (!ok) await loadPaths()
}

// ── Registered commands ──
interface CommandForm { id: string | null; name: string; template: string; original: RegisteredCommand | null; nameError: string }
const commandForm = ref<CommandForm | null>(null)
const commandTitle = computed(() => t(commandForm.value?.id ? 'gui.settings.env.commands.edit_title' : 'gui.settings.env.commands.add_title'))

function openCommandCreate() {
  commandForm.value = { id: null, name: '', template: '', original: null, nameError: '' }
}

function openCommandEdit(row: RegisteredCommand) {
  commandForm.value = { id: row.command_id, name: row.name, template: row.template, original: row, nameError: '' }
}

function closeCommandForm() {
  if (!busy.value) commandForm.value = null
}

async function submitCommand() {
  const form = commandForm.value
  if (!form || busy.value) return
  const name = form.name.trim()
  const template = form.template.trim()
  if (!name || !template) return
  if (!COMMAND_NAME.test(name)) {
    form.nameError = t('gui.settings.env.commands.name_invalid')
    return
  }
  busy.value = true
  try {
    if (!form.id) {
      await createCommand(name, template)
      pushToast(t('gui.settings.env.commands.created', { name }))
    } else {
      const changes: RegisteredCommandChanges = {}
      if (name !== form.original?.name) changes.name = name
      if (template !== form.original?.template) changes.template = template
      if (Object.keys(changes).length) await updateCommand(form.id, changes)
      pushToast(t('gui.settings.env.saved', { name }))
    }
    commandForm.value = null
    await loadCommands()
  } catch (err) {
    if (statusOf(err) === 409) form.nameError = t('gui.settings.env.duplicate_name')
    else pushToast(message(err), 'danger')
  } finally {
    busy.value = false
  }
}

// ── Delete · Remove: one confirmation, then the request ──
interface Pending { message: string; label: string; run: () => Promise<void> }
const pending = ref<Pending | null>(null)

function askDeleteVar(row: EnvVar) {
  pending.value = {
    message: t('gui.settings.env.vars.delete_confirm', { name: row.name }),
    label: t('gui.settings.env.delete'),
    run: async () => {
      await deleteEnvVar(row.var_id)
      forgetReveal(row.var_id)
      pushToast(t('gui.settings.env.deleted', { name: row.name }))
      await loadVars()
    },
  }
}

function askRemovePath(row: SystemPath) {
  pending.value = {
    message: t('gui.settings.env.path.remove_confirm', { dir: row.dir }),
    label: t('gui.settings.env.path.remove'),
    run: async () => {
      await deleteSystemPath(row.path_id)
      pushToast(t('gui.settings.env.path.removed', { dir: row.dir }))
      await loadPaths()
    },
  }
}

function askDeleteCommand(row: RegisteredCommand) {
  pending.value = {
    message: t('gui.settings.env.commands.delete_confirm', { name: row.name }),
    label: t('gui.settings.env.delete'),
    run: async () => {
      await deleteCommand(row.command_id)
      pushToast(t('gui.settings.env.deleted', { name: row.name }))
      await loadCommands()
    },
  }
}

function closePending() {
  if (!busy.value) pending.value = null
}

async function runPending() {
  const action = pending.value
  if (!action || busy.value) return
  if (await write(action.run)) pending.value = null
}
</script>

<style scoped>
.env-cli { --asr-ctl: 360px; }
.fgs-phead { padding: 19px 23px; }
.fgs-panel-body { padding: 22px 23px; display: grid; gap: 16px; }
.env-tabs { justify-self: start; }
.env-headrow { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin-bottom: 12px; }
.env-lead { margin: 0; font-size: 13px; color: var(--fg2-theme-text-2, #b8cbe0); }
.env-lead .fgs-mono { margin: 0 2px; }
.env-name { white-space: nowrap; }
.env-val { overflow-wrap: anywhere; }
.env-val .env-inline { margin-left: 8px; }
.env-act { white-space: nowrap; text-align: right; }
.env-act .fgs-btn + .fgs-btn { margin-left: 6px; }
.env-paths { display: grid; }
.env-pl { display: flex; align-items: center; gap: 12px; padding: 10px 14px; border-top: 1px solid var(--fg2-theme-line, #22384f); font-size: 13px; color: var(--fg2-theme-text, #d5e3f2); }
.env-pl:first-child { border-top: 0; }
.env-no { width: 22px; color: var(--fg2-theme-muted, #70869f); text-align: right; flex: none; }
.env-dir { flex: 1; min-width: 0; }
.env-miss { color: var(--fg2-theme-warn, #f2be55); font-size: 12px; white-space: nowrap; }
.env-mv { display: inline-flex; gap: 4px; }
.env-mv .fgs-btn { width: 30px; padding: 0; justify-content: center; }
.env-phone-act { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.env-quiet { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 10px; margin: 12px 2px 0; font-size: 12px; color: var(--fg2-theme-muted, #94a8c0); }
.env-quiet b { color: var(--fg2-theme-text-2, #b8cbe0); font-weight: 600; }
.env-form { display: grid; gap: 14px; }
.fgs-formfield .fgs-error { margin: 0; }
.env-check { display: inline-flex; align-items: center; gap: 8px; font-size: 13px; }
.env-confirm { display: grid; justify-items: center; gap: 12px; padding: 10px 0 4px; text-align: center; }
.env-confirm p { margin: 0; font-size: 13px; overflow-wrap: anywhere; }
.env-conf-ico { color: var(--fg2-theme-danger, #ffb4b9); }
@media (max-width: 580px) {
  .fgs-phead, .fgs-panel-body { padding: 16px; }
  .env-headrow { flex-direction: column; align-items: stretch; }
  .env-pl { flex-wrap: wrap; }
}

/* FlowGate theme only (theme.css). */
:where(:root[data-flowgate-theme]) .env-tabs button.on { box-shadow: inset 0 -2px 0 var(--fg2-accent, #6eb4ff); }
</style>
