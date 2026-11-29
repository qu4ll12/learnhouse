# MathLive step input for MATH_STEPS (STACK) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Students on STACK MATH_STEPS tasks type each step in a MathLive `<math-field>` (with a mobile virtual keyboard), and the problem and saved steps render as formulas, while the server API and stored data stay exactly as they are.

**Architecture:** The client converts MathLive's `getValue('ascii-math')` output to a Maxima string (only `|…|` → `abs(…)` and whitespace need fixing) and sends it through the existing `check_step` / save path; stored `task_submission.steps` remain Maxima strings. MathLive is loaded with a dynamic `import('mathlive')` inside `useEffect` and the `<math-field>` is created imperatively, so nothing touches SSR or JSX typings; if loading fails, the current text input is rendered. Display uses the existing `MaximaMath` (KaTeX) component.

**Tech Stack:** Next 16 / React 19.3, `mathlive` 0.111.4 (MIT), KaTeX (already installed), Bun test, pytest + live STACK.

**Spec:** `docs/notes/math-steps-stack-pilot.md` (feature spec) plus the MathLive spike findings recorded under Global Constraints below.

**Before you start:** the working tree has uncommitted work from the previous step (rate limit for `stack_preview`, spec changelog). Commit it first:
`git add apps/api docs && git commit -m "feat(api): rate-limit stack_preview per teacher; document changes"`

## Global Constraints

- Pin `"mathlive": "0.111.4"` exactly (pre-1.0, API churns between minors).
- Server code, API shapes and stored data do not change. A step is still a Maxima string, at most `MAX_STACK_LINE_CHARS` characters, sent via `check_step`.
- MathLive only on **STACK** tasks (`contents.checker_version === 'stack_v1'`), **student view only**. Linear (v1) tasks and the teacher equation field keep the text `<input>`.
- MathLive field config: `smartSuperscript = false` (otherwise `x^10` becomes `x^1 0`); inline shortcut `abs` → `\left|#?\right|`; `MathfieldElement.soundsDirectory = null`; fonts self-hosted through `import 'mathlive/fonts.css'` and `MathfieldElement.fontsDirectory = null`.
- Never import `mathlive` at module top level (it touches `window`); only `await import('mathlive')` inside an effect.
- A step is added only on `keydown` Enter or the new "check step" button, never on MathLive's `change` event (it also fires on blur).
- Spike facts (MathLive 0.111.4, verified on local STACK): typed `x^2`→`x^2`, `(x-1)/(x+2)`→`((x-1))/((x+2))`, `-1/2`→`-(1)/(2)`, `sqrt3`→`sqrt(3)`, `<=`→`<=`, `or`/`and` unchanged, `2*x`→`2 * x`, `|x-1|`→`|x-1|`, `x^10` (smartSuperscript off)→`x^(10)`. All of these except `|…|` are accepted by STACK as-is (implicit `2x` too, via `insertstars`).
- UI strings in vi, en, ar, like the existing `math_steps` keys in `apps/web/locales/*.json`.

## Review Focus

1. **Blur must not submit.** A student types a step and taps elsewhere: no `check_step` request, the step stays in the field. (Task 3, Step 4 browser check.)
2. **Take back round-trips.** "Lấy lại bước cuối" on `x=-(7)/(2)` or `abs(x-1)=3` puts a fraction / `|x-1|` back in the field, and re-submitting without edits sends a string STACK accepts. (Task 3, Step 4.)
3. **MathLive fails to load** (chunk blocked / offline): the text input appears and steps can still be added. (Task 3, Step 4, with the mathlive chunk blocked.)
4. **Long steps at 390px:** a long KaTeX step scrolls inside its row; the page does not scroll horizontally (an earlier commit fixed this for the text rendering). (Task 4, Step 3.)
5. **Field is read-only while a check is in flight:** typing during the request does not change what was sent or what is shown after. (Task 3, Step 4.)

---

### Task 1: Lock the MathLive → STACK string contract with live tests

**Files:**
- Modify: `apps/api/src/tests/services/math_steps/test_stack_live.py` (next to `_CHAINS`, ~line 263)

**Interfaces:**
- Consumes: `stack_v1.grade_stack_steps(problem: str, steps: list[str]) -> StackCheck` (has `.status`, `.terminal`).
- Produces: nothing in code; documents the strings Task 2 must emit.

- [ ] **Step 1: Add the characterization test**

```python
# Exact ascii-math strings MathLive 0.111.4 emits (after mathliveToMaxima);
# if STACK stops accepting them, the student input breaks.
_MATHLIVE_CHAINS = {
    "implicit_and_paren_power": ("x^2-4*x+1=0",
        ["x^2-4x+4=3", "(x-2)^(2)=3", "x-2=sqrt(3) or x-2=-sqrt(3)", "x=2+sqrt(3) or x=2-sqrt(3)"]),
    "fractions": ("(x-1)/(x+2)=3", ["((x-1))/((x+2))=3", "x-1=3(x+2)", "-2 * x=7", "x=-(7)/(2)"]),
    "negative_fraction_answer": ("2*x+1=0", ["2x=-1", "x=-(1)/(2)"]),
    "implicit_product_inequality": ("x^2-5*x+6<0", ["(x-2)(x-3)<0", "x>2 and x<3"]),
    "abs_after_conversion": ("abs(x-1)=3", ["x-1=3 or x-1=-3", "x=4 or x=-2"]),
}

@pytest.mark.usefixtures("stack_url")
class TestMathLiveStringsLive:
    @pytest.mark.parametrize("name", list(_MATHLIVE_CHAINS))
    async def test_mathlive_output_is_accepted(self, name):
        problem, steps = _MATHLIVE_CHAINS[name]
        result = await stack_v1.grade_stack_steps(problem, steps)
        assert (result.status, result.terminal) == ("valid", True), result

    async def test_braced_power_is_valid(self):
        result = await stack_v1.grade_stack_steps("x^10-1=0", ["x^(10)=1"])
        assert (result.status, result.terminal) == ("valid", False)
```

- [ ] **Step 2: Run it (characterization: expected PASS on first run)**

Run: `cd apps/api && STACK_LIVE_URL=http://127.0.0.1:3080/grade uv run pytest src/tests/services/math_steps/test_stack_live.py -q -k MathLive`
Expected: `6 passed`. If one fails, stop and report: the contract in Global Constraints is wrong.

- [ ] **Step 3: Commit**

```bash
git add apps/api/src/tests/services/math_steps/test_stack_live.py
git commit -m "test(math-steps): pin the MathLive ascii-math strings STACK must accept"
```

---

### Task 2: `mathliveToMaxima` conversion

**Files:**
- Modify: `apps/web/lib/assignments/mathSteps.ts` (append export)
- Test: `apps/web/tests/math-steps-stack.test.mjs`

**Interfaces:**
- Produces: `export function mathliveToMaxima(ascii: string): string`. Converts every `|…|` pair to `abs(…)`, collapses runs of whitespace to one space, trims. Any other text passes through unchanged (the server decides validity).

- [ ] **Step 1: Write the failing tests**

```js
import { mathliveToMaxima } from "../lib/assignments/mathSteps.ts";

describe("mathliveToMaxima", () => {
  test("passes STACK-ready ascii-math through", () => {
    expect(mathliveToMaxima("((x-1))/((x+2))=3")).toBe("((x-1))/((x+2))=3");
    expect(mathliveToMaxima("x=2 or x=3")).toBe("x=2 or x=3");
    expect(mathliveToMaxima("x^(10)=1")).toBe("x^(10)=1");
  });
  test("normalises whitespace", () => {
    expect(mathliveToMaxima("  -2 *  x=7 ")).toBe("-2 * x=7");
  });
  test("turns |...| into abs(...)", () => {
    expect(mathliveToMaxima("|x-1|=3")).toBe("abs(x-1)=3");
    expect(mathliveToMaxima("2|x|=4")).toBe("2abs(x)=4");
    expect(mathliveToMaxima("|x|+|y|=1")).toBe("abs(x)+abs(y)=1");
    expect(mathliveToMaxima("||x|-1|=2")).toBe("abs(abs(x)-1)=2");
  });
  test("leaves an unmatched bar for the server to reject", () => {
    expect(mathliveToMaxima("|x-1=3")).toBe("|x-1=3");
  });
});
```

- [ ] **Step 2: Run to verify failure**

Run: `cd apps/web && bun test --isolate ./tests/math-steps-stack.test.mjs`
Expected: FAIL, `mathliveToMaxima` is not exported.

- [ ] **Step 3: Implement `mathliveToMaxima(ascii: string): string`**

Bar rule (one pass, keep a stack of open positions): a `|` **opens** when no bar is open, or when the previous non-space character is an operator, `(`, `=`, `<`, `>`, `,` or an opening `|`; otherwise it **closes** the most recent open bar. Emit `abs(` for an opener and `)` for a closer. If any bar is still open at the end, return the whitespace-normalised input unchanged.

- [ ] **Step 4: Run to verify pass**

Run: `cd apps/web && bun test --isolate ./tests/math-steps-stack.test.mjs`
Expected: all pass (7 existing + 4 new).

- [ ] **Step 5: Commit**

```bash
git add apps/web/lib/assignments/mathSteps.ts apps/web/tests/math-steps-stack.test.mjs
git commit -m "feat(web): convert MathLive ascii-math to Maxima step strings"
```

---

### Task 3: `MathStepInput` component wired into STACK student view

**Files:**
- Modify: `apps/web/package.json` (+ lockfile) — add `"mathlive": "0.111.4"`
- Create: `apps/web/app/orgs/[orgslug]/dash/assignments/[assignmentuuid]/_components/TaskEditor/Subs/TaskTypes/MathStepInput.tsx`
- Modify: `…/TaskTypes/TaskMathStepsObject.tsx` (student input block ~line 455–464)
- Modify: `apps/web/locales/{vi,en,ar}.json` (`math_steps` namespace)

**Interfaces:**
- Consumes: `mathliveToMaxima` (Task 2).
- Produces:

```ts
type MathStepInputProps = {
  value: string                         // current draft, a Maxima string
  onChange: (maxima: string) => void    // called with mathliveToMaxima(mf.getValue('ascii-math'))
  onEnter: () => void                   // keydown Enter only
  readOnly: boolean
  ariaLabel: string
  fallback: React.ReactNode             // rendered while loading and if import fails
}
export default function MathStepInput(props: MathStepInputProps): JSX.Element
```

- [ ] **Step 1: Install**

Run: `cd apps/web && bun add mathlive@0.111.4 --exact`
Expected: `package.json` has `"mathlive": "0.111.4"`.

- [ ] **Step 2: Implement `MathStepInput`**

- In `useEffect`: `await import('mathlive')`, import `mathlive/fonts.css`, set the static options from Global Constraints, `new MathfieldElement()`, set `smartSuperscript=false`, add the `abs` shortcut after the element is mounted (setting `inlineShortcuts` before mount throws "Mathfield not mounted"), set `ariaLabel`, append it to a container `div`. On import error, set a `failed` flag and render `fallback`.
- `input` event → `onChange(...)`. `keydown` with `key === 'Enter'` → `preventDefault()` then `onEnter()`. Do not listen to `change`.
- Controlled value: keep the last emitted string in a ref; when `value` differs from it, call `mf.setValue(value, { format: 'ascii-math' })` (this covers clearing after a step is added and "take back"). `readOnly` maps to `mf.readOnly`.
- Remove listeners and the element on unmount.

- [ ] **Step 3: Wire it in `TaskMathStepsObject.tsx`**

When `isStack`, render `<MathStepInput value={draft} onChange={setDraft} onEnter={addStep} readOnly={checking} ariaLabel={tk('step_input_label')} fallback={<the existing <input> element>} />` followed by a button `tk('check_step')` that calls `addStep` (disabled while `checking` or `!draft.trim()`). Non-STACK tasks keep the existing `<input>` unchanged. Add keys:
- `step_input_label`: vi "Bước tiếp theo", en "Next step", ar "الخطوة التالية"
- `check_step`: vi "Kiểm tra bước", en "Check step", ar "تحقق من الخطوة"

- [ ] **Step 4: Verify in the browser** (seeded assignment, student `stacktest_load1@example.com` / `Stacktest12345!`, URL `http://localhost:3000/course/e715b6ad-61ed-401e-9581-00df52a80d9e/activity/b9fbc32b-7eeb-448f-a810-a1ac4a7768a7`; drive Chrome with playwright-core as in `/tmp/ui-drive/lib.mjs`, restart the API only if backend changed)

Expected, each checked and screenshotted:
- Task "Ẩn ở mẫu": typing `x-1=3(x+2)` Enter → ✓; `-2*x=7` Enter → ✓; `x=-7/` → ArrowRight… `2` Enter → ✓ and "Đã giải xong".
- Task "Trị tuyệt đối": typing `|x-1|=3`-style steps `x-1=3 or x-1=-3` → ✓; the request body for a `|…|` step contains `abs(`.
- Review Focus 1: type a step, click outside → no `check_step` request.
- Review Focus 2: "Lấy lại bước cuối" puts the fraction back; Enter re-checks it → ✓.
- Review Focus 3: with `page.route('**/*mathlive*', r => r.abort())`, the text input renders and a step can be added.
- Review Focus 5: type while a check is pending → field does not change.
- Linear task "Bậc nhất" still shows the text input.
- `cd apps/web && bunx tsc --noEmit` → exit 0.

- [ ] **Step 5: Commit**

```bash
git add apps/web/package.json apps/web/bun.lock apps/web/locales apps/web/app/orgs/\[orgslug\]/dash/assignments/\[assignmentuuid\]/_components/TaskEditor/Subs/TaskTypes/
git commit -m "feat(web): MathLive step input for STACK MATH_STEPS tasks"
```

---

### Task 4: Render the problem and saved steps as formulas

**Files:**
- Modify: `…/TaskTypes/TaskMathStepsObject.tsx` (`stepList`, ~lines 325–336)
- Test: `apps/web/tests/math-steps-stack.test.mjs`

**Interfaces:**
- Consumes: existing `MaximaMath({ value })` in the same file, `maximaToTex(src): string | null`.

- [ ] **Step 1: Failing test that `maximaToTex` accepts MathLive-shaped strings**

```js
test("maximaToTex renders MathLive-shaped steps", () => {
  for (const s of ["((x-1))/((x+2))=3", "x=-(7)/(2)", "-2 * x=7", "x^(10)=1", "(x-2)(x-3)<0", "2abs(x)=4"])
    expect(maximaToTex(s)).not.toBeNull();
});
```

Run: `cd apps/web && bun test --isolate ./tests/math-steps-stack.test.mjs`. If it already passes, keep it as a guard and go to Step 3; if it fails, fix the tokenizer in `maximaToTex` for the failing shape only.

- [ ] **Step 2: Run to verify pass**

Same command. Expected: all pass.

- [ ] **Step 3: Use `MaximaMath` in `stepList`**

Replace `{contents.equation}` and `{step}` with `<MaximaMath value={…} />` for both STACK and linear tasks (unconvertible strings already fall back to raw text). Wrap each formula in `overflow-x-auto max-w-full` so long steps scroll inside the row.

Browser check (Review Focus 4): at 1280px and 390px, the seeded assignment shows formulas for every task; add a ~120-character valid step at 390px → `document.documentElement.scrollWidth <= innerWidth`.

- [ ] **Step 4: Commit**

```bash
git add apps/web/tests/math-steps-stack.test.mjs apps/web/lib/assignments/mathSteps.ts "apps/web/app/orgs/[orgslug]/dash/assignments/[assignmentuuid]/_components/TaskEditor/Subs/TaskTypes/TaskMathStepsObject.tsx"
git commit -m "feat(web): render MATH_STEPS problem and steps with KaTeX"
```

---

### Task 5: Mobile virtual keyboard

**Files:**
- Modify: `…/TaskTypes/MathStepInput.tsx`
- Modify: `apps/web/locales/{vi,en,ar}.json`

**Interfaces:**
- Consumes: `MathStepInput` (Task 3). Adds one optional prop: `keyLabels: { or: string; and: string }` (translated labels for the two word keys).

- [ ] **Step 1: Configure the keyboard**

Set `mf.mathVirtualKeyboardPolicy = 'auto'` (shows on touch devices only) and, once per page, `window.mathVirtualKeyboard.layouts = [layout]` with one layout of four rows:
1. `7 8 9 + −`, `x`, `y`, `[backspace]`
2. `4 5 6 × ÷(\frac{#@}{#?})`, `^(#@^{#?})`, `√(\sqrt{#0})`, `|□|(\left|#0\right|)`
3. `1 2 3 ( )`, `=`, `<`, `>`
4. `0 . −(minus)`, `≤`, `≥`, `{label: keyLabels.or, insert: '\\lor '}`, `{label: keyLabels.and, insert: '\\land '}`, `[left]`, `[right]`

No return key: submitting is the "check step" button from Task 3. Keys: `kb_or` vi "hoặc", en "or", ar "أو"; `kb_and` vi "và", en "and", ar "و".

- [ ] **Step 2: Verify on an emulated phone**

Chrome context `{ viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true }`: tap the field → keyboard visible; tap `x`, `−`, `1`, `=`, `3`, `hoặc`, `x`, `−`, `1`, `=`, `−`, `3` on "Trị tuyệt đối", then "Kiểm tra bước" → ✓. Screenshot. Desktop (no touch): keyboard does not appear on focus.

- [ ] **Step 3: Commit**

```bash
git add apps/web/locales "apps/web/app/orgs/[orgslug]/dash/assignments/[assignmentuuid]/_components/TaskEditor/Subs/TaskTypes/MathStepInput.tsx"
git commit -m "feat(web): math virtual keyboard for MATH_STEPS on touch devices"
```

---

### Task 6: Student instructions and spec

**Files:**
- Modify: `apps/web/locales/{vi,en,ar}.json` (`instructions_stack`, `step_placeholder_stack`)
- Modify: `docs/notes/math-steps-stack-pilot.md` (sections 2, 8, 9, 10, 11, 12)

- [ ] **Step 1: Update copy**

`instructions_stack` (vi): "Nhập từng bước bằng bàn phím hoặc bàn phím toán, rồi nhấn Enter hoặc *Kiểm tra bước*. Gõ / để tạo phân số và nhấn → để ra khỏi mẫu số; gõ | để tạo trị tuyệt đối. Kết thúc bằng đáp số, ví dụ x=1 or x=-4, x>2 and x<3, hoặc x=2 and y=1." Translate the same meaning for en and ar.

- [ ] **Step 2: Update the spec**

Section 8: MathLive input and its conversion rules (Global Constraints spike table). Section 10: add `MathStepInput.tsx`. Section 11: MathLive pinned at 0.111.4 pre-1.0; ~830 KB min / 224 KB gzip lazy chunk + 296 KB fonts; MathLive menus are not localised; teacher field and linear tasks still text. Section 12: changelog entry for this plan.

- [ ] **Step 3: Full verification**

Run:
```bash
cd apps/api && uv run pytest src/tests/services/math_steps src/tests/routers/test_assignments_router_wiring.py -q
STACK_LIVE_URL=http://127.0.0.1:3080/grade uv run pytest src/tests/services/math_steps/test_stack_live.py -q
cd ../web && bun test --isolate ./tests/math-steps-stack.test.mjs && bunx tsc --noEmit
```
Expected: no failures; tsc exit 0.

- [ ] **Step 4: Commit**

```bash
git add apps/web/locales docs/notes/math-steps-stack-pilot.md
git commit -m "docs(math-steps): MathLive input instructions and spec"
```
