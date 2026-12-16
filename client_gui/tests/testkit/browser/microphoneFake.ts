// The browser's microphone and MediaRecorder for the voice specs. While a test runs, `navigator.mediaDevices` and
// `MediaRecorder` on the globals are these fakes, so the real recorder module runs on top of them. `remove` puts the
// browser's own back.

export interface FakeRecorder {
  state: 'inactive' | 'recording'
  stopped: boolean
  ondataavailable: ((event: { data: Blob }) => void) | null
  onstop: (() => void) | null
  start(timeslice?: number): void
  stop(): void
}

export interface MicrophoneFake {
  /** Every recorder created, in the order the page created them. */
  recorders: FakeRecorder[]
  /** The next microphone request fails with an error of this name (NotAllowedError, NotFoundError, …). */
  failNext(name: string): void
  /** The next microphone request waits until the returned `release` is called. */
  holdNext(): { release(): void }
  /** Puts the browser's own microphone and recorder back. */
  remove(): void
}

export function installMicrophone(): MicrophoneFake {
  const recorders: FakeRecorder[] = []
  let failure: string | null = null
  let held: Promise<void> | null = null
  const stream = { getTracks: () => [{ stop: () => undefined }] }

  class FakeMediaRecorder implements FakeRecorder {
    state: 'inactive' | 'recording' = 'inactive'
    stopped = false
    ondataavailable: ((event: { data: Blob }) => void) | null = null
    onstop: (() => void) | null = null
    static isTypeSupported(): boolean {
      return false
    }
    constructor() {
      recorders.push(this)
    }
    start(): void {
      this.state = 'recording'
    }
    stop(): void {
      this.state = 'inactive'
      this.stopped = true
      this.ondataavailable?.({ data: new Blob(['voice'], { type: 'audio/webm' }) })
      this.onstop?.()
    }
  }

  const getUserMedia = async (): Promise<typeof stream> => {
    if (failure) {
      const name = failure
      failure = null
      throw Object.assign(new Error(name), { name })
    }
    const gate = held
    held = null
    if (gate) await gate
    return stream
  }

  const globals = globalThis as unknown as { MediaRecorder?: unknown }
  const previousRecorder = globals.MediaRecorder
  const previousDevices = Object.getOwnPropertyDescriptor(navigator, 'mediaDevices')
  Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, writable: true, value: FakeMediaRecorder })
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: { getUserMedia } })

  return {
    recorders,
    failNext(name) {
      failure = name
    },
    holdNext() {
      let open!: () => void
      held = new Promise<void>((resolve) => { open = resolve })
      return { release: () => open() }
    },
    remove() {
      if (previousRecorder === undefined) delete globals.MediaRecorder
      else Object.defineProperty(globalThis, 'MediaRecorder', { configurable: true, writable: true, value: previousRecorder })
      if (previousDevices) Object.defineProperty(navigator, 'mediaDevices', previousDevices)
      else delete (navigator as unknown as { mediaDevices?: unknown }).mediaDevices
    },
  }
}
