// Helpers for MATH_STEPS tasks that use the STACK pilot checker (stack_v1).

export const STACK_VERSION = 'stack_v1'

export type StepCheck = {
  status: 'valid' | 'invalid' | 'unsupported' | 'check_failed'
  feedback: string
  example?: string | null
  terminal: boolean
}

// Response of POST /assignments/{a}/tasks/stack_preview (teacher only).
// `reason` is a code the UI translates with `params`; `message` is its English text.
export type StackPreview = {
  status: 'ok' | 'no_real_solution' | 'unsolved' | 'invalid' | 'check_failed'
  reason: string | null
  message?: string | null
  params?: Record<string, string | number>
  solution: string | null
}

// stack_v1 check_step contract: `previous` is the original equation followed
// by every earlier step, one per line; `current` is the step being checked.
export function stackPrevious(equation: string, priorSteps: string[]): string {
  return [equation, ...priorSteps].join('\n')
}

// Per-line status of saved steps from `result`, the check of the whole chain.
// A valid chain costs no more requests. Otherwise the chain may break before its
// last line (e.g. the teacher changed the equation), so bisect on prefixes (every
// prefix of a valid chain is valid) via `checkPrefix(n)`, the check of the first
// n steps, to mark the first wrong line; later lines stay unmarked.
// Returns null when the checker fails.
export async function restoredChecks(
  stepCount: number,
  result: StepCheck | null,
  checkPrefix: (_n: number) => Promise<StepCheck | null>,
): Promise<(StepCheck | null)[] | null> {
  if (!result || result.status === 'check_failed') return null
  if (!stepCount) return []
  const prior: StepCheck = { status: 'valid', feedback: '', example: null, terminal: false }
  let valid = 0 // the first `valid` steps form a valid chain
  let broken = stepCount // the first `broken` steps do not; `bad` is their check
  let bad = result
  if (bad.status !== 'valid') {
    while (broken - valid > 1) {
      const mid = (valid + broken) >> 1
      const r = await checkPrefix(mid)
      if (!r || r.status === 'check_failed') return null
      if (r.status === 'valid') valid = mid
      else [broken, bad] = [mid, r]
    }
  }
  return [...Array(broken - 1).fill(prior), bad, ...Array(stepCount - broken).fill(null)]
}

const TEX_WORDS: Record<string, string> = {
  and: '\\ \\text{and}\\ ',
  or: '\\ \\text{or}\\ ',
  nounand: '\\ \\text{and}\\ ',
  nounor: '\\ \\text{or}\\ ',
  '%i': 'i',
  '%pi': '\\pi ',
  emptyset: '\\varnothing ',
  universalset: '\\mathbb{R}',
  inf: '\\infty ',
  minf: '-\\infty ',
}
const TEX_OPS: Record<string, string> = { '<=': '\\le ', '>=': '\\ge ', '#': '\\ne ', ',': ',\\ ' }

// TeX for a Maxima expression (the teacher's equation or STACK's solution), or
// null when it contains anything else, so callers fall back to the raw text.
// shortcut: a/b stays inline instead of \frac; upgrade if teachers ask for stacked fractions.
export function maximaToTex(src: string): string | null {
  const tokens: string[] = []
  const re = /\s*(\d+(?:\.\d+)?|%?[A-Za-z_]\w*|<=|>=|[-+*/^()=<>#,[\]])/y
  const text = src.trim()
  while (re.lastIndex < text.length) {
    const m = re.exec(text)
    if (!m) return null
    tokens.push(m[1])
  }
  let i = 0
  const word = (t: string) => TEX_WORDS[t] ?? (t.length === 1 || /^\d/.test(t) ? t : `\\mathrm{${t}}`)
  // Everything up to the ")" closing the current group, or the end.
  function seq(): string | null {
    let out = ''
    while (i < tokens.length && tokens[i] !== ')') {
      const t = tokens[i++]
      if (t === '(' || ((t === 'sqrt' || t === 'abs') && tokens[i] === '(')) {
        if (t !== '(') i++
        const inner = group()
        if (inner === null) return null
        out += t === 'sqrt' ? `\\sqrt{${inner}}` : t === 'abs' ? `\\left|${inner}\\right|` : `\\left(${inner}\\right)`
      } else if (t === '^') {
        const next = tokens[i++]
        const exponent = next === '(' ? group() : next && /^[\w%]/.test(next) ? word(next) : null
        if (exponent === null) return null
        out += `^{${exponent}}`
      } else if (t === '*') {
        out += /^[\d.]/.test(tokens[i] ?? '') ? '\\cdot ' : ''
      } else {
        out += TEX_OPS[t] ?? (/^[\w%]/.test(t) ? word(t) : t)
      }
    }
    return out
  }
  function group(): string | null {
    const inner = seq()
    if (inner === null || tokens[i] !== ')') return null
    i++
    return inner
  }
  const out = seq()
  return out !== null && i === tokens.length ? out : null
}

// Maxima step string from MathLive's getValue('ascii-math'). Everything except
// |…| is already STACK syntax, so only bars become abs(…). A bar opens after an
// operator, "(", a relation, "," or another opening bar (or when none is open)
// and closes otherwise; unbalanced bars are left for the server to reject.
export function mathliveToMaxima(ascii: string): string {
  const text = ascii.replace(/\s+/g, ' ').trim()
  let out = ''
  let open = 0
  for (const ch of text) {
    if (ch !== '|') {
      out += ch
      continue
    }
    // An opening bar was emitted as "abs(", so it counts as "(" here.
    const opens = !open || /[-+*/^(=<>,]$/.test(out.trimEnd())
    out += opens ? 'abs(' : ')'
    open += opens ? 1 : -1
  }
  return open ? text : out
}
