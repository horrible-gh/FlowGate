<template>
  <section class="fgs-panel" data-panel="project-members">
    <div class="fgs-phead">
      <span class="fgs-tico"><SettingsIcon name="users" size="lg" /></span>
      <div class="fgs-ptitle">
        <h2>{{ t('gui.settings.project_nav.members') }}</h2>
        <p>{{ t('gui.settings.page_sub.project_members') }}</p>
      </div>
      <div class="fgs-push">
        <button type="button" class="fgs-btn pri" data-testid="member-add-user" :disabled="!canManage || changing" @click="openAdd('user')">
          <SettingsIcon name="plus" />{{ t('gui.settings.members.add_user') }}
        </button>
        <button type="button" class="fgs-btn pri" data-testid="member-add-team" :disabled="!canManage || changing" @click="openAdd('team')">
          <SettingsIcon name="plus" />{{ t('gui.settings.members.add_team') }}
        </button>
      </div>
    </div>

    <div class="fgs-panel-body">
      <!-- Why the add / change controls are off: the server's own reason, one line. -->
      <!-- Hidden while the capabilities are still out: the reason is only known once they arrive. -->
      <p v-if="!canManage && canRead && !accessPending" class="fgs-hintline" data-testid="members-disabled-reason">{{ disabledReason }}</p>

      <!-- Loading also while the capabilities are out (opened by URL / reloaded): not yet "no access". -->
      <LoadingState v-if="(loading && !loaded) || (accessPending && !canRead)" :label="t('gui.common.loading')" />
      <ErrorState v-else-if="error" :title="errorTitle" :message="error" data-testid="members-error">
        <template #action>
          <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
        </template>
      </ErrorState>
      <EmptyState v-else-if="!canRead" :title="t('gui.settings.members.no_access')" data-testid="members-no-access" />

      <template v-else>
        <!-- Phone: the rows as a list; a row opens its values and controls. -->
        <div v-if="compact" class="mline-list">
          <button v-for="row in rowsPage" :key="row.key" type="button" class="mline" :class="{ dim: row.dim }" :data-member-row="row.key" @click="openKey = row.key">
            <span class="mline-main"><b>{{ row.name }}</b><small>{{ kindName(row) }} · {{ roleName(row.role) }}</small></span>
            <span class="mline-chev" aria-hidden="true">›</span>
          </button>
          <div v-if="!rows.length" class="fgs-empty" data-testid="members-empty">{{ t('gui.settings.members.empty') }}</div>
        </div>
        <div v-else class="fgs-dtable" style="--cols: minmax(140px, 1.6fr) 90px 180px 110px">
          <div class="fgs-dtr head">
            <div>{{ t('gui.settings.members.col_name') }}</div>
            <div>{{ t('gui.settings.members.col_kind') }}</div>
            <div>{{ t('gui.settings.members.col_role') }}</div>
            <div />
          </div>
          <!-- Without project.member.manage the rows are not interactive (no hover / pointer), like the workspace members table. -->
          <div v-for="row in rowsPage" :key="row.key" class="fgs-dtr row" :class="{ dim: row.dim, static: !canManage }" :data-member-row="row.key">
            <div class="fgs-who">
              <div><b>{{ row.name }}</b><span v-if="row.sub">{{ row.sub }}</span></div>
            </div>
            <div class="fgs-muted">{{ kindName(row) }}</div>
            <div>
              <select
                class="fgs-input"
                :value="row.role"
                :disabled="!canManage || changing || (row.kind === 'team' && row.dim)"
                :aria-label="t('gui.settings.members.col_role')"
                :data-testid="`role-${row.key}`"
                @change="changeRole(row, ($event.target as HTMLSelectElement).value)"
              >
                <option v-for="role in PROJECT_ROLE_IDS" :key="role" :value="role">{{ roleName(role) }}</option>
              </select>
            </div>
            <div>
              <button type="button" class="fgs-btn sm" :data-testid="`remove-${row.key}`" :disabled="!canManage || changing" @click="removeRow(row)">
                {{ t('gui.settings.members.remove') }}
              </button>
            </div>
          </div>
          <div v-if="!rows.length" class="fgs-empty" data-testid="members-empty">{{ t('gui.settings.members.empty') }}</div>
        </div>
        <div class="fgs-tablefoot fgs-pager" data-testid="members-foot">
          <span>{{ rowsRange }}</span>
          <button type="button" class="fgs-iconbtn" :title="t('gui.settings.page_prev')" :aria-label="t('gui.settings.page_prev')" :disabled="!rowsHasPrev" data-testid="members-foot-prev" @click="rowsPrev">
            <SettingsIcon name="back" size="sm" />
          </button>
          <button type="button" class="fgs-iconbtn" :title="t('gui.settings.page_next')" :aria-label="t('gui.settings.page_next')" :disabled="!rowsHasNext" data-testid="members-foot-next" @click="rowsNext">
            <SettingsIcon name="chev" size="sm" />
          </button>
        </div>
        <p class="fgs-hintline">{{ t('gui.settings.members.final_hint') }}</p>
      </template>
    </div>

    <!-- Phone: one member, opened from its row. -->
    <ModalShell v-if="compact" :open="!!opened" size="sm" :aria-label="opened?.name" @close="openKey = null">
      <template #header><h2 class="fgs-modal-title">{{ opened?.name }}</h2></template>
      <div v-if="opened" class="fgs-formfield" data-testid="member-detail">
        <span class="fgs-muted">{{ kindName(opened) }}<template v-if="opened.sub"> · {{ opened.sub }}</template></span>
        <label for="member-detail-role">{{ t('gui.settings.members.col_role') }}</label>
        <select
          id="member-detail-role"
          class="fgs-input"
          :value="opened.role"
          :disabled="!canManage || changing || (opened.kind === 'team' && opened.dim)"
          :data-testid="`role-${opened.key}`"
          @change="changeRole(opened, ($event.target as HTMLSelectElement).value)"
        >
          <option v-for="role in PROJECT_ROLE_IDS" :key="role" :value="role">{{ roleName(role) }}</option>
        </select>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button v-if="opened" type="button" class="fgs-btn" :data-testid="`remove-${opened.key}`" :disabled="!canManage || changing" @click="removeRow(opened)">
            {{ t('gui.settings.members.remove') }}
          </button>
          <button type="button" class="fgs-btn" data-testid="member-detail-close" @click="openKey = null">{{ t('gui.common.close') }}</button>
        </div>
      </template>
    </ModalShell>

    <!-- + Human / + Team -->
    <ModalShell :open="!!adding" size="sm" :aria-label="addTitle" @close="adding = null">
      <template #header><h2 class="fgs-modal-title">{{ addTitle }}</h2></template>
      <div v-if="adding" class="fgs-formfield">
        <label for="member-pick">{{ adding.kind === 'team' ? t('gui.settings.members.kind_team') : t('gui.settings.members.kind_user') }}</label>
        <select id="member-pick" v-model="adding.id" class="fgs-input" data-testid="member-pick">
          <option value="" disabled>{{ t('gui.settings.members.pick') }}</option>
          <option v-for="option in addOptions" :key="option.id" :value="option.id">{{ option.label }}</option>
        </select>
        <label for="member-role">{{ t('gui.settings.members.col_role') }}</label>
        <select id="member-role" v-model="adding.role" class="fgs-input" data-testid="member-role">
          <option v-for="role in PROJECT_ROLE_IDS" :key="role" :value="role">{{ roleName(role) }}</option>
        </select>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" @click="adding = null">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="changing || !adding?.id" data-testid="member-add-confirm" @click="submitAdd">
            {{ t('gui.settings.members.add') }}
          </button>
        </div>
      </template>
    </ModalShell>

    <ChangeImpactDialog :state="dialog" :busy="changing" :user-name="userName" :project-name="() => project.project_name" @confirm="confirm" @cancel="cancel" />
    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </section>
</template>

<script setup lang="ts">
// Settings › Project › Members: who holds which role on this
// project — people (directly) and teams. A project administrator opens it and manages it without
// being a system administrator.
//
// - Reading follows project.member.read, adding / changing / removing project.member.manage — both
//   read from the project's capabilities the server sent (../capabilities). A person who may read
//   but not manage sees the list with the controls off and the server's reason on one line.
// - Every change is previewed first ("Lee Duri: Reviewer → Developer (Approval permission lost)"), applied with the
//   revision of that preview, and a 409 (someone changed it first / the last project administrator)
//   is shown with its reason (./components/useChangeFlow, ChangeImpactDialog).
// - The list shows what the project grants directly (people) and to teams. A person's final role
//   also counts the teams they are in and the workspace default; the server reports that in the
//   preview's "after" column, not in this list.
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import EmptyState from '@/components/ui/EmptyState.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import SettingsIcon from '../SettingsIcon.vue'
import ChangeImpactDialog from '../components/ChangeImpactDialog.vue'
import { useChangeFlow, type ChangeSpec } from '../components/useChangeFlow'
import { useSettingsToasts } from '../components/useSettingsToasts'
import { usePagedList } from '../components/usePagedList'
import {
  assignProjectTeamRole,
  assignProjectUserRole,
  getProjectMemberCandidates,
  listProjectMembers,
  listProjectTeamRoles,
  revokeProjectTeamRole,
  revokeProjectUserRole,
} from '../api'
import { allows, refusalReason, useAccessLists } from '../capabilities'
import { PROJECT_ROLE_IDS, type ProjectDirectMember, type ProjectMemberCandidates, type ProjectRoleId, type ProjectRow, type ProjectTeamRole } from '../types'

// `compact` (the phone): the table is a list and a row opens its values and controls.
const props = defineProps<{ project: ProjectRow; compact?: boolean }>()

const { t, te } = useI18n()
const lists = useAccessLists()
const { toasts, pushToast, dismissToast } = useSettingsToasts()
const { dialog, busy: changing, run, confirm, cancel } = useChangeFlow((message) => pushToast(message, 'danger'))

const caps = computed(() => lists.projects.value.find((p) => p.project_id === props.project.project_id)?.capabilities)
const canRead = computed(() => allows(caps.value, 'project.member.read'))
const canManage = computed(() => allows(caps.value, 'project.member.manage'))
// The project list's capabilities are still being read (the page was opened by URL or reloaded: the
// project screen does not wait for them). Then "no access" is not known yet — only 'ready' (refused)
// or 'failed' shows it.
const accessPending = computed(() => lists.status.value === 'idle' || lists.status.value === 'loading')
const disabledReason = computed(() => {
  const reason = refusalReason(caps.value, 'project.member.manage') ?? 'forbidden'
  return te(`gui.settings.refusal.${reason}`) ? t(`gui.settings.refusal.${reason}`) : t('gui.settings.refusal.forbidden')
})

const users = ref<ProjectDirectMember[]>([])
const teams = ref<ProjectTeamRole[]>([])
const candidates = ref<ProjectMemberCandidates>({ users: [], teams: [] })
const loading = ref(false)
const loaded = ref(false)
const error = ref<string | null>(null)
const errorTitle = computed(() => t('gui.settings.errors.load_failed'))
let seq = 0
// The candidates have their own counter: they are also read alone when the manage permission arrives
// after the list, and an older answer (with or without candidates) must not overwrite a newer one.
let pickSeq = 0

/** The project's direct and team roles; the candidates only for someone who may manage. */
async function load() {
  if (!canRead.value) return
  const mine = ++seq
  const pick = ++pickSeq
  loading.value = true
  error.value = null
  try {
    const [direct, byTeam, pickable] = await Promise.all([
      listProjectMembers(props.project.project_id),
      listProjectTeamRoles(props.project.project_id),
      canManage.value ? getProjectMemberCandidates(props.project.project_id) : Promise.resolve<ProjectMemberCandidates>({ users: [], teams: [] }),
    ])
    if (mine !== seq) return
    users.value = direct
    teams.value = byTeam
    if (pick === pickSeq) candidates.value = pickable
    loaded.value = true
  } catch (err) {
    if (mine === seq) error.value = err instanceof Error ? err.message : String(err)
  } finally {
    if (mine === seq) loading.value = false
  }
}

/** Only the candidates (+ Human / + Team): the manage permission arrived after the list was read. */
async function loadCandidates() {
  if (!canManage.value) return
  const pick = ++pickSeq
  try {
    const pickable = await getProjectMemberCandidates(props.project.project_id)
    if (pick === pickSeq) candidates.value = pickable
  } catch (err) {
    if (pick === pickSeq) pushToast(err instanceof Error ? err.message : String(err), 'danger')
  }
}

/**
 * Forget the list and the candidates and drop the answers still on the way (another project, or the
 * read permission was lost — e.g. another person signed in and the capabilities were reset). Without
 * this the previous session's rows stay on screen (`loaded` is still true) until the next answer, and
 * its candidates can be picked.
 */
function resetList() {
  seq++
  pickSeq++
  users.value = []
  teams.value = []
  candidates.value = { users: [], teams: [] }
  adding.value = null
  loading.value = false
  loaded.value = false
  error.value = null
}

/** The manage permission was lost while the read one stayed: the candidates are no longer offered. */
function resetCandidates() {
  pickSeq++
  candidates.value = { users: [], teams: [] }
  adding.value = null
}

onMounted(load)
// One watcher for the project and both permissions, so one change sends at most one request:
// - another project: read it again (as before);
// - the read permission arrived late (capabilities came after the mount): read the list now —
//   load() also takes the candidates when the manage permission came with it;
// - only the manage permission arrived later: read the candidates;
// - the read permission was lost: forget the list (and drop the answers on the way); the manage
//   permission was lost: forget the candidates.
watch([() => props.project.project_id, canRead, canManage], ([projectId, read, manage], [prevProjectId, prevRead, prevManage]) => {
  if (projectId !== prevProjectId) {
    resetList()
    void load()
    return
  }
  if (!read) {
    if (prevRead) resetList()
    return
  }
  if (!prevRead) {
    void load()
    return
  }
  if (manage && !prevManage) void loadCandidates()
  else if (!manage && prevManage) resetCandidates()
})

// ── rows ──
interface Row {
  key: string
  kind: 'user' | 'team'
  id: string
  name: string
  sub: string
  role: string
  dim: boolean
}

const rows = computed<Row[]>(() => [
  ...teams.value.map((team) => ({
    key: `team:${team.team_id}`,
    kind: 'team' as const,
    id: team.team_id,
    name: team.name,
    sub: team.is_active === true || team.is_active === 1 ? '' : t('gui.settings.teams.disabled'),
    role: team.role_id,
    dim: !(team.is_active === true || team.is_active === 1),
  })),
  ...users.value.map((member) => ({
    key: `user:${member.user_id}`,
    kind: 'user' as const,
    id: member.user_id,
    name: member.username,
    sub: member.email ?? '',
    role: member.role_id,
    // A disabled account is dimmed with the workspace members table's class (an older server sends no is_active: not dimmed).
    dim: member.is_active === false || member.is_active === 0,
  })),
])

// 20 rows a time; another project goes back to page 1.
const {
  pageItems: rowsPage,
  rangeLabel: rowsRange,
  hasPrev: rowsHasPrev,
  hasNext: rowsHasNext,
  prev: rowsPrev,
  next: rowsNext,
} = usePagedList(rows, [() => props.project.project_id])

// The row opened on the phone; it closes with its row (removed, another project, the read permission lost).
const openKey = ref<string | null>(null)
const opened = computed(() => rows.value.find((row) => row.key === openKey.value) ?? null)
watch(opened, (row) => { if (!row) openKey.value = null })

const kindName = (row: Row) => (row.kind === 'team' ? t('gui.settings.members.kind_team') : t('gui.settings.members.kind_user'))
const roleName = (role: string) => (te(`gui.settings.project_roles.${role}`) ? t(`gui.settings.project_roles.${role}`) : role)
const userName = (userId: string) =>
  users.value.find((m) => m.user_id === userId)?.username ?? candidates.value.users.find((u) => u.user_id === userId)?.username ?? userId

// ── changes ──
async function change<T>(spec: ChangeSpec<T>, done: () => void) {
  const applied = await run(spec)
  if (!applied) return
  await load()
  done()
}

function changeRole(row: Row, roleId: string) {
  if (!canManage.value || roleId === row.role) return
  const title = t('gui.settings.members.change_title', { name: row.name, from: roleName(row.role), to: roleName(roleId) })
  const request =
    row.kind === 'team'
      ? assignProjectTeamRole(props.project.project_id, row.id, roleId)
      : assignProjectUserRole(props.project.project_id, row.id, roleId)
  void change({ title, request }, () => pushToast(t('gui.settings.members.changed', { name: row.name })))
}

function removeRow(row: Row) {
  if (!canManage.value) return
  const request = row.kind === 'team' ? revokeProjectTeamRole(props.project.project_id, row.id) : revokeProjectUserRole(props.project.project_id, row.id)
  void change({ title: t('gui.settings.members.remove_title', { name: row.name }), request, confirmEmpty: true, label: t('gui.settings.members.remove') }, () =>
    pushToast(t('gui.settings.members.removed', { name: row.name })),
  )
}

const adding = ref<{ kind: 'user' | 'team'; id: string; role: ProjectRoleId } | null>(null)
const addTitle = computed(() => (adding.value?.kind === 'team' ? t('gui.settings.members.add_team') : t('gui.settings.members.add_user')))

const addOptions = computed(() => {
  if (adding.value?.kind === 'team') {
    const held = new Set(teams.value.map((team) => team.team_id))
    return candidates.value.teams.filter((team) => !held.has(team.team_id)).map((team) => ({ id: team.team_id, label: team.name }))
  }
  const held = new Set(users.value.map((member) => member.user_id))
  return candidates.value.users.filter((user) => !held.has(user.user_id)).map((user) => ({ id: user.user_id, label: user.username }))
})

function openAdd(kind: 'user' | 'team') {
  if (!canManage.value) return
  adding.value = { kind, id: '', role: 'role_developer' }
}

async function submitAdd() {
  const form = adding.value
  if (!form || !form.id || changing.value) return
  adding.value = null
  const name = (form.kind === 'team' ? candidates.value.teams.find((team) => team.team_id === form.id)?.name : candidates.value.users.find((user) => user.user_id === form.id)?.username) ?? form.id
  const request =
    form.kind === 'team'
      ? assignProjectTeamRole(props.project.project_id, form.id, form.role)
      : assignProjectUserRole(props.project.project_id, form.id, form.role)
  await change({ title: t('gui.settings.members.add_title', { name, role: roleName(form.role) }), request }, () =>
    pushToast(t('gui.settings.members.added', { name })),
  )
}
</script>
