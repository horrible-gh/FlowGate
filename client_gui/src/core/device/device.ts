import { computed, readonly, ref } from 'vue'

export const DEVICE_KINDS = ['phone-portrait', 'phone-landscape', 'tablet-portrait', 'tablet-landscape', 'desktop'] as const
export type DeviceKind = (typeof DEVICE_KINDS)[number]

/** Shorter screen side (CSS px) below which a touch device is a phone. */
export const PHONE_MAX_SHORT_SIDE = 600

/** The user's choice on a phone or tablet: the mobile screen, or the PC screen (the Designer). */
export type DeviceView = 'mobile' | 'desktop'
export const DEVICE_VIEW_STORAGE_KEY = 'fg_device_view'

const DESKTOP_POINTER_QUERY = '(pointer: fine) and (hover: hover)'
const PORTRAIT_QUERY = '(orientation: portrait)'

export interface DeviceFacts {
  /** The primary input is a mouse or trackpad. */
  readonly desktopPointer: boolean
  readonly screenWidth: number
  readonly screenHeight: number
  readonly portrait: boolean
}

export function detectDevice(facts: DeviceFacts): DeviceKind {
  if (facts.desktopPointer) return 'desktop'
  const size = Math.min(facts.screenWidth, facts.screenHeight) < PHONE_MAX_SHORT_SIDE ? 'phone' : 'tablet'
  return `${size}-${facts.portrait ? 'portrait' : 'landscape'}` as DeviceKind
}

function media(query: string): MediaQueryList | null {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' ? window.matchMedia(query) : null
}

// Screen size and orientation, not the viewport: an on-screen keyboard or a split window must not change the kind.
function readFacts(): DeviceFacts {
  const pointer = media(DESKTOP_POINTER_QUERY)
  const screen = typeof window !== 'undefined' ? window.screen : undefined
  const width = screen?.width || window.innerWidth
  const height = screen?.height || window.innerHeight
  const type = screen?.orientation?.type
  const portrait = type ? type.startsWith('portrait') : (media(PORTRAIT_QUERY)?.matches ?? height >= width)
  return { desktopPointer: pointer ? pointer.matches : true, screenWidth: width, screenHeight: height, portrait }
}

function readView(): DeviceView {
  try {
    return localStorage.getItem(DEVICE_VIEW_STORAGE_KEY) === 'desktop' ? 'desktop' : 'mobile'
  } catch {
    return 'mobile'
  }
}

const detected = ref<DeviceKind>('desktop')
const view = ref<DeviceView>('mobile')
/** What the screen is laid out for: the detected kind, or desktop when a phone or tablet asked for the PC screen. */
const kind = computed<DeviceKind>(() => (view.value === 'desktop' ? 'desktop' : detected.value))

function applyAttribute(): void {
  if (typeof document !== 'undefined') document.documentElement.dataset.device = kind.value
}

function refresh(): void {
  detected.value = detectDevice(readFacts())
  applyAttribute()
}

let installed = false

/** Reads the device once, keeps it current on rotation and input changes, and marks `<html data-device>`. */
export function installDevice(): void {
  if (installed || typeof window === 'undefined') return
  installed = true
  view.value = readView()
  refresh()
  for (const query of [DESKTOP_POINTER_QUERY, PORTRAIT_QUERY]) media(query)?.addEventListener?.('change', refresh)
  window.screen?.orientation?.addEventListener?.('change', refresh)
  window.addEventListener('resize', refresh)
}

export function setDeviceView(next: DeviceView): void {
  view.value = next
  try {
    if (next === 'desktop') localStorage.setItem(DEVICE_VIEW_STORAGE_KEY, next)
    else localStorage.removeItem(DEVICE_VIEW_STORAGE_KEY)
  } catch {
    // The choice still holds for this page.
  }
  applyAttribute()
}

const state = {
  /** The kind the screen is laid out for (`data-device`). */
  kind,
  /** The kind of the device itself, whatever view was chosen. */
  detected: readonly(detected),
  view: readonly(view),
  isDesktop: computed(() => kind.value === 'desktop'),
  isPhone: computed(() => kind.value.startsWith('phone')),
  isTablet: computed(() => kind.value.startsWith('tablet')),
  isPortrait: computed(() => kind.value.endsWith('portrait')),
  /** A phone or tablet, whichever view is shown (where the PC / mobile switch belongs). */
  isTouchDevice: computed(() => detected.value !== 'desktop'),
  setView: setDeviceView,
}

export type DeviceState = typeof state

export function useDevice(): DeviceState {
  installDevice()
  return state
}
