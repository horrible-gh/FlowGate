import { vi } from 'vitest'

/** Stand-in for the media playback methods unavailable in jsdom. */
export function mediaPlaybackFake(): void {
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
}
