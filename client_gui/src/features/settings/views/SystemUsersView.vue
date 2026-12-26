<template>
  <SettingsShell scope="manage">
    <template #nav>
      <SettingsSubnav :items="manageNav" active="users" />
    </template>

    <section class="fgs-panel" data-panel="users">
      <div class="fgs-phead">
        <span class="fgs-tico"><SettingsIcon name="user" size="lg" /></span>
        <div class="fgs-ptitle">
          <h2>{{ t('gui.settings.users.title') }}</h2>
          <p>{{ t('gui.settings.page_sub.system_users') }}</p>
        </div>
        <div class="fgs-push">
          <button type="button" class="fgs-iconbtn" :title="t('gui.settings.csv')" :aria-label="t('gui.settings.csv')" @click="exportUsers">
            <SettingsIcon name="download" />
          </button>
          <button type="button" class="fgs-btn pri" data-testid="user-create" :disabled="!can('system.user.create')" @click="openCreate">
            <SettingsIcon name="plus" />{{ t('gui.settings.users.create') }}
          </button>
        </div>
      </div>

      <div class="fgs-panel-body">
        <LoadingState v-if="loading && !data" :label="t('gui.common.loading')" />
        <ErrorState v-else-if="error && !data" :title="t('gui.settings.errors.load_failed')" :message="error">
          <template #action>
            <Button variant="secondary" @click="load">{{ t('gui.common.retry') }}</Button>
          </template>
        </ErrorState>

        <template v-else-if="data">
          <!-- A failed re-read with a list on screen: the list is the last one read, not the current state. -->
          <div v-if="error" class="fgs-refresh-error" data-testid="users-refresh-error">
            <ErrorState compact :title="t('gui.settings.users.refresh_failed')" :message="error">
              <template #action>
                <Button variant="secondary" data-testid="users-refresh-retry" :disabled="loading" @click="load">{{ t('gui.common.retry') }}</Button>
              </template>
            </ErrorState>
          </div>
          <div class="fgs-glance">
            <div class="fgs-tile">
              <span class="fgs-tico"><SettingsIcon name="users" /></span>
              <div class="tbody">
                <div class="big" data-testid="users-total">{{ data.summary.total }}</div>
                <div class="fgs-sbar">
                  <i class="fgs-c-ok" :style="{ width: pct(data.summary.active) }" />
                  <i class="fgs-c-warn" :style="{ width: pct(data.summary.invited) }" />
                  <i class="fgs-c-off" :style="{ width: pct(data.summary.disabled) }" />
                </div>
                <div class="fgs-legend">
                  <span><span class="fgs-dot fgs-c-ok" />{{ t('gui.settings.state.active') }} {{ data.summary.active }}</span>
                  <span><span class="fgs-dot fgs-c-warn" />{{ t('gui.settings.state.invited_short') }} {{ data.summary.invited }}</span>
                  <span><span class="fgs-dot fgs-c-off" />{{ t('gui.settings.state.disabled') }} {{ data.summary.disabled }}</span>
                </div>
              </div>
            </div>
            <button type="button" class="fgs-tile" :class="{ on: adminOnly }" data-testid="tile-admin" @click="adminOnly = !adminOnly">
              <span class="fgs-tico"><SettingsIcon name="star" /></span>
              <div class="tbody">
                <div class="big">{{ data.summary.admins }}</div>
                <div class="lbl">{{ t('gui.settings.users.system_admin') }}</div>
              </div>
              <span class="avstack">
                <span v-for="admin in admins.slice(0, 3)" :key="admin.user_id" class="fgs-av sm">{{ initials(admin.username) }}</span>
              </span>
            </button>
            <button type="button" class="fgs-tile warn" :class="{ on: tfaMissingOnly }" data-testid="tile-2fa" @click="tfaMissingOnly = !tfaMissingOnly">
              <div class="ring" :style="{ '--p': tfaPct }"><span>{{ data.summary.tfa_enabled }}/{{ data.summary.tfa_enabled + data.summary.tfa_missing }}</span></div>
              <div class="tbody">
                <div class="big">{{ data.summary.tfa_missing }}</div>
                <div class="lbl"><SettingsIcon name="shieldno" size="sm" />{{ t('gui.settings.users.tfa_missing') }}</div>
              </div>
            </button>
          </div>

          <div class="fgs-bar">
            <label class="fgs-search">
              <SettingsIcon name="search" class="fgs-search-icon" />
              <input v-model="query" class="fgs-input" :placeholder="t('gui.settings.search_people')" data-testid="user-search" />
            </label>
            <div class="fgs-chips">
              <button
                v-for="chip in stateChips"
                :key="chip.value"
                type="button"
                class="fgs-chip"
                :class="{ on: stateFilter === chip.value }"
                :data-state-filter="chip.value || 'all'"
                @click="stateFilter = chip.value"
              >
                <span v-if="chip.dot" class="fgs-dot" :class="chip.dot" />{{ chip.label }}
              </button>
            </div>
            <span class="fgs-vsep" />
            <button type="button" class="fgs-chip" :class="{ on: adminOnly }" @click="adminOnly = !adminOnly"><SettingsIcon name="star" size="sm" />{{ t('gui.settings.users.admin') }}</button>
            <button type="button" class="fgs-chip warn" :class="{ on: tfaMissingOnly }" data-testid="chip-2fa" @click="tfaMissingOnly = !tfaMissingOnly"><SettingsIcon name="shieldno" size="sm" />{{ t('gui.settings.users.tfa_missing_short') }}</button>
          </div>

          <PhoneList
            v-if="phone"
            :items="usersPage"
            :item-key="(row) => row.user_id"
            :name="(row) => row.username"
            :sub="(row) => row.email ?? ''"
            :value="(row) => t(`gui.settings.state.${row.state}`)"
            :dim="(row) => row.state === 'disabled'"
            :empty="t('gui.settings.no_match')"
            @select="openDrawer"
          />
          <div v-else class="fgs-dtable" style="--cols: minmax(140px, 1.7fr) 110px 90px 100px 110px 24px">
            <div class="fgs-dtr head">
              <div>{{ t('gui.settings.users.col_user') }}</div>
              <div>{{ t('gui.settings.users.col_permission') }}</div>
              <div>{{ t('gui.settings.detail.col_state') }}</div>
              <div>{{ t('gui.settings.users.col_tfa') }}</div>
              <div>{{ t('gui.settings.users.col_last_login') }}</div>
              <div />
            </div>
            <div
              v-for="row in usersPage"
              :key="row.user_id"
              class="fgs-dtr row"
              :class="{ sel: selected?.user_id === row.user_id, dim: row.state === 'disabled' }"
              :data-user="row.user_id"
              @click="openDrawer(row)"
            >
              <div class="fgs-who">
                <div class="fgs-av">{{ initials(row.username) }}</div>
                <div>
                  <b :title="row.username">{{ row.username }}<span v-if="isOsUser(row)" class="fgs-pill os-badge" data-testid="user-os-badge" :title="t('gui.settings.users.auth_os')">{{ t('gui.settings.users.os_badge') }}</span></b>
                  <span :title="row.email ?? undefined">{{ row.email }}</span>
                </div>
              </div>
              <div>
                <span v-if="row.is_admin" class="adm"><SettingsIcon name="star" size="sm" />{{ t('gui.settings.users.admin') }}</span>
                <span v-else class="fgs-muted">—</span>
              </div>
              <div><span class="fgs-st"><span class="fgs-dot" :class="stateDot(row.state)" />{{ t(`gui.settings.state.${row.state}`) }}</span></div>
              <div>
                <span v-if="row.state === 'disabled'" class="tfa off"><SettingsIcon name="shield" /></span>
                <span v-else-if="row.tfa_enabled" class="tfa ok" :title="t('gui.settings.users.tfa_on')"><SettingsIcon name="shieldok" /></span>
                <span v-else class="tfa no" :title="t('gui.settings.users.tfa_off')"><SettingsIcon name="shieldno" />{{ t('gui.settings.users.tfa_off') }}</span>
              </div>
              <div class="fgs-muted">{{ relativeTime(row.last_login_at, locale) }}</div>
              <div class="fgs-chev"><SettingsIcon name="chev" /></div>
            </div>
            <div v-if="!filtered.length" class="fgs-empty">{{ t('gui.settings.no_match') }}</div>
          </div>
          <div class="fgs-tablefoot fgs-pager" data-testid="users-foot">
            <span>{{ usersRange }}</span>
            <button type="button" class="fgs-iconbtn" :title="t('gui.settings.page_prev')" :aria-label="t('gui.settings.page_prev')" :disabled="!usersHasPrev" data-testid="users-foot-prev" @click="usersPrev">
              <SettingsIcon name="back" size="sm" />
            </button>
            <button type="button" class="fgs-iconbtn" :title="t('gui.settings.page_next')" :aria-label="t('gui.settings.page_next')" :disabled="!usersHasNext" data-testid="users-foot-next" @click="usersNext">
              <SettingsIcon name="chev" size="sm" />
            </button>
          </div>
        </template>
      </div>
    </section>

    <!-- User details drawer. On the phone it is over the whole screen, so it leaves the pane it was opened in. -->
    <Teleport to="body" :disabled="!phone">
    <div class="drawerback" :class="{ on: !!selected }" @click="closeDrawer" />
    <aside class="drawer" :class="{ on: !!selected, 'is-phone': phone }" :aria-hidden="!selected" :aria-label="t('gui.settings.users.detail_aria')" data-testid="user-drawer">
      <template v-if="selected">
        <div class="dr-hd">
          <div class="fgs-av lg">{{ initials(selected.username) }}</div>
          <div class="dr-title">
            <h3>{{ selected.username }}</h3>
            <p>{{ selected.email }}</p>
            <span class="fgs-pill" :class="statePill(selected.state)"><span class="fgs-dot" :class="stateDot(selected.state)" />{{ t(`gui.settings.state.${selected.state}`) }}</span>
            <span v-if="isOsUser(selected)" class="fgs-pill os-badge" data-testid="drawer-os-badge">{{ t('gui.settings.users.os_badge') }}</span>
          </div>
          <button type="button" class="fgs-iconbtn" :title="t('gui.common.close')" :aria-label="t('gui.common.close')" @click="closeDrawer"><SettingsIcon name="x" /></button>
        </div>
        <div class="dr-bd">
          <div class="fgs-actlist">
            <div class="fgs-actrow">
              <span class="fgs-tico sm"><SettingsIcon name="star" /></span>
              <b>{{ t('gui.settings.users.system_admin') }}</b>
              <span class="fgs-spacer" />
              <span v-if="isLastAdmin(selected)" class="fgs-lockmark" :title="t('gui.settings.users.last_admin')"><SettingsIcon name="lock" size="sm" /></span>
              <label class="fgs-toggle">
                <input
                  type="checkbox"
                  :checked="selected.is_admin"
                  :disabled="busy || isLastAdmin(selected) || selected.state === 'disabled' || !can('system.user.assign_admin')"
                  :aria-label="t('gui.settings.users.system_admin')"
                  data-testid="drawer-admin"
                  @click.prevent="askAdmin(!selected.is_admin)"
                />
                <span class="fgs-track" />
              </label>
            </div>
            <div class="fgs-actrow">
              <span class="fgs-tico sm" :class="selected.tfa_enabled ? 'ok' : 'warn'"><SettingsIcon name="shield" /></span>
              <b>{{ t('gui.settings.users.col_tfa') }}</b>
              <span class="fgs-spacer" />
              <span v-if="selected.tfa_enabled" class="tfa ok"><SettingsIcon name="shieldok" />{{ t('gui.settings.users.tfa_on') }}</span>
              <span v-else class="tfa no"><SettingsIcon name="shieldno" />{{ t('gui.settings.users.tfa_off') }}</span>
              <button type="button" class="fgs-btn sm" :disabled="busy || !selected.tfa_enabled || !can('system.user.update')" data-testid="drawer-tfa-reset" @click="askTfaReset">
                <SettingsIcon name="reset" size="sm" />{{ t('gui.settings.users.reset') }}
              </button>
            </div>
            <div class="fgs-actrow" data-testid="drawer-auth-source">
              <span class="fgs-tico sm"><SettingsIcon name="key" /></span>
              <b>{{ t('gui.settings.users.auth_source') }}</b>
              <span class="fgs-spacer" />
              <span class="fgs-muted">{{ isOsUser(selected) ? t('gui.settings.users.auth_os') : t('gui.settings.users.auth_local') }}</span>
            </div>
            <div class="fgs-actrow">
              <span class="fgs-tico sm"><SettingsIcon name="clock" /></span>
              <b>{{ t('gui.settings.users.col_last_login') }}</b>
              <span class="fgs-spacer" />
              <span class="fgs-muted">{{ relativeTime(selected.last_login_at, locale) }}</span>
            </div>
            <div class="fgs-actrow">
              <span class="fgs-tico sm"><SettingsIcon name="user" /></span>
              <b>{{ t('gui.settings.users.created_at') }}</b>
              <span class="fgs-spacer" />
              <span class="fgs-muted">{{ shortDate(selected.created_at) }}</span>
            </div>
          </div>

          <!-- the last administrator's guard in words, and the teams / final project roles the server reports. -->
          <p v-if="modern && isLastAdmin(selected)" class="fgs-hintline" data-testid="drawer-last-admin">{{ t('gui.settings.users.last_admin') }}</p>
          <template v-if="modern">
            <div class="fgs-sec" data-card="user-teams">
              <div class="fgs-sec-head"><h3>{{ t('gui.settings.users.teams') }}</h3></div>
              <LoadingState v-if="detailLoading" inline size="sm" :label="t('gui.common.loading')" />
              <p v-else-if="detailError" class="fgs-error" role="alert" data-testid="user-detail-error">{{ detailError }}</p>
              <template v-else-if="detail">
                <div v-for="team in detail.teams" :key="team.team_id" class="fgs-row" :data-user-team="team.team_id">
                  <div class="fgs-row-label"><strong>{{ team.name }}</strong></div>
                  <div class="fgs-row-ctrl fgs-muted">{{ workspaceNameOf(team.workspace_id) }}</div>
                </div>
                <p v-if="!detail.teams.length" class="fgs-muted" data-testid="user-teams-empty">{{ t('gui.settings.users.teams_empty') }}</p>
              </template>
            </div>
            <div v-if="detail && !detailLoading" class="fgs-sec" data-card="user-projects">
              <div class="fgs-sec-head"><h3>{{ t('gui.settings.users.projects') }}</h3></div>
              <p v-if="detail.is_admin" class="fgs-muted" data-testid="user-projects-admin">{{ t('gui.settings.users.projects_admin') }}</p>
              <div v-for="p in detail.projects" :key="p.project_id" class="fgs-row" :data-user-project="p.project_id">
                <div class="fgs-row-label"><strong>{{ projectNameOf(p.project_id) }}</strong></div>
                <div class="fgs-row-ctrl">
                  <span data-testid="user-project-role">{{ roleLabelOf(p.role) }}</span>
                  <small class="fgs-muted"> — {{ sourcesOf(p.sources) }}</small>
                </div>
              </div>
              <p v-if="!detail.projects.length && !detail.is_admin" class="fgs-muted" data-testid="user-projects-empty">{{ t('gui.settings.users.projects_empty') }}</p>
            </div>
          </template>
        </div>
        <div class="dr-ft">
          <!-- an OS user has no FlowGate password and no invitation (the server answers 409 os_user_no_password). -->
          <span v-if="isOsUser(selected)" class="fgs-muted" data-testid="drawer-os-no-password">{{ t('gui.settings.users.os_no_password') }}</span>
          <button v-else-if="selected.state === 'invited'" type="button" class="fgs-btn sm" :disabled="busy || !can('system.user.update')" data-testid="drawer-resend" @click="resend">
            <SettingsIcon name="mail" size="sm" />{{ t('gui.settings.users.resend_invite') }}
          </button>
          <button v-else type="button" class="fgs-btn sm" :disabled="busy || selected.state === 'disabled' || !can('system.user.update')" data-testid="drawer-password" @click="askPassword">
            <SettingsIcon name="pw" size="sm" />{{ t('gui.settings.users.reset_password') }}
          </button>
          <span class="fgs-spacer" />
          <button
            v-if="selected.state === 'disabled'"
            type="button"
            class="fgs-btn sm pri"
            :disabled="busy || !can('system.user.update')"
            data-testid="drawer-enable"
            @click="enable"
          ><SettingsIcon name="power" size="sm" />{{ t('gui.settings.users.enable') }}</button>
          <button
            v-else
            type="button"
            class="fgs-btn sm danger"
            :disabled="busy || isLastAdmin(selected) || !can('system.user.disable')"
            :title="isLastAdmin(selected) ? t('gui.settings.users.last_admin') : undefined"
            data-testid="drawer-disable"
            @click="askDisable"
          ><SettingsIcon name="power" size="sm" />{{ selected.state === 'invited' ? t('gui.settings.users.cancel_invite') : t('gui.settings.users.disable') }}</button>
        </div>
      </template>
    </aside>
    </Teleport>

    <!-- Confirmation: display the result as an icon chip -->
    <ModalShell :open="!!pending" size="sm" :aria-label="pending?.title" @close="pending = null">
      <div v-if="pending" class="confirm">
        <div class="conf-ico" :class="pending.tone"><SettingsIcon :name="pending.icon" size="xl" /></div>
        <div class="conf-who">{{ pending.title }}</div>
        <div class="effects">
          <span v-for="effect in pending.effects" :key="effect.text" class="effect" :class="effect.tone"><SettingsIcon :name="effect.icon" size="sm" />{{ effect.text }}</span>
        </div>
      </div>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" @click="pending = null">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn" :class="pending?.tone === 'danger' ? 'danger' : 'pri'" :disabled="busy" data-testid="confirm-ok" @click="runPending">{{ pending?.label }}</button>
        </div>
      </template>
    </ModalShell>

    <!-- Create user -->
    <ModalShell :open="createOpen" size="sm" phone-full :aria-label="t('gui.settings.users.create')" @close="createOpen = false">
      <template #header><h2 class="fgs-modal-title">{{ t('gui.settings.users.create') }}</h2></template>
      <div class="fgs-formfield">
        <span class="label">{{ t('gui.settings.users.auth_source') }}</span>
        <div class="fgs-chips">
          <button type="button" class="fgs-chip" :class="{ on: form.auth_source !== 'os' }" data-auth-source="local" @click="form.auth_source = 'local'"><SettingsIcon name="user" size="sm" />{{ t('gui.settings.users.auth_local') }}</button>
          <button type="button" class="fgs-chip" :class="{ on: form.auth_source === 'os' }" data-auth-source="os" @click="form.auth_source = 'os'"><SettingsIcon name="key" size="sm" />{{ t('gui.settings.users.auth_os') }}</button>
        </div>
      </div>
      <div v-if="form.auth_source === 'os'" class="fgs-formfield">
        <label for="new-user-os-username">{{ t('gui.settings.users.os_username') }}</label>
        <input id="new-user-os-username" v-model="form.username" class="fgs-input" spellcheck="false" autocomplete="off" :placeholder="t('gui.settings.users.os_username_placeholder')" data-testid="new-user-os-username" />
        <span class="fgs-hint">{{ t('gui.settings.users.os_username_hint') }}</span>
      </div>
      <div class="fgs-formfield">
        <label for="new-user-name">{{ t('gui.settings.users.name') }}</label>
        <input id="new-user-name" v-model="form.name" class="fgs-input" :placeholder="t('gui.settings.users.name_placeholder')" data-testid="new-user-name" />
      </div>
      <div class="fgs-formfield">
        <label for="new-user-email">{{ form.auth_source === 'os' ? t('gui.settings.users.email_optional') : t('gui.settings.users.email') }}</label>
        <input id="new-user-email" v-model="form.email" type="email" class="fgs-input" placeholder="name@example.com" data-testid="new-user-email" />
      </div>
      <div v-if="form.auth_source !== 'os'" class="fgs-formfield">
        <span class="label">{{ t('gui.settings.users.start') }}</span>
        <div class="fgs-chips">
          <button type="button" class="fgs-chip" :class="{ on: form.start === 'invite' }" data-start="invite" @click="form.start = 'invite'"><SettingsIcon name="mail" size="sm" />{{ t('gui.settings.users.start_invite') }}</button>
          <button type="button" class="fgs-chip" :class="{ on: form.start === 'password' }" data-start="password" @click="form.start = 'password'"><SettingsIcon name="pw" size="sm" />{{ t('gui.settings.users.start_password') }}</button>
        </div>
      </div>
      <div class="fgs-formfield">
        <span class="label">{{ t('gui.settings.users.col_permission') }}</span>
        <div class="fgs-chips">
          <button type="button" class="fgs-chip" :class="{ on: !form.is_admin }" data-new-role="user" @click="form.is_admin = false"><SettingsIcon name="user" size="sm" />{{ t('gui.settings.users.regular') }}</button>
          <button type="button" class="fgs-chip" :class="{ on: form.is_admin }" data-new-role="admin" @click="form.is_admin = true"><SettingsIcon name="star" size="sm" />{{ t('gui.settings.users.system_admin') }}</button>
        </div>
        <span v-if="form.is_admin" class="fgs-hint"><SettingsIcon name="shield" size="sm" />{{ t('gui.settings.users.admin_tfa_hint') }}</span>
      </div>
      <p v-if="formError" class="fgs-error" role="alert">{{ formError }}</p>
      <template #footer>
        <div class="fgs-modal-actions">
          <button type="button" class="fgs-btn" @click="createOpen = false">{{ t('gui.common.cancel') }}</button>
          <button type="button" class="fgs-btn pri" :disabled="busy || !createReady" data-testid="user-create-confirm" @click="submitCreate">
            {{ t('gui.settings.users.create_confirm') }}
          </button>
        </div>
      </template>
    </ModalShell>

    <!-- Credentials to deliver (invitation link / temporary password) -->
    <ModalShell :open="!!credential" size="sm" :aria-label="t('gui.settings.users.credential_title')" @close="credential = null">
      <template #header><h2 class="fgs-modal-title">{{ t('gui.settings.users.credential_title') }}</h2></template>
      <template v-if="credential">
        <p class="fgs-muted">{{ credential.invite_path ? t('gui.settings.users.invite_hint', { name: credential.user.username }) : t('gui.settings.users.password_hint', { name: credential.user.username }) }}</p>
        <div ref="credentialValueRef" class="fgs-secret" data-testid="credential-value">{{ credentialValue }}</div>
        <button type="button" class="fgs-link" style="margin-top: 10px" @click="copyCredential"><SettingsIcon name="check" size="sm" />{{ t('gui.settings.users.copy') }}</button>
      </template>
      <template #footer>
        <div class="fgs-modal-actions"><button type="button" class="fgs-btn pri" @click="credential = null">{{ t('gui.common.close') }}</button></div>
      </template>
    </ModalShell>

    <ToastHost :toasts="toasts" :dismiss-label="t('gui.common.close')" placement="top" @dismiss="dismissToast" />
  </SettingsShell>
</template>

<script setup lang="ts">
// Manage › Users (mockup 13; listed under System before): every system user with state, 2FA and last sign-in; filters and summary
// tiles; a detail drawer for system-admin on/off (the last administrator cannot lose it), 2FA
// reset, password reset / new invitation, disable / cancel invitation / enable; and user creation
// by invitation link or temporary password. The server has no mail transport, so the one-time link
// or password is shown here for the administrator to hand over.
//
// (D): only the existing /system/users routes. Workspace is gone from
// this screen — no tile, filter, column, drawer chips or create-time picker — and the create body
// carries no workspace_id (not even an empty one). The server still reports memberships and keeps
// them; nothing here removes one. The disabled "Activity log · Preparing" row is gone as well. The
// last-administrator and self-disable guards stay the server's (409 last_admin /
// cannot_disable_self); the drawer's lock is only a hint.
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import Button from '@/components/ui/Button.vue'
import ErrorState from '@/components/ui/ErrorState.vue'
import LoadingState from '@/components/ui/LoadingState.vue'
import ModalShell from '@/components/ui/ModalShell.vue'
import ToastHost from '@/components/ui/ToastHost.vue'
import { useCurrentUser } from '@/core/auth/currentUser'
import { copyToClipboard } from '@/core/interaction/clipboard'
import SettingsIcon from '../SettingsIcon.vue'
import PhoneList from '../components/PhoneList.vue'
import { usePhoneFrame } from '../components/phoneFrame'
import SettingsShell from '../components/SettingsShell.vue'
import SettingsSubnav from '../components/SettingsSubnav.vue'
import { useSettingsToasts } from '../components/useSettingsToasts'
import { useManageNav } from '../components/manageNav'
import { usePagedList } from '../components/usePagedList'
import type { SettingsIconName } from '../icons'
import {
  SettingsRequestError,
  createSystemUser,
  disableSystemUser,
  enableSystemUser,
  getSystemUser,
  listSystemUsers,
  resendInvite,
  resetPassword,
  resetTfa,
  setSystemAdmin,
} from '../api'
import { downloadCsv, initials, relativeTime, shortDate, toCsv } from '../format'
import { allows, reportsCapabilities, useAccessLists } from '../capabilities'
import type { CreateUserInput, SystemUser, SystemUserDetail, SystemUsersResponse, UserCredentialResult, UserState } from '../types'

/** an OS user signs in with an OS account; an older server sends no auth_source (FlowGate account). */
const isOsUser = (row: SystemUser | null | undefined) => row?.auth_source === 'os'

const { t, te, locale } = useI18n()
const route = useRoute()
const phone = usePhoneFrame() !== null
// Shown under Manage > Users (/settings/manage/users); the old system address redirects here.
const manageNav = useManageNav()
const { user: me } = useCurrentUser()
const accessLists = useAccessLists()

// a current server sends capabilities, and each button follows its own permission ID
// (create / assign_admin / disable / update). An older server sends none: the buttons stay on, as
// before, and the server's own refusal is shown.
const modern = computed(() => reportsCapabilities(me.value))
const can = (action: string) => !modern.value || allows(me.value?.capabilities, action)
const { toasts, pushToast, dismissToast } = useSettingsToasts()

const data = ref<SystemUsersResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const busy = ref(false)

/**
 * GET /system/users. False when it failed: the error is kept (shown above a list already on screen,
 * or instead of the list on first load) and the list on screen is the last one read. Retrying
 * repeats only this GET, never a change.
 */
async function load(): Promise<boolean> {
  loading.value = true
  error.value = null
  try {
    data.value = await listSystemUsers()
    if (selected.value) selected.value = data.value.users.find((u) => u.user_id === selected.value?.user_id) ?? null
    return true
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
    return false
  } finally {
    loading.value = false
  }
}

// ── filters ──
const query = ref('')
const stateFilter = ref<'' | UserState>('')
const adminOnly = ref(false)
const tfaMissingOnly = ref(false)

const stateChips = computed(() => [
  { value: '' as const, label: t('gui.settings.filter_all'), dot: '' },
  { value: 'active' as const, label: t('gui.settings.state.active'), dot: 'fgs-c-ok' },
  { value: 'invited' as const, label: t('gui.settings.state.invited_short'), dot: 'fgs-c-warn' },
  { value: 'disabled' as const, label: t('gui.settings.state.disabled'), dot: 'fgs-c-off' },
])

const users = computed(() => data.value?.users ?? [])
const admins = computed(() => users.value.filter((u) => u.is_admin && u.state !== 'disabled'))

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  return users.value.filter((u) =>
    (!q || `${u.username} ${u.email ?? ''}`.toLowerCase().includes(q))
    && (!stateFilter.value || u.state === stateFilter.value)
    && (!adminOnly.value || u.is_admin)
    && (!tfaMissingOnly.value || (!u.tfa_enabled && u.state !== 'disabled')),
  )
})

// 20 rows a time; a search / filter change goes back to page 1.
const {
  pageItems: usersPage,
  rangeLabel: usersRange,
  hasPrev: usersHasPrev,
  hasNext: usersHasNext,
  prev: usersPrev,
  next: usersNext,
} = usePagedList(filtered, [query, stateFilter, adminOnly, tfaMissingOnly])

function pct(n: number): string {
  const total = data.value?.summary.total ?? 0
  return total ? `${(n / total) * 100}%` : '0%'
}

const tfaPct = computed(() => {
  const s = data.value?.summary
  if (!s) return 0
  const all = s.tfa_enabled + s.tfa_missing
  return all ? Math.round((s.tfa_enabled / all) * 100) : 0
})

const stateDot = (state: UserState) => (state === 'active' ? 'fgs-c-ok' : state === 'invited' ? 'fgs-c-warn' : 'fgs-c-off')
const statePill = (state: UserState) => (state === 'active' ? 'ok' : state === 'invited' ? 'warn' : 'off')

// System › Security links here with #2fa=none.
function applyHash() {
  if (/2fa=none/.test(route.hash)) tfaMissingOnly.value = true
}
watch(() => route.hash, applyHash)

function exportUsers() {
  const csv = toCsv(
    ['name', 'email', 'system_admin', 'state', 'two_factor', 'last_login_at', 'created_at'],
    filtered.value.map((u) => [
      u.username, u.email, u.is_admin ? 'yes' : 'no', u.state, u.tfa_enabled ? 'on' : 'off',
      u.last_login_at, u.created_at,
    ]),
  )
  downloadCsv('users.csv', csv)
}

// ── drawer ──
const selected = ref<SystemUser | null>(null)

// The drawer's teams and final project roles come from GET /system/users/{id} (current servers only).
const detail = ref<SystemUserDetail | null>(null)
const detailLoading = ref(false)
const detailError = ref<string | null>(null)
let detailSeq = 0

async function loadDetail(userId: string | null) {
  const mine = ++detailSeq
  detail.value = null
  detailError.value = null
  if (!userId || !modern.value) {
    detailLoading.value = false
    return
  }
  detailLoading.value = true
  try {
    const answer = await getSystemUser(userId)
    if (mine === detailSeq) detail.value = answer
  } catch (err) {
    if (mine === detailSeq) detailError.value = err instanceof Error ? err.message : String(err)
  } finally {
    if (mine === detailSeq) detailLoading.value = false
  }
}

watch(() => selected.value?.user_id ?? null, (id) => void loadDetail(id))

const workspaceNameOf = (workspaceId: string) => data.value?.workspaces.find((w) => w.workspace_id === workspaceId)?.name ?? ''
const projectNameOf = (projectId: string) => accessLists.projects.value.find((p) => p.project_id === projectId)?.project_name ?? projectId
const roleLabelOf = (role: string | null) => (role && te(`gui.settings.project_roles.${role}`) ? t(`gui.settings.project_roles.${role}`) : t('gui.settings.impact.no_role'))
const sourcesOf = (sources: readonly string[]) =>
  sources.map((s) => (te(`gui.settings.sources.${s}`) ? t(`gui.settings.sources.${s}`) : s)).join(' · ')

function openDrawer(row: SystemUser) {
  selected.value = row
}

function closeDrawer() {
  selected.value = null
}

function isLastAdmin(row: SystemUser): boolean {
  return row.is_admin && row.state !== 'disabled' && admins.value.length <= 1
}

interface Effect { icon: SettingsIconName; text: string; tone?: 'bad' | 'good' | 'warn' }
interface Pending { icon: SettingsIconName; tone: '' | 'warn' | 'danger'; title: string; effects: Effect[]; label: string; run: () => Promise<void> }
const pending = ref<Pending | null>(null)

async function runPending() {
  const task = pending.value
  if (!task) return
  busy.value = true
  try {
    await task.run()
    pending.value = null
  } catch (err) {
    pushToast(err instanceof Error ? err.message : String(err), 'danger')
    // The server refused (4xx, e.g. a workspace Owner cannot be disabled): pressing again gets the same
    // answer, so the confirmation closes and the refusal notice stays. A failure without an answer
    // (network, 5xx) keeps it open for another try.
    const status = err instanceof SettingsRequestError ? err.status : null
    if (status !== null && status >= 400 && status < 500) pending.value = null
  } finally {
    busy.value = false
  }
}

/**
 * Re-read the list after a change. A change is reported done only when this re-read succeeds; when
 * it fails the outcome is unconfirmed: no success notice, a warning instead, the drawer (showing
 * the old state) closes and the re-read error stays above the list.
 */
async function reloadAfterChange(): Promise<boolean> {
  if (await load()) return true
  selected.value = null
  pushToast(t('gui.settings.users.refresh_unconfirmed'), 'warning')
  return false
}

async function refreshWith(row: SystemUser | UserCredentialResult): Promise<boolean> {
  if (!(await reloadAfterChange())) return false
  const id = 'user' in row ? row.user.user_id : row.user_id
  selected.value = data.value?.users.find((u) => u.user_id === id) ?? null
  return true
}

function askAdmin(next: boolean) {
  const row = selected.value
  if (!row) return
  pending.value = {
    icon: 'star',
    tone: '',
    title: `${row.username} → ${next ? t('gui.settings.users.system_admin') : t('gui.settings.users.regular')}`,
    effects: next
      ? [{ icon: 'globe', text: t('gui.settings.users.effect_manage_all') }, { icon: 'shield', text: t('gui.settings.users.admin_tfa_hint'), tone: 'warn' }]
      : [{ icon: 'user', text: t('gui.settings.users.effect_regular') }],
    label: next ? t('gui.settings.users.assign') : t('gui.settings.users.unassign'),
    run: async () => {
      if (await refreshWith(await setSystemAdmin(row.user_id, next))) pushToast(t('gui.settings.users.admin_changed'))
    },
  }
}

function askTfaReset() {
  const row = selected.value
  if (!row) return
  pending.value = {
    icon: 'reset',
    tone: 'warn',
    title: `${row.username} · ${t('gui.settings.users.tfa_reset')}`,
    effects: [
      { icon: 'x', text: t('gui.settings.users.effect_tfa_deleted'), tone: 'bad' },
      { icon: 'shield', text: t('gui.settings.users.effect_tfa_again'), tone: 'warn' },
    ],
    label: t('gui.settings.users.reset'),
    run: async () => {
      if (await refreshWith(await resetTfa(row.user_id))) pushToast(t('gui.settings.users.tfa_reset_done'))
    },
  }
}

function askDisable() {
  const row = selected.value
  if (!row) return
  const invite = row.state === 'invited'
  pending.value = {
    icon: 'power',
    tone: 'danger',
    title: `${row.username} · ${invite ? t('gui.settings.users.cancel_invite') : t('gui.settings.users.disable')}`,
    effects: [
      { icon: 'lock', text: t('gui.settings.users.effect_login_blocked'), tone: 'bad' },
      { icon: 'logout', text: t('gui.settings.users.effect_sessions_end'), tone: 'bad' },
      { icon: 'check', text: t('gui.settings.users.effect_data_kept'), tone: 'good' },
    ],
    label: invite ? t('gui.settings.users.cancel_invite') : t('gui.settings.users.disable'),
    run: async () => {
      if (await refreshWith(await disableSystemUser(row.user_id))) pushToast(t('gui.settings.users.disabled_done'))
    },
  }
}

function askPassword() {
  const row = selected.value
  if (!row) return
  pending.value = {
    icon: 'pw',
    tone: 'warn',
    title: `${row.username} · ${t('gui.settings.users.reset_password')}`,
    effects: [
      { icon: 'key', text: t('gui.settings.users.effect_temp_password') },
      { icon: 'logout', text: t('gui.settings.users.effect_sessions_end'), tone: 'bad' },
    ],
    label: t('gui.settings.users.reset'),
    run: async () => {
      const result = await resetPassword(row.user_id)
      credential.value = result
      await refreshWith(result)
    },
  }
}

async function enable() {
  const row = selected.value
  if (!row) return
  busy.value = true
  try {
    if (await refreshWith(await enableSystemUser(row.user_id))) pushToast(t('gui.settings.users.enabled_done'))
  } catch (err) {
    pushToast(err instanceof Error ? err.message : String(err), 'danger')
  } finally {
    busy.value = false
  }
}

async function resend() {
  const row = selected.value
  if (!row) return
  busy.value = true
  try {
    const result = await resendInvite(row.user_id)
    credential.value = result
    await refreshWith(result)
  } catch (err) {
    pushToast(err instanceof Error ? err.message : String(err), 'danger')
  } finally {
    busy.value = false
  }
}

// ── create ──
const createOpen = ref(false)
const formError = ref<string | null>(null)
const form = reactive<CreateUserInput>({ name: '', email: '', start: 'invite', is_admin: false, auth_source: 'local', username: '' })

// A FlowGate account needs a name and an email; an OS user needs a name and the OS account name (email optional).
const createReady = computed(() =>
  form.auth_source === 'os'
    ? Boolean(form.name.trim() && (form.username ?? '').trim())
    : Boolean(form.name.trim() && form.email.trim()),
)

function openCreate() {
  Object.assign(form, { name: '', email: '', start: 'invite', is_admin: false, auth_source: 'local', username: '' })
  formError.value = null
  createOpen.value = true
}

async function submitCreate() {
  busy.value = true
  formError.value = null
  try {
    const os = form.auth_source === 'os'
    const result = await createSystemUser(
      os
        ? { name: form.name.trim(), email: form.email.trim(), start: form.start, is_admin: form.is_admin, auth_source: 'os', username: (form.username ?? '').trim() }
        : { name: form.name.trim(), email: form.email.trim(), start: form.start, is_admin: form.is_admin },
    )
    createOpen.value = false
    // The invite link / temporary password is shown once whatever the re-read does: it is the
    // server's answer and cannot be fetched again. The "created" notice waits for the re-read.
    // An OS user gets neither, so there is nothing to hand over.
    if (!os) credential.value = result
    if (await reloadAfterChange()) pushToast(t('gui.settings.users.created', { name: result.user.username }))
  } catch (err) {
    formError.value = err instanceof Error ? err.message : String(err)
  } finally {
    busy.value = false
  }
}

// ── credential hand-over ──
const credential = ref<UserCredentialResult | null>(null)
const credentialValueRef = ref<HTMLElement | null>(null)
const credentialValue = computed(() => {
  const value = credential.value
  if (!value) return ''
  return value.invite_path ? `${window.location.origin}${value.invite_path}` : value.temp_password ?? ''
})

async function copyCredential() {
  const surface = credentialValueRef.value?.closest('.ui-modal-surface') as HTMLElement | null
  if (await copyToClipboard(credentialValue.value, surface)) {
    pushToast(t('gui.settings.users.copied'))
  } else {
    pushToast(t('gui.settings.users.copy_failed'), 'warning')
  }
}

onMounted(async () => {
  applyHash()
  await load()
  if (route.query.create === '1') openCreate()
})
</script>

<style scoped src="./systemUsersView.css"></style>
