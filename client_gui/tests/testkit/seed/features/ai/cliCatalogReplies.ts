// apiFake answers for the CLI model catalog and its compose / parse calls, with the command building of the server.
import type { CliModelCatalog, CliModelSelection, CliPresetComposeInput } from '@/features/ai/types'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

export const CLI_CATALOG: CliModelCatalog = {
  claude: {
    versions: ['5.5'], models: ['opus', 'sonnet', 'haiku'], efforts: ['low', 'medium', 'high', 'xhigh'],
    defaults: { version: '5.5', model: 'opus', effort: 'high', executable: 'claude' },
  },
  codex: {
    versions: ['6.2', '6.1'], models: ['luna', 'terra', 'sol', 'astra'], efforts: ['low', 'medium', 'high', 'xhigh'],
    defaults: { version: '6.2', model: 'sol', effort: 'high', executable: 'codex' },
  },
  gemini: {
    versions: ['3.8'], models: ['flash', 'pro'], efforts: ['low', 'medium', 'high'],
    defaults: { version: '3.8', model: 'flash', effort: 'medium', executable: 'agy' },
  },
}

const title = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

/** The server's compose answer, or the 422 field errors it gives for a bad input. */
function compose(input: CliPresetComposeInput) {
  const entry = CLI_CATALOG[input.kind]
  if (!entry) return { error: [{ field: 'kind', reason: 'unsupported_kind' }] }
  const version = input.version ?? entry.defaults.version
  const model = input.model ?? entry.defaults.model
  const effort = input.effort ?? entry.defaults.effort
  const executable = (input.executable ?? '').trim() || entry.defaults.executable
  if (!/^[A-Za-z0-9_./\\][A-Za-z0-9_./\\-]*$/.test(executable)) {
    return { error: [{ field: 'executable', reason: 'invalid_executable' }] }
  }
  // Same rule as the server's _CLI_SELECTION_PATTERN (ai/service.py): alphanumeric first, then [A-Za-z0-9._-], 64 at most.
  const badFormat = (['version', 'model', 'effort'] as const)
    .filter((name) => !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test({ version, model, effort }[name]))
    .map((name) => ({ field: name, reason: 'invalid_format' }))
  if (badFormat.length) return { error: badFormat }
  const minutes = input.timeout_seconds ? Math.ceil(input.timeout_seconds / 60) : 30
  const cli_command = input.kind === 'claude'
    ? `${executable} --model claude-${model}-${version.replace(/\./g, '-')} --effort ${effort} --dangerously-skip-permissions -p -`
    : input.kind === 'codex'
      ? `${executable} --ask-for-approval never --sandbox danger-full-access exec --skip-git-repo-check --json --model gpt-${version}-${model} -c model_reasoning_effort=${effort} -`
      : `${executable} --output-format stream-json --dangerously-skip-permissions --model gemini-${version}-${model}-${effort} --print-timeout ${minutes}m`
  const name = input.kind === 'claude'
    ? `Claude ${title(model)} ${version}`
    : input.kind === 'codex' ? `Codex GPT-${version} ${title(model)}` : `Gemini ${version} ${title(model)}`
  const selection: CliModelSelection = { kind: input.kind, version, model, effort, executable }
  return { result: { cli_command, name, selection } }
}

/** The server's parse answer: the preset a command was built from, or a custom command. */
function parse(command: string, kind?: string) {
  for (const [k, entry] of Object.entries(CLI_CATALOG)) {
    if (kind && kind !== k) continue
    const executable = command.split(' ')[0]
    const minutes = /--print-timeout (\d+)m$/.exec(command)?.[1]
    for (const version of entry.versions) for (const model of entry.models) for (const effort of entry.efforts) {
      const built = compose({ kind: k as CliPresetComposeInput['kind'], version, model, effort, executable, timeout_seconds: minutes ? Number(minutes) * 60 : undefined })
      if (built.result && built.result.cli_command === command) return { kind: k, selection: built.result.selection }
    }
  }
  return { kind: 'custom', selection: null }
}

/** Registers the catalog, compose and parse routes; a compose body the server refuses gets a 422 with its field errors. */
export function cliCatalogReplies(): void {
  apiFake.on('GET /api/v1/ai-settings/cli-model-catalog', apiFake.ok({ catalog: CLI_CATALOG }))
  apiFake.on('POST /api/v1/ai-settings/cli-preset-compose', (request: RecordedRequest) => {
    const built = compose(request.body as CliPresetComposeInput)
    if (built.error) return httpError(422, { detail: 'invalid', errors: built.error })
    return apiFake.ok(built.result)
  })
  apiFake.on('POST /api/v1/ai-settings/cli-preset-parse', (request: RecordedRequest) => {
    const body = request.body as { cli_command: string; kind?: string }
    return apiFake.ok(parse(body.cli_command, body.kind))
  })
}
