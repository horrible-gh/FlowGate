// Server answers of the CLI model catalog, command composition and command parsing for the AI connection editor.
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import type { CliModelCatalog, CliModelSelection, CliPresetComposeInput } from '@/features/ai/types'

const CATALOG: CliModelCatalog = {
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

interface FieldReason { field: string; reason: string }
interface Composed { cli_command: string; name: string; selection: CliModelSelection }

const title = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

// The server's composition: the command, the name and the selection, or the fields it refuses.
function compose(input: CliPresetComposeInput): Composed | { errors: FieldReason[] } {
  const entry = CATALOG[input.kind]
  if (!entry) return { errors: [{ field: 'kind', reason: 'unsupported_kind' }] }
  const version = input.version ?? entry.defaults.version
  const model = input.model ?? entry.defaults.model
  const effort = input.effort ?? entry.defaults.effort
  const executable = (input.executable ?? '').trim() || entry.defaults.executable
  if (!/^[A-Za-z0-9_./\\][A-Za-z0-9_./\\-]*$/.test(executable)) {
    return { errors: [{ field: 'executable', reason: 'invalid_executable' }] }
  }
  // Same rule as the server's _CLI_SELECTION_PATTERN: alphanumeric first, then [A-Za-z0-9._-], 64 at most.
  const badFormat = (['version', 'model', 'effort'] as const)
    .filter((name) => !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test({ version, model, effort }[name]))
    .map((name) => ({ field: name, reason: 'invalid_format' }))
  if (badFormat.length) return { errors: badFormat }
  const minutes = input.timeout_seconds ? Math.ceil(input.timeout_seconds / 60) : 30
  const cli_command = input.kind === 'claude'
    ? `${executable} --model claude-${model}-${version.replace(/\./g, '-')} --effort ${effort} --dangerously-skip-permissions -p -`
    : input.kind === 'codex'
      ? `${executable} --ask-for-approval never --sandbox danger-full-access exec --skip-git-repo-check --json --model gpt-${version}-${model} -c model_reasoning_effort=${effort} -`
      : `${executable} --output-format stream-json --dangerously-skip-permissions --model gemini-${version}-${model}-${effort} --print-timeout ${minutes}m`
  const name = input.kind === 'claude'
    ? `Claude ${title(model)} ${version}`
    : input.kind === 'codex' ? `Codex GPT-${version} ${title(model)}` : `Gemini ${version} ${title(model)}`
  return { cli_command, name, selection: { kind: input.kind, version, model, effort, executable } }
}

const refused = (errors: FieldReason[]): Reply => httpError(422, { error: { code: 'validation_failed', errors } })

function composeReply(request: RecordedRequest): Reply {
  const outcome = compose(request.body as CliPresetComposeInput)
  return 'errors' in outcome ? refused(outcome.errors) : apiFake.ok(outcome)
}

// The server's parse: the kind and selection of a command this catalog composes, otherwise custom.
function parse(command: string, kind?: string) {
  for (const [name, entry] of Object.entries(CATALOG)) {
    const k = name as CliPresetComposeInput['kind']
    if (kind && kind !== k) continue
    const minutes = /--print-timeout (\d+)m$/.exec(command)?.[1]
    for (const version of entry.versions) for (const model of entry.models) for (const effort of entry.efforts) {
      const outcome = compose({
        kind: k, version, model, effort, executable: command.split(' ')[0],
        timeout_seconds: minutes ? Number(minutes) * 60 : undefined,
      })
      if ('cli_command' in outcome && outcome.cli_command === command) return { kind: k, selection: outcome.selection }
    }
  }
  return { kind: 'custom', selection: null }
}

/** The three CLI routes of the connection editor, answered as the server answers them. A later `on` for a route overrides these. */
export function cliPresetAnswers() {
  return {
    catalog: apiFake.on('GET /api/v1/ai-settings/cli-model-catalog', apiFake.ok({ catalog: CATALOG })),
    compose: apiFake.on('POST /api/v1/ai-settings/cli-preset-compose', composeReply),
    parse: apiFake.on('POST /api/v1/ai-settings/cli-preset-parse', (request) => {
      const body = request.body as { cli_command: string; kind?: string }
      return apiFake.ok(parse(body.cli_command, body.kind))
    }),
  }
}
