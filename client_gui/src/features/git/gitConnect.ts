// The requests behind the `Git connection` window (GitConnectWindow.vue): what the window shows, and the test, save and
// repository preparation it asks for. Whoever mounts the window — the panel's `Git` tab, the `Git settings` button —
// owns one of these and says which project it is for and what to read again after a change.
import { computed, onBeforeUnmount, reactive, ref, shallowRef, watch } from 'vue'
import { gitErrorOf } from './api'
import { createHttpGitSource, type GitSource } from './gitSource'
import type {
  GitConfigSave,
  GitConnectBusy,
  GitConnectForm,
  GitConnectInitial,
  GitConnectMessage,
  GitConnectProvider,
  GitConnectTestState,
  GitConnectionTest,
} from './types'

export interface GitConnectOptions {
  projectId: () => string | null
  readOnly: () => boolean
  source?: GitSource
  /** The settings or the repository may have changed on the server: the screen reads them again. */
  changed: () => Promise<void> | void
}

const CONNECT_PROVIDERS: readonly GitConnectProvider[] = ['generic', 'github', 'gitlab', 'gitea', 'gitbucket']
const asProvider = (value: string): GitConnectProvider => CONNECT_PROVIDERS.find((p) => p === value) ?? 'generic'

const toSave = (form: GitConnectForm): GitConfigSave => ({
  repoUrl: form.repoUrl,
  provider: form.provider,
  username: form.username || null,
  // Blank = keep the stored token (never "", which would clear it).
  secret: form.secret || null,
  baseBranch: form.baseBranch,
})

// test-connection answered: both reachable and authenticated, or which of them failed.
function testFailureKey(result: GitConnectionTest): string | null {
  if (result.reachable === true && result.authenticated === true) return null
  if (result.failureCode === 'auth_failed' || result.authenticated === false) return 'gui.git.connect.result.auth_failed'
  if (result.failureCode === 'unreachable' || result.reachable === false) return 'gui.git.connect.result.unreachable'
  return 'gui.git.connect.result.test_failed'
}

// A request that failed outright. Permission, input check and network have their own words;
// the server's text is never shown (it can carry the URL with credentials).
function requestFailureKey(error: unknown, fallback: string): string {
  const err = gitErrorOf(error)
  if (err.status === 403 || err.code === 'forbidden') return 'gui.git.connect.result.forbidden'
  if (err.status === 422 || err.code === 'invalid_request') return 'gui.git.connect.result.invalid_request'
  if (err.network) return 'gui.git.connect.result.network'
  return fallback
}

/** Belongs to the calling component. */
export function useGitConnect(options: GitConnectOptions) {
  const connectOpen = ref(false)
  const connectMinimized = ref(false)
  const connectInitial = shallowRef<GitConnectInitial | null>(null)
  const connectHasStoredSecret = ref(false)
  const connectTestState = shallowRef<GitConnectTestState | null>(null)
  const connectMessage = shallowRef<GitConnectMessage | null>(null)
  // Settings saved but the Base checkout not prepared: the window offers `Retry repository preparation`.
  const connectRetryProvision = ref(false)

  // `Git Connection` runs the existing project Git settings contracts (v0.1 GitSettingsView) through the
  // same GitSource as the panel — a test hands in its own. Order: test-connection → settings save
  // with Git on → provision → the screen reads again. The token typed in the window goes
  // only into those request bodies: it is never kept in this state, an emit or a message.
  let connectSource: GitSource | null = options.source ?? null
  const connectSrc = (): GitSource => (connectSource ??= createHttpGitSource())

  // One request at a time. Opening / closing the window, another project or unmount starts a new
  // generation: a late answer of an older one changes nothing in the window.
  let connectGen = 0
  let connectDisposed = false
  const connectCurrent = (gen: number) => gen === connectGen && !connectDisposed

  // The generation cannot take back a save or provision already sent, so the request itself is
  // held per project until it has run its course — past closing and reopening the window. Until
  // then that project's window shows it running and starts nothing beside it.
  const connectRunning = reactive(new Map<string, GitConnectBusy>())
  const connectSettled = new Map<string, Promise<void>>()
  const connectBusy = computed<GitConnectBusy>(() => connectRunning.get(options.projectId() ?? '') ?? 'idle')

  function holdConnect(projectId: string, busy: GitConnectBusy, task: () => Promise<void>): void {
    connectRunning.set(projectId, busy)
    const settled = task()
      .catch(() => undefined)
      .finally(() => {
        connectRunning.delete(projectId)
        connectSettled.delete(projectId)
      })
    connectSettled.set(projectId, settled)
  }

  function clearConnectFeedback(): void {
    connectTestState.value = null
    connectMessage.value = null
    connectRetryProvision.value = false
  }

  function openConnect(): void {
    const projectId = options.projectId()
    if (options.readOnly() || !projectId) return
    // Already open: brought back as it is — what was typed, a request running, its outcome.
    if (connectOpen.value) {
      connectMinimized.value = false
      return
    }
    const gen = ++connectGen
    clearConnectFeedback()
    connectInitial.value = null
    connectHasStoredSecret.value = false
    connectMinimized.value = false
    connectOpen.value = true
    void loadConnectConfig(projectId, gen)
  }

  // Settings that exist with Git off open the window filled in (never the token: only whether
  // one is stored). A failed read leaves the form empty with a note; Disconnected stays as it is.
  // A request of a closed window still running is waited for, so the form shows what it left.
  async function loadConnectConfig(projectId: string, gen: number): Promise<void> {
    await connectSettled.get(projectId)
    if (!connectCurrent(gen)) return
    try {
      const config = await connectSrc().fetchGitConfig(projectId)
      if (!connectCurrent(gen) || !config.configured) return
      connectInitial.value = {
        repoUrl: config.repoUrl,
        provider: asProvider(config.provider),
        username: config.username ?? '',
        baseBranch: config.baseBranch,
      }
      connectHasStoredSecret.value = config.hasSecret
    } catch {
      if (!connectCurrent(gen)) return
      connectMessage.value = { tone: 'error', messageKey: 'gui.git.connect.result.config_failed' }
    }
  }

  function closeConnect(): void {
    connectGen += 1
    connectOpen.value = false
    connectMinimized.value = false
    clearConnectFeedback()
  }

  // The window let go of a request that may already have changed the settings on the server:
  // the screen still reads them again (same project only).
  function refreshAfterDrop(projectId: string): void {
    if (!connectDisposed && options.projectId() === projectId) void options.changed()
  }

  function stopConnect(message: GitConnectMessage): void {
    connectMessage.value = message
  }

  function onConnectTest(form: GitConnectForm): void {
    const projectId = options.projectId()
    if (!projectId || options.readOnly() || connectRunning.has(projectId)) return
    const gen = ++connectGen
    clearConnectFeedback()
    holdConnect(projectId, 'testing', () => runTest(projectId, gen, form))
  }

  async function runTest(projectId: string, gen: number, form: GitConnectForm): Promise<void> {
    let state: GitConnectTestState
    try {
      const key = testFailureKey(await connectSrc().testGitConnection(projectId, toSave(form)))
      state = key ? { ok: false, messageKey: key } : { ok: true, messageKey: 'gui.git.connect.result.test_ok' }
    } catch (error) {
      state = { ok: false, messageKey: requestFailureKey(error, 'gui.git.connect.result.test_failed') }
    }
    if (!connectCurrent(gen)) return
    connectTestState.value = state
  }

  function onConnectSubmit(form: GitConnectForm): void {
    const projectId = options.projectId()
    if (!projectId || options.readOnly() || connectRunning.has(projectId)) return
    const gen = ++connectGen
    clearConnectFeedback()
    holdConnect(projectId, 'connecting', () => runConnect(projectId, gen, toSave(form)))
  }

  async function runConnect(projectId: string, gen: number, input: GitConfigSave): Promise<void> {
    // 1. The same test as `Connection test`: nothing is saved unless the remote answers and accepts.
    try {
      const key = testFailureKey(await connectSrc().testGitConnection(projectId, input))
      if (!connectCurrent(gen)) return
      if (key) return stopConnect({ tone: 'error', messageKey: key })
    } catch (error) {
      if (!connectCurrent(gen)) return
      return stopConnect({ tone: 'error', messageKey: requestFailureKey(error, 'gui.git.connect.result.test_failed') })
    }

    // 2. Save with Git on — `Connection` is the Git use switch.
    try {
      await connectSrc().saveGitConfig(projectId, input)
    } catch (error) {
      if (!connectCurrent(gen)) return refreshAfterDrop(projectId)
      return stopConnect({ tone: 'error', messageKey: requestFailureKey(error, 'gui.git.connect.result.save_failed') })
    }
    if (!connectCurrent(gen)) return refreshAfterDrop(projectId)

    // 3. Prepare the Base checkout.
    await prepareBase(projectId, gen)
  }

  function onRetryProvision(): void {
    const projectId = options.projectId()
    if (!projectId || options.readOnly() || connectRunning.has(projectId) || !connectRetryProvision.value) return
    const gen = ++connectGen
    clearConnectFeedback()
    holdConnect(projectId, 'provisioning', () => prepareBase(projectId, gen))
  }

  // POST git/provision is decided on `result.status`: only `ok` (mode none = already there
  // included) is done. `failed` (an HTTP 200), git_busy and a failed request leave the settings
  // saved but the connection not complete: the window says so and offers the preparation again,
  // and the provision state and the screen are read again so the screen follows the server.
  async function prepareBase(projectId: string, gen: number): Promise<void> {
    let outcome: 'ok' | 'busy' | 'failed'
    let failureKey = 'gui.git.connect.result.provision_failed'
    try {
      const result = await connectSrc().provisionGit(projectId)
      outcome = result.status === 'ok' ? 'ok' : result.busy ? 'busy' : 'failed'
    } catch (error) {
      const err = gitErrorOf(error)
      outcome = err.code === 'git_busy' ? 'busy' : 'failed'
      if (err.status === 403 || err.code === 'forbidden') failureKey = 'gui.git.connect.result.provision_forbidden'
    }
    if (!connectCurrent(gen)) return refreshAfterDrop(projectId)

    if (outcome === 'ok') {
      // Done: the window closes (dropping the token) and the screen shows what the server now says.
      closeConnect()
      await options.changed()
      return
    }

    const [provision] = await Promise.all([
      connectSrc()
        .fetchGitProvision(projectId)
        .catch(() => null),
      options.changed(),
    ])
    if (!connectCurrent(gen)) return
    stopConnect({ tone: 'error', messageKey: outcome === 'busy' ? 'gui.git.connect.result.provision_busy' : failureKey })
    // Preparing again needs the saved settings with Git on; an unknown state still offers it.
    connectRetryProvision.value = provision?.enabled !== false
  }

  watch(
    () => options.projectId(),
    () => {
      closeConnect()
      connectInitial.value = null
      connectHasStoredSecret.value = false
    },
  )

  onBeforeUnmount(() => { connectDisposed = true })

  /** Everything GitConnectWindow takes, listeners included. */
  const connectWindow = computed(() => ({
    open: connectOpen.value,
    minimized: connectMinimized.value,
    initial: connectInitial.value,
    busy: connectBusy.value,
    testState: connectTestState.value,
    message: connectMessage.value,
    hasStoredSecret: connectHasStoredSecret.value,
    retryProvision: connectRetryProvision.value,
    readOnly: options.readOnly(),
    'onUpdate:minimized': (value: boolean) => { connectMinimized.value = value },
    onTest: onConnectTest,
    onConnect: onConnectSubmit,
    onRetryProvision,
    onCancel: closeConnect,
    onClose: closeConnect,
    onInputChange: clearConnectFeedback,
  }))

  return { connectWindow, openConnect }
}
