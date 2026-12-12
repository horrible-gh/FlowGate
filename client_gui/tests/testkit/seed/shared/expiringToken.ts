// An access token shaped like a JWT whose `exp` claim lies a given number of seconds after a given moment.

/** `now` is in milliseconds (use `clock.now()`); a negative `secondsFromNow` gives a token that has already expired. */
export function expiringToken(secondsFromNow: number, now: number): string {
  const header = btoa(JSON.stringify({ alg: 'HS256', typ: 'JWT' }))
  const exp = Math.floor(now / 1000) + secondsFromNow
  const payload = btoa(JSON.stringify({ sub: 'u1', exp }))
  return `${header}.${payload}.sig`
}
