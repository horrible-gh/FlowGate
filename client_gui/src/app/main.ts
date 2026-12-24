import axios from 'axios'
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { isNavigationFailure, NavigationFailureType } from 'vue-router'
import i18n from '@shared/i18n'
import router from './router'
import { registerAppMessages } from './i18n'
import './styles/theme.css'
import App from './App.vue'
import StartupLoadingView from './views/StartupLoadingView.vue'
import { ensureValidAccessToken, getBaseUrl, getRequest, isAuthRejection, startTokenAutoRefresh, flushPendingRunStartReports, flushPendingTreeReports } from '@shared/api'
import { resolveSafeReturnPath } from '@shared/auth'
import { connectionLost } from '@shared/connectionStatus'
import { onForbidden } from '@shared/permissions/forbidden'
import { loadCurrentUser, setCurrentUser } from '@/core/auth/currentUser'
import { installDevice } from '@/core/device'
import { startFlowAttachmentOperations } from '@/features/flowAttachments/operations'

// Mirrors client/src/main/main.ts's bootstrap exactly (auth reuse, not a
// second policy): recover the access token for an F5 refresh, rotate it up-front if
// it is near/already expired, and validate it once against the server before the
// router guard makes its first decision.
const getStoredAccessToken = (): string | null =>
  window.__accessToken__ || sessionStorage.getItem('fg_access_token') || null

// B2: background re-ask of /auth/me after a bootstrap failure without a
// verdict. Stops on success, on a definitive rejection (the 401 interceptor already handles the
// session then) or after CURRENT_USER_RETRY_MAX attempts.
const CURRENT_USER_RETRY_MAX = 6
const CURRENT_USER_RETRY_BASE_MS = 2_000
const CURRENT_USER_RETRY_MAX_DELAY_MS = 30_000

// A session still on an issued password goes back to the sign-in page's change step, keeping the whole address (query
// and hash, e.g. Manage > Users' `#2fa=none` filter) as `next`, through the same allow-list as every other return path.
function passwordChangeUrl(): string {
  const { pathname, search, hash } = window.location
  const next = resolveSafeReturnPath(`${pathname}${search}${hash}`)
  return `/login?password_change=required${next ? `&next=${encodeURIComponent(next)}` : ''}`
}

// The server's refusal for such a session on every route but the change, /auth/me and logout (its access boundary).
const PASSWORD_CHANGE_REQUIRED = 'password_change_required'

// Bootstrap, re-ask and refusal listener may each find it: the page leaves once.
let leavingForPasswordChange = false
function leaveForPasswordChange(): void {
  if (leavingForPasswordChange) return
  leavingForPasswordChange = true
  window.location.replace(passwordChangeUrl())
}

// One GET /auth/me: loadCurrentUser() keeps who is signed in, and the twin getRequest joins that in-flight call to read
// first_login_required, which the current user state does not keep. Rejects as loadCurrentUser() does.
async function askCurrentUser(): Promise<boolean> {
  const signedIn = loadCurrentUser()
  const firstLogin = getRequest<{ first_login_required?: boolean }>('/auth/me').then(
    (response) => response.data?.first_login_required === true,
    () => false,
  )
  await signedIn
  return firstLogin
}

// The connection gate opens only on /auth/connection-check, which the server refuses for a session on an issued
// password; /auth/me, which it still answers, is read past the gate.
type PastGateAnswer = 'first_login' | 'signed_in' | 'no_answer'
async function askPastConnectionGate(): Promise<PastGateAnswer> {
  try {
    const { data } = await axios.get<{ first_login_required?: boolean }>(`${getBaseUrl()}/auth/me`, {
      timeout: 5000,
      headers: { Authorization: `Bearer ${getStoredAccessToken() ?? ''}` },
    })
    return data?.first_login_required === true ? 'first_login' : 'signed_in'
  } catch {
    return 'no_answer'
  }
}

async function reaskCurrentUser(): Promise<boolean> {
  if (connectionLost.value && (await askPastConnectionGate()) === 'first_login') return true
  return askCurrentUser()
}

// Once the re-asks ran out nothing else asks /auth/me, so it is read here until the server answers it.
function watchPastConnectionGate(): void {
  setTimeout(() => {
    void askPastConnectionGate().then((answer) => {
      if (answer === 'first_login') leaveForPasswordChange()
      else if (answer === 'no_answer') watchPastConnectionGate()
    })
  }, CURRENT_USER_RETRY_MAX_DELAY_MS)
}

function retryCurrentUser(attempt: number): void {
  const delay = Math.min(CURRENT_USER_RETRY_BASE_MS * 2 ** attempt, CURRENT_USER_RETRY_MAX_DELAY_MS)
  setTimeout(() => {
    reaskCurrentUser().then(
      (firstLogin) => {
        if (firstLogin) leaveForPasswordChange()
      },
      (error) => {
        if (isAuthRejection(error)) return
        if (attempt + 1 < CURRENT_USER_RETRY_MAX) retryCurrentUser(attempt + 1)
        else watchPastConnectionGate()
      },
    )
  }, delay)
}

async function initializeApp() {
  installDevice()
  registerAppMessages(i18n)
  // the Flow attachment work manager listens for the end of the session from here, once.
  startFlowAttachmentOperations()

  // (D, V03): until /auth/me answers, the start screen shows
  // only a neutral loading state. The router is not installed yet, so no route — and no
  // settings view, project picker or system/project request — exists before the answer.
  let startup: ReturnType<typeof createApp> | null = null
  const token = getStoredAccessToken()
  if (token) {
    window.__accessToken__ = token
    sessionStorage.setItem('fg_access_token', token)

    // Backstop: any request refused with password_change_required also sends the page to the change step.
    onForbidden((event) => {
      if (event.detail === PASSWORD_CHANGE_REQUIRED) leaveForPasswordChange()
    })

    startup = createApp(StartupLoadingView, { label: i18n.global.t('gui.common.loading') })
    startup.mount('#app')

    await ensureValidAccessToken()

    try {
      // The /auth/me validation request also tells the Topbar who is signed in.
      if (await askCurrentUser()) {
        leaveForPasswordChange()
        return
      }
      void flushPendingTreeReports()
      void flushPendingRunStartReports()
      startTokenAutoRefresh()
    } catch (error) {
      if (isAuthRejection(error)) {
        // Token is invalid/expired — clear it so the router guard sends us to /login.
        setCurrentUser(null)
        sessionStorage.removeItem('fg_access_token')
        delete window.__accessToken__
      } else {
        // B2: /auth/me never got a verdict (F5 while the server restarts, a
        // network drop, a 5xx). That says nothing about the session, so the tokens stay and the
        // app opens; who is signed in is asked again in the background until the server answers.
        startTokenAutoRefresh()
        retryCurrentUser(0)
      }
    }
  }

  const app = createApp(App)
  app.use(createPinia())
  app.use(i18n)
  app.use(router)

  // Wait for the router (and its auth guard) to resolve before mounting, so an
  // unauthenticated deep-link never flashes the placeholder before redirecting.
  try {
    await router.isReady()
  } catch (error) {
    // Logged out: the auth guard has already handed the browser to /login (full-page
    // redirect in flight) and aborted this initial navigation, so isReady() rejects with
    // an `aborted` NavigationFailure. Nothing to mount — don't let it surface as an
    // "Uncaught (in promise) Error" in the console on every logged-out /app visit.
    // The startup loading state stays up while the browser leaves for /login.
    if (isNavigationFailure(error, NavigationFailureType.aborted)) return
    startup?.unmount()
    throw error
  }

  startup?.unmount()
  app.mount('#app')
}

initializeApp()
