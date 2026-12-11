import { describe, expect, it } from 'vitest'
import { resolveSafeReturnPath } from '@shared/auth'

// resolveSafeReturnPath is the one allow-list gate for the page the sign-in page returns to. It accepts only same-origin
// paths under /app and rejects everything that could turn /login into an open redirect.
describe('resolveSafeReturnPath', () => {
  it('accepts the allow-listed /app prefix', () => {
    expect(resolveSafeReturnPath('/app')).toBe('/app')
    expect(resolveSafeReturnPath('/app/')).toBe('/app/')
    expect(resolveSafeReturnPath('/app/projects?tab=x')).toBe('/app/projects?tab=x')
  })

  it('rejects the removed /main and /settings prefixes', () => {
    expect(resolveSafeReturnPath('/main')).toBeNull()
    expect(resolveSafeReturnPath('/main/')).toBeNull()
    expect(resolveSafeReturnPath('/settings')).toBeNull()
    expect(resolveSafeReturnPath('/settings/projects')).toBeNull()
  })

  it('rejects a missing or empty next', () => {
    expect(resolveSafeReturnPath(null)).toBeNull()
    expect(resolveSafeReturnPath(undefined)).toBeNull()
    expect(resolveSafeReturnPath('')).toBeNull()
  })

  it('rejects protocol-relative and absolute external URLs', () => {
    expect(resolveSafeReturnPath('//evil.example.com/app')).toBeNull()
    expect(resolveSafeReturnPath('https://evil.example.com/app')).toBeNull()
    expect(resolveSafeReturnPath('javascript:alert(1)')).toBeNull()
  })

  it('rejects paths outside the allow-list, including a lookalike prefix', () => {
    expect(resolveSafeReturnPath('/apple')).toBeNull()
    expect(resolveSafeReturnPath('/settingsx')).toBeNull()
    expect(resolveSafeReturnPath('/other')).toBeNull()
  })

  // A raw prefix check would accept all three (they start with "/app/"), but the browser resolves dot segments, including
  // percent-encoded ones, before it navigates, and would land outside /app.
  it('rejects dot-segment traversal out of /app in its literal, backslash and percent-encoded forms', () => {
    expect(resolveSafeReturnPath('/app/../evil')).toBeNull()
    expect(resolveSafeReturnPath('/app/%2e%2e/evil')).toBeNull()
    expect(resolveSafeReturnPath('/app\\..\\evil')).toBeNull()
  })

  it('rejects a dot-segment traversal from /app into the removed /settings', () => {
    expect(resolveSafeReturnPath('/app/../settings')).toBeNull()
  })

  // "/\evil.example.com/app" does not start with "//", but the URL parser reads a leading backslash as a path separator and
  // resolves it to the origin of evil.example.com with the harmless-looking path /app.
  it('rejects a backslash-based cross-origin redirect that the leading double slash check alone would miss', () => {
    expect(resolveSafeReturnPath('/\\evil.example.com/app')).toBeNull()
  })
})
