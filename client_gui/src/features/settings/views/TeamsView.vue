<template>
  <SettingsShell scope="manage">
    <template #nav>
      <SettingsSubnav :items="manageNav" active="teams" />
    </template>

    <!-- min-height 0: this screen lifts the settings-wide 600px first-panel height (settings.css), so the list
         panel is only as tall as its team rows and the detail below it stays reachable on a short window. -->
    <!-- On the phone a picked team takes the place of the list, and the way back returns to it. -->
    <section v-if="!phone || !selected" class="fgs-panel" data-panel="teams" style="min-height: 0">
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
          <PhoneList
            v-if="phone"
            :items="teams"
            :item-key="(row) => row.team_id"
            :name="(row) => row.name"
            :sub="(row) => workspacesText(row.workspaces)"
            :value="(row) => t('gui.settings.ws_team.people', { n: peopleOf(row) })"
            :dim="(row) => !isActive(row)"
            :empty="t('gui.settings.teams.empty')"
            @select="(row) => showDetail(row.team_id)"
          />
          <div
            v-else
            ref="teamsTable"
            class="fgs-dtable teams-table"
            data-testid="teams-table"
            style="--cols: minmax(140px, 1.4fr) 80px minmax(140px, 1.6fr) minmax(180px, 2fr) 24px"
            :style="{ '--teams-bar': `${tableBar}px` }"
          >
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
              @click="showDetail(row.team_id)"
            >
              <div class="fgs-who">
                <div><b :title="row.name">{{ row.name }}</b><span v-if="!isActive(row)">{{ t('gui.settings.teams.disabled') }}</span></div>
              </div>
              <div data-testid="team-people">{{ peopleOf(row) }}</div>
              <div class="fgs-muted team-line" data-testid="team-workspaces" :title="workspacesText(row.workspaces)">{{ workspacesText(row.workspaces) }}</div>
              <div class="fgs-muted team-line" data-testid="team-roles" :title="rolesText(row.team_id)">{{ rolesText(row.team_id) }}</div>
              <div class="fgs-chev"><SettingsIcon name="chev" /></div>
            </div>
            <div v-if="!teams.length" class="fgs-empty" data-testid="teams-empty">{{ t('gui.settings.teams.empty') }}</div>
          </div>
        </template>
      </div>
    </section>

    <!-- The selected team: its people, the roles it holds, rename / turn off -->
    <section v-if="selected" ref="detailPanel" class="fgs-panel team-detail" data-panel="team-detail" :style="{ '--team-cover': `${coverTop}px` }">
      <div class="fgs-phead">
        <span class="fgs-tico sm"><SettingsIcon name="users" /></span>
        <h2 data-testid="team-detail-name">{{ selected.name }}</h2>
        <div class="fgs-push">
          <button type="button" class="fgs-btn sm" data-testid="team-rename" :disabled="!canManage || changing || !isActive(selected)" @click="openName('rename')">
            <SettingsIcon name="edit" size="sm" />{{ t('gui.settings.teams.rename') }}
          </button>
          <!-- A disabled team shows "다시 켜기" in the place of "끄기". -->
          <button v-if="isActive(selected)" type="button" class="fgs-btn sm danger" data-testid="team-disable" :disabled="!canManage || changing" @click="disableSelected">
            <SettingsIcon name="power" size="sm" />{{ t('gui.settings.teams.disable') }}
          </button>
          <button v-else type="button" class="fgs-btn sm" data-testid="team-enable" :disabled="!canManage || changing" @click="enableSelected">
            <SettingsIcon name="power" size="sm" />{{ t('gui.settings.teams.enable') }}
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
                <!-- The workspace's name opens its settings when this person can open that workspace. -->
                <RouterLink v-if="canOpenWorkspace(w.workspace_id)" :to="workspaceHref(w.workspace_id)" class="name-link" data-testid="team-workspace-link"><strong>{{ w.name }}</strong></RouterLink>
                <strong v-else>{{ w.name }}</strong><span v-if="w.status === 'disabled'" class="fgs-muted"> · {{ t('gui.settings.teams.disabled') }}</span>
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
    <!-- Empty room under a short team panel (few people, no workspaces, a new team) so the screen can still
         scroll the panel's title line to the top: the panel is the last thing on the screen. -->
    <div v-if="!phone && selected && tailHeight > 0" class="team-detail-tail" data-testid="team-detail-tail" aria-hidden="true" :style="{ height: `${tailHeight}px` }" />

    <!-- New team / rename -->
    <ModalShell :open="!!nameForm" size="sm" phone-full :aria-label="nameTitle" @close="nameForm = null">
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
// Settings › Management › Team: a team is a group of people that belongs to no
// workspace (/api/v1/teams). Make a team, rename it, turn it off, put people in (any active user) and take
// them out. The workspaces the team was added to and the project roles it holds are shown read only;
// a workspace adds or takes out its teams, and project roles are given in Settings › Project › Members.
//
// - The screen is offered to a system administrator or someone who manages the members of a workspace
//   (../access.ts); only a system administrator may change a team. The buttons follow the server's
//   `can_manage` and the server checks the same on every call.
// - `?team=<team_id>` (the link from a workspace's team names) opens the screen with that team picked.
// - A disabled team can be turned on again (POST /teams/{id}/enable, the same shape as disable).
// - Every change goes preview → impact dialog → apply with the revision (./components/useChangeFlow);
//   a 409 (someone changed access meanwhile / the last project administrator) is shown, never retried
//   silently.
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import SettingsIcon from '../SettingsIcon.vue'
import ChangeImpactDialog from '../components/ChangeImpactDialog.vue'
import PhoneList from '../components/PhoneList.vue'
import { usePhoneDetail, usePhoneFrame } from '../components/phoneFrame'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useChangeFlow, type ChangeSpec } from '../components/useChangeFlow'
import { useManageNav } from '../components/manageNav'
import { useSettingsToasts } from '../components/useSettingsToasts'
import { addTeamMember, createTeam, disableTeam, enableTeam, getTeam, listSystemUsers, listTeams, removeTeamMember, renameTeam } from '../api'
import { useAccessLists } from '../capabilities'
import type { SystemUser, Team, TeamDetail, TeamWorkspace } from '../types'

const { t, te } = useI18n()
const route = useRoute()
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
/** The selected team's panel; a click on a team scrolls the screen down to it. */
const detailPanel = ref<HTMLElement | null>(null)
/** Height of the empty room under the team panel (see fitTail). */
const tailHeight = ref(0)
/**
 * Height of the app's top bar lying over the top of the scroll area: the bar stuck to the window's top
 * when the window itself scrolls (a window 1120px wide or less), 0 when the screen scrolls in its own box.
 * Added to the panel's scroll-margin-top (--team-cover) so its title line stops below the bar.
 */
const coverTop = ref(0)
/** The team table and the height of its sideways scrollbar (a narrow window), added to its 8-row height. */
const teamsTable = ref<HTMLElement | null>(null)
const tableBar = ref(0)
let seq = 0

const isActive = (team: Team) => team.is_active === true || team.is_active === 1
const peopleOf = (team: Team) => team.member_count ?? details.value[team.team_id]?.members.length ?? 0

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
    void nextTick(measure)
  } catch (err) {
    if (mine === seq) error.value = err instanceof Error ? err.message : String(err)
  } finally {
    if (mine === seq) loading.value = false
  }
}

/** The team named by `?team=` (a link from a workspace screen), once the list has it. */
function queryTeam(): string | null {
  const value = route.query.team
  const id = Array.isArray(value) ? value[0] : value
  return typeof id === 'string' && id && teams.value.some((row) => row.team_id === id) ? id : null
}

/** Pick the team the address names (on opening, or when the address changes while the screen is open). */
function openQueryTeam() {
  const id = queryTeam()
  if (id && id !== selectedId.value) void showDetail(id)
}

onMounted(() => {
  window.addEventListener('resize', measure)
  void load().then(openQueryTeam)
})
watch(() => route.query.team, () => {
  if (loaded.value) openQueryTeam()
})
onBeforeUnmount(() => window.removeEventListener('resize', measure))

/** Room kept above the panel's title line when the screen scrolls down to it (scroll-margin-top in the style). */
const TITLE_GAP = 16

/**
 * Whether a box between `box` and the page's body clips up and down (`overflow-y` hidden or clip). Then
 * `box`'s height is held from outside and content past it scrolls inside `box`: on a window wider than
 * 1120px App.vue's `.gui-route-content` (and `.gui-app-shell`) are `overflow: hidden` in a viewport-high
 * grid; at 1120px or less both turn `overflow: visible` and the window scrolls instead.
 */
function heldFromAbove(box: HTMLElement): boolean {
  for (let node = box.parentElement; node && node !== document.body && node !== document.documentElement; node = node.parentElement) {
    const y = getComputedStyle(node).overflowY
    if (y === 'hidden' || y === 'clip') return true
  }
  return false
}

/**
 * Whether a box set to scroll up and down really does: its content is taller than the box, a box above it
 * clips (heldFromAbove: its height is held from outside even when its content fits it exactly, to the
 * pixel), or the box is taller than its content (its height is set from outside, so the content can grow
 * past it). A box that just grows with its content never scrolls: on a window 1120px wide or less the app
 * lets the window scroll and SettingsShell's `.settings-shell-view` keeps `overflow-y: auto` with a height
 * that follows its content.
 */
function scrollsItself(box: HTMLElement): boolean {
  if (box.scrollHeight > box.clientHeight + 1) return true
  if (heldFromAbove(box)) return true
  const content = box.lastElementChild
  if (!content) return false
  const style = getComputedStyle(box)
  const inner = box.getBoundingClientRect().bottom - (parseFloat(style.borderBottomWidth) || 0) - (parseFloat(style.paddingBottom) || 0)
  return content.getBoundingClientRect().bottom < inner - 1
}

/**
 * Where the screen scrolls for the element: the nearest box around it that really scrolls up and down
 * (SettingsShell's `.settings-shell-view` on a wide window), or `null` for the window itself. `frame` is
 * the outermost box passed over on the way (the screen's frame whose bottom is the end of the page).
 * Stops at the page's body: at 1120px or less theme.css sets `body { overflow: auto }`, and a browser
 * hands the body's (or html's) overflow to the window, so the body is never a scrolling box of its own.
 */
function scrollAreaOf(el: HTMLElement): { area: HTMLElement | null; frame: HTMLElement | null } {
  let frame: HTMLElement | null = null
  for (let node = el.parentElement; node && node !== document.body && node !== document.documentElement; node = node.parentElement) {
    const y = getComputedStyle(node).overflowY
    if (y !== 'auto' && y !== 'scroll') continue
    if (scrollsItself(node)) return { area: node, frame }
    frame = node
  }
  return { area: null, frame }
}

/** Bottom of the app's top bar when it is stuck to the window's top (sticky or fixed), else 0. */
function windowCover(): number {
  const bar = document.querySelector<HTMLElement>('.gui-topbar')
  if (!bar) return 0
  const position = getComputedStyle(bar).position
  if (position !== 'sticky' && position !== 'fixed') return 0
  return Math.max(0, Math.ceil(bar.getBoundingClientRect().bottom))
}

/**
 * The team panel is the last thing on the screen, so a panel shorter than the visible area could never be
 * scrolled up to the top: the screen would stop at its bottom end. Leave just enough empty room under it
 * (the visible height less the room above the title line, less what already lies from the panel's top to
 * the end of the screen). Measured from boxes, so it does not depend on how far the screen is scrolled;
 * 0 when the panel is tall enough or nothing is picked.
 * - The screen scrolls in its own box: visible = the box's height; the end = its content's bottom + padding.
 * - The window scrolls (1120px wide or less): visible = the window's height less the top bar stuck over it
 *   (coverTop); the end = the bottom of the screen's frame.
 * The room already there (tailHeight) is taken out first, so it never adds up.
 */
function fitTail() {
  const panel = detailPanel.value
  if (!panel) {
    tailHeight.value = 0
    coverTop.value = 0
    return
  }
  const { area, frame } = scrollAreaOf(panel)
  let visible: number
  let end: number
  if (area) {
    const content = area.lastElementChild
    coverTop.value = 0
    if (!content) {
      tailHeight.value = 0
      return
    }
    visible = area.clientHeight
    end = content.getBoundingClientRect().bottom + (parseFloat(getComputedStyle(area).paddingBottom) || 0)
  } else {
    const box = frame ?? panel.parentElement
    coverTop.value = windowCover()
    if (!box) {
      tailHeight.value = 0
      return
    }
    visible = (document.documentElement.clientHeight || window.innerHeight) - coverTop.value
    end = box.getBoundingClientRect().bottom
  }
  const below = end - tailHeight.value - panel.getBoundingClientRect().top
  tailHeight.value = Math.max(0, Math.ceil(visible - TITLE_GAP - below))
}

/**
 * Size the table's room for its sideways scrollbar and the room under the team panel (after a load, on
 * resize: also when the window crosses 1120px and the scroll area changes). Never scrolls.
 */
function measure() {
  const table = teamsTable.value
  if (table) tableBar.value = Math.max(0, table.offsetHeight - table.clientHeight - 2 * table.clientTop)
  fitTail()
}

/**
 * Pick a team and, once its panel is drawn, bring the panel's title line to the top of the screen, 16px
 * below the top bar when the window scrolls (also when the team was already picked). A short panel first
 * gets the empty room under it that lets the screen go that far, and the panel's scroll-margin-top gets
 * the top bar's height (fitTail). Opening the screen (unless `?team=` names a team) or reading the list again never scrolls.
 * jsdom has no scrollIntoView, hence the optional call.
 */
async function showDetail(teamId: string) {
  selectedId.value = teamId
  if (phone) {
    // In the place of the list, which may have been scrolled down.
    await nextTick()
    detailPanel.value?.scrollIntoView?.({ block: 'start' })
    return
  }
  await nextTick()
  fitTail()
  await nextTick()
  detailPanel.value?.scrollIntoView?.({ block: 'start', behavior: 'smooth' })
}

const selected = computed(() => teams.value.find((row) => row.team_id === selectedId.value) ?? null)
const phone = usePhoneFrame() !== null
usePhoneDetail(() => selected.value?.name ?? null, () => { selectedId.value = null })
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

// A workspace row links to the workspace's settings when it is one this person can open (the access lists).
const canOpenWorkspace = (workspaceId: string) => lists.workspaces.value.some((w) => w.workspace_id === workspaceId)
const workspaceHref = (workspaceId: string) => `/settings/workspaces/${encodeURIComponent(workspaceId)}`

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
        void showDetail(team.team_id)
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

async function enableSelected() {
  const team = selected.value
  if (!team) return
  await change({ title: t('gui.settings.teams.enable_title', { name: team.name }), request: enableTeam(team.team_id), confirmEmpty: true, label: t('gui.settings.teams.enable') }, () =>
    pushToast(t('gui.settings.teams.enabled_done', { name: team.name })),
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
  /* a little room (TITLE_GAP) above the title line when the screen scrolls down to the panel, below the
   * app's top bar when the window scrolls with the bar stuck over it (--team-cover, set by fitTail) */
  scroll-margin-top: calc(16px + var(--team-cover, 0px));
}

/* At most 8 team rows (border 2 + head 40 + 8 rows of 58, border-box), then the table scrolls inside
 * itself with the head row (Name · Human · Workspace · Project role) kept on top. --teams-bar is the
 * height of the table's own sideways scrollbar on a narrow window (0 otherwise; set by measure()). */
.teams-table {
  max-height: calc(2px + 40px + 8 * 58px + var(--teams-bar, 0px));
  overflow-y: auto;
}

/* Fixed row heights, not only the shared minimums, so the 8-row height above always holds. */
.teams-table > .fgs-dtr.head {
  position: sticky;
  top: 0;
  z-index: 1;
  height: 40px;
}

.teams-table > .fgs-dtr.row {
  height: 58px;
}

/* A long list of workspaces or project roles stays on one line and ends in "…"; the whole text is the
 * cell's title. (The team name already does this through .fgs-who.) */
.team-line {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

.name-link {
  color: inherit;
  text-decoration: none;
}

.name-link:hover,
.name-link:focus-visible {
  color: var(--fg2-accent, #54a2ff);
  text-decoration: underline;
}
</style>
