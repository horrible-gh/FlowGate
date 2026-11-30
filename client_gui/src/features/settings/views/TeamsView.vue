<template>
  <SettingsShell scope="manage">
    <template #nav>
      <SettingsSubnav :items="manageNav" active="teams" />
    </template>

    <section class="fgs-panel" data-panel="teams">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="users" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.teams.title') }}</h2>
          <p>{{ t('gui.settings.page_sub.manage_teams') }}</p>
        </div>
        <div class="fgs-push">
          <button type="button" class="fgs-btn pri" data-testid="team-create" :disabled="!canManage || changing" @click="openName('create')">
            <SettingsIcon name="plus" />{{ t('gui.settings.teams.create') }}
          </button>
        </div>
      </div>

      <div class="fgs-panel-body">
        <LoadingState v-if="loading && !loaded" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="error" :title="t('gui.settings.errors.load_failed')" :message="error" data-testid="teams-error">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>

        <template v-else>
          <p v-if="loaded && !canManage" class="fgs-hintline" data-testid="teams-read-only">{{ t('gui.settings.teams.read_only') }}</p>
          <div class="fgs-dtable" style="--cols: minmax(140px, 1.4fr) 80px minmax(140px, 1.6fr) minmax(180px, 2fr) 24px">
            <div class="fgs-dtr head">
              <div>{{ t('gui.settings.teams.col_name') }}</div>
              <div>{{ t('gui.settings.teams.col_people') }}</div>
              <div>{{ t('gui.settings.teams.col_workspaces') }}</div>
              <div>{{ t('gui.settings.teams.col_roles') }}</div>
              <div />
            </div>
            <div
              v-for="row in teams"
              :key="row.team_id"
              class="fgs-dtr row"
              :class="{ sel: selectedId === row.team_id, dim: !isActive(row) }"
              :data-team="row.team_id"
              @click="selectedId = row.team_id"
            >
              <div class="fgs-who">
                <div><b>{{ row.name }}</b><span v-if="!isActive(row)">{{ t('gui.settings.teams.disabled') }}</span></div>
              </div>
              <div data-testid="team-people">{{ row.member_count ?? details[row.team_id]?.members.length ?? 0 }}</div>
              <div class="fgs-muted" data-testid="team-workspaces">{{ workspacesText(row.workspaces) }}</div>
              <div class="fgs-muted" data-testid="team-roles">{{ rolesText(row.team_id) }}</div>
              <div class="fgs-chev"><SettingsIcon name="chev" /></div>
            </div>
            <div v-if="!teams.length" class="fgs-empty" data-testid="teams-empty">{{ t('gui.settings.teams.empty') }}</div>
          </div>
        </template>
      </div>
    </section>

    <!-- The selected team: its people, the roles it holds, rename / turn off -->
    <section v-if="selected" class="fgs-panel team-detail" data-panel="team-detail">
      <div class="fgs-phead">
        <span class="fgs-tico sm"><SettingsIcon name="users" /></span>
        <h2 data-testid="team-detail-name">{{ selected.name }}</h2>
        <div class="fgs-push">
          <button type="button" class="fgs-btn sm" data-testid="team-rename" :disabled="!canManage || changing || !isActive(selected)" @click="openName('rename')">
            <SettingsIcon name="edit" size="sm" />{{ t('gui.settings.teams.rename') }}
          </button>
          <button type="button" class="fgs-btn sm danger" data-testid="team-disable" :disabled="!canManage || changing || !isActive(selected)" @click="disableSelected">
            <SettingsIcon name="power" size="sm" />{{ t('gui.settings.teams.disable') }}
          </button>
        </div>
      </div>
      <div class="fgs-panel-body">
        <div class="fgs-sec">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.teams.members') }}</h3></div>
          <div class="fgs-rows" data-card="team-members">
            <div v-for="m in selectedMembers" :key="m.user_id" class="fgs-row" :data-member="m.user_id">
              <div class="fgs-row-label"><strong>{{ m.username }}</strong></div>
              <div class="fgs-row-ctrl">
                <button type="button" class="fgs-btn sm" :data-testid="`team-member-remove-${m.user_id}`" :disabled="!canManage || changing || !isActive(selected)" @click="removeMemberOf(m.user_id)">
                  {{ t('gui.settings.teams.remove_member') }}
                </button>
              </div>
            </div>
            <div v-if="!selectedMembers.length" class="fgs-empty" data-testid="team-members-empty">{{ t('gui.settings.teams.members_empty') }}</div>
          </div>
          <div v-if="canManage && isActive(selected)" class="add-member">
            <select v-model="pickedMember" class="fgs-input" data-testid="team-member-pick" :aria-label="t('gui.settings.teams.add_member')">
              <option value="" disabled>{{ t('gui.settings.teams.add_member_pick') }}</option>
              <option v-for="m in addable" :key="m.user_id" :value="m.user_id">{{ m.username }}</option>
            </select>
            <button type="button" class="fgs-btn pri sm" data-testid="team-member-add" :disabled="changing || !pickedMember" @click="addPicked">
              <SettingsIcon name="plus" size="sm" />{{ t('gui.settings.teams.add_member') }}
            </button>
          </div>
        </div>

        <!-- The workspaces this team was added to: read only here (a workspace adds or takes out its teams). -->
        <div class="fgs-sec">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.teams.workspaces') }}</h3></div>
          <div class="fgs-rows" data-card="team-workspaces">
            <div v-for="w in selectedWorkspaces" :key="w.workspace_id" class="fgs-row" :data-workspace="w.workspace_id">
              <div class="fgs-row-label">
                <strong>{{ w.name }}</strong><span v-if="w.status === 'disabled'" class="fgs-muted"> · {{ t('gui.settings.teams.disabled') }}</span>
              </div>
              <div class="fgs-row-ctrl" data-testid="team-workspace-role">{{ workspaceRoleName(w.role) }}</div>
            </div>
            <div v-if="!selectedWorkspaces.length" class="fgs-empty" data-testid="team-workspaces-empty">{{ t('gui.settings.teams.workspaces_empty') }}</div>
          </div>
          <p class="fgs-hintline">{{ t('gui.settings.teams.workspaces_hint') }}</p>
        </div>

        <div class="fgs-sec">
          <div class="fgs-sec-head"><h3>{{ t('gui.settings.teams.roles') }}</h3></div>
          <div class="fgs-rows" data-card="team-roles">
            <div v-for="grant in selectedGrants" :key="grant.project_id" class="fgs-row" :data-grant="grant.project_id">
              <div class="fgs-row-label"><strong>{{ projectName(grant.project_id, grant.project_name) }}</strong></div>
              <div class="fgs-row-ctrl">{{ roleName(grant.role_id) }}</div>
            </div>
            <div v-if="!selectedGrants.length" class="fgs-empty" data-testid="team-roles-empty">{{ t('gui.settings.teams.roles_empty') }}</div>
          </div>
          <p class="fgs-hintline">{{ t('gui.settings.teams.roles_hint') }}</p>
        </div>
      </div>
    </section>

    <!-- New team / rename -->
    <ModalShell :open="!!nameForm" size="sm" :aria-label="nameTitle" @close="nameForm = null">
      <template #header><h2 class="fgs-modal-title">{{ nameTitle }}</h2></template>
      <div v-if="nameForm" class="fgs-formfield">
        <label for="team-name">{{ t('gui.settings.teams.name') }}</label>
        <input id="team-name" v-model="nameForm.value" class="fgs-input" :placeholder="t('gui.settings.teams.name_placeholder')" data-testid="team-name" @keydown.enter="submitName" />
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" @click="nameForm = null">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="changing || !nameForm?.value.trim()" data-testid="team-name-confirm" @click="submitName">
            {{ t('gui.common.save') }}
          </button>
        </div>
      </template>
    </ModalShell>

    <ChangeImpactDialog :state="dialog" :busy="changing" :user-name="userName" :project-name="projectName" @confirm="confirm" @cancel="cancel" />
    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </SettingsShell>
</template>

<script setup lang="ts">
// 설정 › 관리 › 팀 (v02test.0090, design 0004-D §6.1 · Q2-A): a team is a group of people that belongs to no
// workspace (/api/v1/teams). Make a team, rename it, turn it off, put people in (any active user) and take
// them out. The workspaces the team was added to and the project roles it holds are shown read only;
// a workspace adds or takes out its teams, and project roles are given in 설정 › 프로젝트 › 멤버.
//
// - The screen is offered to a system administrator or someone who manages the members of a workspace
//   (../access.ts); only a system administrator may change a team. The buttons follow the server's
//   `can_manage` and the server checks the same on every call.
// - Every change goes preview → impact dialog → apply with the revision (./components/useChangeFlow);
//   a 409 (someone changed access meanwhile / the last project administrator) is shown, never retried
//   silently.
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import SettingsIcon from '../SettingsIcon.vue'
import ChangeImpactDialog from '../components/ChangeImpactDialog.vue'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useChangeFlow, type ChangeSpec } from '../components/useChangeFlow'
import { useManageNav } from '../components/manageNav'
import { useSettingsToasts } from '../components/useSettingsToasts'
import { addTeamMember, createTeam, disableTeam, getTeam, listSystemUsers, listTeams, removeTeamMember, renameTeam } from '../api'
import { useAccessLists } from '../capabilities'
import type { SystemUser, Team, TeamDetail, TeamWorkspace } from '../types'

const { t, te } = useI18n()
const manageNav = useManageNav()
const lists = useAccessLists()
const { toasts, pushToast, dismissToast } = useSettingsToasts()
const { dialog, busy: changing, run, confirm, cancel } = useChangeFlow((message) => pushToast(message, 'danger'))

const teams = ref<Team[]>([])
const details = ref<Record<string, TeamDetail>>({})
/** Active users to pick from (read only when the person may change teams). */
const users = ref<SystemUser[]>([])
/** The server's answer: only a system administrator changes teams. */
const canManage = ref(false)
const loading = ref(false)
const loaded = ref(false)
const error = ref<string | null>(null)
const selectedId = ref<string | null>(null)
let seq = 0

const isActive = (team: Team) => team.is_active === true || team.is_active === 1

/** All teams, each with its people, the workspaces it was added to and its roles; and the users to pick from. */
async function load() {
  const mine = ++seq
  loading.value = true
  error.value = null
  try {
    const answer = await listTeams()
    const rows = answer.teams
    const [full, everyone] = await Promise.all([
      Promise.all(rows.map((row) => getTeam(row.team_id))),
      answer.can_manage ? listSystemUsers().catch(() => null) : Promise.resolve(null),
    ])
    if (mine !== seq) return
    teams.value = rows
    details.value = Object.fromEntries(full.map((detail) => [detail.team_id, detail]))
    users.value = everyone?.users ?? []
    canManage.value = answer.can_manage === true
    loaded.value = true
    if (selectedId.value && !rows.some((row) => row.team_id === selectedId.value)) selectedId.value = null
  } catch (err) {
    if (mine === seq) error.value = err instanceof Error ? err.message : String(err)
  } finally {
    if (mine === seq) loading.value = false
  }
}

onMounted(load)

const selected = computed(() => teams.value.find((row) => row.team_id === selectedId.value) ?? null)
const selectedMembers = computed(() => (selectedId.value ? details.value[selectedId.value]?.members ?? [] : []))
const selectedWorkspaces = computed(() => (selectedId.value ? details.value[selectedId.value]?.workspaces ?? [] : []))
const selectedGrants = computed(() => (selectedId.value ? details.value[selectedId.value]?.project_roles ?? [] : []))
const addable = computed(() =>
  users.value.filter((u) => u.state === 'active' && !selectedMembers.value.some((m) => m.user_id === u.user_id)),
)

// ── names ──
const userName = (userId: string) =>
  users.value.find((u) => u.user_id === userId)?.username ??
  Object.values(details.value).flatMap((d) => d.members).find((m) => m.user_id === userId)?.username ??
  userId
const projectName = (projectId: string, named?: string | null) =>
  lists.projects.value.find((p) => p.project_id === projectId)?.project_name ?? named ?? projectId
const workspaceRoleName = (role: string) => (te(`gui.settings.teams.workspace_role.${role}`) ? t(`gui.settings.teams.workspace_role.${role}`) : role)

function workspacesText(rows: TeamWorkspace[] | undefined): string {
  return rows?.length ? rows.map((w) => w.name).join(' · ') : '—'
}
const roleName = (roleId: string) => (te(`gui.settings.project_roles.${roleId}`) ? t(`gui.settings.project_roles.${roleId}`) : roleId)

function rolesText(teamId: string): string {
  const grants = details.value[teamId]?.project_roles ?? []
  return grants.length ? grants.map((g) => `${projectName(g.project_id, g.project_name)} ${roleName(g.role_id)}`).join(' · ') : '—'
}

// ── changes ──
const pickedMember = ref('')

async function change<T>(spec: ChangeSpec<T>, done?: (result: T) => void) {
  const applied = await run(spec)
  if (!applied) return
  await load()
  done?.(applied.result)
}

const nameForm = ref<{ mode: 'create' | 'rename'; value: string } | null>(null)
const nameTitle = computed(() => (nameForm.value?.mode === 'rename' ? t('gui.settings.teams.rename') : t('gui.settings.teams.create')))

function openName(mode: 'create' | 'rename') {
  nameForm.value = { mode, value: mode === 'rename' ? selected.value?.name ?? '' : '' }
}

async function submitName() {
  const form = nameForm.value
  const name = form?.value.trim()
  if (!form || !name || changing.value) return
  nameForm.value = null
  if (form.mode === 'create') {
    await change(
      { title: t('gui.settings.teams.create_title', { name }), request: createTeam(name) },
      (team) => {
        selectedId.value = team.team_id
        pushToast(t('gui.settings.teams.created', { name }))
      },
    )
  } else if (selected.value) {
    await change({ title: t('gui.settings.teams.rename_title', { name }), request: renameTeam(selected.value.team_id, name) }, () =>
      pushToast(t('gui.settings.teams.renamed', { name })),
    )
  }
}

async function disableSelected() {
  const team = selected.value
  if (!team) return
  await change({ title: t('gui.settings.teams.disable_title', { name: team.name }), request: disableTeam(team.team_id), confirmEmpty: true, label: t('gui.settings.teams.disable') }, () =>
    pushToast(t('gui.settings.teams.disabled_done', { name: team.name })),
  )
}

async function addPicked() {
  const team = selected.value
  const userId = pickedMember.value
  if (!team || !userId) return
  pickedMember.value = ''
  await change({ title: t('gui.settings.teams.add_title', { name: userName(userId), team: team.name }), request: addTeamMember(team.team_id, userId) }, () =>
    pushToast(t('gui.settings.teams.member_added', { name: userName(userId) })),
  )
}

async function removeMemberOf(userId: string) {
  const team = selected.value
  if (!team) return
  await change({ title: t('gui.settings.teams.remove_title', { name: userName(userId), team: team.name }), request: removeTeamMember(team.team_id, userId) }, () =>
    pushToast(t('gui.settings.teams.member_removed', { name: userName(userId) })),
  )
}
</script>

<style scoped>
.team-detail {
  margin-top: 16px;
}

.add-member {
  display: flex;
  gap: 8px;
  margin-top: 10px;
  align-items: center;
}

.add-member select {
  max-width: 280px;
}
</style>
