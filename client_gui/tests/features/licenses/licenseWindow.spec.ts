import { describe, expect, it } from 'vitest'
import { LICENSE_PROJECT_TAB, closeLicenseWindow, licenseWindowState, openLicenseWindow, selectLicenseTab } from '@/features/licenses/licenseWindow'

describe('openLicenseWindow', () => {
  it('opens one window on the asked tab and raises it again on a second request', () => {
    closeLicenseWindow()
    openLicenseWindow('vosk')
    expect(licenseWindowState.open).toBe(true)
    expect(licenseWindowState.tab).toBe('vosk')
    const seq = licenseWindowState.seq
    openLicenseWindow()
    expect(licenseWindowState.tab).toBe(LICENSE_PROJECT_TAB)
    expect(licenseWindowState.seq).toBe(seq + 1)
    selectLicenseTab('whisper')
    expect(licenseWindowState.tab).toBe('whisper')
    closeLicenseWindow()
    expect(licenseWindowState.open).toBe(false)
  })
})
