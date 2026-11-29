"""Live end-to-end smoke test of the STACK pilot through the real assignments
router and a real STACK + Maxima. Skipped unless STACK_LIVE_URL is set, e.g.

    STACK_LIVE_URL=http://127.0.0.1:3080/grade uv run pytest \
        src/tests/services/math_steps/test_stack_live.py -q -s

Only auth/RBAC, webhooks, analytics, search indexing and certificate side
effects are patched; the math_steps and grading paths run for real.
"""

import os
from contextlib import ExitStack
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from src.core.events.database import get_db_session
from src.db.courses.assignments import Assignment, GradingTypeEnum
from src.routers.courses.assignments import router as assignments_router
from src.security.auth import get_current_user
from src.services.courses.activities.math_steps import stack_v1

pytestmark = pytest.mark.skipif(
    not os.environ.get("STACK_LIVE_URL"), reason="STACK_LIVE_URL not set"
)

_SVC = "src.services.courses.activities.assignments"
_EQ = "x^2-5*x+6=0"
_STACK = {
    "checker_version": "stack_v1",
    "equation": _EQ,
    "stack_coefficients": [1, -5, 6],
}
_GOOD_CHAIN = ["(x-2)*(x-3)=0", "x=2 or x=3"]
_MAX = 10


@pytest.fixture
def stack_url(monkeypatch):
    monkeypatch.setenv("STACK_API_URL", os.environ["STACK_LIVE_URL"])


@pytest.fixture
def who():
    """Mutable holder for the acting user and whether they are a teacher."""
    return {"user": None, "teacher": False}


@pytest.fixture
async def http(db, who, stack_url):
    app = FastAPI()
    app.include_router(assignments_router, prefix="/api/v1/assignments")
    app.dependency_overrides[get_db_session] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: who["user"]

    async def is_teacher(request, user_id, action, *args, **kwargs):
        # Enrolled learners may read; only the teacher may update.
        return who["teacher"] or action == "read"

    with ExitStack() as stack:
        for name in (
            "authorize_assignment_access",
            "check_resource_access",
            "verify_activity_reader_access",
            "track",
            "dispatch_webhooks",
            "record_audit_event",
            "check_course_completion_and_create_certificate",
        ):
            stack.enter_context(patch(f"{_SVC}.{name}", new_callable=AsyncMock))
        stack.enter_context(
            patch(f"{_SVC}.authorization_verify_based_on_roles", side_effect=is_teacher)
        )
        stack.enter_context(patch(f"{_SVC}.index_activity"))
        stack.enter_context(patch(f"{_SVC}.notify_ee_learner_progress"))
        stack.enter_context(
            patch(
                "src.services.feature_notifications.notify_submission_to_grade",
                new_callable=AsyncMock,
            )
        )
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            yield client


async def _assignment(db, org, course, chapter, activity, uuid):
    assignment = Assignment(
        title=uuid,
        description="",
        published=True,
        grading_type=GradingTypeEnum.NUMERIC,
        auto_grading=True,
        org_id=org.id,
        course_id=course.id,
        chapter_id=chapter.id,
        activity_id=activity.id,
        assignment_uuid=uuid,
        creation_date=str(datetime.now()),
        update_date=str(datetime.now()),
    )
    db.add(assignment)
    await db.commit()
    return uuid


def _body(contents):
    return {
        "title": "Task",
        "description": "",
        "hint": "",
        "assignment_type": "MATH_STEPS",
        "contents": contents,
        "max_grade_value": _MAX,
    }


class _Flow:
    def __init__(self, http, who, teacher, learner, assignment_uuid):
        self.http, self.who = http, who
        self.teacher, self.learner, self.a = teacher, learner, assignment_uuid

    def as_(self, role):
        self.who["teacher"] = role == "teacher"
        self.who["user"] = self.teacher if role == "teacher" else self.learner

    async def create(self, contents):
        self.as_("teacher")
        return await self.http.post(
            f"/api/v1/assignments/{self.a}/tasks", json=_body(contents)
        )

    async def check(self, task, previous, current):
        self.as_("learner")
        response = await self.http.post(
            f"/api/v1/assignments/{self.a}/tasks/{task}/check_step",
            json={"previous": previous, "current": current},
        )
        assert response.status_code == 200, response.text
        return response.json()

    async def save(self, task, steps):
        self.as_("learner")
        # The web client never sends a grade.
        return await self.http.put(
            f"/api/v1/assignments/{self.a}/tasks/{task}/submissions",
            json={"task_submission": {"steps": steps}, "grade": 0},
        )

    async def submit(self):
        self.as_("learner")
        response = await self.http.post(f"/api/v1/assignments/{self.a}/submissions")
        assert response.status_code == 200, response.text
        return response.json()

    async def task_submission(self, task):
        self.as_("learner")
        response = await self.http.get(
            f"/api/v1/assignments/{self.a}/tasks/{task}/submissions/me"
        )
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
def flow_factory(http, who, db, org, course, chapter, activity, admin_user, regular_user):
    async def make(uuid):
        await _assignment(db, org, course, chapter, activity, uuid)
        return _Flow(http, who, admin_user, regular_user, uuid)

    return make


def _chain(*steps):
    return "\n".join((_EQ, *steps))


class TestStackLive:
    async def test_stack_flow_end_to_end(self, flow_factory, http, who):
        flow = await flow_factory("assignment_live_good")

        # 1. Teacher creates; a complex-root quadratic is rejected specifically.
        bad = await flow.create({"checker_version": "stack_v1", "equation": "x^2+1=0"})
        assert bad.status_code == 400 and bad.json()["detail"]["code"] == "no_real_solution"
        created = await flow.create(_STACK)
        assert created.status_code == 200, created.text
        task = created.json()["assignment_task_uuid"]

        # 2. Learner payload keeps checker_version, hides the coefficients.
        flow.as_("learner")
        read = await http.get(f"/api/v1/assignments/task/{task}")
        assert read.status_code == 200, read.text
        contents = read.json()["contents"]
        assert contents["checker_version"] == "stack_v1"
        assert contents["equation"] == _EQ
        assert not any(key.startswith("stack_") for key in contents)

        # 3. check_step with the web client's contract (full chain as previous).
        result = await flow.check(task, _EQ, "(x-2)*(x-3)=0")
        assert (result["status"], result["terminal"]) == ("valid", False)
        previous = _chain("(x-2)*(x-3)=0")
        assert (await flow.check(task, previous, "x=2"))["status"] == "invalid"
        result = await flow.check(task, previous, "x=2 or x=3")
        assert (result["status"], result["terminal"]) == ("valid", True)
        assert (await flow.check(task, _EQ, "x^^2=)"))["status"] == "unsupported"

        # 4. Save progress, re-open, restore check.
        saved = await flow.save(task, _GOOD_CHAIN)
        assert saved.status_code == 200, saved.text
        assert (await flow.task_submission(task))["task_submission"] == {
            "steps": _GOOD_CHAIN
        }
        result = await flow.check(task, _chain(_GOOD_CHAIN[0]), _GOOD_CHAIN[-1])
        assert (result["status"], result["terminal"]) == ("valid", True)

        # 5. Submit: graded server-side at full marks despite the client's grade 0.
        submitted = await flow.submit()
        assert submitted["submission_status"] == "GRADED", submitted
        assert (await flow.task_submission(task))["grade"] == _MAX

    async def test_wrong_chain_scores_zero(self, flow_factory):
        flow = await flow_factory("assignment_live_wrong")
        task = (await flow.create(_STACK)).json()["assignment_task_uuid"]
        assert (await flow.save(task, ["(x-2)*(x-3)=0", "x=2"])).status_code == 200
        submitted = await flow.submit()
        assert submitted["submission_status"] == "GRADED", submitted
        assert (await flow.task_submission(task))["grade"] == 0

    async def test_stack_outage_leaves_submission_pending_for_regrade(
        self, flow_factory, monkeypatch
    ):
        flow = await flow_factory("assignment_live_outage")
        task = (await flow.create(_STACK)).json()["assignment_task_uuid"]
        assert (await flow.save(task, _GOOD_CHAIN)).status_code == 200

        monkeypatch.setenv("STACK_API_URL", "http://127.0.0.1:9/grade")
        result = await flow.check(task, _EQ, "(x-2)*(x-3)=0")
        assert result["status"] == "check_failed"
        submitted = await flow.submit()
        assert submitted["submission_status"] == "SUBMITTED", submitted

    async def test_linear_v1_still_works(self, flow_factory):
        flow = await flow_factory("assignment_live_linear")
        bad = await flow.create({"equation": "x=4"})
        assert bad.status_code == 400
        assert bad.json()["detail"].startswith("Invalid MATH_STEPS equation")

        created = await flow.create({"equation": "2(x+3)=10"})
        assert created.status_code == 200, created.text
        task = created.json()["assignment_task_uuid"]
        assert (await flow.check(task, "2(x+3)=10", "2x+6=10"))["status"] == "valid"
        assert (await flow.save(task, ["2x+6=10", "2x=4", "x=2"])).status_code == 200
        submitted = await flow.submit()
        assert submitted["submission_status"] == "GRADED", submitted
        assert (await flow.task_submission(task))["grade"] == _MAX


# Free-form problems (no answer key): (problem, correct chain, wrong chain).
_CHAINS = {
    "irrational": ("x^2-4*x+1=0",
        ["(x-2)^2=3", "x-2=sqrt(3) or x-2=-sqrt(3)", "x=2+sqrt(3) or x=2-sqrt(3)"],
        ["(x-2)^2=3", "x-2=sqrt(3)", "x=2+sqrt(3)"]),
    "denominator": ("x^2/(x-1)=1/(x-1)", ["(x^2-1)/(x-1)=0", "x+1=0", "x=-1"],
        ["x^2=1", "x=1 or x=-1"]),
    "abs": ("abs(x-1)=3", ["x-1=3 or x-1=-3", "x=4 or x=-2"], ["x-1=3", "x=4"]),
    "inequality": ("-2*x>4", ["x<-2"], ["x>-2"]),
    "quad_inequality": ("x^2-5*x+6<0", ["(x-2)*(x-3)<0", "x>2 and x<3"],
        ["(x-2)*(x-3)<0", "x<2 or x>3"]),
    "system": ("x+y=3 and x-y=1", ["2*x=4 and x-y=1", "x=2 and y=1"],
        ["2*x=4 and x-y=1", "x=2 and y=2"]),
}


@pytest.mark.usefixtures("stack_url")
class TestFreeFormLive:
    @pytest.mark.parametrize("name", list(_CHAINS))
    async def test_correct_chain_is_valid_and_terminal(self, name):
        problem, good, _ = _CHAINS[name]
        result = await stack_v1.grade_stack_steps(problem, good)
        assert (result.status, result.terminal) == ("valid", True)

    @pytest.mark.parametrize("name", list(_CHAINS))
    async def test_wrong_chain_is_invalid(self, name):
        problem, _, bad = _CHAINS[name]
        assert (await stack_v1.grade_stack_steps(problem, bad)).status == "invalid"

    @pytest.mark.parametrize("name", list(_CHAINS))
    async def test_preview_solves_each_supported_type(self, name):
        solved = await stack_v1.solve_stack_equation(_CHAINS[name][0])
        assert solved.status == "ok" and solved.solution, solved

    @pytest.mark.parametrize(
        "problem, status",
        [
            ("x^2+1=0", "no_real_solution"),
            ("x=3", "invalid"),
            ("x=1 and y=2", "invalid"),
            ("x+1=x+1", "invalid"),
            ("x^5-x-1=0", "unsolved"),
        ],
    )
    async def test_preview_rejects_unusable_problems(self, problem, status):
        assert (await stack_v1.solve_stack_equation(problem)).status == status

    async def test_legacy_quadratic_with_coefficients_grades_with_the_new_template(self):
        assert stack_v1.validate_math_steps_task_config("MATH_STEPS", _STACK) is True
        good = await stack_v1.grade_stack_steps(_EQ, _GOOD_CHAIN)
        assert (good.status, good.terminal) == ("valid", True)
        assert (await stack_v1.grade_stack_steps(_EQ, ["(x-2)*(x-3)=0", "x=2"])).terminal is False
        assert (await stack_v1.grade_stack_steps(_EQ, ["x=4"])).status == "invalid"

    async def test_preview_endpoint_and_free_form_task_flow(self, flow_factory, http):
        flow = await flow_factory("assignment_live_free_form")
        flow.as_("teacher")
        url = f"/api/v1/assignments/{flow.a}/tasks/stack_preview"
        ok = await http.post(url, json={"equation": "abs(x-1)=3"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["status"] == "ok" and ok.json()["solution"]
        solved = await http.post(url, json={"equation": "x=3"})
        assert (solved.json()["status"], solved.json()["reason"]) == ("invalid", "already_solved")
        star = (await http.post(url, json={"equation": "2x=4"})).json()
        assert (star["status"], star["reason"]) == ("invalid", "implicit_multiplication")

        # Already-solved problems cannot be saved; a free-form task grades end to end.
        rejected = await flow.create({"checker_version": "stack_v1", "equation": "x=3"})
        assert rejected.status_code == 400
        assert rejected.json()["detail"]["code"] == "already_solved"
        assert rejected.json()["detail"]["message"].startswith("Invalid MATH_STEPS checker configuration: ")
        created = await flow.create({"checker_version": "stack_v1", "equation": "abs(x-1)=3"})
        assert created.status_code == 200, created.text
        task = created.json()["assignment_task_uuid"]
        result = await flow.check(task, "abs(x-1)=3", "x-1=3 or x-1=-3")
        assert (result["status"], result["terminal"]) == ("valid", False)
        assert (await flow.check(task, "abs(x-1)=3", "x=4"))["status"] == "invalid"
        assert (await flow.save(task, _CHAINS["abs"][1])).status_code == 200
        assert (await flow.submit())["submission_status"] == "GRADED"
        assert (await flow.task_submission(task))["grade"] == _MAX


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


@pytest.mark.usefixtures("stack_url")
class TestMaximaConstantsLive:
    @pytest.mark.parametrize(
        "problem,line", [("2*x+3=7", "x=inf"), ("x^2-5*x+6=0", "x=minf")]
    )
    async def test_special_constants_get_no_credit(self, problem, line):
        result = await stack_v1.grade_stack_steps(problem, [line])
        assert (result.status, result.terminal) != ("valid", True), result

    @pytest.mark.parametrize("line", ["x=inf", "x=minf", "x=infinity", "x=und", "x=ind"])
    async def test_solved_form_predicate_rejects_constants_on_its_own(self, line):
        # Bypasses the learner-line allowlist to exercise the STACK-side defense.
        result = await stack_v1._grade_lines("2*x+3=7", (line,), wait_for_slot=True)
        assert result.terminal is False, result

    async def test_correct_chain_still_full_marks(self):
        result = await stack_v1.grade_stack_steps("2*x+3=7", ["2*x=4", "x=2"])
        assert (result.status, result.terminal) == ("valid", True)
