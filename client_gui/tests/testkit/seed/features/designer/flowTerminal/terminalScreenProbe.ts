// Test-side handles on the screen's xterm stand-in: how its fit add-on measures, and what the screen asks xterm.js to do.
import { FitAddon, type Terminal } from '@testkit/modules/xterm'

export function fitAddonOf(term: Terminal): FitAddon {
  const addon = term.addons.find((item): item is FitAddon => item instanceof FitAddon)
  if (!addon) throw new Error('terminalScreenProbe: the screen has no fit add-on')
  return addon
}

/** Makes the screen's next fits measure `size`, as a real measure of the screen's box would. */
export function fitsTo(term: Terminal, size: { cols: number; rows: number }): void {
  const addon = fitAddonOf(term)
  addon.fit = () => {
    addon.fitCalls += 1
    term.resize(size.cols, size.rows)
  }
}

export interface ScreenProbe {
  /** The `immediate` flag of each scroll-area sync, in order. */
  synced: unknown[]
  /** The (start, end) of each redraw, in order. */
  refreshed: [number, number][]
  reset: () => void
  /** Removes the scroll-area handle, as an xterm.js without one looks. */
  dropScrollArea: () => void
}

/** Records the scroll-area sync and the row redraw the window asks of xterm.js when its screen is shown again. */
export function probeScreen(term: Terminal): ScreenProbe {
  const probe: ScreenProbe = {
    synced: [],
    refreshed: [],
    reset: () => {
      probe.synced.length = 0
      probe.refreshed.length = 0
    },
    dropScrollArea: () => {
      Object.assign(term, { _core: undefined })
    },
  }
  Object.assign(term, {
    _core: { viewport: { syncScrollArea: (immediate?: boolean) => { probe.synced.push(immediate) } } },
  })
  term.refresh = (start = -1, end = -1) => {
    probe.refreshed.push([start, end])
  }
  return probe
}
