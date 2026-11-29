"""Small, opt-in STACK REST adapter for free-form equation MATH_STEPS tasks.

Set ``STACK_API_URL`` to the trusted STACK REST ``/grade`` endpoint.
"""

import asyncio
from dataclasses import dataclass
import httpx
import os
import re
from typing import Literal


STACK_VERSION = "stack_v1"
MAX_STACK_EQUATION_CHARS = 200
MAX_STACK_NUMBER_DIGITS = 6
MAX_STACK_EXPONENT = 10
MAX_STACK_POWERS = 6  # bounds nested powers like ((9^10)^10)^10; shortcut: a count, not a size analysis
MAX_STACK_LINE_CHARS = 1024
MAX_STACK_STEPS = 50
MAX_STACK_ANSWER_CHARS = 10_240
MAX_STACK_RESPONSE_BYTES = 65_536
STACK_TIMEOUT_SECONDS = 8.0


def _read_max_concurrency() -> int:
    try:
        value = int(os.getenv("STACK_MAX_CONCURRENCY", ""))
    except ValueError:
        return 10
    return value if value > 0 else 10


# Per API worker process, so total STACK load is workers x this cap.
STACK_MAX_CONCURRENCY = _read_max_concurrency()
_stack_slots: asyncio.Semaphore | None = None

_LINE_SEPARATORS = ("\r", "\n", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029")


class StackConfigurationError(ValueError):
    """The persisted teacher-authored STACK pilot config is not supported.

    `code` and `params` let the teacher UI show the message in its own language."""

    def __init__(self, message: str, code: str = "invalid_config", **params):
        super().__init__(message)
        self.code, self.params = code, params


class StackStudentInputError(ValueError):
    """A student answer exceeds the bounded single-line submission shape."""


class StackTechnicalError(RuntimeError):
    """STACK was unavailable or returned a response outside its REST contract."""


@dataclass(frozen=True)
class StackCheck:
    status: Literal["valid", "invalid", "unsupported", "check_failed"]
    terminal: bool = False


_TOKEN = re.compile(r"[0-9]+(?:\.[0-9]+)?|[A-Za-z_][A-Za-z_0-9]*|<=|>=|[=<>+\-*/^()]")
_RELATIONS = ("=", "<", ">", "<=", ">=")
_LEARNER_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z_0-9]*")
_LEARNER_IDENTIFIERS = frozenset({"x", "y", "sqrt", "abs", "and", "or"})


def validate_stack_equation(equation) -> None:
    """Allowlist for the teacher's problem, the only teacher text that reaches STACK.

    Raises StackConfigurationError with a short reason for the teacher."""
    if not isinstance(equation, str) or not equation.strip():
        raise StackConfigurationError("The equation is empty", "empty")
    if len(equation) > MAX_STACK_EQUATION_CHARS:
        raise StackConfigurationError(
            f"The equation is longer than {MAX_STACK_EQUATION_CHARS} characters",
            "too_long", max=MAX_STACK_EQUATION_CHARS,
        )
    tokens, pos = [], 0
    while pos < len(equation):
        if equation[pos] == " ":
            pos += 1
            continue
        match = _TOKEN.match(equation, pos)
        if not match:
            token = repr(equation[pos])
            raise StackConfigurationError(
                f"The character {token} is not allowed", "char_not_allowed", token=token
            )
        tokens.append(match.group())
        pos = match.end()

    after_operand = False  # the previous token ended an operand
    exponent_next = after_exponent = False
    function = None  # sqrt/abs waiting for its "("
    frames = []  # per open parenthesis: [is_sqrt, contains a variable]
    clause_relations = variables = powers = 0
    previous = None
    star = ("Write * between factors, for example 2*x instead of 2x", "implicit_multiplication")
    for token in tokens:
        chained, after_exponent = after_exponent, False
        if exponent_next:
            if not token.isdigit() or int(token) > MAX_STACK_EXPONENT:
                raise StackConfigurationError(
                    f"An exponent must be a whole number from 0 to {MAX_STACK_EXPONENT}",
                    "exponent", max=MAX_STACK_EXPONENT,
                )
            exponent_next, after_exponent, after_operand = False, True, True
        elif function:
            if token != "(":
                raise StackConfigurationError(
                    f"{function} must be followed by (", "function_paren", name=function
                )
            frames.append([function == "sqrt", False])
            function, after_operand = None, False
        elif token[0] in "0123456789":
            if after_operand:
                raise StackConfigurationError(*star)
            integer, _, fraction = token.partition(".")
            if max(len(integer), len(fraction)) > MAX_STACK_NUMBER_DIGITS:
                raise StackConfigurationError(
                    f"Numbers may have at most {MAX_STACK_NUMBER_DIGITS} digits",
                    "number_too_long", max=MAX_STACK_NUMBER_DIGITS,
                )
            if previous == "/" and float(token) == 0:
                raise StackConfigurationError("Division by zero", "division_by_zero")
            after_operand = True
        elif token in ("x", "y"):
            if after_operand:
                raise StackConfigurationError(*star)
            for frame in frames:
                frame[1] = True
            variables += 1
            after_operand = True
        elif token in ("sqrt", "abs"):
            if after_operand:
                raise StackConfigurationError(*star)
            function = token
        elif token in ("and", "or"):
            if not after_operand or frames or clause_relations != 1:
                raise StackConfigurationError(
                    f"Use {token} only between complete relations such as x+y=3 {token} x-y=1",
                    "connective", token=token,
                )
            clause_relations, after_operand = 0, False
        elif token[0].isalpha() or token[0] == "_":
            name = repr(token[:20])
            raise StackConfigurationError(
                f"The name {name} is not allowed; use only x and y and write * for multiplication",
                "name_not_allowed", token=name,
            )
        elif token == "(":
            if after_operand:
                raise StackConfigurationError(*star)
            frames.append([False, False])
        elif token == ")":
            if not after_operand or not frames:
                raise StackConfigurationError("Parentheses are not balanced", "parentheses")
            if frames.pop() == [True, True]:
                raise StackConfigurationError(
                    "Square roots of an expression with a variable are not supported",
                    "sqrt_variable",
                )
        elif token in _RELATIONS:
            if not after_operand or frames or clause_relations:
                raise StackConfigurationError(
                    "Each part needs exactly one relation (=, <, >, <=, >=) outside parentheses",
                    "relation",
                )
            clause_relations, after_operand = 1, False
        elif token == "-":
            after_operand = False  # binary or unary minus
        elif not after_operand:
            raise StackConfigurationError(
                f"Unexpected {token!r}", "unexpected", token=repr(token)
            )
        elif token == "^":
            powers += 1
            if chained or powers > MAX_STACK_POWERS:
                raise StackConfigurationError(
                    "Chained or too many powers are not supported", "powers"
                )
            exponent_next, after_operand = True, False
        else:  # + * /
            after_operand = False
        previous = token
    if function or exponent_next or frames:
        raise StackConfigurationError(
            "Parentheses are not balanced or the equation is incomplete", "incomplete"
        )
    if not after_operand or clause_relations != 1:
        raise StackConfigurationError(
            "Each part needs exactly one relation and complete sides", "relation"
        )
    if not variables:
        raise StackConfigurationError("The equation must contain x or y", "no_variable")


def validate_stack_task_contents(contents) -> None:
    """Validate the complete persisted pilot definition before every use."""
    if not isinstance(contents, dict) or contents.get("checker_version") != STACK_VERSION:
        raise StackConfigurationError("Missing STACK pilot version")
    if any(
        key in contents
        for key in (
            "questionDefinition",
            "question_definition",
            "stack_question_definition",
            "teacher_answer",
            "trusted_solution",
            "gold_answer",
        )
    ):
        raise StackConfigurationError("STACK definitions and gold answers are generated internally")
    # Legacy rows may still carry stack_coefficients; the stored equation is all that is used.
    validate_stack_equation(contents.get("equation"))


def validate_math_steps_task_config(assignment_type, contents) -> bool:
    """Validate create/update data; True for a STACK task, False for a legacy linear one."""
    if getattr(assignment_type, "value", assignment_type) != "MATH_STEPS":
        return False
    if not isinstance(contents, dict):
        return False
    version = contents.get("checker_version")
    if version is None:
        if any(key.startswith("stack_") for key in contents):
            raise StackConfigurationError("STACK fields require checker_version")
        return False
    if version != STACK_VERSION:
        raise StackConfigurationError("Unknown MATH_STEPS checker version")
    validate_stack_task_contents(contents)
    return True


def _validate_line(line, *, problem: bool = False) -> str:
    if (
        not isinstance(line, str)
        or not line.strip()
        or len(line) > MAX_STACK_LINE_CHARS
        or any(separator in line for separator in _LINE_SEPARATORS)
        or any(ord(character) < 32 or ord(character) == 127 for character in line)
    ):
        error = StackConfigurationError if problem else StackStudentInputError
        raise error("Each STACK answer must be one non-empty bounded line")
    # Same alphabet as the teacher problem: blocks Maxima constants (inf, und, %pi) and costly functions.
    if not problem and (
        "%" in line or not _LEARNER_IDENTIFIERS.issuperset(_LEARNER_IDENTIFIER.findall(line))
    ):
        raise StackStudentInputError("STACK answers may only use x, y, sqrt, abs, and, or")
    return line


_EXPONENT = re.compile(r"\s*(?:(\d+)|\(\s*(\d+)\s*\))(?![\d.])")
MAX_LEARNER_POWER = 10
MAX_LEARNER_POWER_DEPTH = 2
MAX_LEARNER_DIGITS = 20


def _check_learner_cost(line: str, problem: str) -> None:
    """Reject input Maxima can make arbitrarily expensive (huge powers, factorials, bignums).

    Only `^N` / `^(N)` with N in 0..10 is allowed, powers of powers nest at most
    MAX_LEARNER_POWER_DEPTH deep with an effective exponent of at most MAX_LEARNER_POWER,
    and numbers have at most MAX_LEARNER_DIGITS digits.
    The teacher problem is exempt: its own allowlist already bounded it."""
    if line.replace(" ", "") == problem.replace(" ", ""):
        return
    error = StackStudentInputError("STACK answer is too expensive to check")
    if "!" in line or "**" in line or re.search(r"\d{%d}" % (MAX_LEARNER_DIGITS + 1), line):
        raise error
    # Per open paren: (power depth, effective exponent) of the worst power inside it. The
    # effective exponent of a nested power is the product of the exponents along its chain.
    groups, after_group, i = [(0, 0)], (0, 0), 0  # after_group: the group just closed
    while i < len(line):
        char = line[i]
        if char == "(":
            groups.append((0, 0))
        elif char == ")":
            after_group = groups.pop() if len(groups) > 1 else (0, 0)
            groups[-1] = tuple(map(max, groups[-1], after_group))
            i += 1
            continue
        elif char == "^":
            match = _EXPONENT.match(line, i + 1)
            if not match or int(match[1] or match[2]) > MAX_LEARNER_POWER or re.match(r"\s*\^", line[match.end():]):
                raise error
            depth = after_group[0] + 1
            effective = max(int(match[1] or match[2]), 1) * max(after_group[1], 1)
            if depth > MAX_LEARNER_POWER_DEPTH or effective > MAX_LEARNER_POWER:
                raise error
            groups[-1] = tuple(map(max, groups[-1], (depth, effective)))
            i = match.end()
            after_group = (0, 0)
            continue
        if char != " ":
            after_group = (0, 0)
        i += 1


def _validate_step_lines(problem: str, steps, *, allow_empty: bool = False) -> tuple[str, ...]:
    _validate_line(problem, problem=True)
    if not isinstance(steps, list):
        raise StackStudentInputError("STACK steps must be a list of single lines")
    if not steps and allow_empty:
        return ()
    if not steps or len(steps) > MAX_STACK_STEPS:
        raise StackStudentInputError("STACK submissions must contain between 1 and 50 lines")
    lines = tuple(_validate_line(step) for step in steps)
    for line in lines:
        _check_learner_cost(line, problem)
    answer_size = len(problem) + sum(len(line) for line in lines) + len(lines)
    if answer_size > MAX_STACK_ANSWER_CHARS:
        raise StackStudentInputError("STACK answer is too large")
    return lines


def validate_stack_steps(problem: str, steps) -> tuple[str, ...]:
    """Validate saved student lines before replay or persistence."""
    return _validate_step_lines(problem, steps)


def validate_stack_submission(contents, submission) -> tuple[str, ...]:
    """Validate STACK answer data at the normal assignment submission boundary."""
    validate_stack_task_contents(contents)
    if not isinstance(submission, dict):
        raise StackStudentInputError("STACK submission must be an object")
    return _validate_step_lines(
        contents["equation"], submission.get("steps", []), allow_empty=True
    )


# Solved-form predicate: `ok` is true when the last line is a tree of nounor/nounand whose
# leaves are `variable REL real constant`. STACK rejects self-recursive functions, so the
# and/or tree is flattened with subst. No single quotes: it sits in a YAML single-quoted string.
_SOLVED_FORM = (
    "vs:listofvars(first(ta)); lo:[op(p nounor q),op(p nounand q)]; "
    "rc(e):=is(listofvars(e)=[]) and freeof(%i,e) and freeof(inf,e) and freeof(minf,e) and "
    "freeof(infinity,e) and freeof(und,e) and freeof(ind,e) and is(ev(imagpart(rectform(e)),simp)=0); "
    'leaf(e):=not atom(e) and member(op(e),["=","<",">","<=",">="]) and '
    '((member(lhs(e),vs) and rc(rhs(e))) or (op(e)#"=" and member(rhs(e),vs) and rc(lhs(e)))); '
    'sa:last(ans1); L:flatten([subst("[",lo[2],subst("[",lo[1],sa))]); ok:every(leaf,L);'
)


def _stack_expression(problem: str) -> str:
    # Students cannot type nounand/nounor, so only the answer key spells them out.
    return re.sub(r"\bor\b", "nounor", re.sub(r"\band\b", "nounand", problem))


def _solve_statements(problem: str) -> str:
    """Maxima assignments that solve the (or-free) problem into `sol`, read back via feedback."""
    equations = "[" + ",".join(part.strip() for part in re.split(r"\band\b", problem)) + "]"
    unknowns = "[" + ",".join(v for v in "xy" if re.search(rf"\b{v}\b", problem)) + "]"
    return (
        f" sol1:ev(fourier_elim({equations},{unknowns}),simp);"
        f" sol:if is(sol1=ev({equations},simp)) then ev(solve({equations},{unknowns}),simp) else sol1;"
    )


def _question_definition(problem: str, *, solve: bool = False) -> str:
    # This fixed YAML is the only definition sent to STACK. Student text is placed
    # solely in answers; the teacher's problem passed the validate_stack_equation
    # allowlist, so it cannot add statements, quotes or YAML structure.
    solving = ""
    if solve:  # the preview reads Maxima's solution back through the node feedback
        solving = "        truefeedback: 'SOL={#sol#}@@'\n        falsefeedback: 'SOL={#sol#}@@'\n"
    return f"""name: LearnHouse MATH_STEPS pilot
questiontext: '[[input:ans1]] [[validation:ans1]]'
questionvariables: 'ta:[{_stack_expression(problem)}];{_solve_statements(problem) if solve else ""}'
questionsimplify: '0'
assumereal: '1'
specificfeedback: '[[feedback:prt1]]'
input:
  - name: ans1
    type: equiv
    tans: ta
    insertstars: '1'
    mustverify: '0'
    showvalidation: '1'
    options: 'firstline,assume_real'
prt:
  - name: prt1
    autosimplify: '0'
    feedbackvariables: '{_SOLVED_FORM}'
    node:
      - name: '0'
        answertest: EquivFirst
        testoptions: assume_real
        sans: ans1
        tans: ta
        quiet: '0'
        truescore: '0'
        truenextnode: '1'
        falsescore: '0'
        trueanswernote: chain-valid
        falseanswernote: chain-invalid
      - name: '1'
        answertest: AlgEquiv
        sans: ok
        tans: 'true'
        quiet: '{"0" if solve else "1"}'
        truescore: '1'
        falsescore: '0'
        trueanswernote: final-answer
        falseanswernote: continue-working
{solving}"""


def _parse_grade_response(payload) -> StackCheck:
    if not isinstance(payload, dict) or type(payload.get("isgradable")) is not bool:
        raise StackTechnicalError("Malformed STACK response")
    if not payload["isgradable"]:
        if payload.get("prtresults") not in ([], {}):
            raise StackTechnicalError("Malformed STACK response")
        return StackCheck("unsupported")

    results = payload.get("prtresults")
    prt = results.get("prt1") if isinstance(results, dict) else None
    if not isinstance(prt, dict) or prt.get("errors") or prt.get("fverrors"):
        raise StackTechnicalError("Malformed STACK response")
    notes = prt.get("prtanswernotes")
    if not isinstance(notes, list):
        raise StackTechnicalError("Malformed STACK response")
    flat_notes = []
    pending = list(notes)
    while pending:
        note = pending.pop()
        if isinstance(note, str):
            flat_notes.append(note)
        elif isinstance(note, list):
            pending.extend(note)
        else:
            raise StackTechnicalError("Malformed STACK response")

    chain_notes = {note for note in flat_notes if note in ("chain-valid", "chain-invalid")}
    final_notes = {note for note in flat_notes if note in ("final-answer", "continue-working")}
    if len(chain_notes) != 1:
        raise StackTechnicalError("Malformed STACK response")
    if "chain-invalid" in chain_notes:
        if final_notes:
            raise StackTechnicalError("Malformed STACK response")
        return StackCheck("invalid")
    if len(final_notes) != 1:
        raise StackTechnicalError("Malformed STACK response")
    return StackCheck("valid", terminal="final-answer" in final_notes)


async def _post_stack(
    problem: str, lines: tuple[str, ...], *, wait_for_slot: bool, solve: bool = False
) -> dict:
    validate_stack_equation(problem)
    url = (os.getenv("STACK_API_URL") or "").strip()
    if not url:
        raise StackTechnicalError("STACK endpoint is not configured")
    request_body = {
        "questionDefinition": _question_definition(problem, solve=solve),
        "answers": {"ans1": "\n".join((problem, *lines))},
    }
    global _stack_slots
    if _stack_slots is None:
        _stack_slots = asyncio.Semaphore(STACK_MAX_CONCURRENCY)
    slots = _stack_slots
    if wait_for_slot:
        try:
            await asyncio.wait_for(slots.acquire(), STACK_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            raise StackTechnicalError("STACK is busy") from None
    elif slots.locked():
        raise StackTechnicalError("STACK is busy")
    else:
        await slots.acquire()  # free slot: returns without yielding
    try:
        async with httpx.AsyncClient(timeout=STACK_TIMEOUT_SECONDS) as client:
            response = await client.post(url, json=request_body)
        if response.status_code != 200 or len(response.content) > MAX_STACK_RESPONSE_BYTES:
            raise StackTechnicalError("STACK returned an unexpected response")
        payload = response.json()
    except StackTechnicalError:
        raise
    except Exception:
        # Do not propagate response bodies, URLs, or transport exception text.
        raise StackTechnicalError("STACK request failed") from None
    finally:
        slots.release()
    return payload


async def _grade_lines(
    problem: str, lines: tuple[str, ...], *, wait_for_slot: bool
) -> StackCheck:
    return _parse_grade_response(await _post_stack(problem, lines, wait_for_slot=wait_for_slot))


@dataclass(frozen=True)
class StackSolve:
    status: Literal["ok", "no_real_solution", "unsolved", "invalid"]
    reason: str | None = None  # a key of SOLVE_MESSAGES
    solution: str | None = None

    @property
    def message(self) -> str | None:
        return SOLVE_MESSAGES.get(self.reason)


SOLVE_MESSAGES = {
    "unreadable": "The checker cannot read this equation",
    "already_solved": "The equation is already in solved form",
    "unsolved": "The checker could not solve this equation automatically",
    "identity": "The equation is true for every value (an identity)",
    "no_real_solution": "The equation has no real solution",
}


def _solved_piece(piece: str) -> bool:
    """One `var REL value` (either side) with the variable occurring exactly once."""
    return len(re.findall(r"\b[xy]\b", piece)) == 1 and bool(
        re.match(r"\s*[xy]\s*(?:<=|>=|=|<|>)", piece)
        or re.search(r"(?:<=|>=|=|<|>)\s*[xy]\s*$", piece)
    )


async def solve_stack_equation(problem: str) -> StackSolve:
    """Ask STACK/Maxima to solve a teacher problem so the teacher can check it.

    Also reports a problem that is already in solved form. The ``or`` problems are
    not solved (no solution shown), only checked for solved form."""
    validate_stack_equation(problem)
    solve = not re.search(r"\bor\b", problem)
    payload = await _post_stack(problem, (), wait_for_slot=True, solve=solve)
    check = _parse_grade_response(payload)
    if check.status != "valid":
        return StackSolve("invalid", "unreadable")
    if check.terminal:
        return StackSolve("invalid", "already_solved")
    found = re.search(r"SOL=(.*?)@@", str((payload.get("prts") or {}).get("prt1", "")), re.DOTALL)
    solution = found.group(1).strip() if found else None
    unsolved = StackSolve("unsolved", "unsolved")
    if not solution:
        return unsolved
    if solution == "universalset":
        return StackSolve("invalid", "identity")
    if solution in ("emptyset", "[]"):
        return StackSolve("no_real_solution", "no_real_solution", solution)
    pieces = [p for p in re.split(r",|\bor\b|\band\b|[\[\]{}]", solution) if p.strip()]
    if not all(_solved_piece(piece) for piece in pieces):
        return unsolved
    if all("%i" in piece for piece in pieces):
        return StackSolve("no_real_solution", "no_real_solution", solution)
    return StackSolve("ok", None, solution)


def _live_lines(problem: str, previous: str, current: str) -> tuple[str, ...]:
    problem = _validate_line(problem, problem=True)
    if not isinstance(previous, str) or not previous or len(previous) > MAX_STACK_ANSWER_CHARS:
        raise StackStudentInputError("Previous STACK work is empty or too large")
    if any(separator != "\n" and separator in previous for separator in _LINE_SEPARATORS):
        raise StackStudentInputError("Previous STACK work contains an invalid line break")
    prior = previous.split("\n")
    prior = [_validate_line(line) for line in prior]
    current = _validate_line(current)
    for line in (*prior, current):
        _check_learner_cost(line, problem)
    same_problem = prior[0].replace(" ", "") == problem.replace(" ", "")
    lines = tuple((*prior[1:], current) if same_problem else (*prior, current))
    if len(lines) > MAX_STACK_STEPS:
        raise StackStudentInputError("STACK submissions may contain at most 50 steps")
    if len(problem) + sum(map(len, lines)) + len(lines) > MAX_STACK_ANSWER_CHARS:
        raise StackStudentInputError("STACK answer is too large")
    return lines


async def check_stack_step(problem: str, previous: str, current: str) -> StackCheck:
    try:
        lines = _live_lines(problem, previous, current)
    except StackStudentInputError:
        return StackCheck("unsupported")
    return await _grade_lines(problem, lines, wait_for_slot=False)


async def grade_stack_steps(problem: str, steps) -> StackCheck:
    try:
        lines = _validate_step_lines(problem, steps)
    except StackStudentInputError:
        return StackCheck("unsupported")
    return await _grade_lines(problem, lines, wait_for_slot=True)


def public_stack_check(result: StackCheck) -> dict:
    """Return only local status and feedback; never STACK's HTML or answer data."""
    messages = {
        "valid": ("Bước biến đổi hợp lệ.", None),
        "invalid": ("Bước biến đổi chưa đúng.", "invalid_transformation"),
        "unsupported": ("Chưa thể kiểm tra đầu vào này.", "unsupported_input"),
        "check_failed": (
            "Hiện chưa thể kiểm tra do lỗi kỹ thuật. Vui lòng thử lại.",
            "checker_unavailable",
        ),
    }
    feedback, reason = messages[result.status]
    return {
        "status": result.status,
        "feedback": feedback,
        "reason": reason,
        "example": None,
        "terminal": result.status == "valid" and result.terminal,
    }
