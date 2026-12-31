// Which Agent program the download dialog preselects, and how its size reads.
import type { AgentProgram } from './types'

export interface AgentDevice { os: 'windows' | 'darwin' | 'linux' | null; arch: 'amd64' | 'arm64' | null }

type UaData = { getHighEntropyValues?: (hints: string[]) => Promise<{ architecture?: string; bitness?: string }> }

/** OS and CPU of this device as far as the browser tells; `os` is null for phones, tablets and anything else. */
export async function detectDevice(nav: Navigator = navigator): Promise<AgentDevice> {
  const ua = nav.userAgent
  // iPadOS names itself a Mac: only the touch screen tells it apart.
  const handheld = /Android|iPhone|iPad|iPod|CrOS/.test(ua) || (/Macintosh/.test(ua) && nav.maxTouchPoints > 1)
  const os = handheld ? null
    : /Windows/.test(ua) ? 'windows' : /Macintosh|Mac OS X/.test(ua) ? 'darwin' : /Linux/.test(ua) ? 'linux' : null
  if (!os) return { os: null, arch: null }
  let arch: AgentDevice['arch'] = /aarch64|arm64/i.test(ua) ? 'arm64' : null
  try {
    const hints = await (nav as Navigator & { userAgentData?: UaData }).userAgentData?.getHighEntropyValues?.(['architecture', 'bitness'])
    if (hints?.bitness !== '32') {
      if (hints?.architecture === 'arm') arch = 'arm64'
      else if (hints?.architecture === 'x86') arch = 'amd64'
    }
  } catch { /* the CPU stays unknown */ }
  return { os, arch }
}

/** The offered program for `device`; an unknown CPU is Apple Silicon on macOS and x64 elsewhere. */
export function preferredTarget(programs: readonly AgentProgram[], device: AgentDevice): string {
  const offered = programs.map((program) => program.target)
  const wanted = device.os ? `${device.os}-${device.arch ?? (device.os === 'darwin' ? 'arm64' : 'amd64')}` : ''
  return offered.find((target) => target === wanted)
    ?? offered.find((target) => !!device.os && target.startsWith(`${device.os}-`))
    ?? offered[0] ?? ''
}

export const programSize = (bytes: number): string => `${(bytes / 1024 / 1024).toFixed(1)}MB`
