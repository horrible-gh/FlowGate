<template>
  <SettingsShell scope="manage">
    <template #nav>
      <!-- The 관리 pages (팀 · 워크스페이스 설정) stay listed here as on the list and teams screens (C-1): with one
           workspace this screen is the "워크스페이스 설정" entry itself, and 팀 must not drop out of the menu. -->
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
                <!-- The team's name opens it on the 팀 screen for someone who may open that screen; the chevron opens its people. -->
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

          <div class="fgs-dtable" style="--cols: minmax(140px, 1.6fr) 120px 100px 110px 110px 24px">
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

      <!-- ── Project access ── -->
      <section v-else-if="tab === 'projects'" class="fgs-panel" data-panel="projects">
        <div class="fgs-phead">
          <span class="fgs-tico"><SettingsIcon name="folder" size="lg" /></span>
          <h2>{{ t('gui.settings.detail.project_access') }}</h2>
        </div>
        <div class="fgs-panel-body">
          <div class="fgs-card">
            <div class="fgs-card-h"><span class="fgs-tico sm"><SettingsIcon name="gear" /></span><b>{{ t('gui.settings.detail.default_access') }}</b></div>
            <div v-for="role in ROLES" :key="role" class="fgs-line" :data-default-role="role">
              <div class="k"><span class="fgs-pill" :class="rolePillClass(role)"><SettingsIcon :name="roleIcon(role)" size="sm" />{{ roleLabel(role) }}</span></div>
              <div class="v end">
                <div class="fgs-segment" role="radiogroup">
                  <button
                    v-for="level in ACCESS"
                    :key="level"
                    type="button"
                    :class="{ on: detail.access.defaults[role] === level }"
                    :title="t(`gui.settings.access_title.${level}`)"
                    :disabled="!canManage || busy"
                    :data-access="level"
                    @click="saveDefault(role, level)"
                  >
                    <SettingsIcon :name="accessIcon(level)" size="sm" />{{ t(`gui.settings.access.${level}`) }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <div class="fgs-card">
            <div class="fgs-card-h">
              <span class="fgs-tico sm warn"><SettingsIcon name="user" /></span>
              <b>{{ t('gui.settings.detail.exceptions') }}</b>
              <span class="fgs-pill warn" data-testid="exception-count">{{ exceptionCount }}</span>
              <div class="fgs-push">
                <div class="fgs-chips">
                  <button
                    v-for="project in detail.projects"
                    :key="project.project_id"
                    type="button"
                    class="fgs-chip"
                    :class="{ on: project.project_id === selectedProject }"
                    :data-project="project.project_id"
                    @click="selectedProject = project.project_id"
                  >
                    <SettingsIcon v-if="project.project_id === selectedProject" name="folder" size="sm" />{{ project.project_name }}
                  </button>
                </div>
              </div>
            </div>
            <p v-if="!detail.projects.length" class="fgs-empty">{{ t('gui.settings.detail.no_projects') }}</p>
            <div v-for="member in (selectedProject ? detail.members : [])" :key="member.user_id" class="fgs-line" :data-exception-member="member.user_id">
              <div class="k"><div class="fgs-who"><div class="fgs-av sm">{{ initials(member.username) }}</div><b>{{ member.username }}</b></div></div>
              <div class="v">
                <span class="fgs-pill" :class="rolePillClass(member.role)"><SettingsIcon :name="roleIcon(member.role)" size="sm" />{{ roleLabel(member.role) }}</span>
                <span class="fgs-spacer" />
                <span class="excmark"><span v-if="exceptionOf(member.user_id)" class="exc" :title="t('gui.settings.detail.exception')" /></span>
                <div class="fgs-segment" role="radiogroup">
                  <button
                    type="button"
                    :class="{ on: !exceptionOf(member.user_id) }"
                    :title="t('gui.settings.detail.role_default')"
                    :disabled="!canManage || busy"
                    data-access="default"
                    @click="saveException(member.user_id, 'default')"
                  >
                    {{ t('gui.settings.detail.default_is', { access: t(`gui.settings.access.${detail.access.defaults[member.role]}`) }) }}
                  </button>
                  <button
                    v-for="level in ACCESS"
                    :key="level"
                    type="button"
                    :class="{ on: exceptionOf(member.user_id) === level }"
                    :title="t(`gui.settings.access_title.${level}`)"
                    :disabled="!canManage || busy"
                    :data-access="level"
                    @click="saveException(member.user_id, level)"
                  >
                    <SettingsIcon :name="accessIcon(level)" size="sm" />{{ t(`gui.settings.access.${level}`) }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <!-- Project roles of the teams added to this workspace (the project's team-roles). -->
          <div v-if="teamList.length && selectedProject && (canManage || teamRolesReady)" class="fgs-card" data-testid="team-project-roles">
            <div class="fgs-card-h">
              <span class="fgs-tico sm teal"><SettingsIcon name="users" /></span>
              <b>{{ t('gui.settings.ws_team.project_roles') }}</b>
              <span class="fgs-muted">{{ projectName(selectedProject) }}</span>
            </div>
            <p v-if="teamRolesError" class="fgs-error" role="alert">{{ teamRolesError }}</p>
            <div v-for="team in teamList" :key="team.team_id" class="fgs-line" :class="{ dim: !isOn(team.is_active) }" :data-team-project-role="team.team_id">
              <div class="k">
                <div class="fgs-who"><div class="fgs-av sm">{{ initials(team.name) }}</div><b>{{ team.name }}</b></div>
              </div>
              <div class="v end">
                <div class="fgs-segment" role="radiogroup">
                  <button
                    type="button"
                    :class="{ on: !teamProjectRole(team.team_id) }"
                    :disabled="!canManage || busy || !teamRolesReady"
                    data-team-role="none"
                    @click="saveTeamProjectRole(team, null)"
                  >
                    {{ t('gui.settings.ws_team.no_project_role') }}
                  </button>
                  <button
                    v-for="role in PROJECT_ROLE_IDS"
                    :key="role"
                    type="button"
                    :class="{ on: teamProjectRole(team.team_id) === role }"
                    :disabled="!canManage || busy || !teamRolesReady || !isOn(team.is_active)"
                    :data-team-role="role"
                    @click="saveTeamProjectRole(team, role)"
                  >
                    {{ t(`gui.settings.project_roles.${role}`) }}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </template>

    <!-- Add member: a person or a team -->
    <ModalShell :open="addOpen" size="sm" :aria-label="t('gui.settings.detail.add_member')" @close="addOpen = false">
      <template #header><h2 class="fgs-modal-title">{{ t('gui.settings.detail.add_member') }}</h2></template>
      <div class="fgs-formfield">
        <div class="fgs-segment" role="radiogroup" data-testid="add-kind">
          <button type="button" :class="{ on: addKind === 'user' }" data-add-kind="user" @click="setAddKind('user')">
            <SettingsIcon name="user" size="sm" />{{ t('gui.settings.members.kind_user') }}
          </button>
          <button type="button" :class="{ on: addKind === 'team' }" data-add-kind="team" @click="setAddKind('team')">
            <SettingsIcon name="users" size="sm" />{{ t('gui.settings.members.kind_team') }}
          </button>
        </div>
      </div>
      <div v-if="addKind === 'team'" class="fgs-formfield">
        <span class="label">{{ t('gui.settings.members.kind_team') }}</span>
        <div class="candidates" role="listbox">
          <button
            v-for="team in teamCandidates"
            :key="team.team_id"
            type="button"
            class="candidate"
            role="option"
            :class="{ on: team.team_id === pickedTeam }"
            :aria-selected="team.team_id === pickedTeam"
            :data-team-candidate="team.team_id"
            @click="pickTeam(team.team_id)"
          >
            <span class="fgs-av sm">{{ initials(team.name) }}</span>
            <span><b>{{ team.name }}</b><small>{{ t('gui.settings.ws_team.people', { n: team.member_count }) }}</small></span>
          </button>
          <p v-if="teamCatalogLoading" class="fgs-muted">{{ t('gui.common.loading') }}</p>
          <p v-else-if="!teamCandidates.length" class="fgs-muted">{{ t('gui.settings.ws_team.no_team') }}</p>
        </div>
      </div>
      <div v-else class="fgs-formfield">
        <span class="label">{{ t('gui.settings.detail.user') }}</span>
        <label class="fgs-search" style="flex: none">
          <SettingsIcon name="search" class="fgs-search-icon" />
          <input v-model="candidateQuery" class="fgs-input" :placeholder="t('gui.settings.search_people')" data-testid="candidate-search" @input="searchCandidates" />
        </label>
        <div class="candidates" role="listbox">
          <button
            v-for="candidate in candidates"
            :key="candidate.user_id"
            type="button"
            class="candidate"
            role="option"
            :class="{ on: candidate.user_id === pickedCandidate }"
            :aria-selected="candidate.user_id === pickedCandidate"
            :data-candidate="candidate.user_id"
            @click="pickedCandidate = candidate.user_id"
          >
            <span class="fgs-av sm">{{ initials(candidate.username) }}</span>
            <span><b>{{ candidate.username }}</b><small>{{ candidate.email }}</small></span>
          </button>
          <p v-if="!candidates.length" class="fgs-muted">{{ t('gui.settings.no_match') }}</p>
        </div>
      </div>
      <div class="fgs-formfield">
        <span class="label">{{ t('gui.settings.detail.col_role') }}</span>
        <div class="fgs-chips">
          <button type="button" class="fgs-chip" :class="{ on: addRole === 'member' }" data-add-role="member" @click="addRole = 'member'">
            <SettingsIcon name="user" size="sm" />Member
          </button>
          <button type="button" class="fgs-chip" :class="{ on: addRole === 'admin' }" data-add-role="admin" @click="addRole = 'admin'">
            <SettingsIcon name="star" size="sm" />Admin
          </button>
        </div>
      </div>
      <p v-if="addKind === 'team' && pickedTeamEntry" class="fgs-hintline" data-testid="team-incoming">
        {{ t('gui.settings.ws_team.incoming', { n: pickedTeamEntry.member_count }) }}
      </p>
      <RouterLink v-if="canInviteUsers && addKind === 'user'" to="/settings/manage/users?create=1" class="fgs-link">
        <SettingsIcon name="plus" size="sm" />{{ t('gui.settings.detail.new_account') }}
      </RouterLink>
      <p v-if="formError" class="fgs-error" role="alert">{{ formError }}</p>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" @click="addOpen = false">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="busy || (addKind === 'team' ? !pickedTeam : !pickedCandidate)" data-testid="member-add-confirm" @click="submitAdd">
            {{ t('gui.settings.detail.add_confirm') }}
          </button>
        </div>
      </template>
    </ModalShell>

    <!-- Member menu -->
    <ModalShell :open="!!memberMenu" size="sm" :aria-label="memberMenu?.username" @close="memberMenu = null">
      <template #header>
        <div class="member-head"><div class="fgs-av">{{ initials(memberMenu?.username) }}</div><h2 class="fgs-modal-title" style="padding: 0">{{ memberMenu?.username }}</h2></div>
      </template>
      <div v-if="memberMenu" class="fgs-actlist">
        <div class="fgs-actrow">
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
        <div class="fgs-actrow">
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
// mockup 12 Workspace details. 멤버: role/state/project counts, add (existing users), change role,
// remove (also leaves every project of the workspace). 프로젝트 접근: role default access and
// per-person exceptions per project, materialised by the server into the project roles. Plain members
// see everything read-only.
//
// v02test.0090: reopened as 설정 › 워크스페이스 (with one workspace, "워크스페이스 설정" with no list in
// between). The five changes — member add / role / remove, default access, per-project exception — go
// through the server's common change path: each is previewed ("누가 무엇을 얻고 잃는지"), applied with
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
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav, { type SubnavItem } from '../components/SettingsSubnav.vue'
import { useManageNav } from '../components/manageNav'
import { useChangeFlow, type ChangeSpec } from '../components/useChangeFlow'
import { useSettingsToasts } from '../components/useSettingsToasts'
import { usePagedList } from '../components/usePagedList'
import { allows, refusalReason, reportsCapabilities, useAccessLists } from '../capabilities'
import type { SettingsIconName } from '../icons'
import {
  addMember,
  assignProjectTeamRole,
  changeMemberRole,
  getTeamCatalogDetail,
  getWorkspace,
  listMemberCandidates,
  listProjectTeamRoles,
  listTeamCatalog,
  listWorkspaceTeams,
  removeMember,
  removeWorkspaceTeam,
  revokeProjectTeamRole,
  setDefaultAccess,
  setProjectAccess,
  setWorkspaceTeam,
  transferOwner,
} from '../api'
import { downloadCsv, initials, relativeTime, toCsv } from '../format'
import {
  PROJECT_ROLE_IDS,
  type MemberCandidate,
  type ProjectAccess,
  type ProjectRoleId,
  type ProjectTeamRole,
  type TeamCatalogEntry,
  type UserState,
  type WorkspaceDetail,
  type WorkspaceMember,
  type WorkspaceMemberSource,
  type WorkspaceRole,
  type WorkspaceTeam,
  type WorkspaceTeamMember,
  type WorkspaceTeamRole,
} from '../types'

type DetailTab = 'members' | 'projects'

const ROLES: WorkspaceRole[] = ['owner', 'admin', 'member']
const ACCESS: ProjectAccess[] = ['admin', 'dev', 'review', 'none']
// A team is added as Member or Admin, never Owner.
const TEAM_ROLES: WorkspaceTeamRole[] = ['member', 'admin']

const props = defineProps<{ workspaceId: string }>()
const { t, te, locale } = useI18n()
const route = useRoute()
const router = useRouter()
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
// Handing over the Owner: this workspace's owner or a system administrator (workspace.admin); an older server's flag stands in.
const canTransferOwner = computed(() => {
  const d = detail.value
  if (!d) return false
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
const roleIcon = (role: WorkspaceRole): SettingsIconName => (role === 'owner' ? 'crown' : role === 'admin' ? 'star' : 'user')
const rolePillClass = (role: WorkspaceRole) => (role === 'member' ? '' : role)
const stateDot = (state: UserState) => (state === 'active' ? 'fgs-c-ok' : state === 'invited' ? 'fgs-c-warn' : 'fgs-c-off')
const accessIcon = (level: ProjectAccess): SettingsIconName =>
  level === 'admin' ? 'key' : level === 'dev' ? 'code' : level === 'review' ? 'eye' : 'ban'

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

// v02test.0090 (F90-12): 20 rows a time; a search / filter change goes back to page 1.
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

// add
const addOpen = ref(false)
const candidateQuery = ref('')
const candidates = ref<MemberCandidate[]>([])
const pickedCandidate = ref<string | null>(null)
const addRole = ref<'member' | 'admin'>('member')
let searchSeq = 0

async function searchCandidates() {
  const seq = ++searchSeq
  try {
    const found = await listMemberCandidates(props.workspaceId, candidateQuery.value.trim())
    if (seq === searchSeq) candidates.value = found
  } catch (err) {
    if (seq === searchSeq) formError.value = err instanceof Error ? err.message : String(err)
  }
}

function openAdd() {
  candidateQuery.value = ''
  pickedCandidate.value = null
  addRole.value = 'member'
  addKind.value = 'user'
  pickedTeam.value = null
  pickedTeamPeople.value = []
  formError.value = null
  addOpen.value = true
  void searchCandidates()
}

// add a team: the enabled teams not yet in this workspace
const addKind = ref<'user' | 'team'>('user')
const teamCatalog = ref<TeamCatalogEntry[]>([])
const teamCatalogLoading = ref(false)
const pickedTeam = ref<string | null>(null)
const pickedTeamPeople = ref<WorkspaceTeamMember[]>([])
let teamPickSeq = 0

const teamCandidates = computed(() => {
  const added = new Set(teamList.value.map((team) => team.team_id))
  return teamCatalog.value.filter(
    (team) => isOn(team.is_active) && !added.has(team.team_id) && !team.workspaces.some((w) => w.workspace_id === props.workspaceId),
  )
})
const pickedTeamEntry = computed(() => teamCandidates.value.find((team) => team.team_id === pickedTeam.value) ?? null)

async function setAddKind(kind: 'user' | 'team') {
  if (addKind.value === kind) return
  addKind.value = kind
  formError.value = null
  if (kind !== 'team') return
  teamCatalogLoading.value = true
  try {
    teamCatalog.value = await listTeamCatalog()
  } catch (err) {
    teamCatalog.value = []
    formError.value = err instanceof Error ? err.message : String(err)
  } finally {
    teamCatalogLoading.value = false
  }
}

/** Pick a team; its people are read too so the impact dialog can name them. */
async function pickTeam(teamId: string) {
  pickedTeam.value = teamId
  pickedTeamPeople.value = []
  const seq = ++teamPickSeq
  try {
    const found = await getTeamCatalogDetail(teamId)
    if (seq === teamPickSeq) pickedTeamPeople.value = found.members ?? []
  } catch {
    // Names fall back to the user ID in the dialog; adding still works.
  }
}

async function submitAdd() {
  if (addKind.value === 'team') {
    const team = pickedTeamEntry.value
    if (!team) return
    const role = addRole.value
    if (await applyAndReload(
      { title: t('gui.settings.ws_team.add_title', { name: team.name, role: roleLabel(role) }), request: setWorkspaceTeam(props.workspaceId, team.team_id, role), confirmEmpty: true },
      t('gui.settings.ws_team.added', { name: team.name }),
    )) {
      addOpen.value = false
    }
    return
  }
  const picked = candidates.value.find((c) => c.user_id === pickedCandidate.value)
  if (!picked) return
  if (await apply({ title: t('gui.settings.ws_change.add', { name: picked.username }), request: addMember(props.workspaceId, picked.user_id, addRole.value) }, t('gui.settings.detail.added', { name: picked.username }))) {
    addOpen.value = false
  }
}

// member menu
const memberMenu = ref<WorkspaceMember | null>(null)
const confirmRemove = ref(false)
const confirmTransfer = ref(false)

function openMember(member: WorkspaceMember) {
  if (!canOpenMember.value) return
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

// ── ways to the 팀 screen ──
// Team names link to 관리 › 팀 with the team picked when this person is offered that screen (the manage menu);
// otherwise they stay plain text.
const canOpenTeams = computed(() => manageNav.value.some((item) => item.key === 'teams'))
const teamHref = (teamId: string) => ({ path: '/settings/manage/teams', query: { team: teamId } })

/** The teams a person came in through, comma separated; each a link to the 팀 screen when canOpenTeams. */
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
const isOn = (value: boolean | number | undefined) => value === true || value === 1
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

// ── project access ──
const selectedProject = ref<string | null>(null)

watch(detail, (value) => {
  if (!value) return
  if (!selectedProject.value || !value.projects.some((p) => p.project_id === selectedProject.value)) {
    selectedProject.value = value.projects[0]?.project_id ?? null
  }
})

const exceptionCount = computed(() =>
  (detail.value?.access.exceptions ?? []).filter((e) => e.project_id === selectedProject.value).length,
)

function exceptionOf(userId: string): ProjectAccess | null {
  return detail.value?.access.exceptions.find((e) => e.project_id === selectedProject.value && e.user_id === userId)?.access ?? null
}

function saveDefault(role: WorkspaceRole, level: ProjectAccess) {
  if (detail.value?.access.defaults[role] === level) return
  void apply({ title: t('gui.settings.ws_change.default', { role: roleLabel(role), access: t(`gui.settings.access.${level}`) }), request: setDefaultAccess(props.workspaceId, { [role]: level }), confirmEmpty: true })
}

function saveException(userId: string, level: ProjectAccess | 'default') {
  const project = selectedProject.value
  if (!project) return
  const current = exceptionOf(userId)
  if ((level === 'default' && !current) || current === level) return
  void apply({ title: t('gui.settings.ws_change.exception', { name: userName(userId), project: projectName(project) }), request: setProjectAccess(props.workspaceId, project, userId, level), confirmEmpty: true })
}

// team project roles of the selected project (the existing /rbac/projects/{id}/team-roles)
const teamRoles = ref<ProjectTeamRole[]>([])
const teamRolesLoaded = ref(false)
const teamRolesError = ref<string | null>(null)
/** The project `teamRoles` belong to. */
const teamRolesFor = ref<string | null>(null)
let teamRolesSeq = 0

/** The roles shown are the selected project's own: nothing shows or saves until its answer arrives. */
const teamRolesReady = computed(() => teamRolesLoaded.value && !!selectedProject.value && teamRolesFor.value === selectedProject.value)

async function loadTeamRoles() {
  const project = selectedProject.value
  const seq = ++teamRolesSeq
  teamRolesError.value = null
  if (teamRolesFor.value !== project) {
    // another project: drop the previous project's roles at once
    teamRoles.value = []
    teamRolesLoaded.value = false
    teamRolesFor.value = null
  }
  if (!project || tab.value !== 'projects' || !teamList.value.length) {
    teamRoles.value = []
    teamRolesLoaded.value = false
    teamRolesFor.value = null
    return
  }
  try {
    const found = await listProjectTeamRoles(project)
    if (seq !== teamRolesSeq) return
    teamRoles.value = found
    teamRolesFor.value = project
    teamRolesLoaded.value = true
  } catch (err) {
    if (seq !== teamRolesSeq) return
    teamRoles.value = []
    teamRolesLoaded.value = false
    teamRolesFor.value = null
    teamRolesError.value = err instanceof Error ? err.message : String(err)
  }
}

const teamProjectRole = (teamId: string): string | null =>
  teamRolesReady.value ? teamRoles.value.find((r) => r.team_id === teamId)?.role_id ?? null : null

async function saveTeamProjectRole(team: WorkspaceTeam, roleId: ProjectRoleId | null) {
  const project = selectedProject.value
  if (!project || !canManage.value || !teamRolesReady.value || teamRolesFor.value !== project) return
  const current = teamProjectRole(team.team_id)
  if (current === roleId) return
  const roleText = roleId ? t(`gui.settings.project_roles.${roleId}`) : t('gui.settings.ws_team.no_project_role')
  const title = t('gui.settings.ws_team.project_role_title', { name: team.name, project: projectName(project), role: roleText })
  const request = roleId ? assignProjectTeamRole(project, team.team_id, roleId) : revokeProjectTeamRole(project, team.team_id)
  formError.value = null
  const applied = await run({ title, request, confirmEmpty: true })
  if (!applied) return
  pushToast(t('gui.settings.ws_team.project_role_changed', { name: team.name }))
  await loadTeamRoles()
}

watch([selectedProject, tab, () => teamList.value.length], () => void loadTeamRoles())
watch(() => props.workspaceId, () => void load())
onMounted(load)
</script>

<style scoped>
.workspace-mark {
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  border-radius: 9px;
  display: grid;
  place-items: center;
  font-size: 12px;
  font-weight: 800;
  background: #11383e;
  color: #5bdabb;
}

.pdots {
  display: inline-flex;
  gap: 4px;
}

.pdots i {
  width: 9px;
  height: 9px;
  border-radius: 3px;
  background: #22324a;
}

.pdots i.on {
  background: #35c7a4;
}

.excmark {
  width: 10px;
  display: inline-grid;
  place-items: center;
}

.exc {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #f5b84b;
  box-shadow: 0 0 8px rgba(245, 184, 75, 0.5);
}

.allowchip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  border: 1px solid #2f76c7;
  border-radius: 999px;
  background: #102b4c;
  color: #d8e8fb;
  padding: 0 6px 0 12px;
  font-size: 12px;
}

.allowchip.unavailable {
  border-style: dashed;
  opacity: 0.7;
}

.allowchip button {
  border: 0;
  background: transparent;
  color: #8fb1d3;
  display: grid;
  place-items: center;
  cursor: pointer;
  padding: 2px;
}

.addchip {
  height: 32px;
  border: 1px dashed var(--fg2-line-strong);
  border-radius: 999px;
  background: transparent;
  color: #8fb1d3;
  padding: 0 12px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.policy-note {
  margin: 0;
  padding: 14px 18px;
}

.candidates {
  display: grid;
  gap: 6px;
  max-height: 260px;
  overflow-y: auto;
  margin-top: 6px;
}

.candidate {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid var(--fg2-line);
  border-radius: 9px;
  background: #0b1929;
  color: var(--fg2-text);
  padding: 8px 10px;
  text-align: left;
  font: inherit;
  cursor: pointer;
}

.candidate small {
  display: block;
  color: #7d92a8;
  font-size: 11px;
}

.candidate.on,
.candidate:hover:not(:disabled) {
  border-color: #2f76c7;
  background: #12304f;
}

.team-line.dim,
.fgs-line.dim {
  opacity: 0.6;
}

.team-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: 0;
  background: transparent;
  color: var(--fg2-text);
  padding: 0;
  font: inherit;
  cursor: pointer;
}

.team-chev {
  display: inline-grid;
  place-items: center;
  transition: transform 0.15s ease;
}

.team-chev.open {
  transform: rotate(90deg);
}

.team-people {
  display: grid;
  gap: 8px;
  padding: 4px 18px 12px 44px;
}

.team-people .fgs-who {
  gap: 10px;
}

.team-people .fgs-st {
  margin-left: auto;
}

.role-cell {
  display: grid;
  gap: 2px;
  justify-items: start;
}

.via {
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}

.member-head {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 18px 22px 0;
}

.team-k {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
</style>

<style>
/* Not scoped: the links are also drawn by the TeamNames function component, which gets no scope attribute. */
.ws-team-name-link {
  color: inherit;
  text-decoration: none;
}

.ws-team-name-link:hover,
.ws-team-name-link:focus-visible {
  color: #54a2ff;
  text-decoration: underline;
}
</style>
