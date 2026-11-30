"""Tests for `buildRollup.py`. Run with `python3 -m pytest maintenance/tests`.

They build a tiny stand-in for the Galacticus repository (a bare "origin", a checkout of it, and pull requests as branches
with `refs/pull/<number>/head` refs) in a temporary directory, and put a stand-in for the GitHub CLI on the path, so they
need git 2.38 or later but neither a Galacticus checkout nor a network.
"""
import datetime
import json
import os
import stat
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "buildRollup.py")

GATES = {
    "passed": [{"name": "CI-Gate", "status": "completed", "conclusion": "success", "started_at": "2026-01-02T00:00:00Z"},
               # An earlier run, which failed, is not the one that counts.
               {"name": "CI-Gate", "status": "completed", "conclusion": "failure", "started_at": "2026-01-01T00:00:00Z"}],
    "failed": [{"name": "CI-Gate", "status": "completed", "conclusion": "failure", "started_at": "2026-01-02T00:00:00Z"}],
    "running": [{"name": "CI-Gate", "status": "in_progress", "conclusion": None, "started_at": "2026-01-02T00:00:00Z"}],
    "none": [],
}


class World:
    """The stand-in repository, its checkout, its pull requests, and the means to run the tool against them."""

    def __init__(self, root):
        self.root = str(root)
        self.origin = os.path.join(self.root, "origin.git")
        self.checkout = os.path.join(self.root, "galacticus")
        self.scratch = os.path.join(self.root, "scratch")
        self.worktree = self.checkout + "-rollup"
        self.state = os.path.join(self.root, "pulls.json")
        self.log = os.path.join(self.root, "gh.log")
        binaries = os.path.join(self.root, "bin")
        os.makedirs(binaries)
        with open(os.path.join(binaries, "gh"), "w") as stream:
            stream.write("#!/bin/sh\nexec '{}' '{}' \"$@\"\n".format(sys.executable, os.path.join(HERE, "fakeGh.py")))
        os.chmod(os.path.join(binaries, "gh"), stat.S_IRWXU)
        self.environment = dict(os.environ, PATH=binaries + os.pathsep + os.environ["PATH"], FAKE_GH_STATE=self.state,
                                FAKE_GH_LOG=self.log, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                                GIT_COMMITTER_EMAIL="t@t",
                                # No hooks: a global `init.templateDir` may install the Galacticus hooks into every new
                                # repository, and their checks are not what is being tested.
                                GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0="/dev/null")
        self.environment.pop("GALACTICUS_EXEC_PATH", None)
        self.pulls = {}
        self.git(self.root, "init", "--quiet", "--bare", "--initial-branch=master", self.origin)
        self.git(self.root, "clone", "--quiet", self.origin, self.scratch)
        self.commit(self.scratch, {"a.txt": "one\ntwo\nthree\n", "b.txt": "one\n"}, "chore: begin")
        self.git(self.scratch, "push", "--quiet", "origin", "HEAD:master")
        self.git(self.root, "clone", "--quiet", self.origin, self.checkout)
        self.save()

    def git(self, directory, *arguments, check=True):
        result = subprocess.run(["git", "-C", directory] + list(arguments), env=self.environment, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True)
        if check and result.returncode != 0:
            raise AssertionError("git {} failed:\n{}".format(arguments, result.stderr))
        return result.stdout.strip()

    def commit(self, directory, files, message):
        for name, text in files.items():
            path = os.path.join(directory, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as stream:
                stream.write(text)
        self.git(directory, "add", "-A")
        self.git(directory, "commit", "--quiet", "-m", message)
        return self.git(directory, "rev-parse", "HEAD")

    def save(self):
        with open(self.state, "w") as stream:
            json.dump(self.pulls, stream)

    def load(self):
        with open(self.state) as stream:
            self.pulls = json.load(stream)
        return self.pulls

    def pull(self, number, files, gate="passed", labels=("ci:rollup",), draft=False, fork=False):
        """Open a pull request: a branch from `master` of the origin which changes `files`."""
        branch = "feature-{}".format(number)
        self.git(self.scratch, "fetch", "--quiet", "origin")
        self.git(self.scratch, "checkout", "--quiet", "-B", branch, "origin/master")
        head = self.commit(self.scratch, files, "feat: change {}".format(number))
        if not fork:
            self.git(self.scratch, "push", "--quiet", "--force", "origin", branch)
        self.git(self.scratch, "push", "--quiet", "--force", "origin", "HEAD:refs/pull/{}/head".format(number))
        self.pulls[str(number)] = dict(number=number, title="feat: change {}".format(number), branch=branch, head=head,
                                       draft=draft, fork=fork, state="OPEN", labels=list(labels), gate=GATES[gate])
        self.save()
        return head

    def advance_master(self, files):
        self.git(self.scratch, "fetch", "--quiet", "origin")
        self.git(self.scratch, "checkout", "--quiet", "-B", "advance", "origin/master")
        head = self.commit(self.scratch, files, "fix: something else")
        self.git(self.scratch, "push", "--quiet", "origin", "HEAD:master")
        return head

    def run(self, *arguments, status=0, env=None):
        result = subprocess.run([sys.executable, TOOL, arguments[0], "--repository", self.checkout] + list(arguments[1:]),
                                env=dict(self.environment, **(env or {})), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, universal_newlines=True)
        if result.returncode != status:
            raise AssertionError("buildRollup {} exited {} (expected {}):\n{}\n{}".format(
                arguments, result.returncode, status, result.stdout, result.stderr))
        return result.stdout + result.stderr

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as stream:
            return [json.loads(line) for line in stream]

    def writes(self):
        """What was asked of GitHub which changes something, in order: `create`, `label` and `ready`."""
        kinds = []
        for call in self.calls():
            if call[:1] == ["api"] and ("-f" in call or "-F" in call):
                kinds.append("create" if call[1].endswith("/pulls") else "label")
            elif call[:2] == ["pr", "ready"]:
                kinds.append("ready")
        return kinds

    def merges(self):
        """The subjects of the commits of the rollup, oldest first, and whether each is a merge."""
        lines = self.git(self.worktree, "log", "--first-parent", "--reverse", "--format=%s|%P", "origin/master..HEAD")
        return [(subject, len(parents.split()) == 2) for subject, parents in (line.split("|") for line in lines.splitlines())]


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_list_shows_what_would_be_rolled_up_and_changes_nothing(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(2, {"b.txt": "two\n"}, fork=True)
    world.pull(3, {"a.txt": "uno\ntwo\nthree\n"})
    world.pull(4, {"c.txt": "new\n"}, draft=True)
    world.pull(5, {"d.txt": "new\n"}, gate="failed")
    world.pull(6, {"e.txt": "new\n"}, labels=())
    before = world.git(world.checkout, "for-each-ref", "refs/heads", "refs/remotes")
    output = world.run("list")
    assert "#1 feat: change 1\n    CI/CD: passed\n    merges cleanly" in output
    assert "#2 feat: change 2 [fork]\n    CI/CD: passed\n    merges cleanly" in output
    assert "#3 feat: change 3\n    CI/CD: passed\n    CONFLICTS with what comes before it, in: a.txt" in output
    assert "#4 feat: change 4 [draft]\n    CI/CD: draft\n    left out: it is a draft" in output
    assert "#5 feat: change 5\n    CI/CD: failed\n    left out: its CI/CD run failed" in output
    assert "#6" not in output
    assert "2 of 5 would be merged cleanly onto origin/master." in output
    assert world.git(world.checkout, "for-each-ref", "refs/heads", "refs/remotes") == before
    assert not os.path.exists(world.worktree)
    assert world.writes() == []


def test_list_with_no_candidates(world):
    assert "No open pull request carries the `ci:rollup` label." in world.run("list")


def test_build_merges_the_labeled_pull_requests_and_pushes_nothing(world):
    heads = [world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"}), world.pull(2, {"b.txt": "two\n"}, fork=True)]
    world.pull(4, {"c.txt": "new\n"}, draft=True)
    world.pull(5, {"d.txt": "new\n"}, gate="running")
    master = world.git(world.origin, "rev-parse", "master")
    branch = world.git(world.checkout, "rev-parse", "--abbrev-ref", "HEAD")
    output = world.run("build")
    assert "Leaving out #4 feat: change 4 [draft]: it is a draft" in output
    assert "Leaving out #5 feat: change 5: its CI/CD run has not finished" in output
    assert "The rollup contains 2 pull request(s): #1, #2." in output and "Nothing has been pushed." in output
    assert world.merges() == [("chore(merge): bring #1 (feature-1) into the rollup", True),
                              ("chore(merge): bring #2 (feature-2) into the rollup", True)]
    # The pull requests' own commits are in the rollup, so that merging it marks them as merged.
    for head in heads:
        world.git(world.worktree, "merge-base", "--is-ancestor", head, "HEAD")
    today = datetime.date.today().isoformat()
    assert world.git(world.worktree, "rev-parse", "--abbrev-ref", "HEAD") == "rollup/" + today
    # Its branch does not track the base branch: a careless `git push` from the worktree must not go to master.
    assert world.git(world.worktree, "config", "--get", "branch.rollup/{}.merge".format(today), check=False) == ""
    # Nothing left the machine, and the checkout which it was run from is as it was.
    assert world.git(world.origin, "rev-parse", "master") == master
    assert world.git(world.origin, "for-each-ref", "refs/heads/rollup") == ""
    assert world.git(world.checkout, "rev-parse", "--abbrev-ref", "HEAD") == branch
    assert world.git(world.checkout, "status", "--porcelain") == ""
    assert world.writes() == []


def test_build_takes_named_pull_requests_in_the_order_given(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"}, labels=())
    world.pull(2, {"b.txt": "two\n"}, labels=())
    world.pull(4, {"c.txt": "new\n"}, labels=(), draft=True)
    world.run("build", "2", "4", "1", "--include-unpassed", "--branch", "rollup/mine")
    assert [subject.split()[2] for subject, _ in world.merges()] == ["#2", "#4", "#1"]
    assert world.git(world.worktree, "rev-parse", "--abbrev-ref", "HEAD") == "rollup/mine"


def test_build_with_nothing_to_roll_up(world):
    assert "there is nothing to roll up" in world.run("build", status=1)
    world.pull(4, {"c.txt": "new\n"}, draft=True)
    assert "No pull request is left to roll up." in world.run("build", status=1)
    assert not os.path.exists(world.worktree)


def test_a_conflict_is_left_to_be_resolved_and_the_build_continued(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(3, {"a.txt": "uno\ntwo\nthree\n"})
    world.pull(7, {"f.txt": "new\n"})
    output = world.run("build", status=2)
    assert "Merging #3 gave conflicts in:\n    a.txt" in output and "--continue" in output
    assert [subject.split()[2] for subject, _ in world.merges()] == ["#1"]
    # Neither starting again, nor continuing before the conflict is resolved, is allowed to lose the merge in progress.
    assert "exists already" in world.run("build", status=1)
    assert "A merge is still in progress" in world.run("build", "--continue", status=2)
    assert "unfinished merge" in world.run("open", "--yes", status=2)
    with open(os.path.join(world.worktree, "a.txt"), "w") as stream:
        stream.write("ONE and uno\ntwo\nthree\n")
    world.git(world.worktree, "add", "-A")
    world.git(world.worktree, "commit", "--quiet", "--no-edit")
    output = world.run("build", "--continue")
    assert "Already merged: #1" in output and "Already merged: #3" in output and "Merged: #7" in output
    assert world.merges() == [("chore(merge): bring #1 (feature-1) into the rollup", True),
                              ("chore(merge): bring #3 (feature-3) into the rollup", True),
                              ("chore(merge): bring #7 (feature-7) into the rollup", True)]


def test_a_pull_request_can_be_excluded(world):
    """One whose merge conflicts in a way which needs a compile to resolve is better left for the next rollup."""
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(3, {"a.txt": "uno\ntwo\nthree\n"})
    world.pull(7, {"f.txt": "new\n"})
    output = world.run("list", "--exclude", "3", "--exclude", "99")
    assert "#3 feat: change 3\n    CI/CD: passed\n    left out: it was excluded with `--exclude`" in output
    assert "Note: #99 was excluded, but is not among the pull requests chosen." in output
    assert "2 of 3 would be merged cleanly onto origin/master." in output
    output = world.run("build", "--exclude", "3")
    assert "Leaving out #3 feat: change 3: it was excluded with `--exclude`." in output
    assert [subject.split()[2] for subject, _ in world.merges()] == ["#1", "#7"]
    # It applies to pull requests named on the command line too.
    world.run("build", "1", "3", "7", "--exclude", "3", "--continue")
    assert [subject.split()[2] for subject, _ in world.merges()] == ["#1", "#7"]


def test_a_pull_request_already_merged_can_not_be_excluded(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(2, {"b.txt": "two\n"})
    world.run("build")
    output = world.run("build", "--continue", "--exclude", "2", status=1)
    assert "#2 is already merged into the rollup" in output and "start the rollup again" in output
    assert [subject.split()[2] for subject, _ in world.merges()] == ["#1", "#2"]


def test_checks_of_the_merged_tree(world):
    # The check passes only if it is run from the worktree with GALACTICUS_EXEC_PATH pointing at it.
    check = "import os, sys\nsys.exit(0 if os.path.realpath(os.environ.get('GALACTICUS_EXEC_PATH', '')) == os.getcwd() else 1)\n"
    world.advance_master({"scripts/aux/auditTestMarkers.py": check})
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    assert "Checking test markers... passed" in world.run("build")
    world.pull(2, {"scripts/aux/auditTestMarkers.py": "import sys\nprint('test-x.py: no marker')\nsys.exit(1)\n"})
    output = world.run("build", "--continue", status=3)
    assert "Checking test markers... FAILED\n    test-x.py: no marker" in output
    assert "These checks failed: test markers." in output
    assert "Checking" not in world.run("build", "--continue", "--skip-checks")


def test_the_python_tests_show_their_output_as_they_run(world):
    # The output of pytest itself (here its count of tests, and on failure the name of the failing one) comes between the line
    # announcing the check and its result, and is not repeated after a failure.
    world.advance_master({"pytest.ini": "[pytest]\n", "test_a.py": "def test_a():\n    assert True\n"})
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    output = world.run("build")
    announced, result = output.index("Checking Python tests (its output follows):"), output.index("Checking Python tests... passed")
    assert announced < output.index("1 passed") < result
    world.pull(2, {"test_b.py": "def test_b():\n    assert False\n"})
    output = world.run("build", "--continue", status=3)
    result = output.index("Checking Python tests... FAILED (see its output above)")
    assert output.index("Checking Python tests (its output follows):") < output.index("FAILED test_b.py::test_b") < result
    assert output.count("FAILED test_b.py::test_b") == 1
    assert "These checks failed: Python tests." in output


def test_open_needs_confirmation(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.run("build")
    assert "Not confirmed" in world.run("open", status=1)
    assert world.git(world.origin, "for-each-ref", "refs/heads/rollup") == ""
    assert world.writes() == []
    assert "There is no rollup at" in world.run("open", "--yes", "--worktree", world.worktree + "-missing", status=1)


def test_open_pushes_and_starts_the_full_suite(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(2, {"b.txt": "two\n"})
    world.pull(7, {"f.txt": "new\n"})
    world.run("build")
    output = world.run("open", "--yes")
    assert "Opened https://example.test/galacticus/pull/8" in output and "verify 8" in output
    branch = "rollup/" + datetime.date.today().isoformat()
    assert world.git(world.origin, "rev-parse", branch) == world.git(world.worktree, "rev-parse", "HEAD")
    # The label must be on the pull request before the event which begins its run: draft, then label, then ready.
    assert world.writes() == ["create", "label", "ready"]
    rollup = world.load()["8"]
    assert rollup["title"] == "chore(rollup): land #1, #2 and #7"
    assert rollup["labels"] == ["ci:full"] and rollup["draft"] is False
    assert rollup["branch"] == branch and rollup["base"] == "master"
    for number in (1, 2, 7):
        assert "- #{0} feat: change {0}".format(number) in rollup["body"]
    assert "## Summary" in rollup["body"] and "## Checklist" in rollup["body"]


def test_open_where_the_pull_request_can_not_be_marked_ready(world):
    """Some environments allow the REST API only, which can not mark a pull request as ready for review."""
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.run("build")
    output = world.run("open", "--yes", env={"FAKE_GH_NO_GRAPHQL": "1"})
    assert "as a DRAFT, labeled `ci:full`" in output and "Mark it as ready for review yourself" in output
    assert "verify 2" in output
    rollup = world.load()["2"]
    assert rollup["labels"] == ["ci:full"] and rollup["draft"] is True


def test_build_then_open_in_one_step(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    assert "Not confirmed" in world.run("build", "--open", status=1)
    assert "Opened https://example.test/galacticus/pull/2" in world.run("build", "--continue", "--open", "--yes")
    assert world.load()["2"]["title"] == "chore(rollup): land #1"


def test_a_rollup_is_not_opened_if_the_base_branch_has_moved(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.run("build")
    moved = world.advance_master({"g.txt": "new\n"})
    assert "master has moved since the rollup was built" in world.run("open", "--yes", status=1)
    assert world.git(world.origin, "for-each-ref", "refs/heads/rollup") == ""
    assert "master has moved since the rollup was begun: merging it in." in world.run("build", "--continue")
    world.git(world.worktree, "merge-base", "--is-ancestor", moved, "HEAD")
    assert world.merges()[-1] == ("chore(merge): bring master into the rollup", True)
    output = world.run("open", "--yes")
    assert world.load()["2"]["title"] == "chore(rollup): land #1" and "Opened" in output


def land(world, number):
    """Merge the rollup's branch into `master` with a merge commit, as the merge queue does, and mark it as merged."""
    rollup = world.load()[str(number)]
    world.git(world.scratch, "fetch", "--quiet", "origin")
    world.git(world.scratch, "checkout", "--quiet", "-B", "landing", "origin/master")
    world.git(world.scratch, "merge", "--quiet", "--no-ff", "-m", "Merge pull request #{}".format(number),
              "origin/" + rollup["branch"])
    world.git(world.scratch, "push", "--quiet", "origin", "HEAD:master")
    rollup.update(state="MERGED", head=world.git(world.scratch, "rev-parse", "origin/" + rollup["branch"]),
                  merge=world.git(world.scratch, "rev-parse", "HEAD"))
    world.save()


def test_verify_a_merged_rollup(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(2, {"b.txt": "two\n"})
    world.run("build", "--open", "--yes")
    assert "has not merged: it is open" in world.run("verify", "3", status=1)
    land(world, 3)
    world.pulls["1"]["state"] = world.pulls["2"]["state"] = "MERGED"
    world.save()
    output = world.run("verify", "3")
    assert "#1: merged, and in master" in output and "#2: merged, and in master" in output
    assert "All 2 pull requests in #3 are in master." in output


def test_verify_finds_a_pull_request_which_did_not_land(world):
    world.pull(1, {"a.txt": "ONE\ntwo\nthree\n"})
    world.pull(2, {"b.txt": "two\n"})
    world.run("build", "--open", "--yes")
    # The second pull request is pushed to after the rollup was built: GitHub does not then mark it as merged.
    world.git(world.scratch, "checkout", "--quiet", "feature-2")
    later = world.commit(world.scratch, {"b.txt": "three\n"}, "fix: one more thing")
    world.git(world.scratch, "push", "--quiet", "origin", "feature-2")
    land(world, 3)
    world.pulls["1"]["state"] = "MERGED"
    world.pulls["2"]["head"] = later
    world.save()
    output = world.run("verify", "3", status=1)
    assert "#1: merged, and in master" in output
    assert "#2: its head {} is NOT in master; it is marked as open, not merged".format(later[:8]) in output
    assert "1 of the 2 pull requests in #3 did not land as expected." in output
