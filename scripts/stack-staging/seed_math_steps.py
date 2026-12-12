"""Seed a staging assignment with one stack_v1 MATH_STEPS task per chain in load_test.py.

    export LH_ADMIN_TOKEN=...            # or LH_ADMIN_EMAIL + LH_ADMIN_PASSWORD
    export LH_LEARNER_PASSWORD=...       # only with --learners
    cd apps/api && uv run python ../../scripts/stack-staging/seed_math_steps.py \
        --api https://staging.example.org --course-id 4 --chapter-id 18 --org-id 1 \
        --learners 10 --learner-prefix stg_load

Writes --out (api, assignment_uuid, course_uuid, tasks) and --users-out (emails only).
Signup is IP rate limited: on 429 it stops cleanly; rerun with --skip-assignment to resume.
"""
import argparse
import json
import os
import sys
import time

import httpx

from load_test import CHAINS


def ok(r):
    if r.status_code >= 400:
        sys.exit(f"{r.request.method} {r.request.url} -> {r.status_code} {r.text[:300]}")
    return r.json()


def admin_token(c, api):
    if os.environ.get("LH_ADMIN_TOKEN"):
        return os.environ["LH_ADMIN_TOKEN"]
    email, pw = os.environ.get("LH_ADMIN_EMAIL"), os.environ.get("LH_ADMIN_PASSWORD")
    if not (email and pw):
        sys.exit("set LH_ADMIN_TOKEN, or LH_ADMIN_EMAIL and LH_ADMIN_PASSWORD")
    return ok(c.post(f"{api}/api/v1/auth/login", data={"username": email, "password": pw}))["tokens"]["access_token"]


def seed_assignment(c, a):
    title = f"STACK staging {time.strftime('%Y-%m-%d %H:%M')}"
    act = ok(c.post(f"/activities/?coursechapter_id={a.chapter_id}&org_id={a.org_id}", json={
        "name": title, "chapter_id": a.chapter_id, "activity_type": "TYPE_ASSIGNMENT",
        "activity_sub_type": "SUBTYPE_ASSIGNMENT_ANY", "published": False, "course_id": a.course_id, "content": {}}))
    asg = ok(c.post("/assignments/", json={
        "title": title, "description": "Staging load/test data for MATH_STEPS + STACK.", "due_date": None,
        "grading_type": "PERCENTAGE", "ungraded": False, "auto_grading": True, "anti_copy_paste": False,
        "show_correct_answers": True, "allow_retries": True, "max_retries": 0,
        "course_id": a.course_id, "org_id": a.org_id, "chapter_id": a.chapter_id, "activity_id": act["id"]}))
    tasks = {}
    for key, (eq, _, _) in CHAINS.items():
        t = ok(c.post(f"/assignments/{asg['assignment_uuid']}/tasks", json={
            "title": key, "description": "", "hint": "", "assignment_type": "MATH_STEPS", "max_grade_value": 100,
            "contents": {"equation": eq, "explanation": "", "checker_version": "stack_v1"}}))
        tasks[key] = t["assignment_task_uuid"]
        print("task", key.ljust(16), eq.ljust(20), tasks[key])
    ok(c.put(f"/assignments/{asg['assignment_uuid']}", json={"published": True}))
    ok(c.put(f"/activities/{act['activity_uuid']}", json={"published": True}))
    return asg["assignment_uuid"], tasks


def seed_learners(c, api, a, course_uuid):
    pw = os.environ.get("LH_LEARNER_PASSWORD") or sys.exit("set LH_LEARNER_PASSWORD")
    emails, created = [], 0
    for i in range(1, a.learners + 1):
        email = f"{a.learner_prefix}{i}@example.com"
        form = {"username": email, "password": pw}
        r = c.post(f"{api}/api/v1/auth/login", data=form)
        if r.status_code == 429:  # login is 30 attempts / 5 min / IP
            print(f"login rate limited after {created} new learners; retry in ~{r.headers.get('Retry-After', '300')}s."
                  " Rerun with --skip-assignment to resume.")
            break
        if r.status_code != 200:  # not there yet: sign up
            r = c.post(f"{api}/api/v1/users/{a.org_id}", headers=c.headers, json={
                "username": f"{a.learner_prefix}{i}", "email": email, "password": pw,
                "first_name": "Stack", "last_name": f"Load{i}"})
            if r.status_code == 429:
                print(f"signup rate limited after {created} new learners; Retry-After={r.headers.get('Retry-After')}s."
                      " Rerun with --skip-assignment to resume.")
                break
            ok(r)
            created += 1
            r = c.post(f"{api}/api/v1/auth/login", data=form)
        if r.status_code != 200:
            sys.exit(f"login failed for {email}: {r.status_code} (email verification required? wrong password?)")
        h = {"Authorization": f"Bearer {r.json()['tokens']['access_token']}"}
        # add_course needs an existing trail; "already exists" answers are fine on reruns
        t = c.post(f"{api}/api/v1/trail/start", headers=h, json={"org_id": a.org_id, "user_id": r.json()["user"]["id"]})
        if t.status_code >= 400 and "already exists" not in t.text:
            sys.exit(f"trail start {email}: {t.status_code} {t.text[:200]}")
        e = c.post(f"{api}/api/v1/trail/add_course/{course_uuid}", headers=h)
        if e.status_code >= 400 and "already exists" not in e.text:
            sys.exit(f"enroll {email}: {e.status_code} {e.text[:200]}")
        emails.append(email)
    json.dump(emails, open(a.users_out, "w"))
    print(f"learners ready={len(emails)} newly created={created} -> {a.users_out}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--api", required=True, help="base URL without /api/v1")
    p.add_argument("--course-id", type=int, required=True)
    p.add_argument("--chapter-id", type=int, required=True)
    p.add_argument("--org-id", type=int, required=True)
    p.add_argument("--out", default="stack_seed.json")
    p.add_argument("--skip-assignment", action="store_true", help="reuse --out; only (re)create learners")
    p.add_argument("--learners", type=int, default=0)
    p.add_argument("--learner-prefix", default="stg_load")
    p.add_argument("--learner-password-env", default="LH_LEARNER_PASSWORD")
    p.add_argument("--users-out", default="users.json")
    a = p.parse_args()
    api = a.api.rstrip("/")
    if a.learner_password_env != "LH_LEARNER_PASSWORD":
        os.environ["LH_LEARNER_PASSWORD"] = os.environ.get(a.learner_password_env, "")
    with httpx.Client(timeout=60) as c:
        c.headers["Authorization"] = f"Bearer {admin_token(c, api)}"
        course_uuid = ok(c.get(f"{api}/api/v1/courses/id/{a.course_id}"))["course_uuid"]
        c.base_url = f"{api}/api/v1"
        if a.skip_assignment:
            seed = json.load(open(a.out))
        else:
            asg, tasks = seed_assignment(c, a)
            seed = {"api": api, "assignment_uuid": asg, "course_uuid": course_uuid, "tasks": tasks}
            json.dump(seed, open(a.out, "w"), indent=1)
            print("assignment", asg, "->", a.out)
        if a.learners:
            seed_learners(c, api, a, course_uuid)


if __name__ == "__main__":
    main()
