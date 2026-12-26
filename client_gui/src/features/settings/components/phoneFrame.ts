import { inject, onBeforeUnmount, provide, shallowRef, watch, type InjectionKey, type ShallowRef } from 'vue'

// The settings screens on the phone (app/mobile More › Settings). The phone draws the title and the way back, so
// SettingsShell leaves out the navigation on its left, and the screens draw their wide tables as lists
// (./PhoneList.vue). Without this frame — the PC page, the Designer's windows — every screen is as it was.

/** Something a screen opened in its own place: its name is the title, and the way back closes it first. */
export interface PhoneDetail {
  title: () => string
  close: () => void
}

export interface PhoneFrame {
  detail: ShallowRef<PhoneDetail | null>
}

const PHONE_FRAME: InjectionKey<PhoneFrame> = Symbol('settings-phone-frame')

export function providePhoneFrame(): PhoneFrame {
  const frame: PhoneFrame = { detail: shallowRef(null) }
  provide(PHONE_FRAME, frame)
  return frame
}

/** The phone's frame, or null on the PC. */
export function usePhoneFrame(): PhoneFrame | null {
  return inject(PHONE_FRAME, null)
}

/** While `title` answers a name, the phone shows it as the title and its way back calls `close`. */
export function usePhoneDetail(title: () => string | null, close: () => void): void {
  const frame = usePhoneFrame()
  if (!frame) return
  const entry: PhoneDetail = { title: () => title() ?? '', close }
  const drop = () => {
    if (frame.detail.value === entry) frame.detail.value = null
  }
  watch(() => title() !== null, (open) => {
    if (open) frame.detail.value = entry
    else drop()
  }, { immediate: true })
  onBeforeUnmount(drop)
}
