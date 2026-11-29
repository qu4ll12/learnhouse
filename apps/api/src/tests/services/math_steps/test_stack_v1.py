"""STACK pilot: bounded author config and learner-safe REST grading."""

import asyncio

import httpx
import pytest
from fastapi import HTTPException
from unittest.mock import AsyncMock, patch

from src.db.courses.assignments import (
    Assignment,
    AssignmentTaskCreate,
    AssignmentTaskTypeEnum,
    AssignmentTaskUpdate,
)
from src.services.courses.activities.assignments import _strip_answer_key
from src.services.courses.activities.assignments import (
    create_assignment_task,
    preview_stack_equation,
    read_assignment_task,
    read_assignment_tasks,
    update_assignment_task,
)
from src.security.rbac import AccessAction
from src.services.courses.activities.math_steps import stack_v1


_CONTENTS = {
    "equation": "x^2 - 5*x + 6 = 0",
    "checker_version": "stack_v1",
    "stack_coefficients": [1, -5, 6],
}
_REAL_ASYNC_CLIENT = httpx.AsyncClient


def _install_stack_response(monkeypatch, payload=None, *, exception=None):
    real_client = _REAL_ASYNC_CLIENT
    seen = []

    def handler(request):
        seen.append((request.url.path, httpx.Request("POST", request.url, content=request.content)))
        if exception:
            raise exception
        return httpx.Response(200, json=payload)

    monkeypatch.setattr(
        stack_v1.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    monkeypatch.setenv("STACK_API_URL", "http://stack.test/grade")
    return seen


@pytest.fixture(autouse=True)
def _stack_url(monkeypatch):
    monkeypatch.setenv("STACK_API_URL", "http://stack.test/grade")


@pytest.fixture(autouse=True)
def stack_solve():
    """The create/update solve call; individual tests change its return value."""
    with patch(
        "src.services.courses.activities.assignments.solve_stack_equation",
        new_callable=AsyncMock,
        return_value=stack_v1.StackSolve("ok", None, "[x = 2] or [x = 3]"),
    ) as mock:
        yield mock


class TestStackConfiguration:
    def test_stored_equation_is_all_that_is_validated(self):
        assert stack_v1.validate_stack_task_contents(_CONTENTS) is None
        free_form = {"checker_version": "stack_v1", "equation": "abs(x-1)=3"}
        assert stack_v1.validate_stack_task_contents(free_form) is None

    @pytest.mark.parametrize(
        "contents",
        [
            {**_CONTENTS, "stack_question_definition": "questionvariables: unsafe"},
            {**_CONTENTS, "teacher_answer": "x=2"},
            {**_CONTENTS, "equation": "x^2-5*x+6=0\nquestionvariables: 'bad'"},
            {**_CONTENTS, "equation": "x=1;y=2"},
            {"checker_version": "stack_v1"},
        ],
    )
    def test_rejects_untrusted_author_config(self, contents):
        with pytest.raises(stack_v1.StackConfigurationError):
            stack_v1.validate_stack_task_contents(contents)

    def test_task_config_validation_preserves_legacy_and_rejects_unknown_versions(self):
        assert stack_v1.validate_math_steps_task_config(
            AssignmentTaskTypeEnum.MATH_STEPS, {"equation": "2x+6=10"}
        ) is False
        assert stack_v1.validate_math_steps_task_config(
            AssignmentTaskTypeEnum.CUSTOM, {"checker_version": "custom", "stack_layout": []}
        ) is False
        assert stack_v1.validate_math_steps_task_config(
            AssignmentTaskTypeEnum.MATH_STEPS, _CONTENTS
        ) is True
        with pytest.raises(stack_v1.StackConfigurationError):
            stack_v1.validate_math_steps_task_config(
                AssignmentTaskTypeEnum.MATH_STEPS,
                {**_CONTENTS, "checker_version": "unknown"},
            )
        with pytest.raises(stack_v1.StackConfigurationError):
            stack_v1.validate_math_steps_task_config(
                AssignmentTaskTypeEnum.MATH_STEPS,
                {"equation": _CONTENTS["equation"], "stack_coefficients": [1, -5, 6]},
            )


async def _create_parent_assignment(db, org, course, chapter, activity):
    assignment = Assignment(
        title="STACK pilot",
        description="",
        published=True,
        grading_type="NUMERIC",
        org_id=org.id,
        course_id=course.id,
        chapter_id=chapter.id,
        activity_id=activity.id,
        assignment_uuid="assignment_stack_config_test",
        creation_date="2026-01-01",
        update_date="2026-01-01",
    )
    db.add(assignment)
    await db.commit()
    await db.refresh(assignment)
    return assignment


class TestNormalTaskCrudValidation:
    async def test_create_accepts_valid_stack_config_and_rejects_bad_equation(
        self, db, org, course, chapter, activity, admin_user
    ):
        await _create_parent_assignment(db, org, course, chapter, activity)
        valid = AssignmentTaskCreate(
            title="Quadratic",
            description="",
            hint="",
            assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
            contents=_CONTENTS,
        )
        invalid = valid.model_copy(
            update={"contents": {**_CONTENTS, "equation": "x^2-5*x+7"}}
        )
        with patch(
            "src.services.courses.activities.assignments.authorize_assignment_access",
            new_callable=AsyncMock,
        ), patch("src.services.courses.activities.assignments.index_activity"):
            created = await create_assignment_task(
                None, "assignment_stack_config_test", valid, admin_user, db
            )
            assert created.contents == _CONTENTS
            with pytest.raises(HTTPException) as error:
                await create_assignment_task(
                    None, "assignment_stack_config_test", invalid, admin_user, db
                )
        assert error.value.status_code == 400

    async def test_learner_task_reads_hide_stack_config(
        self, db, org, course, chapter, activity, admin_user, regular_user
    ):
        await _create_parent_assignment(db, org, course, chapter, activity)
        task_data = AssignmentTaskCreate(
            title="Quadratic",
            description="",
            hint="",
            assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
            contents=_CONTENTS,
        )
        with patch(
            "src.services.courses.activities.assignments.authorize_assignment_access",
            new_callable=AsyncMock,
        ), patch("src.services.courses.activities.assignments.index_activity"):
            created = await create_assignment_task(
                None, "assignment_stack_config_test", task_data, admin_user, db
            )
        with patch(
            "src.services.courses.activities.assignments.authorize_assignment_access",
            new_callable=AsyncMock,
        ), patch(
            "src.services.courses.activities.assignments._is_assignment_instructor",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "src.services.courses.activities.assignments._student_may_see_answer_key",
            new_callable=AsyncMock,
            return_value=False,
        ):
            single = await read_assignment_task(
                None, created.assignment_task_uuid, regular_user, db
            )
            listed = await read_assignment_tasks(
                None, "assignment_stack_config_test", regular_user, db
            )

        learner_contents = {
            "equation": _CONTENTS["equation"],
            "checker_version": "stack_v1",
        }
        assert single.contents == learner_contents
        assert listed[0].contents == learner_contents

    async def test_partial_update_keeps_config_and_rejects_bad_equation(
        self, db, org, course, chapter, activity, admin_user
    ):
        await _create_parent_assignment(db, org, course, chapter, activity)
        task_data = AssignmentTaskCreate(
            title="Quadratic",
            description="",
            hint="",
            assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
            contents=_CONTENTS,
        )
        with patch(
            "src.services.courses.activities.assignments.authorize_assignment_access",
            new_callable=AsyncMock,
        ), patch("src.services.courses.activities.assignments.index_activity"):
            created = await create_assignment_task(
                None, "assignment_stack_config_test", task_data, admin_user, db
            )
            updated = await update_assignment_task(
                None,
                created.assignment_task_uuid,
                AssignmentTaskUpdate(title="Renamed"),
                admin_user,
                db,
            )
            assert updated.title == "Renamed" and updated.contents == _CONTENTS

            with pytest.raises(HTTPException) as error:
                await update_assignment_task(
                    None,
                    created.assignment_task_uuid,
                    AssignmentTaskUpdate(
                        contents={**_CONTENTS, "equation": "x^2-5*x+7"}
                    ),
                    admin_user,
                    db,
                )
        assert error.value.status_code == 400


class TestStackRequests:
    def test_prt_node_notes_can_be_flat_or_nested(self):
        result = stack_v1._parse_grade_response(
            {
                "isgradable": True,
                "prtresults": {
                    "prt1": {
                        "prtanswernotes": [["chain-valid"], ["final-answer"]]
                    }
                },
            }
        )
        assert result == stack_v1.StackCheck("valid", terminal=True)

    @pytest.mark.asyncio
    async def test_live_check_replays_original_and_prior_chain_only_in_answers(self, monkeypatch):
        seen = _install_stack_response(
            monkeypatch,
            {
                "isgradable": True,
                "prtresults": {
                    "prt1": {"prtanswernotes": ["chain-valid", "final-answer"]}
                },
            },
        )

        result = await stack_v1.check_stack_step(
            _CONTENTS["equation"],
            "x^2 - 5*x + 6 = 0\n(x-2)*(x-3)=0",
            "x=3 or x=2",
        )

        assert result.status == "valid" and result.terminal
        assert len(seen) == 1 and seen[0][0] == "/grade"
        request = seen[0][1]
        import json

        payload = json.loads(request.content)
        assert payload["answers"] == {
            "ans1": "x^2 - 5*x + 6 = 0\n(x-2)*(x-3)=0\nx=3 or x=2"
        }
        definition = payload["questionDefinition"]
        assert "ta:[x^2 - 5*x + 6 = 0];" in definition
        assert "x=3 or x=2" not in definition
        assert "answertest: AlgEquiv" in definition and "EqualComAss" not in definition
        assert "SOL=" not in definition

    @pytest.mark.asyncio
    async def test_persisted_replay_anchors_on_the_stored_problem(self, monkeypatch):
        seen = _install_stack_response(
            monkeypatch,
            {
                "isgradable": True,
                "prtresults": {
                    "prt1": {"prtanswernotes": ["chain-valid", "final-answer"]}
                },
            },
        )

        result = await stack_v1.grade_stack_steps(
            _CONTENTS["equation"],
            ["(x-2)*(x-3)=0", "x=2 or x=3"],
        )

        assert result.status == "valid" and result.terminal
        import json

        payload = json.loads(seen[0][1].content)
        assert payload["answers"]["ans1"] == (
            "x^2 - 5*x + 6 = 0\n(x-2)*(x-3)=0\nx=2 or x=3"
        )

    @pytest.mark.asyncio
    async def test_bad_math_is_not_a_technical_error(self, monkeypatch):
        _install_stack_response(
            monkeypatch,
            {
                "isgradable": True,
                "prtresults": {
                    "prt1": {"prtanswernotes": ["chain-valid", "continue-working"]}
                },
            },
        )
        result = await stack_v1.check_stack_step(
            _CONTENTS["equation"], "x^2-5*x+6=0", "(x-2)*(x-3)=0"
        )
        assert result.status == "valid" and not result.terminal

        _install_stack_response(
            monkeypatch,
            {
                "isgradable": True,
                "prtresults": {"prt1": {"prtanswernotes": ["chain-invalid"]}},
            },
        )
        result = await stack_v1.check_stack_step(
            _CONTENTS["equation"], "x^2-5*x+6=0", "x=4"
        )
        assert result.status == "invalid"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("prtresults", [[], {}])
    async def test_ungradable_student_input_is_not_a_stack_outage(self, monkeypatch, prtresults):
        seen = _install_stack_response(
            monkeypatch, {"isgradable": False, "prtresults": prtresults}
        )
        result = await stack_v1.check_stack_step(
            _CONTENTS["equation"], "x^2-5*x+6=0", "x=("
        )
        assert result.status == "unsupported"
        assert len(seen) == 1

    @pytest.mark.asyncio
    async def test_timeout_and_malformed_upstream_are_technical_errors(self, monkeypatch):
        _install_stack_response(
            monkeypatch,
            exception=httpx.ConnectTimeout("private upstream text"),
        )
        with pytest.raises(stack_v1.StackTechnicalError):
            await stack_v1.check_stack_step(
                _CONTENTS["equation"], _CONTENTS["equation"], "x=2"
            )

        _install_stack_response(monkeypatch, {"isgradable": "yes"})
        with pytest.raises(stack_v1.StackTechnicalError):
            await stack_v1.check_stack_step(
                _CONTENTS["equation"], _CONTENTS["equation"], "x=2"
            )

    def test_student_lines_are_bounded_and_cannot_add_lines(self):
        for steps in (
            ["x=2\nquestionvariables: 'bad'"],
            ["x" * (stack_v1.MAX_STACK_LINE_CHARS + 1)],
            ["x=2"] * (stack_v1.MAX_STACK_STEPS + 1),
        ):
            with pytest.raises(stack_v1.StackStudentInputError):
                stack_v1.validate_stack_steps(_CONTENTS["equation"], steps)

    def test_public_result_and_learner_task_contents_hide_internal_config(self):
        result = stack_v1.StackCheck("valid", terminal=True)
        public = stack_v1.public_stack_check(result)
        assert public == {
            "status": "valid",
            "feedback": public["feedback"],
            "reason": None,
            "example": None,
            "terminal": True,
        }

        learner = _strip_answer_key(
            {**_CONTENTS, "stack_question_definition": "internal gold"},
            assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
        )
        assert learner == {
            "equation": _CONTENTS["equation"],
            "checker_version": "stack_v1",
        }
        assert _CONTENTS["stack_coefficients"] == [1, -5, 6]


_AUTH = "src.services.courses.activities.assignments.authorize_assignment_access"
_INDEX = "src.services.courses.activities.assignments.index_activity"


def _math_task(contents):
    return AssignmentTaskCreate(
        title="T",
        description="",
        hint="",
        assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
        contents=contents,
    )


class TestStackNotConfigured:
    async def test_create_rejects_stack_task_without_stack_url(
        self, db, org, course, chapter, activity, admin_user, monkeypatch
    ):
        monkeypatch.delenv("STACK_API_URL", raising=False)
        await _create_parent_assignment(db, org, course, chapter, activity)
        task = AssignmentTaskCreate(
            title="Quadratic",
            description="",
            hint="",
            assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
            contents=_CONTENTS,
        )
        with patch(
            "src.services.courses.activities.assignments.authorize_assignment_access",
            new_callable=AsyncMock,
        ):
            with pytest.raises(HTTPException) as exc:
                await create_assignment_task(
                    None, "assignment_stack_config_test", task, admin_user, db
                )
        assert exc.value.status_code == 400
        assert exc.value.detail == {
            "code": "stack_not_configured",
            "message": "Invalid MATH_STEPS checker configuration: STACK is not configured on this server",
            "params": {},
        }


class TestStackSolveOutcomes:
    """create/update re-run the server-side STACK solve (mocked here)."""

    async def _create(self, db, contents):
        with patch(_AUTH, new_callable=AsyncMock), patch(_INDEX):
            return await create_assignment_task(
                None, "assignment_stack_config_test", _math_task(contents), None, db
            )

    async def _update(self, db, uuid, **fields):
        with patch(_AUTH, new_callable=AsyncMock), patch(_INDEX):
            return await update_assignment_task(
                None, uuid, AssignmentTaskUpdate(**fields), None, db
            )

    @pytest.fixture(autouse=True)
    async def _parent(self, db, org, course, chapter, activity):
        await _create_parent_assignment(db, org, course, chapter, activity)

    async def test_allowlist_failure_is_400_without_a_stack_call(self, db, stack_solve):
        with pytest.raises(HTTPException) as error:
            await self._create(db, {**_CONTENTS, "equation": "2x=4"})
        assert error.value.status_code == 400
        assert error.value.detail["code"] == "implicit_multiplication"
        assert error.value.detail["message"].startswith("Invalid MATH_STEPS checker configuration: ")
        assert "*" in error.value.detail["message"]
        stack_solve.assert_not_awaited()

    @pytest.mark.parametrize(
        "status, reason",
        [
            ("no_real_solution", "no_real_solution"),
            ("invalid", "already_solved"),
        ],
    )
    async def test_create_and_update_reject_unusable_equations(
        self, db, stack_solve, status, reason
    ):
        created = await self._create(db, _CONTENTS)
        stack_solve.return_value = stack_v1.StackSolve(status, reason)
        bad = {"checker_version": "stack_v1", "equation": "x^2+1=0"}
        with pytest.raises(HTTPException) as error:
            await self._create(db, bad)
        expected = {
            "code": reason,
            "message": f"Invalid MATH_STEPS checker configuration: {stack_v1.SOLVE_MESSAGES[reason]}",
            "params": {},
        }
        assert error.value.status_code == 400
        assert error.value.detail == expected
        with pytest.raises(HTTPException) as error:
            await self._update(db, created.assignment_task_uuid, contents=bad)
        assert error.value.status_code == 400
        assert error.value.detail == expected

    async def test_unsolved_equation_is_saved(self, db, stack_solve):
        stack_solve.return_value = stack_v1.StackSolve("unsolved", "unsolved")
        created = await self._create(
            db, {"checker_version": "stack_v1", "equation": "x^5-x-1=0"}
        )
        assert created.contents["equation"] == "x^5-x-1=0"

    async def test_stack_down_is_503_on_create_and_update(self, db, stack_solve):
        created = await self._create(db, _CONTENTS)
        stack_solve.side_effect = stack_v1.StackTechnicalError("down")
        new = {"checker_version": "stack_v1", "equation": "abs(x-1)=3"}
        with pytest.raises(HTTPException) as error:
            await self._create(db, new)
        assert error.value.status_code == 503
        with pytest.raises(HTTPException) as error:
            await self._update(db, created.assignment_task_uuid, contents=new)
        assert error.value.status_code == 503

    async def test_unchanged_equation_skips_stack_so_other_edits_work_while_it_is_down(
        self, db, stack_solve
    ):
        created = await self._create(db, _CONTENTS)
        assert stack_solve.await_count == 1
        stack_solve.side_effect = stack_v1.StackTechnicalError("down")
        renamed = await self._update(db, created.assignment_task_uuid, title="Renamed")
        explained = await self._update(
            db,
            created.assignment_task_uuid,
            contents={**_CONTENTS, "explanation": "new"},
        )
        assert renamed.title == "Renamed" and explained.contents["explanation"] == "new"
        assert stack_solve.await_count == 1

    async def test_changed_equation_is_solved_again(self, db, stack_solve):
        created = await self._create(db, _CONTENTS)
        await self._update(
            db,
            created.assignment_task_uuid,
            contents={"checker_version": "stack_v1", "equation": "-2*x>4"},
        )
        assert stack_solve.await_count == 2
        assert stack_solve.await_args.args == ("-2*x>4",)

    async def test_equation_is_locked_once_learners_saved_work(self, db, stack_solve, admin_user):
        from datetime import datetime
        from src.db.courses.assignments import AssignmentTask, AssignmentTaskSubmission
        from sqlmodel import select

        created = await self._create(db, _CONTENTS)
        task = (await db.execute(
            select(AssignmentTask).where(AssignmentTask.assignment_task_uuid == created.assignment_task_uuid)
        )).scalars().one()
        now = str(datetime.now())
        db.add(AssignmentTaskSubmission(
            assignment_task_submission_uuid="ats_locked",
            task_submission={"steps": ["(x-2)*(x-3)=0"]},
            task_submission_grade_feedback="",
            assignment_type=AssignmentTaskTypeEnum.MATH_STEPS,
            user_id=admin_user.id,
            activity_id=task.activity_id,
            course_id=task.course_id,
            chapter_id=task.chapter_id,
            assignment_task_id=task.id,
            creation_date=now,
            update_date=now,
        ))
        await db.commit()

        with pytest.raises(HTTPException) as error:
            await self._update(
                db, created.assignment_task_uuid,
                contents={"checker_version": "stack_v1", "equation": "abs(x-1)=3"},
            )
        assert error.value.status_code == 400
        assert error.value.detail["code"] == "equation_locked"
        assert stack_solve.await_count == 1
        # Other edits, including the explanation, still go through.
        updated = await self._update(
            db, created.assignment_task_uuid, contents={**_CONTENTS, "explanation": "new"}
        )
        assert updated.contents["explanation"] == "new"


class TestStackPreview:
    @pytest.fixture(autouse=True)
    async def _parent(self, db, org, course, chapter, activity, admin_user):
        await _create_parent_assignment(db, org, course, chapter, activity)
        self.user = admin_user

    async def _preview(self, db, equation):
        with patch(_AUTH, new_callable=AsyncMock):
            return await preview_stack_equation(
                None, "assignment_stack_config_test", equation, self.user, db
            )

    async def test_returns_the_solve_result(self, db, stack_solve):
        stack_solve.return_value = stack_v1.StackSolve("ok", None, "[x = 2]")
        assert await self._preview(db, "x-2=0") == {
            "status": "ok", "reason": None, "message": None, "params": {}, "solution": "[x = 2]"
        }
        stack_solve.return_value = stack_v1.StackSolve(
            "no_real_solution", "no_real_solution", "emptyset"
        )
        result = await self._preview(db, "x^2+1=0")
        assert result["status"] == "no_real_solution" and result["reason"] == "no_real_solution"
        assert result["message"] == "The equation has no real solution"

    async def test_allowlist_failure_is_invalid_without_a_stack_call(self, db, stack_solve):
        result = await self._preview(db, "2x=4")
        assert result["status"] == "invalid" and result["reason"] == "implicit_multiplication"
        assert "*" in result["message"] and result["params"] == {}
        result = await self._preview(db, "x=1#")
        assert result["reason"] == "char_not_allowed" and result["params"] == {"token": "'#'"}
        stack_solve.assert_not_awaited()

    async def test_stack_trouble_is_check_failed(self, db, stack_solve):
        stack_solve.side_effect = stack_v1.StackTechnicalError("STACK is busy")
        assert await self._preview(db, "x-2=0") == {
            "status": "check_failed", "reason": "checker_unavailable", "message": "STACK is busy",
            "params": {}, "solution": None
        }

    async def test_stack_solves_are_rate_limited_per_teacher(self, db, stack_solve, admin_user):
        from src.services.courses.activities.assignments import STACK_CHECKS_PER_MINUTE as limit
        from src.tests.services.math_steps.test_check_step_rate_limit import _fake_limiter

        stack_solve.return_value = stack_v1.StackSolve("ok", None, "[x = 2]")
        with patch(_AUTH, new_callable=AsyncMock), patch(
            "src.services.courses.activities.assignments.check_rate_limit",
            side_effect=_fake_limiter(),
        ) as limiter:
            for _i in range(limit):
                await preview_stack_equation(None, "assignment_stack_config_test", "x-2=0", admin_user, db)
            # Allowlist rejections never reach STACK, so they are not counted.
            await preview_stack_equation(None, "assignment_stack_config_test", "2x=4", admin_user, db)
            with pytest.raises(HTTPException) as error:
                await preview_stack_equation(None, "assignment_stack_config_test", "x-2=0", admin_user, db)
        assert error.value.status_code == 429
        assert error.value.headers == {"Retry-After": "42"}
        assert stack_solve.await_count == limit
        assert {c.kwargs["key"] for c in limiter.call_args_list} == {f"stack_preview:{admin_user.id}"}

    async def test_requires_task_update_permission(self, db, stack_solve):
        with patch(
            _AUTH,
            new_callable=AsyncMock,
            side_effect=HTTPException(status_code=403, detail="no"),
        ) as authorize:
            with pytest.raises(HTTPException) as error:
                await preview_stack_equation(
                    None, "assignment_stack_config_test", "x-2=0", None, db
                )
        assert error.value.status_code == 403
        assert authorize.await_args.args[-1] == AccessAction.UPDATE
        stack_solve.assert_not_awaited()

    async def test_unknown_assignment_is_404(self, db):
        with pytest.raises(HTTPException) as error:
            await preview_stack_equation(None, "missing", "x-2=0", None, db)
        assert error.value.status_code == 404


class TestLinearEquationValidation:
    async def _update(self, db, uuid, admin_user, **fields):
        with patch(_AUTH, new_callable=AsyncMock), patch(_INDEX):
            return await update_assignment_task(
                None, uuid, AssignmentTaskUpdate(**fields), admin_user, db
            )

    async def test_create_checks_equation_but_allows_empty_contents(
        self, db, org, course, chapter, activity, admin_user
    ):
        await _create_parent_assignment(db, org, course, chapter, activity)
        with patch(_AUTH, new_callable=AsyncMock), patch(_INDEX):
            await create_assignment_task(
                None, "assignment_stack_config_test", _math_task({}), admin_user, db
            )
            with pytest.raises(HTTPException) as error:
                await create_assignment_task(
                    None,
                    "assignment_stack_config_test",
                    _math_task({"equation": "x=4"}),
                    admin_user,
                    db,
                )
        assert error.value.status_code == 400
        assert error.value.detail.startswith("Invalid MATH_STEPS equation")

    async def test_update_validates_changed_equation_only(
        self, db, org, course, chapter, activity, admin_user
    ):
        await _create_parent_assignment(db, org, course, chapter, activity)
        with patch(_AUTH, new_callable=AsyncMock), patch(_INDEX):
            # Legacy task whose stored equation is no longer valid.
            created = await create_assignment_task(
                None, "assignment_stack_config_test", _math_task({}), admin_user, db
            )
        uuid = created.assignment_task_uuid
        for bad in ("x=4", "x^2=4"):
            with pytest.raises(HTTPException) as error:
                await self._update(db, uuid, admin_user, contents={"equation": bad})
            assert error.value.status_code == 400

        updated = await self._update(db, uuid, admin_user, contents={"equation": "2(x+3)=10"})
        assert updated.contents == {"equation": "2(x+3)=10"}

        from sqlalchemy import update
        from src.db.courses.assignments import AssignmentTask

        await db.execute(
            update(AssignmentTask)
            .where(AssignmentTask.assignment_task_uuid == uuid)
            .values(contents={"equation": "x=4"})
        )
        await db.commit()
        renamed = await self._update(db, uuid, admin_user, title="Renamed")
        assert renamed.title == "Renamed" and renamed.contents == {"equation": "x=4"}

    async def test_switching_stack_task_back_to_linear(
        self, db, org, course, chapter, activity, admin_user
    ):
        await _create_parent_assignment(db, org, course, chapter, activity)
        with patch(_AUTH, new_callable=AsyncMock), patch(_INDEX):
            created = await create_assignment_task(
                None, "assignment_stack_config_test", _math_task(_CONTENTS), admin_user, db
            )
        # Dropping checker_version but keeping the quadratic is a new v1 equation.
        with pytest.raises(HTTPException) as error:
            await self._update(
                db,
                created.assignment_task_uuid,
                admin_user,
                contents={"equation": _CONTENTS["equation"]},
            )
        assert error.value.status_code == 400
        updated = await self._update(
            db,
            created.assignment_task_uuid,
            admin_user,
            contents={"equation": "2(x+3)=10"},
        )
        assert updated.contents == {"equation": "2(x+3)=10"}


_OK = {"isgradable": True, "prtresults": {"prt1": {"prtanswernotes": ["chain-valid", "final-answer"]}}}
_EQ = _CONTENTS["equation"]


@pytest.fixture
def _cap_one(monkeypatch):
    monkeypatch.setattr(stack_v1, "STACK_MAX_CONCURRENCY", 1)
    monkeypatch.setattr(stack_v1, "_stack_slots", None)


def _install_gated_stack(monkeypatch, gate, calls):
    async def handler(request):
        calls.append(request)
        if len(calls) == 1:
            await gate.wait()
        return httpx.Response(200, json=_OK)

    monkeypatch.setattr(
        stack_v1.httpx,
        "AsyncClient",
        lambda **kwargs: _REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler), **kwargs),
    )


class TestStackConcurrencyCap:
    @pytest.mark.parametrize("value", ["abc", "0", "-3", ""])
    def test_invalid_cap_falls_back_to_default(self, monkeypatch, value):
        monkeypatch.setenv("STACK_MAX_CONCURRENCY", value)
        assert stack_v1._read_max_concurrency() == 10
        monkeypatch.setenv("STACK_MAX_CONCURRENCY", "3")
        assert stack_v1._read_max_concurrency() == 3

    @pytest.mark.asyncio
    async def test_live_check_fails_fast_when_busy_without_http_call(self, monkeypatch, _cap_one):
        gate, calls = asyncio.Event(), []
        _install_gated_stack(monkeypatch, gate, calls)
        first = asyncio.create_task(stack_v1.check_stack_step(_EQ, _EQ, "x=2"))
        while not calls:
            await asyncio.sleep(0)

        with pytest.raises(stack_v1.StackTechnicalError, match="busy"):
            await stack_v1.check_stack_step(_EQ, _EQ, "x=3")
        assert len(calls) == 1

        gate.set()
        assert (await first).status == "valid"

    @pytest.mark.asyncio
    async def test_grading_waits_for_a_slot(self, monkeypatch, _cap_one):
        gate, calls = asyncio.Event(), []
        _install_gated_stack(monkeypatch, gate, calls)
        first = asyncio.create_task(stack_v1.check_stack_step(_EQ, _EQ, "x=2"))
        while not calls:
            await asyncio.sleep(0)
        graded = asyncio.create_task(stack_v1.grade_stack_steps(_EQ, ["x=2"]))
        await asyncio.sleep(0.01)
        assert not graded.done() and len(calls) == 1

        gate.set()
        assert (await first).status == "valid"
        assert (await graded).status == "valid"

    @pytest.mark.asyncio
    async def test_grading_times_out_waiting_for_a_slot(self, monkeypatch, _cap_one):
        gate, calls = asyncio.Event(), []
        _install_gated_stack(monkeypatch, gate, calls)
        monkeypatch.setattr(stack_v1, "STACK_TIMEOUT_SECONDS", 0.05)
        first = asyncio.create_task(stack_v1.check_stack_step(_EQ, _EQ, "x=2"))
        while not calls:
            await asyncio.sleep(0)
        with pytest.raises(stack_v1.StackTechnicalError):
            await stack_v1.grade_stack_steps(_EQ, ["x=2"])
        gate.set()
        await first

    @pytest.mark.asyncio
    async def test_slot_is_released_after_http_error(self, monkeypatch, _cap_one):
        _install_stack_response(monkeypatch, exception=httpx.ConnectError("down"))
        with pytest.raises(stack_v1.StackTechnicalError):
            await stack_v1.check_stack_step(_EQ, _EQ, "x=2")

        _install_stack_response(monkeypatch, _OK)
        result = await stack_v1.check_stack_step(_EQ, _EQ, "x=2")
        assert result.status == "valid"


_SPECIAL_CONSTANT_LINES = [
    "x=inf", "x=minf", "x=infinity", "x=und", "x=ind", "x=zeroa", "x=zerob",
    "x=%pi", "x=%i", "x=binomial(9,4)",
]


class TestLearnerIdentifierAllowlist:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("line", _SPECIAL_CONSTANT_LINES)
    async def test_out_of_alphabet_lines_are_unsupported_without_calling_stack(
        self, monkeypatch, line
    ):
        seen = _install_stack_response(monkeypatch, {})
        assert await stack_v1.grade_stack_steps("2*x+3=7", [line]) == stack_v1.StackCheck("unsupported")
        assert await stack_v1.check_stack_step("2*x+3=7", "2*x+3=7", line) == stack_v1.StackCheck("unsupported")
        assert seen == []

    @pytest.mark.parametrize(
        "line",
        ["2x=4", "x=sqrt(3)", "abs(x-1)=3", "x=2 or x=3", "x>2 and x<3", "(x-2)(x-3)=0", "3(x+2)=y"],
    )
    def test_normal_lines_pass(self, line):
        assert stack_v1._validate_line(line) == line


_HEAVY_LINES = [
    "x=2^(2^30)", "x=9^9^9", "x=2^1000000", "x=9**99999999", "x=9^^999999", "x=9999!",
    "x=((((9^10)^10)^10)^10)^10", "x=(((9^10)^10)^10)", "x=9^x", "x=9^(-1)", "x=9^(1/2)",
    "x=9^11", "x=9 ^ 2 ^ 2", "x=9^2.5", "x=" + "9" * 1000 + "^10", "x=((" + "9" * 1000 + "^10)^10)",
    "x=" + "9" * 21,
    "((x+1)^10)^10=0", "((x+x+x+x+x+x+x+x+1)^10)^10=1", "x=((99999999999999999999^10)^10)", "(x^5)^3=1",
]
_CHEAP_LINES = [
    "(x-2)^2=3", "(x-2)^(2)=3", "x^(10)=1", "x^2-4x+4=3", "((x-1))/((x+2))=3", "x=-(7)/(2)",
    "-2 * x=7", "x-2=sqrt(3) or x-2=-sqrt(3)", "(x-2)(x-3)<0", "x>2 and x<3", "x^2-5*x+6=0",
    "((x^2+1)^2)=3", "x=" + "9" * 20, "x = 0.5 ^ 10", "x^ ( 2 )=4",
    "(x^2)^2=16", "((x+1)^2)^5=0", "(x^2+1)^2=4", "((x^0)^10)=1",
]


class TestLearnerCostLimits:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("line", _HEAVY_LINES)
    async def test_heavy_lines_are_unsupported_without_calling_stack(self, monkeypatch, line):
        seen = _install_stack_response(monkeypatch, {})
        assert await stack_v1.grade_stack_steps("2*x+3=7", [line]) == stack_v1.StackCheck("unsupported")
        assert await stack_v1.check_stack_step("2*x+3=7", "2*x+3=7", line) == stack_v1.StackCheck("unsupported")
        assert await stack_v1.check_stack_step("2*x+3=7", "2*x+3=7\n" + line, "x=2") == stack_v1.StackCheck("unsupported")
        assert seen == []

    @pytest.mark.parametrize("line", _CHEAP_LINES)
    def test_ordinary_lines_pass(self, line):
        assert stack_v1._validate_step_lines("2*x+3=7", [line]) == (line,)

    def test_teacher_problem_is_exempt_from_the_limits(self):
        problem = "x^2 + y = 0 and (((x^2+1)^2)^2)^2 = 1"
        assert stack_v1._validate_step_lines(problem, [problem.replace(" ", "")]) == (problem.replace(" ", ""),)
        assert stack_v1._live_lines(problem, problem, "x=2") == ("x=2",)
