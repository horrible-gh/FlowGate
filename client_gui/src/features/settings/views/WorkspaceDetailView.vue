<template>
  <SettingsShell scope="manage">
    <template #nav>
      <!-- The Management pages (Team · Workspace settings) stay listed here as on the list and teams screens (C-1): with one
           workspace this screen is the "Workspace settings" entry itself, and Team must not drop out of the menu. -->
      <SettingsSubnav :items="manageNav" active="workspace" />
      <SettingsSubnav
        :title="detail?.name ?? ''"
        :items="tabItems"
        :active="tab"
        :back="showBack ? { to: '/settings/workspaces', label: t('gui.settings.workspaces.list') } : null"
        @select="selectTab"
      >
        <template #mark><div class="workspace-mark">{{ initials(detail?.name) }}</div></template>
      </SettingsSubnav>
    </template>

    <LoadingState v-if="loading && !detail" :label="t('gui.common.loading')" />
    <ErrorState v-else-if="error && !detail" :title="t('gui.settings.errors.load_failed')" :message="error">
      <template #action>
        <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
      </template>
    </ErrorState>

    <template v-else-if="detail">
      <!-- Why the controls are off: the server's own reason, one line. -->
      <p v-if="!canManage" class="fgs-hintline readonly-reason" data-testid="ws-readonly-reason">{{ readonlyReason }}</p>

      <!-- ── Members ── -->
      <section v-if="tab === 'members'" class="fgs-panel" data-panel="members">
        <div class="fgs-phead">
          <span class="fgs-tico teal"><SettingsIcon name="users" size="lg" /></span>
          <h2>{{ t('gui.settings.detail.members') }}</h2>
          <div class="fgs-push">
            <button v-if="canManage" type="button" class="fgs-btn pri" data-testid="member-add" @click="openAdd">
              <SettingsIcon name="plus" />{{ t('gui.settings.detail.add_member') }}
            </button>
          </div>
        </div>
        <div class="fgs-panel-body">
          <div class="fgs-glance" style="--n:3">
            <div class="fgs-tile">
              <span class="fgs-tico teal"><SettingsIcon name="users" /></span>
              <div class="tbody">
                <div class="big" data-testid="member-total">{{ detail.members.length }}</div>
                <div class="fgs-sbar">
                  <i class="fgs-c-pur" :style="{ width: pct(roleCount.owner) }" />
                  <i class="fgs-c-blue" :style="{ width: pct(roleCount.admin) }" />
                  <i class="fgs-c-member" :style="{ width: pct(roleCount.member) }" />
                </div>
                <div class="fgs-legend">
                  <span><span class="fgs-dot fgs-c-pur" />Owner {{ roleCount.owner }}</span>
                  <span><span class="fgs-dot fgs-c-blue" />Admin {{ roleCount.admin }}</span>
                  <span><span class="fgs-dot fgs-c-member" />Member {{ roleCount.member }}</span>
                </div>
              </div>
            </div>
            <div class="fgs-tile">
              <span class="fgs-tico ok"><SettingsIcon name="check" /></span>
              <div class="tbody">
                <div class="big">{{ stateCount.active }}<small>/ {{ detail.members.length }}</small></div>
                <div class="fgs-sbar">
                  <i class="fgs-c-ok" :style="{ width: pct(stateCount.active) }" />
                  <i class="fgs-c-warn" :style="{ width: pct(stateCount.invited) }" />
                </div>
                <div class="fgs-legend">
                  <span><span class="fgs-dot fgs-c-ok" />{{ t('gui.settings.state.active') }} {{ stateCount.active }}</span>
                  <span><span class="fgs-dot fgs-c-warn" />{{ t('gui.settings.state.invited') }} {{ stateCount.invited }}</span>
                  <span v-if="stateCount.disabled"><span class="fgs-dot fgs-c-off" />{{ t('gui.settings.state.disabled') }} {{ stateCount.disabled }}</span>
                </div>
              </div>
            </div>
            <button type="button" class="fgs-tile" data-testid="to-projects" @click="selectTab('projects')">
              <span class="fgs-tico"><SettingsIcon name="folder" /></span>
              <div class="tbody">
                <div class="big">{{ detail.project_count }}</div>
                <div class="lbl">{{ t('gui.settings.workspaces.projects') }} <SettingsIcon name="chev" size="sm" /></div>
              </div>
            </button>
          </div>

          <!-- Teams added to the workspace: one row each (name, people, role); opened, the people show. -->
          <div v-if="teamList.length || teamsPartial" class="fgs-card" data-testid="ws-teams">
            <div class="fgs-card-h">
              <span class="fgs-tico sm teal"><SettingsIcon name="users" /></span>
              <b>{{ t('gui.settings.ws_team.teams') }}</b>
              <span class="fgs-pill" data-testid="ws-team-count">{{ teamList.length }}</span>
            </div>
            <p v-if="teamsPartial" class="fgs-hintline" data-testid="ws-teams-partial">{{ t('gui.settings.ws_team.partial_list') }}</p>
            <template v-for="team in teamList" :key="team.team_id">
              <div class="fgs-line team-line" :class="{ dim: !isOn(team.is_active) }" :data-ws-team="team.team_id">
                <!-- The team's name opens it on the Team screen for someone who may open that screen; the chevron opens its people. -->
                <div class="k team-k">
                  <button
                    type="button"
                    class="team-toggle"
                    :aria-expanded="openTeams.has(team.team_id)"
                    :aria-label="canOpenTeams ? team.name : undefined"
                    :data-testid="`ws-team-toggle-${team.team_id}`"
                    @click="toggleTeam(team.team_id)"
                  >
                    <span class="team-chev" :class="{ open: openTeams.has(team.team_id) }"><SettingsIcon name="chev" size="sm" /></span>
                    <template v-if="!canOpenTeams">
                      <b>{{ team.name }}</b>
                      <small class="fgs-muted">{{ t('gui.settings.ws_team.people', { n: team.member_count }) }}</small>
                      <small v-if="!isOn(team.is_active)" class="fgs-muted">· {{ t('gui.settings.teams.disabled') }}</small>
                    </template>
                  </button>
                  <template v-if="canOpenTeams">
                    <RouterLink :to="teamHref(team.team_id)" class="ws-team-name-link" :data-testid="`ws-team-link-${team.team_id}`"><b>{{ team.name }}</b></RouterLink>
                    <small class="fgs-muted">{{ t('gui.settings.ws_team.people', { n: team.member_count }) }}</small>
                    <small v-if="!isOn(team.is_active)" class="fgs-muted">· {{ t('gui.settings.teams.disabled') }}</small>
                  </template>
                </div>
                <div class="v end">
                  <div v-if="canManage" class="fgs-chips">
                    <button
                      v-for="role in TEAM_ROLES"
                      :key="role"
                      type="button"
                      class="fgs-chip"
                      :class="{ on: team.role === role }"
                      :disabled="busy"
                      :data-ws-team-role="role"
                      @click="changeTeamRole(team, role)"
                    >
                      <SettingsIcon :name="roleIcon(role)" size="sm" />{{ roleLabel(role) }}
                    </button>
                  </div>
                  <span v-else class="fgs-pill" :class="rolePillClass(team.role)"><SettingsIcon :name="roleIcon(team.role)" size="sm" />{{ roleLabel(team.role) }}</span>
                  <button v-if="canManage" type="button" class="fgs-btn sm danger" :disabled="busy" data-testid="ws-team-remove" @click="teamToRemove = team">
                    {{ t('gui.settings.detail.remove_short') }}
                  </button>
                </div>
              </div>
              <div v-if="openTeams.has(team.team_id)" class="team-people" :data-ws-team-people="team.team_id">
                <div v-for="person in team.members" :key="person.user_id" class="fgs-who">
                  <div class="fgs-av sm">{{ initials(person.username) }}</div>
                  <div><b>{{ person.username }}</b><span>{{ person.email }}</span></div>
                  <span class="fgs-st"><span class="fgs-dot" :class="stateDot(person.state)" />{{ t(`gui.settings.state.${person.state}`) }}</span>
                </div>
                <p v-if="!team.members.length" class="fgs-muted">{{ t('gui.settings.teams.members_empty') }}</p>
              </div>
            </template>
          </div>

          <div class="fgs-bar">
            <label class="fgs-search">
              <SettingsIcon name="search" class="fgs-search-icon" />
              <input v-model="memberQuery" class="fgs-input" :placeholder="t('gui.settings.search_people')" data-testid="member-search" />
            </label>
            <div class="fgs-chips">
              <button
                v-for="chip in roleChips"
                :key="chip.value"
                type="button"
                class="fgs-chip"
                :class="{ on: roleFilter === chip.value }"
                :data-role-filter="chip.value || 'all'"
                @click="roleFilter = chip.value"
              >
                <SettingsIcon v-if="chip.icon" :name="chip.icon" size="sm" />{{ chip.label }}
              </button>
            </div>
            <span class="fgs-vsep" />
            <button type="button" class="fgs-chip warn" :class="{ on: invitedOnly }" data-testid="invited-filter" @click="invitedOnly = !invitedOnly">
              <span class="fgs-dot fgs-c-warn" />{{ t('gui.settings.state.invited') }}
            </button>
            <span class="fgs-spacer" />
            <button type="button" class="fgs-iconbtn" :title="t('gui.settings.csv')" :aria-label="t('gui.settings.csv')" @click="exportMembers">
              <SettingsIcon name="download" />
            </button>
          </div>

          <PhoneList
            v-if="phone"
            :items="membersPage"
            :item-key="(member) => member.user_id"
            :name="(member) => member.username"
            :sub="(member) => member.email ?? ''"
            :value="(member) => roleLabel(member.role)"
            :dim="(member) => member.state === 'disabled'"
            :empty="t('gui.settings.no_match')"
            @select="openMember"
          />
          <div v-else class="fgs-dtable" style="--cols: minmax(140px, 1.6fr) 120px 100px 110px 110px 24px">
            <div class="fgs-dtr head">
              <div>{{ t('gui.settings.detail.col_member') }}</div>
              <div>{{ t('gui.settings.detail.col_role') }}</div>
              <div>{{ t('gui.settings.detail.col_state') }}</div>
              <div>{{ t('gui.settings.workspaces.projects') }}</div>
              <div>{{ t('gui.settings.detail.col_activity') }}</div>
              <div />
            </div>
            <div
              v-for="member in membersPage"
              :key="member.user_id"
              class="fgs-dtr row"
              :class="{ static: !canOpenMember, dim: member.state === 'disabled' }"
              :data-member="member.user_id"
              @click="openMember(member)"
            >
              <div class="fgs-who">
                <div class="fgs-av">{{ initials(member.username) }}</div>
                <div><b>{{ member.username }}</b><span>{{ member.email }}</span></div>
              </div>
              <div class="role-cell">
                <!-- The final role (the higher of direct and team); how it came is one line under it. -->
                <span class="fgs-pill" :class="rolePillClass(member.role)" :title="sourceTitle(member)"><SettingsIcon :name="roleIcon(member.role)" size="sm" />{{ roleLabel(member.role) }}</span>
                <Translation v-if="onlyViaTeam(member)" keypath="gui.settings.ws_team.via" tag="small" scope="global" class="fgs-muted via" data-testid="member-via-team">
                  <template #team><TeamNames :sources="teamSources(member)" /></template>
                </Translation>
                <Translation v-else-if="raisedByTeam(member)" keypath="gui.settings.ws_team.raised" tag="small" scope="global" class="fgs-muted via" data-testid="member-raised-by-team">
                  <template #role>{{ roleLabel(member.direct_role!) }}</template>
                  <template #team><TeamNames :sources="teamSources(member)" /></template>
                </Translation>
              </div>
              <div><span class="fgs-st"><span class="fgs-dot" :class="stateDot(member.state)" />{{ t(`gui.settings.state.${member.state}`) }}</span></div>
              <div>
                <span class="pdots" :title="t('gui.settings.detail.projects_of', { n: member.project_count, total: detail.active_project_count })">
                  <template v-if="detail.active_project_count <= 8">
                    <i v-for="n in detail.active_project_count" :key="n" :class="{ on: n <= member.project_count }" />
                  </template>
                  <span v-else class="fgs-muted">{{ member.project_count }} / {{ detail.active_project_count }}</span>
                </span>
              </div>
              <div class="fgs-muted">{{ relativeTime(member.last_login_at, locale) }}</div>
              <div class="fgs-chev"><SettingsIcon v-if="canOpenMember" name="chev" /></div>
            </div>
            <div v-if="!filteredMembers.length" class="fgs-empty">{{ t('gui.settings.no_match') }}</div>
          </div>
          <div class="fgs-tablefoot fgs-pager" data-testid="member-foot">
            <span>{{ membersRange }}</span>
            <button type="button" class="fgs-iconbtn" :title="t('gui.settings.page_prev')" :aria-label="t('gui.settings.page_prev')" :disabled="!membersHasPrev" data-testid="member-foot-prev" @click="membersPrev">
              <SettingsIcon name="back" size="sm" />
            </button>
            <button type="button" class="fgs-iconbtn" :title="t('gui.settings.page_next')" :aria-label="t('gui.settings.page_next')" :disabled="!membersHasNext" data-testid="member-foot-next" @click="membersNext">
              <SettingsIcon name="chev" size="sm" />
            </button>
          </div>
        </div>
      </section>

      <!-- ── Project access (components/WorkspaceProjectAccess.vue) ── -->
      <WorkspaceProjectAccess
        v-else-if="tab === 'projects'"
        v-model:selected-project="selectedProject"
        :workspace-id="workspaceId"
        :detail="detail"
        :can-manage="canManage"
        :busy="busy"
        :team-list="teamList"
        :apply="apply"
        :run-change="runChange"
        :user-name="userName"
        :project-name="projectName"
      />
    </template>

    <!-- Add member: a person or a team (components/WorkspaceAddMemberDialog.vue) -->
    <WorkspaceAddMemberDialog
      v-model:open="addOpen"
      v-model:form-error="formError"
      :workspace-id="workspaceId"
      :team-list="teamList"
      :busy="busy"
      :apply="apply"
      :apply-and-reload="applyAndReload"
      @update:team-people="pickedTeamPeople = $event"
    >
      <template #user-extra>
        <RouterLink v-if="canInviteUsers" to="/settings/manage/users?create=1" class="fgs-link">
          <SettingsIcon name="plus" size="sm" />{{ t('gui.settings.detail.new_account') }}
        </RouterLink>
      </template>
    </WorkspaceAddMemberDialog>

    <!-- Member menu -->
    <ModalShell :open="!!memberMenu" size="sm" phone-full :aria-label="memberMenu?.username" @close="memberMenu = null">
      <template #header>
        <div class="member-head"><div class="fgs-av">{{ initials(memberMenu?.username) }}</div><h2 class="fgs-modal-title" style="padding: 0">{{ memberMenu?.username }}</h2></div>
      </template>
      <!-- The phone's list shows two values, so the rest of the row is here; someone who may not change anything can look too. -->
      <dl v-if="phone && memberMenu && detail" class="fgs-kv member-kv" data-testid="member-values">
        <div v-if="memberMenu.email"><dt>{{ t('gui.settings.users.email') }}</dt><dd>{{ memberMenu.email }}</dd></div>
        <div><dt>{{ t('gui.settings.detail.col_role') }}</dt><dd>{{ roleLabel(memberMenu.role) }}</dd></div>
        <div><dt>{{ t('gui.settings.detail.col_state') }}</dt><dd>{{ t(`gui.settings.state.${memberMenu.state}`) }}</dd></div>
        <div><dt>{{ t('gui.settings.workspaces.projects') }}</dt><dd>{{ memberMenu.project_count }} / {{ detail.active_project_count }}</dd></div>
        <div><dt>{{ t('gui.settings.detail.col_activity') }}</dt><dd>{{ relativeTime(memberMenu.last_login_at, locale) }}</dd></div>
      </dl>
      <div v-if="memberMenu" class="fgs-actlist">
        <div v-if="!phone || canOpenMember" class="fgs-actrow">
          <span class="fgs-tico sm"><SettingsIcon name="star" /></span>
          <b>{{ t('gui.settings.detail.col_role') }}</b>
          <span class="fgs-spacer" />
          <div class="fgs-chips">
            <button
              v-for="role in (['admin', 'member'] as const)"
              :key="role"
              type="button"
              class="fgs-chip"
              :class="{ on: directRoleOf(memberMenu) === role }"
              :disabled="!canManage || memberMenu.role === 'owner' || onlyViaTeam(memberMenu) || busy"
              :data-member-role="role"
              @click="changeRole(role)"
            >
              <SettingsIcon :name="roleIcon(role)" size="sm" />{{ roleLabel(role) }}
            </button>
          </div>
        </div>
        <div v-if="canTransferOwner && memberMenu.role !== 'owner'" class="fgs-actrow">
          <span class="fgs-tico sm"><SettingsIcon name="crown" /></span>
          <b>{{ t('gui.settings.detail.transfer_owner') }}</b>
          <span class="fgs-spacer" />
          <!-- Someone in only through a team can take the Owner too: they become a direct Owner and stay in the team. -->
          <button type="button" class="fgs-btn sm" :disabled="busy" data-testid="member-transfer-owner" @click="confirmTransfer = true">
            {{ t('gui.settings.detail.transfer_owner_short') }}
          </button>
        </div>
        <div v-if="!phone || canOpenMember" class="fgs-actrow">
          <span class="fgs-tico sm danger"><SettingsIcon name="logout" /></span>
          <b>{{ t('gui.settings.detail.remove') }}</b>
          <span class="fgs-spacer" />
          <button type="button" class="fgs-btn sm danger" :disabled="!canManage || memberMenu.role === 'owner' || onlyViaTeam(memberMenu) || busy" data-testid="member-remove" @click="confirmRemove = true">
            {{ t('gui.settings.detail.remove_short') }}
          </button>
        </div>
        <!-- In only through a team: the role is the team's; the way to change it is the team's row on this screen. -->
        <template v-if="canManage && memberMenu.role !== 'owner' && onlyViaTeam(memberMenu)">
          <div v-for="source in teamSources(memberMenu)" :key="source.team_id ?? source.name" class="fgs-actrow" :data-member-team="source.team_id">
            <span class="fgs-tico sm teal"><SettingsIcon name="users" /></span>
            <b>{{ source.name ?? source.team_id }}</b>
            <span class="fgs-spacer" />
            <button type="button" class="fgs-btn sm" :disabled="busy || !source.team_id" data-testid="member-team-role" @click="goToTeamRole(source.team_id ?? '')">
              {{ t('gui.settings.ws_team.change_team_role') }}
            </button>
          </div>
        </template>
        <p v-if="memberMenu.role === 'owner'" class="fgs-muted">{{ t('gui.settings.detail.owner_locked') }}</p>
        <Translation v-else-if="onlyViaTeam(memberMenu)" keypath="gui.settings.ws_team.team_locked" tag="p" scope="global" class="fgs-muted" data-testid="member-team-locked">
          <template #team><TeamNames :sources="teamSources(memberMenu)" /></template>
        </Translation>
        <Translation v-else-if="raisedByTeam(memberMenu)" keypath="gui.settings.ws_team.raised" tag="p" scope="global" class="fgs-muted">
          <template #role>{{ roleLabel(memberMenu.direct_role!) }}</template>
          <template #team><TeamNames :sources="teamSources(memberMenu)" /></template>
        </Translation>
        <p v-if="formError" class="fgs-error" role="alert">{{ formError }}</p>
      </div>
      <template #footer>
        <div class="fgs-modal-actions"><button type="button" class="fgs-btn" @click="memberMenu = null">{{ t('gui.common.close') }}</button></div>
      </template>
    </ModalShell>

    <ConfirmDialog
      :open="confirmRemove"
      danger
      :title="t('gui.settings.detail.remove_title', { name: memberMenu?.username ?? '' })"
      :message="removeMessage"
      :confirm-label="t('gui.settings.detail.remove_short')"
      :cancel-label="t('gui.common.cancel')"
      @confirm="submitRemove"
      @cancel="confirmRemove = false"
    />

    <ConfirmDialog
      :open="confirmTransfer"
      :title="t('gui.settings.detail.transfer_owner_title', { name: memberMenu?.username ?? '' })"
      :message="t('gui.settings.detail.transfer_owner_message', { name: memberMenu?.username ?? '' })"
      :confirm-label="t('gui.settings.detail.transfer_owner_short')"
      :cancel-label="t('gui.common.cancel')"
      @confirm="submitTransferOwner"
      @cancel="confirmTransfer = false"
    >
      <template #message>
        <p v-if="memberMenu && onlyViaTeam(memberMenu)" class="fgs-hintline" data-testid="transfer-team-kept">
          {{ t('gui.settings.detail.transfer_owner_team_kept', { team: teamNamesOf(memberMenu) }) }}
        </p>
      </template>
    </ConfirmDialog>

    <ConfirmDialog
      :open="!!teamToRemove"
      danger
      :title="t('gui.settings.ws_team.remove_title', { name: teamToRemove?.name ?? '' })"
      :message="t('gui.settings.ws_team.remove_message')"
      :confirm-label="t('gui.settings.detail.remove_short')"
      :cancel-label="t('gui.common.cancel')"
      @confirm="submitRemoveTeam"
      @cancel="teamToRemove = null"
    />

    <ChangeImpactDialog :state="dialog" :busy="changing" :user-name="userName" :project-name="projectName" @confirm="confirm" @cancel="cancel" />

    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </SettingsShell>
</template>

<script setup lang="ts">
// mockup 12 Workspace details. Members: role/state/project counts, add (existing users), change role,
// remove (also leaves every project of the workspace). Project access: role default access and
// per-person exceptions per project, materialised by the server into the project roles. Plain members
// see everything read-only.
//
// reopened as Settings › Workspace (with one workspace, "Workspace settings" with no list in
// between). The five changes — member add / role / remove, default access, per-project exception — go
// through the server's common change path: each is previewed ("Who gains or loses what"), applied with
// the revision of that preview, and the answer's `result` is the new detail (./components/useChangeFlow).
// A 409 revision_conflict re-reads the preview; nothing is applied silently. Whether the controls are on
// is the workspace's capability workspace.member.manage. The AI / Agent allow-list tab is not part of
// this screen (requirement 5).
import { computed, h, nextTick, onMounted, ref, watch, type FunctionalComponent } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { Translation, useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { systemCan } from '@shared/permissions/capabilities'
import SettingsIcon from '../SettingsIcon.vue'
import ChangeImpactDialog from '../components/ChangeImpactDialog.vue'
import WorkspaceAddMemberDialog from '../components/WorkspaceAddMemberDialog.vue'
import WorkspaceProjectAccess from '../components/WorkspaceProjectAccess.vue'
import { isOn, roleIcon, rolePillClass, stateDot } from '../components/workspaceLabels'
import PhoneList from '../components/PhoneList.vue'
import { usePhoneFrame } from '../components/phoneFrame'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav, { type SubnavItem } from '../components/SettingsSubnav.vue'
import { useManageNav } from '../components/manageNav'
import { useChangeFlow, type ChangeSpec } from '../components/useChangeFlow'
import { useSettingsToasts } from '../components/useSettingsToasts'
import { usePagedList } from '../components/usePagedList'
import { allows, refusalReason, reportsCapabilities, useAccessLists } from '../capabilities'
import type { SettingsIconName } from '../icons'
import { changeMemberRole, getWorkspace, listWorkspaceTeams, removeMember, removeWorkspaceTeam, setWorkspaceTeam, transferOwner } from '../api'
import { downloadCsv, initials, relativeTime, toCsv } from '../format'
import type { WorkspaceDetail, WorkspaceMember, WorkspaceMemberSource, WorkspaceRole, WorkspaceTeam, WorkspaceTeamMember, WorkspaceTeamRole } from '../types'

type DetailTab = 'members' | 'projects'

// A team is added as Member or Admin, never Owner.
const TEAM_ROLES: WorkspaceTeamRole[] = ['member', 'admin']

const props = defineProps<{ workspaceId: string }>()
const { t, te, locale } = useI18n()
const route = useRoute()
const router = useRouter()
const phone = usePhoneFrame() !== null
const { user } = useCurrentUser()
// The link to invite a person is offered when the server lets this person create users.
const canInviteUsers = computed(() => systemCan('system.user.create'))
const { toasts, pushToast, dismissToast } = useSettingsToasts()
const manageNav = useManageNav()

const detail = ref<WorkspaceDetail | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const formError = ref<string | null>(null)
const { dialog, busy: changing, run, confirm, cancel } = useChangeFlow((message) => {
  formError.value = message
  pushToast(message, 'danger')
})
const busy = computed(() => changing.value)

const tab = computed<DetailTab>(() => (route.query.tab === 'projects' ? 'projects' : 'members'))

const tabItems = computed<SubnavItem[]>(() => [
  { key: 'members', label: t('gui.settings.detail.members'), icon: 'users' },
  { key: 'projects', label: t('gui.settings.detail.project_access'), icon: 'folder' },
])

// Controls follow the capability the server sent for this workspace; an older server's flag stands in.
const canManage = computed(() => {
  const d = detail.value
  if (!d) return false
  return d.capabilities ? allows(d.capabilities, 'workspace.member.manage') : d.can_manage
})
// Handing over the Owner: the server's can_transfer_owner (the owner, or a system administrator when there is none); an older server falls back to workspace.admin.
const canTransferOwner = computed(() => {
  const d = detail.value
  if (!d) return false
  if (typeof d.can_transfer_owner === 'boolean') return d.can_transfer_owner
  return d.capabilities ? allows(d.capabilities, 'workspace.admin') : d.can_admin
})
// The member detail opens for either: an inactive workspace's owner keeps workspace.admin (hand over the Owner)
// while losing workspace.member.manage, so role and remove stay disabled there.
const canOpenMember = computed(() => canManage.value || canTransferOwner.value)
const readonlyReason = computed(() => {
  const reason = (detail.value?.capabilities && refusalReason(detail.value.capabilities, 'workspace.member.manage')) || 'forbidden'
  return te(`gui.settings.refusal.${reason}`) ? t(`gui.settings.refusal.${reason}`) : t('gui.settings.refusal.forbidden')
})
// With one workspace the list is skipped; the way back to it is shown only when there is something to pick or create.
const lists = useAccessLists()
const showBack = computed(
  () => !(reportsCapabilities(user.value) && lists.workspaces.value.length === 1 && !allows(user.value?.capabilities, 'system.workspace.create')),
)

// The impact dialog also names the people of a team being added (they are not members yet).
const userName = (userId: string) =>
  detail.value?.members.find((m) => m.user_id === userId)?.username
  ?? teamList.value.flatMap((team) => team.members).find((m) => m.user_id === userId)?.username
  ?? pickedTeamPeople.value.find((m) => m.user_id === userId)?.username
  ?? userId
const projectName = (projectId: string) => detail.value?.projects.find((p) => p.project_id === projectId)?.project_name ?? projectId

function selectTab(key: string) {
  void router.replace({ query: { ...route.query, tab: key === 'members' ? undefined : key } })
}

async function load() {
  loading.value = true
  error.value = null
  try {
    detail.value = await getWorkspace(props.workspaceId)
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  } finally {
    loading.value = false
  }
  await loadTeams()
}

/** After a change whose answer is not the detail (teams, team project roles): read the screen again. */
async function applyAndReload<T>(spec: ChangeSpec<T>, message?: string): Promise<boolean> {
  formError.value = null
  const applied = await run(spec)
  if (!applied) return false
  await load()
  if (message) pushToast(message)
  return true
}

/** Run one access change (preview → impact dialog → apply); the answer's result is the fresh detail. */
async function apply(spec: ChangeSpec<WorkspaceDetail>, message?: string): Promise<boolean> {
  formError.value = null
  const applied = await run(spec)
  if (!applied) return false
  detail.value = applied.result
  if (message) pushToast(message)
  return true
}

// ── labels ──
const roleLabel = (role: WorkspaceRole) => t(`gui.settings.roles.${role}`)

// ── members ──
const memberQuery = ref('')
const roleFilter = ref<'' | WorkspaceRole>('')
const invitedOnly = ref(false)

const roleChips = computed(() => [
  { value: '' as const, label: t('gui.settings.filter_all'), icon: null },
  { value: 'owner' as const, label: roleLabel('owner'), icon: 'crown' as SettingsIconName },
  { value: 'admin' as const, label: roleLabel('admin'), icon: 'star' as SettingsIconName },
  { value: 'member' as const, label: roleLabel('member'), icon: 'user' as SettingsIconName },
])

const roleCount = computed(() => {
  const members = detail.value?.members ?? []
  return {
    owner: members.filter((m) => m.role === 'owner').length,
    admin: members.filter((m) => m.role === 'admin').length,
    member: members.filter((m) => m.role === 'member').length,
  }
})

const stateCount = computed(() => {
  const members = detail.value?.members ?? []
  return {
    active: members.filter((m) => m.state === 'active').length,
    invited: members.filter((m) => m.state === 'invited').length,
    disabled: members.filter((m) => m.state === 'disabled').length,
  }
})

function pct(n: number): string {
  const total = detail.value?.members.length ?? 0
  return total ? `${(n / total) * 100}%` : '0%'
}

const filteredMembers = computed(() => {
  const q = memberQuery.value.trim().toLowerCase()
  return (detail.value?.members ?? []).filter((m) =>
    (!q || `${m.username} ${m.email ?? ''}`.toLowerCase().includes(q))
    && (!roleFilter.value || m.role === roleFilter.value)
    && (!invitedOnly.value || m.state === 'invited'),
  )
})

// 20 rows a time; a search / filter change goes back to page 1.
const {
  pageItems: membersPage,
  rangeLabel: membersRange,
  hasPrev: membersHasPrev,
  hasNext: membersHasNext,
  prev: membersPrev,
  next: membersNext,
} = usePagedList(filteredMembers, [memberQuery, roleFilter, invitedOnly, () => props.workspaceId])

function exportMembers() {
  if (!detail.value) return
  const csv = toCsv(
    ['name', 'email', 'role', 'state', 'projects', 'last_login_at'],
    filteredMembers.value.map((m) => [m.username, m.email, m.role, m.state, m.project_count, m.last_login_at]),
  )
  downloadCsv(`${detail.value.name}-members.csv`, csv)
}

// add (components/WorkspaceAddMemberDialog.vue); the people of a team it picked are kept for the impact dialog's names
const addOpen = ref(false)
const pickedTeamPeople = ref<WorkspaceTeamMember[]>([])

function openAdd() {
  formError.value = null
  addOpen.value = true
}

// member menu
const memberMenu = ref<WorkspaceMember | null>(null)
const confirmRemove = ref(false)
const confirmTransfer = ref(false)

function openMember(member: WorkspaceMember) {
  if (!phone && !canOpenMember.value) return
  formError.value = null
  memberMenu.value = member
}

async function changeRole(role: 'admin' | 'member') {
  const member = memberMenu.value
  if (!member || !canManage.value || onlyViaTeam(member) || directRoleOf(member) === role) return
  if (await apply({ title: t('gui.settings.ws_change.role', { name: member.username, role: roleLabel(role) }), request: changeMemberRole(props.workspaceId, member.user_id, role) }, t('gui.settings.detail.role_changed'))) {
    memberMenu.value = detail.value?.members.find((m) => m.user_id === member.user_id) ?? null
  }
}

async function submitRemove() {
  confirmRemove.value = false
  const member = memberMenu.value
  if (!member || !canManage.value || onlyViaTeam(member)) return
  if (await apply({ title: t('gui.settings.ws_change.remove', { name: member.username }), request: removeMember(props.workspaceId, member.user_id), label: t('gui.settings.detail.remove_short') }, t('gui.settings.detail.removed', { name: member.username }))) {
    memberMenu.value = null
  }
}

async function submitTransferOwner() {
  confirmTransfer.value = false
  const member = memberMenu.value
  if (!member || !canTransferOwner.value || member.role === 'owner') return
  if (await apply({ title: t('gui.settings.ws_change.transfer_owner', { name: member.username }), request: transferOwner(props.workspaceId, member.user_id) }, t('gui.settings.detail.owner_transferred'))) {
    memberMenu.value = detail.value?.members.find((m) => m.user_id === member.user_id) ?? null
  }
}

/** Directly added and in through a team as well: taking out the direct row leaves the team's way in. */
const removeMessage = computed(() => {
  const member = memberMenu.value
  return member && member.direct_role && teamSources(member).length
    ? t('gui.settings.detail.remove_message_team_kept', { team: teamNamesOf(member) })
    : t('gui.settings.detail.remove_message')
})

/**
 * "팀 역할 바꾸기" of someone in only through a team: close the detail, bring that team's row of the team card
 * into view and put the focus on its role control. Waits for the modal to hand the focus back first.
 */
async function goToTeamRole(teamId: string) {
  if (!teamId) return
  memberMenu.value = null
  await nextTick()
  window.setTimeout(() => {
    const row = Array.from(document.querySelectorAll<HTMLElement>('[data-ws-team]')).find((el) => el.dataset.wsTeam === teamId)
    if (!row) return
    row.scrollIntoView?.({ block: 'center', behavior: 'smooth' })
    const control = row.querySelector<HTMLElement>('[data-ws-team-role].on') ?? row.querySelector<HTMLElement>('[data-ws-team-role]')
    control?.focus({ preventScroll: true })
  }, 0)
}

// ── ways to the Team screen ──
// Team names link to Management › Team with the team picked when this person is offered that screen (the manage menu);
// otherwise they stay plain text.
const canOpenTeams = computed(() => manageNav.value.some((item) => item.key === 'teams'))
const teamHref = (teamId: string) => ({ path: '/settings/manage/teams', query: { team: teamId } })

/** The teams a person came in through, comma separated; each a link to the Team screen when canOpenTeams. */
const TeamNames: FunctionalComponent<{ sources: WorkspaceMemberSource[] }> = (props) =>
  props.sources.flatMap((source, index) => {
    const name = source.name ?? source.team_id ?? ''
    const item = canOpenTeams.value && source.team_id
      ? h(
        RouterLink,
        // The member row opens the detail on click: following the link must not open it as well.
        { to: teamHref(source.team_id), class: 'ws-team-name-link', 'data-testid': 'team-link', onClick: (event: Event) => event.stopPropagation() },
        () => name,
      )
      : name
    return index ? [', ', item] : [item]
  })
TeamNames.props = ['sources']

// ── teams added to the workspace ──
const teams = ref<WorkspaceTeam[]>([])
const teamsLoaded = ref(false)
const openTeams = ref(new Set<string>())
const teamToRemove = ref<WorkspaceTeam | null>(null)

/** True when the server refused the team list: only the teams the members' `sources` name are shown. */
const teamsPartial = ref(false)

/**
 * Everyone who can open the workspace asks for the full list (empty and disabled teams included).
 * If the server refuses it (today it needs workspace.member.manage), the list is built from the
 * members' `sources` and a line says that empty and disabled teams are missing.
 */
async function loadTeams() {
  if (!detail.value) {
    teams.value = []
    teamsLoaded.value = false
    teamsPartial.value = false
    return
  }
  try {
    teams.value = await listWorkspaceTeams(props.workspaceId)
    teamsLoaded.value = true
    teamsPartial.value = false
  } catch {
    teams.value = []
    teamsLoaded.value = false
    teamsPartial.value = true
  }
}

const teamsFromSources = computed<WorkspaceTeam[]>(() => {
  const byId = new Map<string, WorkspaceTeam>()
  for (const member of detail.value?.members ?? []) {
    for (const source of member.sources ?? []) {
      if (source.kind !== 'team' || !source.team_id) continue
      let team = byId.get(source.team_id)
      if (!team) {
        team = { team_id: source.team_id, name: source.name ?? source.team_id, is_active: true, role: source.role === 'admin' ? 'admin' : 'member', member_count: 0, members: [] }
        byId.set(source.team_id, team)
      }
      team.members.push({ user_id: member.user_id, username: member.username, email: member.email, state: member.state })
      team.member_count = team.members.length
    }
  }
  return [...byId.values()].sort((a, b) => a.name.localeCompare(b.name))
})

const teamList = computed<WorkspaceTeam[]>(() => (teamsLoaded.value ? teams.value : teamsFromSources.value))

function toggleTeam(teamId: string) {
  const next = new Set(openTeams.value)
  if (next.has(teamId)) next.delete(teamId)
  else next.add(teamId)
  openTeams.value = next
}

function changeTeamRole(team: WorkspaceTeam, role: WorkspaceTeamRole) {
  if (!canManage.value || team.role === role) return
  void applyAndReload(
    { title: t('gui.settings.ws_team.role_title', { name: team.name, role: roleLabel(role) }), request: setWorkspaceTeam(props.workspaceId, team.team_id, role) },
    t('gui.settings.detail.role_changed'),
  )
}

async function submitRemoveTeam() {
  const team = teamToRemove.value
  teamToRemove.value = null
  if (!team) return
  await applyAndReload(
    { title: t('gui.settings.ws_team.remove_title', { name: team.name }), request: removeWorkspaceTeam(props.workspaceId, team.team_id), confirmEmpty: true, label: t('gui.settings.detail.remove_short') },
    t('gui.settings.ws_team.removed', { name: team.name }),
  )
}

// how a person is in: directly and / or through teams (an older server sends neither field)
const teamSources = (member: WorkspaceMember) => (member.sources ?? []).filter((s) => s.kind === 'team')
const onlyViaTeam = (member: WorkspaceMember) => member.direct_role === null && teamSources(member).length > 0
const directRoleOf = (member: WorkspaceMember): WorkspaceRole => member.direct_role ?? member.role
const raisedByTeam = (member: WorkspaceMember) => !!member.direct_role && member.direct_role !== member.role && teamSources(member).length > 0
const teamNamesOf = (member: WorkspaceMember) => teamSources(member).map((s) => s.name ?? s.team_id ?? '').join(', ')
function sourceTitle(member: WorkspaceMember): string | undefined {
  if (!member.sources?.length) return undefined
  return member.sources
    .map((s) => (s.kind === 'direct' ? `${t('gui.settings.sources.direct')} · ${roleLabel(s.role)}` : `${s.name ?? s.team_id} · ${roleLabel(s.role)}`))
    .join('\n')
}

// ── project access (components/WorkspaceProjectAccess.vue) ──
const selectedProject = ref<string | null>(null)

watch(detail, (value) => {
  if (!value) return
  if (!selectedProject.value || !value.projects.some((p) => p.project_id === selectedProject.value)) {
    selectedProject.value = value.projects[0]?.project_id ?? null
  }
})

/** A change whose answer is not used (team project roles): the toast once it is applied; the caller reads again. */
async function runChange<T>(spec: ChangeSpec<T>, message: string): Promise<boolean> {
  formError.value = null
  const applied = await run(spec)
  if (!applied) return false
  pushToast(message)
  return true
}

watch(() => props.workspaceId, () => void load())
onMounted(load)
</script>

<style scoped src="./workspaceDetailView.css"></style>

<style src="./workspaceTeamLinks.css"></style>
