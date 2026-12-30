"""Tests for the audit-loop tools. Run with `python3 -m pytest codeAudits/auditLoop/tests`.

They build a tiny fake Galacticus repository and state directory in a
temporary directory, so they need git but no Galacticus checkout.
"""
import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, TOOLS)
import auditCommon as common  # noqa: E402
import auditState  # noqa: E402
import prioritize  # noqa: E402


def run(tool, *arguments, env=None, check=True):
    environment = dict(os.environ)
    environment.update(env or {})
    result = subprocess.run([sys.executable, os.path.join(TOOLS, tool)] + list(arguments), env=environment,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    if check and result.returncode != 0:
        raise AssertionError("{} {} exited {}:\n{}\n{}".format(tool, arguments, result.returncode, result.stdout,
                                                             result.stderr))
    return result


def git(repo, *arguments):
    # No hooks: a global `init.templateDir` may install the Galacticus hooks into every new
    # repository, and their Conventional Commits check rejects the fixtures' commit messages.
    subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-C", repo] + list(arguments), check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                            GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as stream:
        stream.write(textwrap.dedent(text))


@pytest.fixture
def state(tmp_path, monkeypatch):
    root = str(tmp_path / "state")
    monkeypatch.setenv("AUDIT_STATE_DIR", root)
    common.ensure_layout(root)
    return root


@pytest.fixture
def repo(tmp_path):
    """A fake Galacticus checkout: one functionClass with three implementations,
    a component, a helper module, and reference/validate parameter files."""
    path = str(tmp_path / "galacticus")
    write(os.path.join(path, "source/cooling/_class.F90"), """\
        !![
        <functionClass>
         <name>coolingRate</name>
         <default>whiteFrenk1991</default>
        </functionClass>
        !!]
        """)
    write(os.path.join(path, "source/cooling/white_frenk.F90"), """\
        !![
        <coolingRate name="coolingRateWhiteFrenk1991">
        </coolingRate>
        !!]
        module Cooling_White_Frenk
          use Numerical_Helper
        end module Cooling_White_Frenk
        """)
    write(os.path.join(path, "source/cooling/cole2000.F90"), """\
        !![
        <coolingRate name="coolingRateCole2000">
        </coolingRate>
        !!]
        """)
    write(os.path.join(path, "source/cooling/multiplier.F90"), """\
        !![
        <coolingRate name="coolingRateMultiplier">
        </coolingRate>
        !!]
        module Cooling_Multiplier
          use, intrinsic :: ISO_C_Binding
          use :: Numerical_Helper
        end module Cooling_Multiplier
        """)
    write(os.path.join(path, "source/numerical/helper.F90"), """\
        module Numerical_Helper
        end module Numerical_Helper
        """)
    write(os.path.join(path, "source/unused/orphan.F90"), "module Orphan\nend module Orphan\n")
    write(os.path.join(path, "source/objects/nodes/components/disk/standard/_class.F90"), """\
        !![
        <component>
         <class>disk</class>
         <name>standard</name>
         <isDefault>true</isDefault>
        </component>
        !!]
        """)
    write(os.path.join(path, "source/objects/nodes/components/disk/simple/_class.F90"), """\
        !![
        <component>
         <class>disk</class>
         <name>simple</name>
        </component>
        !!]
        """)
    write(os.path.join(path, "parameters/reference/evolution.xml"), """\
        <parameters>
          <coolingRate value="multiplier">
            <coolingRate value="cole2000"/>
          </coolingRate>
        </parameters>
        """)
    write(os.path.join(path, "testSuite/parameters/validate_model.xml"), """\
        <parameters xmlns:xi="http://www.w3.org/2001/XInclude">
          <xi:include href="../../parameters/reference/evolution.xml" xpointer="xpointer(parameters/*)"/>
          <componentDisk value="simple"/>
        </parameters>
        """)
    git(path, "init", "-q", "-b", "master")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "initial")
    return path


# ------------------------------------------------------------------ front matter

def test_front_matter_round_trip():
    fields = {"id": "F-0001", "title": "A: tricky [title]", "files": ["a.F90:1", "b.F90"], "review_rounds": 2,
              "affects_reference_models": True, "pr": None, "questions_for_andrew": "true",
              "diff_lines": {"source": 3, "tests": 4}}
    text = common.format_front_matter(fields, "\nbody\n")
    parsed, body = common.parse_front_matter(text)
    assert parsed == fields
    assert body == "\nbody\n"


def test_front_matter_rejects_garbage():
    with pytest.raises(ValueError):
        common.parse_front_matter("no front matter")
    with pytest.raises(ValueError):
        common.parse_front_matter("---\nthis is not a key value line\n---\n")


# ------------------------------------------------------------------ findings

def test_finding_lifecycle(state):
    result = run("auditState.py", "finding", "new", "--title", "Wrong exponent", "--severity", "high",
                 "--category", "physics", "--file", "source/a.F90:12", "--complexity", "S")
    identifier = result.stdout.strip()
    assert identifier == "F-0001"
    second = run("auditState.py", "finding", "new", "--title", "Other", "--severity", "low", "--category", "docs",
                 "--file", "source/a.F90:99")
    assert second.stdout.strip() == "F-0002"
    assert "F-0001 also concerns" in second.stderr
    run("auditState.py", "finding", "set", identifier, "status=fix-staged", "branch=audit/F-0001-exponent",
        'diff_lines={"source": 7, "tests": 20}', "--note", "built and tested")
    fields, body = common.load_finding(state, identifier)
    assert fields["status"] == "fix-staged"
    assert fields["diff_lines"] == {"source": 7, "tests": 20}
    assert "status: \"verified\" -> \"fix-staged\"" in body
    assert "note: built and tested" in body
    bad = run("auditState.py", "finding", "set", identifier, "status=done", check=False)
    assert bad.returncode == 2
    assert common.load_finding(state, identifier)[0]["status"] == "fix-staged"


def test_conflicted_copies_are_reported(state):
    run("auditState.py", "finding", "new", "--title", "x", "--severity", "low", "--category", "docs", "--file", "a")
    open(os.path.join(state, "findings", "F-0001 (abenson's conflicted copy 2026-11-07).md"), "w").write("x")
    findings, problems = common.list_findings(state)
    assert len(findings) == 1
    assert any("conflicted copy" in problem for problem in problems)


def new_finding(title, path="source/a.F90"):
    return run("auditState.py", "finding", "new", "--title", title, "--severity", "low", "--category", "docs",
               "--file", path).stdout.strip()


def lose_to_collision(state, identifier, name, title, path="source/b.F90"):
    """Simulate another machine filing a different finding under the same id before the state synced:
    the sync keeps that one, and leaves this machine's file as a conflict copy called `name`."""
    main = common.finding_path(state, identifier)
    saved = open(main).read()
    os.remove(main)
    time.sleep(1.1)   # so the two findings have different `created` times
    assert new_finding(title, path) == identifier
    write(os.path.join(state, "findings", name), saved)


def test_conflict_names():
    assert common.conflict_original("F-0911.md.dropbox-conflict1") == "F-0911.md"
    assert common.conflict_original("F-0911.md.login1-conflict12") == "F-0911.md"
    assert common.conflict_original("F-0911.md.node.example.org-conflict2") == "F-0911.md"
    assert common.conflict_original("F-0001 (abenson's conflicted copy 2026-11-07).md") == "F-0001.md"
    assert common.conflict_original("run-usage.jsonl.dropbox-conflict3") == "run-usage.jsonl"
    for name in ("F-0911.md", "INDEX.md", "conflict.md", "F-0911.md.conflict1"):
        assert common.conflict_original(name) is None


def test_conflict_copy_of_a_different_finding_is_refiled(state):
    # Two machines both filed F-0001: this machine's file lost, and the sync left it as a copy.
    lost = new_finding("Split from F-0539: tree events")
    run("auditState.py", "finding", "set", lost, "status=fix-staged", "branch=fix/events")
    lose_to_collision(state, lost, "F-0001.md.dropbox-conflict1", "Einstein radius leak")
    findings, problems = common.list_findings(state)
    assert any("F-0001.md.dropbox-conflict1" in problem for problem in problems)

    dry = run("auditState.py", "conflicts", "--dry-run").stdout
    assert "would re-file" in dry and "fix/events" in dry
    assert os.path.exists(os.path.join(state, "findings", "F-0001.md.dropbox-conflict1"))

    result = run("auditState.py", "conflicts").stdout
    assert "re-filed as F-0002" in result and "fix/events" in result
    assert not os.path.exists(os.path.join(state, "findings", "F-0001.md.dropbox-conflict1"))
    refiled, body = common.load_finding(state, "F-0002")
    assert refiled["title"] == "Split from F-0539: tree events"
    assert refiled["status"] == "fix-staged" and refiled["branch"] == "fix/events"
    assert refiled["refiled_from"] == "F-0001"
    assert "re-filed from F-0001" in body and "status: \"verified\" -> \"fix-staged\"" in body
    winner, body = common.load_finding(state, "F-0001")
    assert winner["title"] == "Einstein radius leak"
    assert "re-filed as F-0002" in body
    assert common.list_findings(state)[1] == []
    assert run("auditState.py", "conflicts").stdout == ""


def test_conflict_refile_is_not_repeated(state):
    lost = new_finding("First")
    path = os.path.join(state, "findings", "F-0001.md.dropbox-conflict1")
    lose_to_collision(state, lost, "F-0001.md.dropbox-conflict1", "Second", "source/a.F90")
    saved = open(path).read()
    assert "re-filed as F-0002" in run("auditState.py", "conflicts").stdout
    # An interrupted run re-filed it but left the copy behind.
    open(path, "w").write(saved)
    result = run("auditState.py", "conflicts").stdout
    assert "already re-filed as F-0002" in result
    assert not os.path.exists(path)
    assert sorted(fields["id"] for fields, _ in common.list_findings(state)[0]) == ["F-0001", "F-0002"]


def test_conflict_copy_of_the_same_finding(state):
    identifier = new_finding("One finding")
    main = common.finding_path(state, identifier)
    stale = os.path.join(state, "findings", "F-0001 (abenson's conflicted copy 2026-12-24).md")
    shutil.copy(main, stale)
    run("auditState.py", "finding", "set", identifier, "status=parked", "--note", "edited here")
    # An older edit whose history the main file already has: deleted.
    assert "older edit of F-0001, with nothing" in run("auditState.py", "conflicts").stdout
    assert not os.path.exists(stale)
    # An edit made on the other machine, which the main file lacks: left for a hand merge.
    shutil.copy(main, stale)
    with open(stale, "a") as stream:
        stream.write("- 2026-12-24T00:00:00Z note: edited on the other machine\n")
    result = run("auditState.py", "conflicts").stdout
    assert "left for a hand merge" in result and "edited on the other machine" in result
    assert os.path.exists(stale)
    assert len(common.list_findings(state)[0]) == 1


def test_conflict_copies_of_index_and_logs(state):
    new_finding("x")
    run("auditState.py", "index")
    write(os.path.join(state, "INDEX.md.dropbox-conflict1"), "old index\n")
    write(os.path.join(state, "runs", "r-usage.jsonl"), '{"a": 1}\n{"a": 2}\n')
    write(os.path.join(state, "runs", "r-usage.jsonl.login1-conflict1"), '{"a": 1}\n{"a": 3}\n')
    write(os.path.join(state, "runs", "r.md.dropbox-conflict1"), "old summary\n")
    result = run("auditState.py", "conflicts").stdout
    assert "INDEX.md.dropbox-conflict1: deleted" in result
    assert "merged 1 line(s)" in result
    assert "runs/r.md.dropbox-conflict1: left for a hand merge" in result
    assert open(os.path.join(state, "runs", "r-usage.jsonl")).read() == '{"a": 1}\n{"a": 2}\n{"a": 3}\n'
    assert os.path.exists(os.path.join(state, "runs", "r.md.dropbox-conflict1"))
    assert not os.path.exists(os.path.join(state, "INDEX.md.dropbox-conflict1"))


def test_review_order_easiest_first_and_parents_first():
    findings = [
        {"id": "F-0003", "complexity": "S", "diff_lines": {"source": 5, "tests": 0}, "depends_on": ["F-0002"]},
        {"id": "F-0002", "complexity": "M", "diff_lines": {"source": 50, "tests": 0}},
        {"id": "F-0001", "complexity": "S", "diff_lines": {"source": 10, "tests": 0}},
        {"id": "F-0004", "complexity": "S", "diff_lines": {"source": 1, "tests": 0}},
    ]
    order = [fields["id"] for fields in auditState.review_order(findings)]
    assert order == ["F-0004", "F-0001", "F-0002", "F-0003"]


def test_backlog_and_index(state):
    for number in range(3):
        identifier = run("auditState.py", "finding", "new", "--title", "t{}".format(number), "--severity", "high",
                         "--category", "crash", "--file", "f{}.F90".format(number)).stdout.strip()
        run("auditState.py", "finding", "set", identifier, "status=ready-for-review", "complexity=S")
    assert run("auditState.py", "backlog").stdout.strip() == "3"
    assert run("auditState.py", "backlog", "--max", "3", check=False).returncode == 1
    assert run("auditState.py", "backlog", "--max", "4").returncode == 0
    run("auditState.py", "index")
    index = open(os.path.join(state, "INDEX.md")).read()
    assert "3 ready-for-review" in index
    assert "[F-0001](findings/F-0001.md)" in index


# ------------------------------------------------------------------ claims

def test_claims(state):
    assert run("auditState.py", "claim", "source/a.F90", "--session", "s1").returncode == 0
    refused = run("auditState.py", "claim", "source/a.F90", "--session", "s2", check=False)
    assert refused.returncode == 1 and "held by s1" in refused.stdout
    assert run("auditState.py", "claim", "source/a.F90", "--session", "s1").returncode == 0  # renew own claim
    run("auditState.py", "release", "source/a.F90", "--session", "s1")
    assert run("auditState.py", "claim", "source/a.F90", "--session", "s2", "--lease-hours", "-1").returncode == 0
    assert run("auditState.py", "claim", "source/a.F90", "--session", "s3").returncode == 0  # expired: taken over
    assert common.active_claims(state)["source/a.F90"]["session"] == "s3"


# ------------------------------------------------------------------ coverage and ranking

def ranking(repo, *extra):
    rows = json.loads(run("prioritize.py", "--repo", repo, "--top", "100", "--json", *extra).stdout)
    return {row["path"]: row for row in rows}


def test_reference_use(repo, state):
    rows = ranking(repo)
    assert rows["source/cooling/multiplier.F90"]["R"] == 1.0        # named by a reference model
    assert rows["source/cooling/cole2000.F90"]["R"] == 1.0          # nested in it
    assert rows["source/cooling/_class.F90"]["R"] == 1.0            # its class
    assert rows["source/cooling/white_frenk.F90"]["R"] == 0.5       # class default
    assert rows["source/numerical/helper.F90"]["R"] == 0.3          # used by a direct file
    assert rows["source/objects/nodes/components/disk/simple/_class.F90"]["R"] == 1.0   # via validate_ XInclude
    assert rows["source/objects/nodes/components/disk/standard/_class.F90"]["R"] == 0.5  # default component
    assert rows["source/unused/orphan.F90"]["R"] == 0.0


def test_coverage_staleness_change_and_cooldown(repo, state):
    run("auditState.py", "coverage", "add", "--repo", repo, "--session", "s1", "--lens", "bugs",
        "source/cooling/cole2000.F90", "source/cooling/multiplier.F90")
    old = (common.now_utc() - common.datetime.timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
    run("auditState.py", "coverage", "add", "--repo", repo, "--session", "s1", "--lens", "bugs", "--date", old,
        "source/numerical/helper.F90")
    run("auditState.py", "coverage", "add", "--repo", repo, "--session", "s1", "--lens", "physics",
        "source/unused/orphan.F90")
    with open(os.path.join(repo, "source/cooling/multiplier.F90"), "a") as stream:
        stream.write("! changed\n")
    git(repo, "commit", "-q", "-am", "change multiplier")
    rows = ranking(repo)
    assert "source/cooling/cole2000.F90" not in rows                    # reviewed just now, unchanged
    assert rows["source/cooling/multiplier.F90"]["changed_since_review"]
    assert rows["source/cooling/multiplier.F90"]["C"] == 1.0
    assert rows["source/numerical/helper.F90"]["S"] == pytest.approx(0.5, abs=0.01)
    assert rows["source/unused/orphan.F90"]["S"] == 1.0                 # reviewed under another lens only
    assert "source/unused/orphan.F90" not in ranking(repo, "--lens", "physics")


def test_claimed_files_are_skipped_for_other_sessions(repo, state):
    run("auditState.py", "claim", "source/cooling/cole2000.F90", "--session", "other")
    assert "source/cooling/cole2000.F90" not in ranking(repo, "--session", "me")
    assert "source/cooling/cole2000.F90" in ranking(repo, "--session", "other")


def test_bulk_commits_do_not_count_as_churn(repo, state):
    rows = ranking(repo, "--bulk-files", "3")       # the initial commit touches 8 files: ignored
    assert all(row["C"] == 0.0 for row in rows.values())
    rows = ranking(repo)
    assert rows["source/cooling/cole2000.F90"]["C"] > 0.0


def test_backfill_is_a_skim(repo, state):
    run("auditState.py", "coverage", "backfill", "--repo", repo, "--commit", "HEAD", "--date",
        common.iso_now(), "--session", "backfill")
    rows = ranking(repo)
    # A skim today counts as 120 days old: still listed, staleness 120/180.
    assert rows["source/cooling/cole2000.F90"]["S"] == pytest.approx(120 / 180, abs=0.01)


# ------------------------------------------------------------------ sync

def test_sync_diff_size_and_merge(repo, state):
    git(repo, "checkout", "-q", "-b", "audit/F-0001-fix")
    with open(os.path.join(repo, "source/cooling/cole2000.F90"), "a") as stream:
        stream.write("! fix 1\n! fix 2\n")
    write(os.path.join(repo, "testSuite/test-fix.py"), "print('SUCCESS: x')\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fix")
    git(repo, "checkout", "-q", "master")
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "source/cooling/cole2000.F90").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "status=ready-for-review", "branch=audit/F-0001-fix")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "audit/F-0001-fix")
    result = run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert "no recorded base" in result.stdout          # can not tell merged from empty: left alone
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    base = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], stdout=subprocess.PIPE,
                          universal_newlines=True).stdout.strip()
    run("auditState.py", "finding", "set", identifier, "base=" + base[:10])
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    fields, _ = common.load_finding(state, identifier)
    assert fields["diff_lines"] == {"source": 2, "tests": 1}
    assert fields["status"] == "ready-for-review"
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "audit/F-0001-fix")
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    fields, _ = common.load_finding(state, identifier)
    assert fields["status"] == "merged"
    assert fields["diff_lines"] == {"source": 2, "tests": 1}    # not overwritten by the now-empty diff


# ------------------------------------------------------------------ usage gate

def write_usage(path, seven_used, seven_hours, five_used=10.0, five_hours=3.0, age=0.0):
    now = time.time()
    payload = {"written": now - age, "rate_limits": {
        "seven_day": {"used_percentage": seven_used, "resets_at": now + seven_hours * 3600},
        "five_hour": {"used_percentage": five_used, "resets_at": now + five_hours * 3600}}}
    with open(path, "w") as stream:
        json.dump(payload, stream)


def gate(usage, *arguments):
    result = run("usageGate.py", *arguments, env={"AUDIT_USAGE_FILE": usage}, check=False)
    return result.returncode, json.loads(result.stdout)


def test_ceiling_curve():
    class Arguments:
        reserve_min, reserve_max, reserve_horizon_hours = 5.0, 20.0, 12.0
    import usageGate
    assert usageGate.ceiling(Arguments, 24) == 80.0
    assert usageGate.ceiling(Arguments, 6) == 90.0
    assert usageGate.ceiling(Arguments, 1) == 95.0


def test_preflight(tmp_path, state):
    usage = str(tmp_path / "usage.json")
    write_usage(usage, 50, 12)
    code, decision = gate(usage, "preflight", "--require-reset-within-hours", "14")
    assert code == 0 and decision["action"] == "go" and decision["ceiling"] == 80.0
    write_usage(usage, 75, 12)
    assert gate(usage, "preflight")[0] == 3                                    # headroom 5 < 10
    write_usage(usage, 10, 40)
    assert gate(usage, "preflight", "--require-reset-within-hours", "14")[0] == 3  # reset day moved
    write_usage(usage, 10, 12, age=3600)
    assert gate(usage, "preflight")[0] == 4                                    # stale
    os.unlink(usage)
    assert gate(usage, "preflight")[0] == 4                                    # missing


def test_check_forecast_wait_and_stop(tmp_path, state):
    usage = str(tmp_path / "usage.json")
    write_usage(usage, 40, 10)
    assert gate(usage, "mark", "--session", "s", "--label", "start")[0] == 0
    code, decision = gate(usage, "check", "--session", "s")
    assert code == 0 and decision["forecast_weekly"] == pytest.approx(3.75)  # default 3 * 1.25
    # One iteration cost 10 points: the forecast is now 12.5, which would cross 100 - 20*10/12 = 83.3.
    marks = os.path.join(state, "runs", "s-usage.jsonl")
    with open(marks) as stream:
        first = json.loads(stream.readline())
    later = dict(first, t=first["t"] + 600, seven_used=50.0, label="F-0001")
    with open(marks, "a") as stream:
        stream.write(json.dumps(later) + "\n")
    write_usage(usage, 72, 10)
    code, decision = gate(usage, "check", "--session", "s")
    assert code == 3 and "weekly ceiling" in decision["reason"]
    # Plenty of weekly room, but the five-hour window is nearly full (85% + at least the weekly
    # forecast of 12.5% > 90%): wait for its reset.
    write_usage(usage, 20, 10, five_used=85, five_hours=1)
    code, decision = gate(usage, "check", "--session", "s")
    assert code == 10 and decision["action"] == "wait"
    # ... unless the five-hour reset is too close to the deadline.
    code, decision = gate(usage, "--deadline", str(time.time() + 3600), "check", "--session", "s")
    assert code == 3


def test_segment_start_marks_are_not_iterations(tmp_path, state):
    import usageGate

    class Arguments:
        default_cost, cost_safety, default_duration_minutes = 3.0, 1.0, 60.0
    marks = [{"t": 0, "label": "start", "seven_used": 10, "seven_reset": 1e9, "five_used": 5, "five_reset": 1},
             {"t": 600, "label": "F-1", "seven_used": 12, "seven_reset": 1e9, "five_used": 9, "five_reset": 1},
             {"t": 20000, "label": "start", "seven_used": 13, "seven_reset": 1e9, "five_used": 0, "five_reset": 2}]
    weekly, hourly, duration = usageGate.forecast(Arguments, marks)
    assert (weekly, hourly, duration) == (2, 4, 600)
    # The five-hour forecast is never below the weekly one.
    marks[1]["five_used"] = 5
    assert usageGate.forecast(Arguments, marks)[1] == 2


def test_statusline_records_usage(tmp_path):
    usage = str(tmp_path / "cache" / "usage.json")
    payload = {"session_id": "abc", "rate_limits": {"seven_day": {"used_percentage": 42.0, "resets_at": 1},
                                                    "five_hour": {"used_percentage": 7.0, "resets_at": 2}}}
    environment = dict(os.environ, AUDIT_USAGE_FILE=usage)
    environment.pop("AUDIT_STATUSLINE_NEXT", None)
    result = subprocess.run([sys.executable, os.path.join(TOOLS, "statuslineUsage.py")], input=json.dumps(payload),
                            env=environment, stdout=subprocess.PIPE, universal_newlines=True, check=True)
    assert result.stdout.strip() == "7d 42% · 5h 7%"
    assert json.load(open(usage))["rate_limits"]["seven_day"]["used_percentage"] == 42.0
    # A payload without rate_limits keeps the previous reading.
    subprocess.run([sys.executable, os.path.join(TOOLS, "statuslineUsage.py")], input=json.dumps({"model": {}}),
                   env=environment, stdout=subprocess.PIPE, universal_newlines=True, check=True)
    assert json.load(open(usage))["session_id"] == "abc"


# ------------------------------------------------------------------ regressions from review

def test_empty_branch_is_not_merged(repo, state):
    base = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"], stdout=subprocess.PIPE,
                          universal_newlines=True).stdout.strip()
    git(repo, "branch", "audit/F-0001-abandoned")
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "a").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "branch=audit/F-0001-abandoned", "base=" + base[:10])
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert common.load_finding(state, identifier)[0]["status"] == "verified"


def test_conflicting_branch_is_reported(repo, state):
    git(repo, "checkout", "-q", "-b", "audit/F-0001-conflict")
    write(os.path.join(repo, "source/unused/orphan.F90"), "branch\n")
    git(repo, "commit", "-q", "-am", "branch side")
    git(repo, "checkout", "-q", "master")
    write(os.path.join(repo, "source/unused/orphan.F90"), "master\n")
    git(repo, "commit", "-q", "-am", "master side")
    assert auditState.merges_cleanly(repo, "master", "audit/F-0001-conflict") is False
    assert auditState.merges_cleanly(repo, "master", "master") is True


def test_set_keeps_strings_and_lists(state):
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "low", "--category", "docs",
                     "--file", "a").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "base=1234567890", "head=0012345678", "depends_on=F-0002",
        "pr=1730")
    fields, _ = common.load_finding(state, identifier)
    assert fields["base"] == "1234567890" and fields["head"] == "0012345678"
    assert fields["depends_on"] == ["F-0002"]
    assert fields["pr"] == 1730
    run("auditState.py", "finding", "set", identifier, "depends_on=F-0002,F-0003")
    assert common.load_finding(state, identifier)[0]["depends_on"] == ["F-0002", "F-0003"]


def test_corrupt_claim_does_not_block(state):
    path = common.claim_path(state, "source/a.F90")
    open(path, "w").write("{not json")
    assert run("auditState.py", "claim", "source/a.F90", "--session", "s1").returncode == 0
    open(path, "w").write("{not json")
    run("auditState.py", "release", "source/a.F90", "--session", "s1")
    assert not os.path.exists(path)


def test_single_file_components_and_includes(repo, state):
    write(os.path.join(repo, "source/objects/nodes/components/satellite/orbiting.F90"), """\
        !![
        <component>
         <class>satellite</class>
         <name>orbiting</name>
         <functions>objects.nodes.components.satellite.orbiting.bound_functions.inc</functions>
        </component>
        !!]
        include 'objects/nodes/components/satellite/shared.inc'
        """)
    write(os.path.join(repo, "source/objects/nodes/components/satellite/merge_time.F90"), """\
        !![
        <component>
         <class>satellite</class>
         <name>mergeTime</name>
        </component>
        !!]
        """)
    write(os.path.join(repo, "source/objects/nodes/components/satellite/shared.Inc"), "! shared\n")
    write(os.path.join(repo, "source/objects.nodes.components.satellite.orbiting.bound_functions.Inc"), "! b\n")
    write(os.path.join(repo, "testSuite/parameters/validate_satellites.xml"),
          "<parameters><componentSatellite value=\"orbiting\"/></parameters>\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "satellites")
    rows = ranking(repo)
    assert rows["source/objects/nodes/components/satellite/orbiting.F90"]["R"] == 1.0
    assert rows["source/objects/nodes/components/satellite/merge_time.F90"]["R"] == 0.0
    assert rows["source/objects/nodes/components/satellite/shared.Inc"]["R"] == 1.0
    assert rows["source/objects.nodes.components.satellite.orbiting.bound_functions.Inc"]["R"] == 1.0


def test_statusline_ignores_readings_without_a_weekly_window(tmp_path):
    usage = "usage.json"   # relative: written in the working directory
    environment = dict(os.environ, AUDIT_USAGE_FILE=usage)
    environment.pop("AUDIT_STATUSLINE_NEXT", None)
    good = {"rate_limits": {"seven_day": {"used_percentage": 1.0, "resets_at": 1}}}
    partial = {"rate_limits": {"five_hour": {"used_percentage": 2.0, "resets_at": 2}}}
    for payload in (good, partial):
        subprocess.run([sys.executable, os.path.join(TOOLS, "statuslineUsage.py")], input=json.dumps(payload),
                       env=environment, cwd=str(tmp_path), stdout=subprocess.PIPE, universal_newlines=True,
                       check=True)
    assert "seven_day" in json.load(open(str(tmp_path / usage)))["rate_limits"]


def test_statusline_debug_saves_raw_input(tmp_path):
    usage = str(tmp_path / "cache" / "usage.json")
    environment = dict(os.environ, AUDIT_USAGE_FILE=usage, AUDIT_STATUSLINE_DEBUG="1")
    environment.pop("AUDIT_STATUSLINE_NEXT", None)
    subprocess.run([sys.executable, os.path.join(TOOLS, "statuslineUsage.py")], input='{"model": {}}',
                   env=environment, stdout=subprocess.PIPE, universal_newlines=True, check=True)
    saved = json.load(open(str(tmp_path / "cache" / "last-input.json")))
    assert saved["stdin"] == '{"model": {}}'
    assert not os.path.exists(usage)


# ------------------------------------------------------------------ PLAN.md import and open-PR exclusion

PLAN = """\
# Plan

## Phase 1 — land the fixes

- [x] **L9** Recent-review commits. — done: PR #1767 merged 2026-11-13
- [x] **L3** (accepted 2026-11-18; PRs #1822 (with N-x), #1824) Crash fixes. — done

## PRs from review queue

| # | Item | Branch | PR | Status |
|---|---|---|---|---|
| 37 | P24–P26+P39 | `fix/physics-minor-halos` @ `7183738da7` | #1806 | open 2026-11-17 |
| 29 | L9 | `fix/recent-review-followups` @ `b434ebd07f` | #1767 | **merged 2026-11-13** |

## Phase 2 — open findings

### High
- [ ] **B18** Local Group targets drop asymmetric errors. `interface/Local_Group_database.F90:226`
- [ ] **PG3-15** Jiang (2008) wrong coefficients. `cooling/cole2000.F90` — Andrew's call (6b9726a7, 2026-10-24): fix to eq. 7 or document.
- [-] **B99** Not a bug. `cooling/cole2000.F90`

### Minor / latent (bugs and recent review)
- [x] **P25** Soliton series. `cooling/multiplier.F90` — done on fix/physics-minor-halos
- [ ] **N-latentThing** (new, 2026-11-18; *not run*; latent) A latent race in `numerical/helper.F90` (`work/build/numerical/helper.p.F90` ~l.3) mentions #1801 in passing.
- [~] **N-claimed** Claimed thing. `unused/orphan.F90` — taken: abc @ host 2026-11-01

## Phase 3 — unfinished audit work
- [ ] **R-continue** Review merges.
"""


def test_import_plan_preview_and_write(repo, state, tmp_path):
    import importPlan
    records, skipped = importPlan.parse_plan(PLAN, repo, open_prs={1822, 1824}, pr_files={1806: ["source/cooling/multiplier.F90",
                                                                          "source/cooling/_class.F90"]})
    by_id = {record["plan_id"]: record for record in records}
    assert [identifier for identifier, _ in skipped] == ["R-continue"]
    assert by_id["L9"]["status"] == "merged"
    assert by_id["L3"]["status"] == "pr-open" and by_id["L3"]["pr"] == 1822
    assert by_id["P25"]["status"] == "pr-open" and by_id["P25"]["pr"] == 1806       # via the PR table range
    assert by_id["P25"]["branch"] == "fix/physics-minor-halos"
    assert by_id["P25"]["pr_files"] == ["source/cooling/multiplier.F90", "source/cooling/_class.F90"]
    assert by_id["B18"]["status"] == "verified" and by_id["B18"]["severity"] == "high"
    assert by_id["B18"]["files"] == ["interface/Local_Group_database.F90"]            # not in this checkout
    assert by_id["PG3-15"]["status"] == "parked" and "eq. 7" in by_id["PG3-15"]["questions_for_andrew"]
    assert by_id["PG3-15"]["category"] == "physics"
    assert by_id["B99"]["status"] == "rejected"
    latent = by_id["N-latentThing"]
    assert latent["status"] == "verified" and "pr" not in latent                        # a mention, not its PR
    assert latent["confidence"] == "plausible" and latent["severity"] == "latent"
    assert latent["files"] == ["source/numerical/helper.F90"]                         # generated path mapped back
    assert latent["category"] == "threading" and latent["created"] == "2026-11-18"
    assert by_id["N-claimed"]["files"] == ["source/unused/orphan.F90"]
    plan = tmp_path / "PLAN.md"
    plan.write_text(PLAN)
    run("importPlan.py", str(plan), "--repo", repo, "--open-pr", "1822", "--write")
    assert common.load_finding(state, "F-0002")[0]["status"] == "pr-open"
    findings, problems = common.list_findings(state)
    assert not problems and len(findings) == len(records)
    again = run("importPlan.py", str(plan), "--repo", repo, "--write")                 # idempotent
    assert "created 0 finding(s)" in again.stdout
    assert len(common.list_findings(state)[0]) == len(records)


def test_open_pr_files_are_not_ranked(repo, state):
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "physics",
                     "--file", "source/cooling/cole2000.F90:12").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "status=pr-open", "pr=1806",
        "pr_files=source/cooling/multiplier.F90")
    rows = ranking(repo)
    assert "source/cooling/cole2000.F90" not in rows and "source/cooling/multiplier.F90" not in rows
    assert "source/cooling/white_frenk.F90" in rows
    explained = json.loads(run("prioritize.py", "--repo", repo, "--explain", "source/cooling/cole2000.F90").stdout)
    assert identifier in explained["reason"]
    assert "source/cooling/cole2000.F90" in ranking(repo, "--include-pr-open")
    run("auditState.py", "finding", "set", identifier, "status=merged")
    assert "source/cooling/cole2000.F90" in ranking(repo)


def test_sync_marks_imported_pr_merged_from_merge_commit(repo, state):
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "a").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "status=pr-open", "pr=1806", "branch=fix/not-here")
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert common.load_finding(state, identifier)[0]["status"] == "pr-open"
    git(repo, "checkout", "-q", "-b", "fix/not-here")
    git(repo, "commit", "-q", "--allow-empty", "-m", "fix")
    git(repo, "checkout", "-q", "master")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #1806 from galacticusorg/fix/not-here",
        "fix/not-here")
    git(repo, "branch", "-q", "-D", "fix/not-here")
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    fields, body = common.load_finding(state, identifier)
    assert fields["status"] == "merged"
    assert 'sync: status: "pr-open" -> "merged"' in body
    import auditDashboard
    assert auditDashboard.resolution(fields, body) == (fields["updated"][:10], False)


def test_import_refresh_updates_titles_and_questions_but_not_edits(repo, state, tmp_path):
    import importPlan
    plan = tmp_path / "PLAN.md"
    plan.write_text(PLAN.replace("## Phase 3", "- [ ] **N-tagged** (new, 2026-11-01; *Andrew's call*: needs weights) "
                                 "`cooling/cole2000.F90` mixes two conventions.\n\n## Phase 3"))
    run("importPlan.py", str(plan), "--repo", repo, "--write")
    records, _ = importPlan.parse_plan(plan.read_text(), repo)
    by_id = {record["plan_id"]: record for record in records}
    assert by_id["N-tagged"]["questions_for_andrew"] == \
        "Andrew's call: needs weights (the decision is described in the finding)"
    assert by_id["N-tagged"]["title"] == "`cole2000.F90` mixes two conventions"
    assert by_id["PG3-15"]["questions_for_andrew"].startswith("Andrew's call (6b9726a7, 2026-10-24): fix to eq. 7")
    findings = {fields["plan_id"]: fields for fields, _ in common.list_findings(state)[0]}
    tagged, parked = findings["N-tagged"]["id"], findings["PG3-15"]["id"]
    # Simulate findings written by the earlier importer: stale title and question.
    for identifier in (tagged, parked):
        fields, body = common.load_finding(state, identifier)
        fields["title"], fields["questions_for_andrew"] = "mixes two conventions", "Andrew's call*) …"
        common.save_finding(state, fields, body)
    run("auditState.py", "finding", "set", parked, "title=My own title")      # an edit to keep
    result = run("importPlan.py", str(plan), "--repo", repo, "--write", "--refresh")
    assert "refreshed 2 finding(s)" in result.stdout
    fields, body = common.load_finding(state, tagged)
    assert fields["title"] == "`cole2000.F90` mixes two conventions"
    assert fields["questions_for_andrew"].startswith("Andrew's call: needs weights")
    assert "refresh from PLAN.md item N-tagged: title, questions_for_andrew" in body
    fields, _ = common.load_finding(state, parked)
    assert fields["title"] == "My own title"                                  # edited: left alone
    assert fields["questions_for_andrew"].startswith("Andrew's call (6b9726a7")
    again = run("importPlan.py", str(plan), "--repo", repo, "--write", "--refresh")
    assert "refreshed 0 finding(s)" in again.stdout


def test_complexity_mismatch_is_flagged(repo, state):
    import auditState
    assert auditState.complexity_from_size({"source": 30, "tests": 400}) == "S"
    assert auditState.complexity_from_size({"source": 67, "tests": 0}) == "M"
    assert auditState.complexity_from_size({"source": 500, "tests": 0}) == "L"
    assert auditState.complexity_mismatch({"complexity": "S", "diff_lines": {"source": 67}}) == "S (size suggests M)"
    assert auditState.complexity_mismatch({"complexity": "M", "diff_lines": {"source": 20}}) is None  # higher is fine
    assert auditState.complexity_mismatch({"complexity": "S"}) is None                              # no diff yet
    git(repo, "checkout", "-q", "-b", "audit/F-0001-big")
    with open(os.path.join(repo, "source/cooling/cole2000.F90"), "a") as stream:
        stream.write("".join("! line {}\n".format(number) for number in range(60)))
    git(repo, "commit", "-q", "-am", "big fix")
    git(repo, "checkout", "-q", "master")
    base = subprocess.run(["git", "-C", repo, "rev-parse", "master"], stdout=subprocess.PIPE,
                          universal_newlines=True).stdout.strip()
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "a", "--complexity", "S").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "status=ready-for-review", "branch=audit/F-0001-big",
        "base=" + base[:10])
    result = run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert "complexity S (size suggests M) for 60 changed source lines" in result.stdout
    run("auditState.py", "index")
    assert "| S (size suggests M) | 60/0 |" in open(os.path.join(state, "INDEX.md")).read()


def test_sync_sees_pr_merge_with_local_branch_and_no_base(repo, state):
    git(repo, "checkout", "-q", "-b", "fix/local-pr-branch")
    git(repo, "commit", "-q", "--allow-empty", "-m", "fix")
    git(repo, "checkout", "-q", "master")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #1900 from galacticusorg/fix/local-pr-branch",
        "fix/local-pr-branch")
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "a").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "status=pr-open", "pr=1900", "branch=fix/local-pr-branch")
    result = run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert "no recorded base" not in result.stdout
    assert common.load_finding(state, identifier)[0]["status"] == "merged"


def land_in_rollup(repo, number, branch):
    """Commit to `branch`, merge it into a rollup as buildRollup.py does, and land the rollup as GitHub does."""
    git(repo, "checkout", "-q", "-b", branch)
    git(repo, "commit", "-q", "--allow-empty", "-m", "fix")
    git(repo, "checkout", "-q", "-b", "rollup/x", "master")
    git(repo, "merge", "-q", "--no-ff", "-m",
        "chore(merge): bring #{} ({}) into the rollup".format(number, branch), branch)
    git(repo, "checkout", "-q", "master")
    git(repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #1999 from galacticusorg/rollup/x", "rollup/x")


def rolled_up_finding(number, branch):
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "a").stdout.strip()
    run("auditState.py", "finding", "set", identifier, "status=pr-open", "pr={}".format(number), "branch=" + branch)
    return identifier


@pytest.mark.parametrize("keep_branch", (True, False))
def test_sync_sees_pr_landed_by_a_rollup(repo, state, keep_branch):
    identifier = rolled_up_finding(1945, "fix/rolled-up")
    other = rolled_up_finding(194, "fix/not-in-the-rollup")         # a prefix of the number that is in it
    land_in_rollup(repo, 1945, "fix/rolled-up")
    if not keep_branch:
        git(repo, "branch", "-q", "-D", "fix/rolled-up")
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert common.load_finding(state, identifier)[0]["status"] == "merged"
    assert common.load_finding(state, other)[0]["status"] == "pr-open"


@pytest.mark.parametrize("namespace", ("refs/heads/", "refs/remotes/origin/"))
def test_sync_leaves_a_pr_pushed_to_since_its_rollup(repo, state, namespace):
    identifier = rolled_up_finding(1945, "fix/rolled-up")
    land_in_rollup(repo, 1945, "fix/rolled-up")
    git(repo, "checkout", "-q", "fix/rolled-up")
    git(repo, "commit", "-q", "--allow-empty", "-m", "a later push")
    git(repo, "checkout", "-q", "master")
    if namespace != "refs/heads/":
        git(repo, "update-ref", namespace + "fix/rolled-up", "fix/rolled-up")
        git(repo, "branch", "-q", "-D", "fix/rolled-up")
    result = run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert "PR #1945 is in a rollup" in result.stdout
    assert common.load_finding(state, identifier)[0]["status"] == "pr-open"


def test_staged_fixes_hold_their_files_back(repo, state):
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "high", "--category", "crash",
                     "--file", "source/cooling/cole2000.F90").stdout.strip()
    for status in ("fix-staged", "in-peer-review", "ready-for-review"):
        run("auditState.py", "finding", "set", identifier, "status=" + status)
        assert "source/cooling/cole2000.F90" not in ranking(repo)
    run("auditState.py", "finding", "set", identifier, "status=verified")
    assert "source/cooling/cole2000.F90" in ranking(repo)


def test_dashboard(tmp_path, state):
    """The dashboard embeds every finding, keeps the review order, and cannot be broken out of."""
    hostile = "</script><script>alert(1)</script>"
    first = run("auditState.py", "finding", "new", "--title", "Easy fix " + hostile, "--severity", "low",
                "--category", "docs", "--file", "source/a.F90").stdout.split()[0]
    second = run("auditState.py", "finding", "new", "--title", "Harder fix", "--severity", "high",
                 "--category", "physics", "--file", "source/b.F90").stdout.split()[0]
    run("auditState.py", "finding", "set", first, "status=ready-for-review", "complexity=M")
    run("auditState.py", "finding", "set", second, "status=ready-for-review", "complexity=S")
    output = str(tmp_path / "site" / "index.html")
    run("auditDashboard.py", "--output", output)
    with open(output) as stream:
        page = stream.read()
    assert hostile not in page
    payload = page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0]
    data = json.loads(payload)
    assert {finding["id"] for finding in data["findings"]} == {first, second}
    assert data["queue"] == [second, first]  # easiest (S) first
    assert any(hostile in finding["title"] for finding in data["findings"])
    assert run("auditDashboard.py", "--output", output, "--state", str(tmp_path / "nowhere"),
               check=False).returncode == 1


def test_dashboard_trends(tmp_path, state):
    """The Trends data dates a finding's closing by its History, and approximates it when there is none."""
    import auditDashboard
    fields = {"id": "F-0001", "status": "merged", "severity": "high", "created": "2026-11-01"}
    body = textwrap.dedent("""\
        Text.

        ## History

        - 2026-11-01T10:00:00Z created (status: verified)
        - 2026-11-05T10:00:00Z status: "verified" -> "pr-open"; pr: null -> 12
        - 2026-11-09T10:00:00Z status: "pr-open" -> "merged"; note: PR #12 merged
        """)
    assert auditDashboard.resolution(fields, body) == ("2026-11-09", False)
    assert auditDashboard.resolution(dict(fields, status="pr-open"), body) == (None, False)
    imported = "## History\n\n- 2026-11-19T17:43:58Z imported from PLAN.md item L1 (status: merged)\n"
    assert auditDashboard.resolution(fields, imported) == ("2026-11-01", True)
    # Lines written by `sync` before it recorded the old status are still read as closing the finding.
    for legacy in ('sync: status: "merged"', 'sync: status: "merged"; pr_files: 6 files'):
        synced = imported + "- 2026-12-15T20:39:21Z " + legacy + "\n"
        assert auditDashboard.resolution(fields, synced) == ("2026-12-15", False)
    identifier = run("auditState.py", "finding", "new", "--title", "x", "--severity", "critical", "--category", "crash",
                     "--file", "source/a.F90").stdout.split()[0]
    run("auditState.py", "finding", "set", identifier, "status=rejected")
    output = str(tmp_path / "site" / "index.html")
    run("auditDashboard.py", "--output", output)
    with open(output) as stream:
        page = stream.read()
    data = json.loads(page.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0])
    (entry,) = data["trends"]["findings"]
    assert entry["severity"] == "critical" and entry["closed"] == entry["found"] and not entry["approximate"]


def test_sync_reports_missing_branches_only_for_audit_branches(repo, state):
    other = run("auditState.py", "finding", "new", "--title", "x", "--severity", "low", "--category", "docs",
                "--file", "a").stdout.strip()
    run("auditState.py", "finding", "set", other, "status=fix-staged", "branch=fix/in-another-checkout")
    own = run("auditState.py", "finding", "new", "--title", "y", "--severity", "low", "--category", "docs",
              "--file", "b").stdout.strip()
    run("auditState.py", "finding", "set", own, "status=fix-staged", "branch=audit/F-9999-gone")
    result = run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert "fix/in-another-checkout" not in result.stdout
    assert "audit/F-9999-gone not found" in result.stdout


def test_list_fix_pending_findings(state):
    pending = run("auditState.py", "finding", "new", "--title", "x", "--severity", "medium", "--category", "crash",
                  "--file", "a", "--found-by", "s1").stdout.strip()
    other = run("auditState.py", "finding", "new", "--title", "y", "--severity", "low", "--category", "docs",
                "--file", "b", "--found-by", "s1").stdout.strip()
    run("auditState.py", "finding", "set", pending, "fix_pending=true", "--note", "test not written yet")
    listed = json.loads(run("auditState.py", "finding", "list", "--fix-pending", "--found-by", "s1", "--json").stdout)
    assert [fields["id"] for fields in listed] == [pending]
    assert common.load_finding(state, pending)[0]["fix_pending"] is True
    run("auditState.py", "finding", "set", pending, "fix_pending=false")
    assert json.loads(run("auditState.py", "finding", "list", "--fix-pending", "--json").stdout) == []
    assert other


def test_sync_measures_stacked_fix_against_its_parent(repo, state):
    base = subprocess.run(["git", "-C", repo, "rev-parse", "master"], stdout=subprocess.PIPE,
                          universal_newlines=True).stdout.strip()
    git(repo, "checkout", "-q", "-b", "audit/F-0001-parent")
    with open(os.path.join(repo, "source/cooling/cole2000.F90"), "a") as stream:
        stream.write("".join("! parent {}\n".format(number) for number in range(50)))
    git(repo, "commit", "-q", "-am", "parent fix")
    git(repo, "checkout", "-q", "-b", "audit/F-0002-child")
    with open(os.path.join(repo, "source/cooling/multiplier.F90"), "a") as stream:
        stream.write("! child 1\n! child 2\n")
    git(repo, "commit", "-q", "-am", "child fix")
    git(repo, "checkout", "-q", "master")
    parent = run("auditState.py", "finding", "new", "--title", "p", "--severity", "low", "--category", "docs",
                 "--file", "a").stdout.strip()
    child = run("auditState.py", "finding", "new", "--title", "c", "--severity", "low", "--category", "docs",
                "--file", "b").stdout.strip()
    run("auditState.py", "finding", "set", parent, "status=ready-for-review", "branch=audit/F-0001-parent",
        "base=" + base[:10])
    run("auditState.py", "finding", "set", child, "status=ready-for-review", "branch=audit/F-0002-child",
        "base=" + base[:10], "depends_on=" + parent)
    run("auditState.py", "sync", "--repo", repo, "--base", "master")
    assert common.load_finding(state, parent)[0]["diff_lines"] == {"source": 50, "tests": 0}
    assert common.load_finding(state, child)[0]["diff_lines"] == {"source": 2, "tests": 0}
