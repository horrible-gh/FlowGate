// Stand-in for the terminal packages, which jsdom cannot run. The vitest config maps both `@xterm/xterm` and
// `@xterm/addon-fit` to this file. It records what the screen wrote and lets a test type and resize.

type Listener<T> = (value: T) => void

/** Every terminal created so far, oldest first. */
export const terminals: Terminal[] = []

export class Terminal {
  cols = 80
  rows = 24
  options: Record<string, unknown>
  element: HTMLElement | null = null
  /** Text written to the screen, in order. */
  written: string[] = []
  focusCount = 0
  disposed = false
  /** true: a `write` stays unfinished (its callback waits) until `finishWrites`. */
  holdWrites = false
  private unfinished: (() => void)[] = []
  addons: unknown[] = []
  private dataListeners: Listener<string>[] = []
  private resizeListeners: Listener<{ cols: number; rows: number }>[] = []

  constructor(options: Record<string, unknown> = {}) {
    this.options = { ...options }
    terminals.push(this)
  }

  loadAddon(addon: { activate?: (terminal: Terminal) => void }): void {
    this.addons.push(addon)
    addon.activate?.(this)
  }

  open(element: HTMLElement): void {
    this.element = element
  }

  attachCustomKeyEventHandler(): void {}

  onData(listener: Listener<string>) {
    this.dataListeners.push(listener)
    return { dispose: () => { this.dataListeners = this.dataListeners.filter((item) => item !== listener) } }
  }

  onResize(listener: Listener<{ cols: number; rows: number }>) {
    this.resizeListeners.push(listener)
    return { dispose: () => { this.resizeListeners = this.resizeListeners.filter((item) => item !== listener) } }
  }

  write(data: string | Uint8Array, callback?: () => void): void {
    this.written.push(typeof data === 'string' ? data : new TextDecoder().decode(data))
    if (!callback) return
    if (this.holdWrites) this.unfinished.push(callback)
    else callback()
  }

  /** xterm.js has parsed everything held back: the write callbacks run. */
  finishWrites(): void {
    this.unfinished.splice(0).forEach((callback) => callback())
  }

  resize(cols: number, rows: number): void {
    this.cols = cols
    this.rows = rows
    this.resizeListeners.forEach((listener) => listener({ cols, rows }))
  }

  focus(): void {
    this.focusCount += 1
  }

  refresh(): void {}
  hasSelection(): boolean { return false }
  getSelection(): string { return '' }
  clearSelection(): void {}

  dispose(): void {
    this.disposed = true
  }

  /** The person types: the screen's input listeners get `data`. */
  type(data: string): void {
    this.dataListeners.forEach((listener) => listener(data))
  }
}

export class FitAddon {
  terminal: Terminal | null = null
  /** How many times the screen asked to fit. */
  fitCalls = 0

  activate(terminal: Terminal): void {
    this.terminal = terminal
  }

  fit(): void {
    this.fitCalls += 1
  }

  proposeDimensions(): { cols: number; rows: number } | undefined {
    return this.terminal ? { cols: this.terminal.cols, rows: this.terminal.rows } : undefined
  }

  dispose(): void {}
}
