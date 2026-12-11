import { isAxiosError } from 'axios'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { businessUnauthorized, getRequest, postRequest } from '@shared/api'
import { forgetSignInMethod, rememberSignInMethod, resolveSafeReturnPath } from '@shared/auth'

// the sign-in state machine moved here from v0.1's
// client/src/login/stores/auth.ts with the same steps, API calls and token storage. The only
// change is where a successful sign-in lands: /app, or an allow-listed `next`.

export type AuthState =
  | 'IDLE'
  | 'SUBMITTING'
  | 'TOTP_INPUT'
  | 'TOTP_SUBMITTING'
  | 'TOTP_SETUP'
  | 'TOTP_SETUP_SUBMITTING'
  | 'INVITE'
  | 'INVITE_SUBMITTING'
  | 'BACKUP_CODE_INPUT'
  | 'BACKUP_CODE_SUBMITTING'
  | 'PW_CHANGE_REQUIRED'
  /** `/login?password_change=required` reopened: the server is asked whether the session still needs the change. */
  | 'PW_CHANGE_CHECKING'
  | 'LOCKED'
  | 'SUCCESS'
  | 'ERROR'

export interface LoginCredentials {
  username: string
  password: string
  remember_me: boolean
}

/** Which sign-in the form sends: a FlowGate password (/auth/login) or an OS account (/auth/os-login). */
export type LoginMode = 'local' | 'os'

/** GET /auth/login-options (no sign-in needed). */
interface LoginOptions {
  os_login?: boolean
  /** F143: the install wizard's administrator could not be created (see the server log). */
  admin_setup_failed?: boolean
}

interface UserProfile {
  user_id: string
  username: string
  email: string
  first_login_required?: boolean
}

interface TokenResponse {
  access_token: string
  refresh_token: string
  token_type: string
  /** The server sends it beside the tokens; `user.first_login_required` is only a fallback. */
  first_login_required?: boolean
  user: UserProfile
}

interface LoginResponse {
  totp_required?: boolean
  /** the 2FA policy covers this user and the grace period is over. */
  totp_setup_required?: boolean
  temp_token?: string
  access_token?: string
  refresh_token?: string
  token_type?: string
  first_login_required?: boolean
  user?: UserProfile
  pw_change_required?: boolean
}

export interface TotpSetupInfo {
  secret: string
  qr_uri: string
  backup_codes: string[]
  /** Carries the pending enrolment; the code is confirmed with this token. */
  temp_token: string
}

export interface InviteInfo {
  username: string
  email: string | null
}

interface ErrorPayload {
  detail?: string | { code?: string; locked_until?: string }
}

/** Sign-in attempts before the server locks the account (shown as "n/5"). */
export const MAX_LOGIN_ATTEMPTS = 5

/** Where a signed-in user lands when there is no allow-listed `next`. */
export const DEFAULT_LANDING = '/app'

/** `/login?password_change=required`: /app sends a session still on an issued password back to the change step. */
const passwordChangeSessionToken = (): string | null =>
  typeof window !== 'undefined' && new URLSearchParams(window.location.search).get('password_change') === 'required'
    ? sessionStorage.getItem('fg_access_token')
    : null

const unwrapResponseData = <T>(payload: T | { data: T }): T => {
  if (payload && typeof payload === 'object' && 'data' in payload) {
    return payload.data
  }
  return payload
}

const getErrorPayload = (error: unknown): ErrorPayload | undefined => {
  if (!isAxiosError<ErrorPayload>(error)) {
    return undefined
  }
  return error.response?.data
}

const getErrorStatus = (error: unknown): number | undefined => {
  if (!isAxiosError(error)) {
    return undefined
  }
  return error.response?.status
}

const getErrorDetail = (error: unknown): string => {
  if (!isAxiosError<ErrorPayload>(error)) {
    return 'network'
  }
  const detail = error.response?.data?.detail
  return typeof detail === 'string' && detail ? detail : 'network'
}

export const authRedirect = {
  /** Landing after sign-in: an allow-listed `next` return path, otherwise /app. */
  target: (): string => {
    const next =
      typeof window !== 'undefined'
        ? resolveSafeReturnPath(new URLSearchParams(window.location.search).get('next'))
        : null
    return next ?? DEFAULT_LANDING
  },
  toDashboard: () => {
    window.location.replace(authRedirect.target())
  },
}

export const useAuthStore = defineStore('auth', () => {
  const resumedToken = passwordChangeSessionToken()
  if (resumedToken) window.__accessToken__ = resumedToken
  const state = ref<AuthState>(resumedToken ? 'PW_CHANGE_CHECKING' : 'IDLE')
  const error = ref<string | null>(null)
  const tempToken = ref<string | null>(null)
  const lockedUntil = ref<string | null>(null)
  const user = ref<UserProfile | null>(null)
  const isInitialChange = ref(false)
  const rememberMe = ref(false)
  // Shown sign-in failures ("n/5"), kept per sign-in method: an OS account and a FlowGate account are different
  // accounts with their own server-side lock counters, so failures of one must not show on the other.
  const failedCounts = ref<Record<LoginMode, number>>({ local: 0, os: 0 })
  const passwordChangeLoading = ref(false)
  const totpSetup = ref<TotpSetupInfo | null>(null)
  const invite = ref<InviteInfo | null>(null)
  const inviteToken = ref<string | null>(null)
  const notice = ref<string | null>(null)
  const loginMode = ref<LoginMode>('local')
  /** null while GET /auth/login-options is out; false when the server says no or the read failed. */
  const osLoginAvailable = ref<boolean | null>(null)
  const adminSetupFailed = ref(false)
  /** Failures of the method the form is on now. */
  const failedCount = computed<number>({
    get: () => failedCounts.value[loginMode.value],
    set: (value) => {
      failedCounts.value[loginMode.value] = value
    },
  })

  const isBusy = computed(() =>
    ['SUBMITTING', 'TOTP_SUBMITTING', 'BACKUP_CODE_SUBMITTING', 'TOTP_SETUP_SUBMITTING', 'INVITE_SUBMITTING'].includes(
      state.value,
    ),
  )

  function clearRefreshTokens() {
    localStorage.removeItem('fg_refresh_token')
    sessionStorage.removeItem('fg_refresh_token')
    forgetSignInMethod()
  }

  function setAccessToken(token: string) {
    window.__accessToken__ = token
    sessionStorage.setItem('fg_access_token', token)
  }

  function clearAccessToken() {
    sessionStorage.removeItem('fg_access_token')
    delete window.__accessToken__
  }

  function storeRefreshToken(token: string) {
    clearRefreshTokens()
    if (rememberMe.value) {
      localStorage.setItem('fg_refresh_token', token)
      return
    }
    sessionStorage.setItem('fg_refresh_token', token)
  }

  function handleTokenResponse(data: TokenResponse) {
    setAccessToken(data.access_token)
    storeRefreshToken(data.refresh_token)
    // The app hides the password change for an OS user even when /auth/me has no `auth_source`.
    rememberSignInMethod(loginMode.value, rememberMe.value)
    user.value = data.user
  }

  function enterLocked(caughtError: unknown) {
    const detail = getErrorPayload(caughtError)?.detail
    lockedUntil.value = typeof detail === 'object' ? detail?.locked_until ?? null : null
    state.value = 'LOCKED'
  }

  async function completeLogin(data: TokenResponse, requirePasswordChange?: boolean) {
    handleTokenResponse(data)

    // Permission info for the first screen after sign-in (B005).
    try {
      const meResponse = await getRequest<{
        user_id: string
        username: string
        email: string
        is_admin: boolean
        first_login_required: boolean
        roles: string[]
      }>('/auth/me')
      const meData = unwrapResponseData(meResponse.data)
      window.__userPermissions__ = {
        is_admin: meData.is_admin,
        roles: meData.roles,
      }
    } catch {
      window.__userPermissions__ = {
        is_admin: false,
        roles: [],
      }
    }

    const firstLogin = data.first_login_required ?? data.user.first_login_required ?? false
    if (requirePasswordChange || firstLogin) {
      isInitialChange.value = firstLogin
      state.value = 'PW_CHANGE_REQUIRED'
      return
    }
    state.value = 'SUCCESS'
    authRedirect.toDashboard()
  }

  // v02test.0090 (OS sign-in): the server says whether OS authentication (Linux PAM / Windows
  // LogonUser) can be used. Anything but an explicit true — including a failed read or an older
  // server without the route — leaves the OS button off.
  async function loadLoginOptions() {
    try {
      const response = await getRequest<LoginOptions | { data: LoginOptions }>('/auth/login-options')
      const options = unwrapResponseData(response.data)
      osLoginAvailable.value = options?.os_login === true
      adminSetupFailed.value = options?.admin_setup_failed === true
    } catch {
      osLoginAvailable.value = false
    }
    if (!osLoginAvailable.value && loginMode.value === 'os') loginMode.value = 'local'
  }

  function setLoginMode(mode: LoginMode) {
    if (mode === 'os' && osLoginAvailable.value !== true) return
    loginMode.value = mode
    error.value = null
    notice.value = null
    if (state.value === 'ERROR') state.value = 'IDLE'
  }

  async function login(credentials: LoginCredentials) {
    const mode = loginMode.value
    // OS sign-in is not sent once the server said it cannot be used (503 os_login_unavailable).
    if (mode === 'os' && osLoginAvailable.value !== true) return
    state.value = 'SUBMITTING'
    error.value = null
    notice.value = null
    rememberMe.value = credentials.remember_me

    try {
      // An OS account goes to /auth/os-login with only the account name and password; the answer has
      // the same shape as /auth/login, so the TOTP / enrolment / token steps below are shared.
      const response =
        mode === 'os'
          ? await postRequest<LoginResponse | { data: LoginResponse }>('/auth/os-login', {
              username: credentials.username,
              password: credentials.password,
            })
          : await postRequest<LoginResponse | { data: LoginResponse }>('/auth/login', credentials)
      const data = unwrapResponseData(response.data)

      if (data.totp_required && data.temp_token) {
        tempToken.value = data.temp_token
        state.value = 'TOTP_INPUT'
        return
      }

      if (data.totp_setup_required && data.temp_token) {
        tempToken.value = data.temp_token
        totpSetup.value = null
        state.value = 'TOTP_SETUP'
        return
      }

      if (data.access_token && data.refresh_token && data.user && data.token_type) {
        await completeLogin(
          {
            access_token: data.access_token,
            refresh_token: data.refresh_token,
            token_type: data.token_type,
            first_login_required: data.first_login_required,
            user: data.user,
          },
          data.pw_change_required,
        )
        return
      }

      throw new Error('Unexpected login response')
    } catch (caughtError: unknown) {
      failedCounts.value[mode] = Math.min(failedCounts.value[mode] + 1, MAX_LOGIN_ATTEMPTS)
      if (getErrorStatus(caughtError) === 423) {
        enterLocked(caughtError)
        return
      }
      error.value = getErrorDetail(caughtError)
      // 503 os_login_unavailable: the server turned OS authentication off since the page opened.
      if (error.value === 'os_login_unavailable') osLoginAvailable.value = false
      state.value = 'ERROR'
    }
  }

  async function verifyTotp(code: string) {
    state.value = 'TOTP_SUBMITTING'
    error.value = null

    try {
      const response = await postRequest<TokenResponse | { data: TokenResponse }>(
        '/auth/totp',
        { temp_token: tempToken.value, code },
        businessUnauthorized(true),
      )
      await completeLogin(unwrapResponseData(response.data))
    } catch (caughtError: unknown) {
      if (getErrorStatus(caughtError) === 423) {
        enterLocked(caughtError)
        return
      }
      if (getErrorDetail(caughtError) === 'token_expired') {
        tempToken.value = null
        error.value = 'code_expired'
        state.value = 'IDLE'
        return
      }
      error.value = getErrorDetail(caughtError)
      state.value = 'TOTP_INPUT'
    }
  }

  async function verifyBackupCode(backupCode: string) {
    state.value = 'BACKUP_CODE_SUBMITTING'
    error.value = null

    try {
      const response = await postRequest<TokenResponse | { data: TokenResponse }>(
        '/auth/totp/backup',
        { temp_token: tempToken.value, backup_code: backupCode },
        businessUnauthorized(true),
      )
      await completeLogin(unwrapResponseData(response.data))
    } catch (caughtError: unknown) {
      if (getErrorStatus(caughtError) === 423) {
        enterLocked(caughtError)
        return
      }
      if (getErrorDetail(caughtError) === 'token_expired') {
        tempToken.value = null
        error.value = 'code_expired'
        state.value = 'IDLE'
        return
      }
      error.value = getErrorDetail(caughtError)
      state.value = 'BACKUP_CODE_INPUT'
    }
  }

  // flowgate.v02.0020 ("시스템" › "보안"): enrolment the 2FA policy requires before sign-in.
  async function startTotpSetup() {
    state.value = 'TOTP_SETUP_SUBMITTING'
    error.value = null
    try {
      const response = await postRequest<TotpSetupInfo | { data: TotpSetupInfo }>(
        '/auth/totp/enroll',
        { temp_token: tempToken.value },
        businessUnauthorized(true),
      )
      const setup = unwrapResponseData(response.data)
      // Nothing is saved until the code is confirmed: leaving this step leaves the user
      // unenrolled, and the next sign-in starts the enrolment again with a new key.
      tempToken.value = setup.temp_token
      totpSetup.value = setup
      state.value = 'TOTP_SETUP'
    } catch (caughtError: unknown) {
      if (getErrorDetail(caughtError) === 'token_expired') {
        tempToken.value = null
        error.value = 'code_expired'
        state.value = 'IDLE'
        return
      }
      error.value = getErrorDetail(caughtError)
      state.value = 'TOTP_SETUP'
    }
  }

  async function confirmTotpSetup(code: string) {
    state.value = 'TOTP_SETUP_SUBMITTING'
    error.value = null
    try {
      const response = await postRequest<TokenResponse | { data: TokenResponse }>(
        '/auth/totp',
        { temp_token: tempToken.value, code },
        businessUnauthorized(true),
      )
      totpSetup.value = null
      await completeLogin(unwrapResponseData(response.data))
    } catch (caughtError: unknown) {
      if (getErrorStatus(caughtError) === 423) {
        enterLocked(caughtError)
        return
      }
      if (getErrorDetail(caughtError) === 'token_expired') {
        // The pending enrolment expired unsaved; signing in again starts over.
        tempToken.value = null
        totpSetup.value = null
        error.value = 'code_expired'
        state.value = 'IDLE'
        return
      }
      error.value = getErrorDetail(caughtError)
      state.value = 'TOTP_SETUP'
    }
  }

  // flowgate.v02.0020 ("시스템" › "사용자" › "초대"): /login?invite=<token>.
  async function openInvite(token: string) {
    inviteToken.value = token
    invite.value = null
    error.value = null
    state.value = 'INVITE_SUBMITTING'
    try {
      const response = await getRequest<InviteInfo | { data: InviteInfo }>('/auth/invite', { token })
      invite.value = unwrapResponseData(response.data)
    } catch (caughtError: unknown) {
      error.value = getErrorStatus(caughtError) === 404 ? 'invite_invalid' : getErrorDetail(caughtError)
    }
    state.value = 'INVITE'
  }

  async function acceptInvite(password: string) {
    state.value = 'INVITE_SUBMITTING'
    error.value = null
    try {
      await postRequest('/auth/invite/accept', { token: inviteToken.value, password })
      inviteToken.value = null
      invite.value = null
      notice.value = 'invite_accepted'
      state.value = 'IDLE'
    } catch (caughtError: unknown) {
      const status = getErrorStatus(caughtError)
      error.value = status === 400 ? 'policy_violation' : status === 404 ? 'invite_invalid' : getErrorDetail(caughtError)
      state.value = 'INVITE'
    }
  }

  async function changePassword(payload: { current_password?: string; new_password: string }) {
    error.value = null
    passwordChangeLoading.value = true

    try {
      await postRequest('/auth/password/change', payload)
      state.value = 'SUCCESS'
      authRedirect.toDashboard()
    } catch (caughtError: unknown) {
      error.value = getErrorDetail(caughtError)
    } finally {
      passwordChangeLoading.value = false
    }
  }

  // `/login?password_change=required` reopened (from /app, or a tab left on it): the address and the stored token only
  // say a change was asked once. GET /auth/me (open to a session on an issued password) says whether it still is: then
  // the initial change without the current password; already changed, back to the requested address; a refused session
  // signs in again. Without an answer the change step asks for the current password, which the server takes either way.
  async function resumePasswordChange() {
    try {
      const response = await getRequest<{ first_login_required?: boolean } | { data: { first_login_required?: boolean } }>(
        '/auth/me',
      )
      if (unwrapResponseData(response.data)?.first_login_required === true) {
        isInitialChange.value = true
        state.value = 'PW_CHANGE_REQUIRED'
        return
      }
      state.value = 'SUCCESS'
      authRedirect.toDashboard()
    } catch (caughtError: unknown) {
      const status = getErrorStatus(caughtError)
      if (status === 401 || status === 403) {
        backToIdle()
        return
      }
      isInitialChange.value = false
      state.value = 'PW_CHANGE_REQUIRED'
    }
  }

  function goToBackup() {
    state.value = 'BACKUP_CODE_INPUT'
    error.value = null
  }

  function backToTotp() {
    state.value = 'TOTP_INPUT'
    error.value = null
  }

  function backToIdle() {
    state.value = 'IDLE'
    error.value = null
    tempToken.value = null
    lockedUntil.value = null
    user.value = null
    isInitialChange.value = false
    rememberMe.value = false
    failedCounts.value = { local: 0, os: 0 }
    passwordChangeLoading.value = false
    totpSetup.value = null
    invite.value = null
    inviteToken.value = null
    clearAccessToken()
    clearRefreshTokens()
  }

  if (resumedToken) void resumePasswordChange()

  return {
    state,
    error,
    tempToken,
    lockedUntil,
    user,
    isInitialChange,
    rememberMe,
    failedCount,
    passwordChangeLoading,
    totpSetup,
    invite,
    notice,
    loginMode,
    osLoginAvailable,
    adminSetupFailed,
    isBusy,
    loadLoginOptions,
    setLoginMode,
    login,
    verifyTotp,
    startTotpSetup,
    confirmTotpSetup,
    openInvite,
    acceptInvite,
    verifyBackupCode,
    changePassword,
    goToBackup,
    backToIdle,
    backToTotp,
  }
})
