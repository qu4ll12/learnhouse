'use client'
import { useAssignments } from '@components/Contexts/Assignments/AssignmentContext'
import { useAssignmentSubmission } from '@components/Contexts/Assignments/AssignmentSubmissionContext'
import {
  useAssignmentsTask,
  useAssignmentsTaskDispatch,
} from '@components/Contexts/Assignments/AssignmentsTaskContext'
import { useLHSession } from '@components/Contexts/LHSessionContext'
import AssignmentBoxUI from '@components/Objects/Activities/Assignment/AssignmentBoxUI'
import { answerInputClass, answerKeyPanelClass } from '@components/Objects/Activities/Assignment/assignmentUI'
import {
  checkMathStep,
  getAssignmentTask,
  getAssignmentTaskSubmissionsMe,
  getAssignmentTaskSubmissionsUser,
  handleAssignmentTaskSubmission,
  previewStackEquation,
  updateAssignmentTask,
} from '@services/courses/assignments'
import { SegmentedControl } from '@/design'
import {
  STACK_VERSION,
  maximaToTex,
  restoredChecks,
  stackPrevious,
  type StackPreview,
  type StepCheck,
} from '@/lib/assignments/mathSteps'
import { ArrowClockwise, ArrowCounterClockwise, CheckCircle, Question, WarningCircle, XCircle } from '@phosphor-icons/react'
import React, { Suspense, lazy, useEffect, useState } from 'react'
import toast from 'react-hot-toast'
import { useTranslation } from 'react-i18next'
import { useQueryClient } from '@tanstack/react-query'
import { queryKeys } from '@/lib/query/keys'
import { applyManualGrade } from './applyManualGrade'
import MathStepInput from './MathStepInput'

// Step-by-step equation solving. Linear tasks use the MATHCDT checker; tasks
// with checker_version stack_v1 (free-form equation, pilot) are checked by
// STACK, which needs the whole chain. Each step is checked live (POST
// .../check_step); the grade is all-or-nothing and re-computed server-side from
// the saved steps (_server_verified_task_grade), so these live checks are
// feedback only.

type MathStepsContents = { equation: string; explanation?: string; checker_version?: string }
type Degree = 'linear' | 'stack'

const InlineMath = lazy(() => {
  import('katex/dist/katex.min.css')
  return import('react-katex').then((m) => ({ default: m.InlineMath }))
})

// KaTeX for a Maxima string, falling back to the raw text it can't convert.
function MaximaMath({ value }: { value: string }) {
  const tex = maximaToTex(value)
  const raw = <span className="font-mono">{value}</span>
  if (tex === null) return raw
  return (
    <Suspense fallback={raw}>
      <InlineMath math={tex} renderError={() => raw} />
    </Suspense>
  )
}

const PREVIEW_STYLE: Record<StackPreview['status'], string> = {
  ok: 'text-emerald-700',
  unsolved: 'text-amber-700',
  no_real_solution: 'text-rose-600',
  invalid: 'text-rose-600',
  check_failed: 'text-neutral-600',
}

type TaskMathStepsObjectProps = {
  view: 'teacher' | 'student' | 'grading'
  assignmentTaskUUID?: string
  user_id?: string
  onGraded?: () => void
}

const STATUS_STYLE: Record<StepCheck['status'], { Icon: any; className: string }> = {
  valid: { Icon: CheckCircle, className: 'text-emerald-600' },
  invalid: { Icon: XCircle, className: 'text-rose-600' },
  unsupported: { Icon: Question, className: 'text-amber-600' },
  check_failed: { Icon: WarningCircle, className: 'text-neutral-500' },
}

function savedSteps(raw: any): string[] {
  const steps = raw?.task_submission?.steps
  return Array.isArray(steps) ? steps.filter((s: any) => typeof s === 'string') : []
}

function TaskMathStepsObject({ view, assignmentTaskUUID, user_id, onGraded }: TaskMathStepsObjectProps) {
  const { t } = useTranslation()
  const tk = (key: string) => t(`dashboard.assignments.editor.task_editor.math_steps.${key}`)
  // A server reason code in the UI language; the server's English text if the code is unknown.
  const reasonText = (code: string | null | undefined, params?: object, message?: string | null) =>
    t(`dashboard.assignments.editor.task_editor.math_steps.reasons.${code}`, { ...params, defaultValue: message ?? code ?? '' })
  const session = useLHSession() as any
  const access_token = session?.data?.tokens?.access_token
  const assignmentTaskState = useAssignmentsTask() as any
  const assignmentTaskStateHook = useAssignmentsTaskDispatch() as any
  const assignment = useAssignments() as any
  const assignmentUUID = assignment?.assignment_object?.assignment_uuid
  const queryClient = useQueryClient()
  const assignmentSubmission = useAssignmentSubmission() as any
  const submissionStatus = Array.isArray(assignmentSubmission) && assignmentSubmission.length > 0
    ? assignmentSubmission[0].submission_status
    : null
  const answersLocked = submissionStatus === 'GRADED' || submissionStatus === 'SUBMITTED'
  const showCorrectAnswers = view === 'student'
    && submissionStatus === 'GRADED'
    && !!assignment?.assignment_object?.show_correct_answers

  const [contents, setContents] = useState<MathStepsContents>({ equation: '', explanation: '' })
  const [equationError, setEquationError] = useState<string | null>(null)
  const [degree, setDegree] = useState<Degree>('linear')
  const [preview, setPreview] = useState<StackPreview | null>(null)
  const [previewing, setPreviewing] = useState(false)
  // The checker could not be reached (or the saved chain could not be re-checked).
  const [serviceError, setServiceError] = useState<'step' | 'restore' | null>(null)
  const [steps, setSteps] = useState<string[]>([])
  const [initialSteps, setInitialSteps] = useState<string[]>([])
  const [checks, setChecks] = useState<(StepCheck | null)[]>([])
  const [draft, setDraft] = useState('')
  // Stays false while MathLive loads or if it fails, so the text-input instructions show.
  const [mathLiveLoaded, setMathLiveLoaded] = useState(false)
  const [checking, setChecking] = useState(false)
  // Once the learner edits, stop re-hydrating from the server (same guard as
  // the other task types) so a late response can't clobber their work.
  const interactedRef = React.useRef(false)
  const fieldId = React.useId()

  const [userSubmissions, setUserSubmissions] = useState<any>(null)
  const [userSubmissionObject, setUserSubmissionObject] = useState<any>(null)
  const [taskOutsideProvider, setTaskOutsideProvider] = useState<any>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const taskUUID = assignmentTaskUUID || assignmentTaskState?.assignmentTask?.assignment_task_uuid

  const isStack = contents.checker_version === STACK_VERSION

  async function check(previous: string, current: string): Promise<StepCheck | null> {
    const res = await checkMathStep(previous, current, taskUUID, assignmentUUID, access_token)
    return res.success ? res.data : null
  }

  // What `previous` must carry for the next step: the last line for the
  // linear checker, the whole chain so far for STACK.
  function previousFor(c: MathStepsContents, prior: string[]) {
    if (c.checker_version === STACK_VERSION) return stackPrevious(c.equation, prior)
    return prior.length ? prior[prior.length - 1] : c.equation
  }

  // Re-derive every line's status for saved steps (they aren't stored). STACK
  // gets a single whole-chain check rather than one request per line.
  async function checkAll(c: MathStepsContents, list: string[]) {
    if (c.checker_version !== STACK_VERSION) {
      const chain = [c.equation, ...list]
      const results = await Promise.all(list.map((step, i) => check(chain[i], step)))
      setServiceError(results.some((r) => !r || r.status === 'check_failed') ? 'restore' : null)
      setChecks(results)
      return
    }
    setChecking(true)
    const checkPrefix = (n: number) => check(previousFor(c, list.slice(0, n - 1)), list[n - 1])
    const restored = await restoredChecks(list.length, await checkPrefix(list.length), checkPrefix)
    setChecking(false)
    setServiceError(restored ? null : 'restore')
    setChecks(restored ?? list.map(() => null))
  }

  // --- TEACHER VIEW ---
  useEffect(() => {
    if (view === 'teacher' && assignmentTaskState?.assignmentTask?.contents) {
      const c = assignmentTaskState.assignmentTask.contents
      /* eslint-disable-next-line react-hooks/set-state-in-effect */
      setContents({ equation: c.equation ?? '', explanation: c.explanation ?? '' })
      setDegree(c.checker_version === STACK_VERSION ? 'stack' : 'linear')
      setPreview(null)
    }
  }, [view, assignmentTaskState])

  // --- STUDENT / GRADING VIEW ---
  useEffect(() => {
    if (view === 'teacher' || !assignmentTaskUUID || !assignmentUUID || (view === 'grading' && !user_id)) return
    let cancelled = false
    ;(async () => {
      const taskRes = await getAssignmentTask(assignmentTaskUUID, access_token)
      if (cancelled || !taskRes.success) return
      const raw = taskRes.data.contents || {}
      const c = { equation: raw.equation ?? '', explanation: raw.explanation ?? '', checker_version: raw.checker_version }
      setTaskOutsideProvider(taskRes.data)
      setContents(c)
      const subRes = view === 'student'
        ? await getAssignmentTaskSubmissionsMe(assignmentTaskUUID, assignmentUUID, access_token)
        : await getAssignmentTaskSubmissionsUser(assignmentTaskUUID, String(user_id), assignmentUUID, access_token)
      if (cancelled || !subRes.success || !subRes.data) return
      setUserSubmissions(subRes.data)
      if (view === 'grading') setUserSubmissionObject(subRes.data)
      const saved = savedSteps(subRes.data)
      setInitialSteps(saved)
      if (!interactedRef.current) {
        setSteps(saved)
        if (c.equation && saved.length) checkAll(c, saved)
      }
    })()
    return () => { cancelled = true }
  }, [view, assignmentTaskUUID, assignmentUUID, user_id, access_token, reloadKey])

  // --- SAVE (teacher) ---
  async function saveFC() {
    if (!assignmentTaskState?.assignmentTask?.assignment_task_uuid) return
    // The server validates both kinds (supported linear equation / STACK
    // allowlist and solvability) and its message is shown as-is.
    const equation = contents.equation.trim()
    if (!equation) {
      setEquationError(tk(degree === 'stack' ? 'equation_required' : 'equation_invalid'))
      return
    }
    const saved: MathStepsContents = degree === 'stack'
      ? { checker_version: STACK_VERSION, equation, explanation: contents.explanation }
      : { equation, explanation: contents.explanation }
    setEquationError(null)
    const saveRes = await updateAssignmentTask(
      { contents: saved },
      assignmentTaskState.assignmentTask.assignment_task_uuid,
      assignmentUUID,
      access_token
    )
    if (saveRes.success) {
      assignmentTaskStateHook({ type: 'reload' })
      toast.success(t('dashboard.assignments.editor.toasts.task_updated'))
    } else if (saveRes.status === 400 && saveRes.data?.detail) {
      const d = saveRes.data.detail
      setEquationError(`${tk('server_invalid')}: ${typeof d === 'string' ? d : reasonText(d.code, d.params, d.message)}`)
    } else if (saveRes.status === 503) {
      setEquationError(tk('preview_check_failed'))
    } else {
      toast.error(t('dashboard.assignments.editor.toasts.task_update_error'))
    }
  }

  // --- PREVIEW (teacher, STACK): the server parses and solves the equation ---
  async function runPreview() {
    const equation = contents.equation.trim()
    if (!equation || previewing) return
    setPreviewing(true)
    const res = await previewStackEquation(equation, assignmentUUID, access_token)
    setPreviewing(false)
    setPreview(res.success ? res.data : { status: 'check_failed', reason: null, solution: null })
  }

  // --- SAVE PROGRESS (student): persist the steps only, never a grade ---
  async function submitFC(opts?: { silent?: boolean }) {
    if (!assignmentTaskUUID) return true
    const res = await handleAssignmentTaskSubmission(
      {
        assignment_task_submission_uuid: userSubmissions?.assignment_task_submission_uuid || null,
        task_submission: { steps },
        grade: 0,
        task_submission_grade_feedback: '',
      },
      assignmentTaskUUID,
      assignmentUUID,
      access_token
    )
    if (res.success) {
      setUserSubmissions(res.data)
      setInitialSteps(steps)
      queryClient.setQueryData(
        queryKeys.assignments.taskSubmission(assignmentUUID),
        (prev: any) => (prev ? { ...prev, [assignmentTaskUUID]: res.data } : prev)
      )
      if (!opts?.silent) toast.success(t('dashboard.assignments.editor.toasts.task_saved'))
      return true
    }
    if (!opts?.silent) toast.error(t('dashboard.assignments.editor.toasts.task_save_error'))
    return false
  }

  const lastCheck = checks[steps.length - 1]
  const completed = steps.length > 0 && lastCheck?.status === 'valid' && lastCheck.terminal
  // A step can only follow a valid one; a wrong step is fixed by taking it back.
  const canAddStep = !answersLocked && !completed && serviceError !== 'restore'
    && (steps.length === 0 || lastCheck?.status === 'valid')

  async function addStep() {
    const current = draft.trim()
    if (!current || checking || !canAddStep) return
    interactedRef.current = true
    setChecking(true)
    const result = await check(previousFor(contents, steps), current)
    setChecking(false)
    // A checker outage is not the learner's mistake: keep the draft to retry.
    if (!result || result.status === 'check_failed') {
      setServiceError('step')
      return
    }
    setServiceError(null)
    setSteps((prev) => [...prev, current])
    setChecks((prev) => [...prev.slice(0, steps.length), result])
    setDraft('')
  }

  function takeBackLastStep() {
    if (!steps.length || answersLocked || checking || serviceError === 'restore') return
    interactedRef.current = true
    setDraft(steps[steps.length - 1])
    setSteps((prev) => prev.slice(0, -1))
    setChecks((prev) => prev.slice(0, steps.length - 1))
  }

  async function gradeCustomFC(grade: number, feedback?: string) {
    if (!userSubmissions) return
    await applyManualGrade({
      grade,
      feedback,
      maxPoints: taskOutsideProvider?.max_grade_value || assignmentTaskState?.assignmentTask?.max_grade_value || 100,
      assignmentTaskUUID,
      assignmentUUID,
      accessToken: access_token,
      username: session?.data?.user?.username,
      assignmentTaskSubmissionUUID: userSubmissions.assignment_task_submission_uuid,
      taskSubmissionPayload: userSubmissions.task_submission,
      onSuccess: () => { setReloadKey((k) => k + 1); onGraded?.() },
    })
  }

  const textStepInput = (
    <input
      value={draft}
      onChange={(e) => setDraft(e.target.value)}
      onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addStep() } }}
      readOnly={checking}
      aria-label={tk('step_input_label')}
      placeholder={tk(isStack ? 'step_placeholder_stack' : 'step_placeholder')}
      className={`${answerInputClass} font-mono`}
    />
  )

  const stepList = (
    <ol className="flex flex-col gap-1.5">
      <li className="text-base text-neutral-900 px-3 py-2 rounded-lg bg-neutral-50 overflow-x-auto max-w-full">
        <MaximaMath value={contents.equation} />
      </li>
      {steps.map((step, i) => {
        const c = checks[i]
        const style = c ? STATUS_STYLE[c.status] : null
        return (
          <li key={i} className="flex flex-col gap-0.5 px-3 py-2 rounded-lg border border-neutral-100">
            <div className="flex items-center gap-2">
              <span className="text-neutral-400 font-mono">⇔</span>
              <span className="text-base text-neutral-900 flex-1 min-w-0 max-w-full overflow-x-auto"><MaximaMath value={step} /></span>
              {style && <style.Icon size={18} weight="fill" className={style.className} />}
            </div>
            {c && c.status !== 'valid' && (
              <p className={`text-xs ${style?.className}`}>
                {c.feedback}
                {c.example ? ` ${tk('example')}: ${c.example}` : ''}
              </p>
            )}
            {c?.status === 'valid' && !c.terminal && i === steps.length - 1 && (
              <p className="text-xs text-emerald-700">{tk('valid_partial')}</p>
            )}
          </li>
        )
      })}
    </ol>
  )

  return (
    <AssignmentBoxUI
      type="steps"
      view={view}
      saveFC={saveFC}
      submitFC={submitFC}
      taskUUID={assignmentTaskUUID}
      gradeCustomFC={gradeCustomFC}
      currentPoints={userSubmissionObject?.grade}
      currentFeedback={userSubmissionObject?.task_submission_grade_feedback}
      maxPoints={taskOutsideProvider?.max_grade_value || assignmentTaskState?.assignmentTask?.max_grade_value}
      dirtyValue={JSON.stringify(steps)}
      savedValue={JSON.stringify(initialSteps)}
    >
      <div className="flex flex-col space-y-4">
        {view === 'teacher' && (
          <>
            <div className="flex flex-col space-y-1">
              <label className="text-xs font-semibold text-slate-500">{tk('degree_label')}</label>
              <SegmentedControl<Degree>
                value={degree}
                onChange={(d) => { setEquationError(null); setPreview(null); setDegree(d) }}
                ariaLabel={tk('degree_label')}
                options={[
                  { key: 'linear', label: tk('degree_linear') },
                  { key: 'stack', label: tk('degree_stack') },
                ]}
              />
            </div>
            <div className="flex flex-col space-y-1">
              <label htmlFor={`${fieldId}-equation`} className="text-xs font-semibold text-slate-500">{tk('equation_label')}</label>
              <div className="flex gap-2">
                <input
                  id={`${fieldId}-equation`}
                  value={contents.equation}
                  onChange={(e) => {
                    setEquationError(null)
                    setPreview(null)
                    setContents((prev) => ({ ...prev, equation: e.target.value }))
                  }}
                  readOnly={previewing}
                  placeholder={degree === 'stack' ? 'x^2-4*x+1=0' : '2(x + 3) = 10'}
                  className="flex-1 min-w-0 px-3 py-1.5 text-sm font-mono border border-gray-200 rounded-md bg-white"
                />
                {degree === 'stack' && (
                  <button
                    type="button"
                    onClick={runPreview}
                    disabled={previewing || !contents.equation.trim()}
                    className="px-3 py-1.5 text-xs font-semibold rounded-md border border-gray-200 bg-white text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                  >
                    {tk('preview_label')}
                  </button>
                )}
              </div>
              {equationError
                ? <p className="text-[11px] text-rose-600">{equationError}</p>
                : <p className="text-[10px] text-slate-400">{tk(degree === 'stack' ? 'equation_hint_stack' : 'equation_hint')}</p>}
              {degree === 'stack' && preview && (
                <div role="status" className="flex flex-col gap-1 p-2.5 rounded-md bg-slate-50 text-sm">
                  {preview.status !== 'invalid' && preview.status !== 'check_failed' && (
                    <div className="text-neutral-900"><MaximaMath value={contents.equation.trim()} /></div>
                  )}
                  <p className={`text-xs font-semibold ${PREVIEW_STYLE[preview.status]}`}>
                    {/* Only "invalid" has a reason the status text does not already say. */}
                    {preview.status === 'invalid' && preview.reason
                      ? reasonText(preview.reason, preview.params, preview.message)
                      : tk(`preview_${preview.status}`)}
                  </p>
                  {preview.solution && (
                    <div className="flex flex-wrap items-center gap-1.5 text-xs text-slate-600">
                      {tk('solution_label')}: <MaximaMath value={preview.solution} />
                    </div>
                  )}
                </div>
              )}
            </div>
            <div className="flex flex-col space-y-1">
              <label htmlFor={`${fieldId}-explanation`} className="text-xs font-semibold text-slate-500">{tk('explanation_label')}</label>
              <textarea
                id={`${fieldId}-explanation`}
                value={contents.explanation ?? ''}
                onChange={(e) => setContents((prev) => ({ ...prev, explanation: e.target.value }))}
                placeholder={tk('explanation_placeholder')}
                rows={3}
                className="px-3 py-2 text-sm border border-gray-200 rounded-md bg-white resize-y"
              />
            </div>
          </>
        )}

        {view === 'student' && (
          <>
            <p className="text-sm text-neutral-600">{tk(!isStack ? 'instructions' : mathLiveLoaded ? 'instructions_stack' : 'instructions_stack_text')}</p>
            {stepList}
            {completed && (
              <div className="flex items-center gap-1.5 text-sm font-semibold text-emerald-700">
                <CheckCircle size={16} weight="fill" /> {tk('completed')}
              </div>
            )}
            {!answersLocked && (
              <div className="flex flex-col gap-2">
                {canAddStep && !isStack && textStepInput}
                {canAddStep && isStack && (
                  <>
                    <MathStepInput
                      value={draft}
                      onChange={setDraft}
                      onEnter={addStep}
                      readOnly={checking}
                      ariaLabel={tk('step_input_label')}
                      fallback={textStepInput}
                      onLoad={() => setMathLiveLoaded(true)}
                      keyLabels={{ or: tk('kb_or'), and: tk('kb_and') }}
                    />
                    <button
                      type="button"
                      onClick={addStep}
                      disabled={checking || !draft.trim()}
                      className="self-start px-3 py-1.5 text-sm font-semibold rounded-lg bg-neutral-900 text-white hover:bg-neutral-800 disabled:opacity-50"
                    >
                      {tk('check_step')}
                    </button>
                  </>
                )}
                {serviceError && (
                  <div role="alert" className="flex items-center gap-2 text-xs text-neutral-600">
                    <WarningCircle size={14} weight="fill" className="text-neutral-500" />
                    {tk(serviceError === 'restore' ? 'restore_failed' : 'check_failed')}
                    <button
                      type="button"
                      onClick={() => (serviceError === 'restore' ? checkAll(contents, steps) : addStep())}
                      disabled={checking}
                      className="inline-flex items-center gap-1 font-semibold text-neutral-700 hover:text-neutral-900"
                    >
                      <ArrowClockwise size={13} /> {tk('retry')}
                    </button>
                  </div>
                )}
                {!canAddStep && !completed && !checking && !serviceError && <p className="text-xs text-neutral-500">{tk('fix_last_hint')}</p>}
                {steps.length > 0 && (
                  <button
                    type="button"
                    onClick={takeBackLastStep}
                    className="self-start inline-flex items-center gap-1 text-xs font-semibold text-neutral-600 hover:text-neutral-900"
                  >
                    <ArrowCounterClockwise size={13} /> {tk('take_back')}
                  </button>
                )}
              </div>
            )}
            {showCorrectAnswers && contents.explanation && (
              <div className={answerKeyPanelClass}>
                <div className="text-xs font-semibold text-emerald-700">{tk('worked_solution_label')}</div>
                <p className="text-sm text-emerald-800 whitespace-pre-wrap">{contents.explanation}</p>
              </div>
            )}
          </>
        )}

        {view === 'grading' && (
          <>
            {steps.length ? stepList : <p className="text-sm text-gray-400 italic">{tk('no_steps')}</p>}
            <div
              className={`flex items-center space-x-2 p-2.5 rounded-md text-xs font-semibold ${
                userSubmissionObject?.grade > 0
                  ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                  : 'bg-rose-50 text-rose-700 border border-rose-200'
              }`}
            >
              {userSubmissionObject?.grade > 0 ? <CheckCircle size={14} /> : <XCircle size={14} />}
              <span>{userSubmissionObject?.grade > 0 ? tk('correct') : tk('incorrect')}</span>
            </div>
          </>
        )}
      </div>
    </AssignmentBoxUI>
  )
}

export default TaskMathStepsObject
