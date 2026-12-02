#!/usr/bin/env python3
"""Build, open and verify a "rollup" pull request for Galacticus.

Galacticus' CI/CD runs in tiers (see "Getting a change onto master" in the developer guide, and `docs/agents/ci.md`): a pull
request runs a cheap subset of the tests, and the merge queue admits only content for which the full suite has passed. A rollup
is how several pull requests share one run of the full suite: a branch cut from `master`, with the branch of each pull request
merged into it by a merge commit, whose own pull request runs the full suite and is then queued. Merging it marks the pull
requests which it contains as merged.

    buildRollup.py list   [PR ...]        show the pull requests which would be rolled up, and whether they merge cleanly
    buildRollup.py build  [PR ...]        merge them onto master in a separate worktree, and check the result
    buildRollup.py open                   push the rollup, open its pull request, and start the full suite
    buildRollup.py verify <rollup PR>     once it has merged, check that every pull request in it reached master, and delete
                                          their branches

With no pull request numbers, the open pull requests which carry the `ci:rollup` label are used; `--exclude <PR>` leaves one
of them out (one whose merge conflicts in a way that needs a compile to resolve, say). Nothing is pushed, and no pull request
is opened, until `open` (or `build --open`) is run and confirmed: that starts a run of about 100 runner-hours.

Run it from a Galacticus checkout (or pass `--repository`). Requires git 2.38 or later and the GitHub CLI (`gh`), logged in.
GitHub is reached through its REST API (`gh api`), which is all that some environments allow. The one exception is marking the
rollup's pull request as ready for review, which REST can not do: where `gh pr ready` fails, the script says so, and leaves
that one step to be done by hand.

Andrew Benson, Claude (28-November-2026)
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse

# The check which reports the result of a CI/CD run, and the labels which the workflow's planner reads.
GATE = "CI-Gate"
LABEL_ROLLUP = "ci:rollup"
LABEL_FULL = "ci:full"
# Where the heads of the pull requests are fetched to, in the local repository.
REFS = "refs/rollup/pr-"
# The subject of the commit which merges a pull request into the rollup. `open` and `verify` find the pull requests which a
# rollup contains by reading these back, so the two must agree.
# `codeAudits/auditLoop/auditState.py sync` looks for this subject too (`pr_merged_on_base`): change it there as well.
SUBJECT = "chore(merge): bring #{number} ({branch}) into the rollup"
SUBJECT_PATTERN = re.compile(r"^chore\(merge\): bring #(\d+) \(")
# The REST endpoints used. `gh api` fills in `{owner}` and `{repo}` from the checkout (or from `--repo`).
API = "repos/{owner}/{repo}/"
# The checks made of the merged tree before it is offered for a pull request: a name, a command (run from the root of the
# worktree, with `GALACTICUS_EXEC_PATH` set to it), a file which must exist there for the check to apply, and whether the
# check's output is shown as it runs. That is done for the Python tests, which take some minutes: shown only once they had
# finished, they could not be told from a stall.
CHECKS = (
    ("Python tests", [sys.executable, "-m", "pytest", "-q"], "pytest.ini", True),
    ("documentation blocks", [sys.executable, "scripts/aux/docBlockAudit.py", "--check"], "scripts/aux/docBlockAudit.py",
     False),
    ("test markers", [sys.executable, "scripts/aux/auditTestMarkers.py", "--check"], "scripts/aux/auditTestMarkers.py", False),
    ("contributor markers", [sys.executable, "scripts/doc/extractContributors.py", "--check"],
     "scripts/doc/extractContributors.py", False),
    ("revision stamps", [sys.executable, "scripts/aux/auditRevisions.py", "--check"], "scripts/aux/auditRevisions.py",
     False),
)
EXIT_CONFLICT = 2
EXIT_CHECKS = 3


class Failure(Exception):
    """An error to report to the user, with the status to exit with."""

    def __init__(self, message, status=1):
        super().__init__(message)
        self.status = status


def run(command, cwd, check=True, env=None):
    try:
        result = subprocess.run(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True)
    except FileNotFoundError:
        raise Failure(f"`{command[0]}` was not found: it is needed by this script.")
    if check and result.returncode != 0:
        raise Failure(f"`{' '.join(command)}` failed:\n{result.stderr.strip() or result.stdout.strip()}")
    return result


def git(directory, *arguments, check=True):
    return run(["git"] + list(arguments), directory, check=check)


def gh(options, *arguments, check=True):
    environment = dict(os.environ, GH_REPO=options.repo) if options.repo else None
    return run(["gh"] + list(arguments), options.repository, check=check, env=environment)


def api(options, endpoint, *fields):
    """Call the GitHub REST API. `fields` are `-f`/`-F` arguments, which make the call a POST."""
    return json.loads(gh(options, "api", API + endpoint, *fields).stdout or "null")


def is_ancestor(directory, ancestor, descendant):
    return git(directory, "merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0


def base_ref(options):
    return f"{options.remote}/{options.base}"


# --- The pull requests ---------------------------------------------------------------------------------------------------------


def pull_request(options, number):
    """Return what is needed to know of a pull request: its title, branch, head, and state (`OPEN`, `CLOSED` or `MERGED`)."""
    data = api(options, f"pulls/{number}")
    head, base = data["head"], data["base"]
    return {"number": data["number"], "title": data["title"], "branch": head["ref"], "head": head["sha"],
            "draft": bool(data.get("draft")),
            "fork": (head.get("repo") or {}).get("full_name") != (base.get("repo") or {}).get("full_name"),
            "state": "MERGED" if data.get("merged_at") else data["state"].upper(),
            "merge": data.get("merge_commit_sha"), "url": data.get("html_url")}


def gate_state(options, pull):
    """Return what the gate of a pull request's latest CI/CD run says: `passed`, `failed`, `running`, `draft` or `none`.

    A draft runs nothing, and its gate passes all the same, so a draft is never `passed`.
    """
    if pull["draft"]:
        return "draft"
    gates = api(options, f"commits/{pull['head']}/check-runs?check_name={GATE}&per_page=100")["check_runs"]
    if not gates:
        return "none"
    gate = max(gates, key=lambda check: check.get("started_at") or "")
    if gate.get("status") != "completed":
        return "running"
    return "passed" if gate.get("conclusion") == "success" else "failed"


def select(options):
    """Return the pull requests to roll up, each with its `gate` state and, if it is to be left out, the `reason`."""
    if options.pulls:
        numbers = options.pulls
    else:
        # Pull requests are issues to the REST API, and only issues can be listed by label.
        issues = api(options, f"issues?labels={options.label}&state=open&per_page=100")
        if len(issues) == 100:
            print(f"Note: only the first 100 open issues labeled `{options.label}` were read.")
        numbers = sorted(issue["number"] for issue in issues if "pull_request" in issue)
    for number in sorted(set(options.exclude) - set(numbers)):
        print(f"Note: #{number} was excluded, but is not among the pull requests chosen.")
    pulls = [pull_request(options, number) for number in numbers]
    for pull in pulls:
        pull["gate"] = gate_state(options, pull)
        pull["reason"] = None
        if pull["number"] in options.exclude:
            pull["reason"] = "it was excluded with `--exclude`"
        elif pull["state"] != "OPEN":
            pull["reason"] = f"it is {pull['state'].lower()}"
        elif pull["gate"] != "passed" and not options.include_unpassed:
            pull["reason"] = {"draft": "it is a draft, so none of its tests have run",
                              "none": "it has no CI/CD run",
                              "running": "its CI/CD run has not finished",
                              "failed": "its CI/CD run failed"}[pull["gate"]] + " (`--include-unpassed` would include it)"
    return pulls


def fetch(options, pulls):
    """Fetch the base branch and the head of each pull request (which works for a pull request from a fork too)."""
    refs = [f"+refs/pull/{pull['number']}/head:{REFS}{pull['number']}" for pull in pulls]
    git(options.repository, "fetch", "--quiet", options.remote, f"+{options.base}:refs/remotes/{base_ref(options)}", *refs)
    for pull in pulls:
        pull["ref"] = f"{REFS}{pull['number']}"
        fetched = git(options.repository, "rev-parse", pull["ref"]).stdout.strip()
        if fetched != pull["head"]:
            print(f"Note: #{pull['number']} was pushed to while this ran; using its head as fetched ({fetched[:8]}).")


def trial_merge(directory, onto, head):
    """Merge `head` into `onto` without touching any working tree. Return the merge commit, or `None` and the files in conflict."""
    result = git(directory, "merge-tree", "--write-tree", "--name-only", onto, head, check=False)
    lines = result.stdout.splitlines()
    if result.returncode == 0:
        commit = git(directory, "commit-tree", lines[0], "-p", onto, "-p", head, "-m", "trial merge").stdout.strip()
        return commit, []
    if result.returncode == 1:
        files = []
        for line in lines[1:]:
            if not line:
                break
            files.append(line)
        return None, files
    raise Failure("The trial merges need `git merge-tree --write-tree` (git 2.38 or later):\n" + result.stderr.strip())


def describe(pull):
    flags = [flag for flag in ("draft", "fork") if pull[flag]]
    return f"#{pull['number']} {pull['title']}" + (f" [{', '.join(flags)}]" if flags else "")


def command_list(options):
    pulls = select(options)
    if not pulls:
        print(f"No open pull request carries the `{options.label}` label.")
        return 0
    fetch(options, pulls)
    tip = git(options.repository, "rev-parse", base_ref(options)).stdout.strip()
    included = 0
    for pull in pulls:
        print(describe(pull))
        print(f"    CI/CD: {pull['gate']}")
        if pull["reason"]:
            print(f"    left out: {pull['reason']}")
            continue
        if is_ancestor(options.repository, pull["ref"], tip):
            print(f"    already in {options.base}")
            continue
        merged, conflicts = trial_merge(options.repository, tip, pull["ref"])
        if merged is None:
            print("    CONFLICTS with what comes before it, in: " + ", ".join(conflicts))
            continue
        tip = merged
        included += 1
        print("    merges cleanly")
    print(f"\n{included} of {len(pulls)} would be merged cleanly onto {base_ref(options)}.")
    return 0


# --- Building the rollup -------------------------------------------------------------------------------------------------------


def merging(directory):
    return git(directory, "rev-parse", "--quiet", "--verify", "MERGE_HEAD", check=False).returncode == 0


def prepare_worktree(options):
    """Create the worktree which holds the rollup, or return to one which an earlier run left. Return its path and branch."""
    path = os.path.abspath(options.worktree or options.repository.rstrip(os.sep) + "-rollup")
    if options.resume:
        if not os.path.isdir(path):
            raise Failure(f"There is no rollup to continue at {path}.")
        if merging(path):
            raise Failure(f"A merge is still in progress in {path}: resolve it and commit, then run this again.",
                          EXIT_CONFLICT)
        if git(path, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            raise Failure(f"There are uncommitted changes in {path}: commit or discard them first.")
        return path, git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    branch = options.branch or "rollup/" + datetime.date.today().isoformat()
    if os.path.exists(path):
        raise Failure(f"{path} exists already. To carry on with the rollup in it, add `--continue`; to start again, remove "
                      f"it (`git worktree remove {path}`) and its branch.")
    if git(options.repository, "rev-parse", "--quiet", "--verify", f"refs/heads/{branch}", check=False).returncode == 0:
        raise Failure(f"The branch `{branch}` exists already: remove it, or name another with `--branch`.")
    git(options.repository, "worktree", "add", "--quiet", "--no-track", "-b", branch, path, base_ref(options))
    return path, branch


def merge(path, ref, message, what):
    result = git(path, "merge", "--no-ff", "-m", message, ref, check=False)
    if result.returncode == 0:
        return
    if not merging(path):
        raise Failure(f"Merging {what} failed:\n{result.stderr.strip() or result.stdout.strip()}")
    conflicts = git(path, "diff", "--name-only", "--diff-filter=U").stdout.split()
    raise Failure(f"Merging {what} gave conflicts in:\n" + "".join(f"    {file}\n" for file in conflicts)
                  + f"Resolve them in {path} (the rollup is the place to do so, not the pull request), run\n"
                  "    git add -A && git commit --no-edit\n"
                  "there, and then run this command again with `--continue` added.", EXIT_CONFLICT)


def run_checks(path):
    """Run the checks which apply to the tree at `path`. Return the names of those which failed."""
    failed = []
    environment = dict(os.environ, GALACTICUS_EXEC_PATH=path)
    for name, command, needs, stream in CHECKS:
        if not os.path.exists(os.path.join(path, needs)):
            continue
        if stream:
            # The check writes straight to this process's own output, so its progress is seen as it runs (and, on a terminal,
            # in the form it gives a terminal). Its output is then already shown, so it is not repeated on failure.
            print(f"Checking {name} (its output follows):", flush=True)
            if subprocess.run(command, cwd=path, env=environment).returncode == 0:
                print(f"Checking {name}... passed")
            else:
                print(f"Checking {name}... FAILED (see its output above)")
                failed.append(name)
            continue
        print(f"Checking {name}...", end=" ", flush=True)
        result = run(command, path, check=False, env=environment)
        if result.returncode == 0:
            print("passed")
        else:
            print("FAILED")
            failed.append(name)
            print("".join(f"    {line}\n" for line in (result.stdout + result.stderr).strip().splitlines()[-15:]), end="")
    return failed


def predict(path, options):
    """Return the tier which the planner would give a pull request for the rollup, and the key of its content."""
    planner = os.path.join(path, "scripts", "build", "ciPlan.py")
    if not os.path.exists(planner):
        return None, None
    environment = {name: value for name, value in os.environ.items() if name not in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY")}
    with tempfile.TemporaryDirectory() as scratch:
        changed = os.path.join(scratch, "changedFiles")
        workflow = os.path.join(scratch, "baseWorkflow.yml")
        with open(changed, "w") as stream:
            stream.write(git(path, "diff", "--name-only", "--no-renames", "-z", base_ref(options), "HEAD").stdout)
        with open(workflow, "w") as stream:
            stream.write(git(path, "show", f"{base_ref(options)}:.github/workflows/cicd.yml", check=False).stdout)
        plan = run([sys.executable, planner, "plan", "--event", "pull_request", "--changed-files", changed, "--base-workflow",
                    workflow], path, check=False, env=environment)
        key = run([sys.executable, planner, "key"], path, check=False, env=environment)
    tier = next((line[5:] for line in plan.stdout.splitlines() if line.startswith("tier=")), None)
    return tier, key.stdout.strip() or None


def contained(path, options):
    """Return the numbers of the pull requests merged into the rollup at `path`, oldest first."""
    subjects = git(path, "log", "--first-parent", "--reverse", "--format=%s", f"{base_ref(options)}..HEAD").stdout.splitlines()
    return [int(match.group(1)) for match in map(SUBJECT_PATTERN.match, subjects) if match]


def command_build(options):
    pulls = select(options)
    if not pulls:
        raise Failure(f"No open pull request carries the `{options.label}` label: there is nothing to roll up.")
    fetch(options, pulls)
    for pull in pulls:
        if pull["reason"]:
            print(f"Leaving out {describe(pull)}: {pull['reason']}.")
    wanted = [pull for pull in pulls if not pull["reason"]]
    if not wanted:
        raise Failure("No pull request is left to roll up.")
    path, branch = prepare_worktree(options)
    print(f"Rollup branch `{branch}` in {path}.")
    merged = sorted(set(options.exclude) & set(contained(path, options)))
    if merged:
        # A merge can not be taken back out of the rollup without rewriting its history, which the pull requests merged
        # after it depend on.
        raise Failure(f"{series(merged)} {'is' if len(merged) == 1 else 'are'} already merged into the rollup in {path}, so "
                      f"can not be excluded from it. To leave {'it' if len(merged) == 1 else 'them'} out, start the rollup "
                      f"again: `git worktree remove {path}`, delete the branch `{branch}`, and build with `--exclude`.")
    if not is_ancestor(path, base_ref(options), "HEAD"):
        print(f"{options.base} has moved since the rollup was begun: merging it in.")
        merge(path, base_ref(options), f"chore(merge): bring {options.base} into the rollup", options.base)
    for pull in wanted:
        if is_ancestor(path, pull["ref"], "HEAD"):
            print(f"Already merged: {describe(pull)}")
            continue
        subject = SUBJECT.format(number=pull["number"], branch=pull["branch"])
        merge(path, pull["ref"], f"{subject}\n\n{pull['title']}", f"#{pull['number']}")
        print(f"Merged: {describe(pull)}")
    numbers = contained(path, options)
    if not numbers:
        raise Failure(f"Every one of those pull requests is in {options.base} already: there is nothing to roll up.")
    failed = [] if options.skip_checks else run_checks(path)
    tier, key = predict(path, options)
    print(f"\nThe rollup contains {len(numbers)} pull request(s): " + ", ".join(f"#{number}" for number in numbers) + ".")
    if tier:
        print(f"Its own changes would give it the `{tier}` tier; it is opened with `{LABEL_FULL}`, so runs the full suite.")
    if key:
        print(f"Content key: {key}")
    if failed:
        raise Failure("These checks failed: " + ", ".join(failed) + ". Fix what they report in the rollup or in the pull "
                      f"request at fault, and build again with `--continue`. To open it regardless: `open --worktree {path}`.",
                      EXIT_CHECKS)
    if options.open:
        return command_open(options, path)
    print(f"Nothing has been pushed. To open its pull request and start the full suite:\n"
          f"    {os.path.basename(sys.argv[0])} open --worktree {path}")
    return 0


# --- Opening the pull request --------------------------------------------------------------------------------------------------


def series(numbers):
    names = [f"#{number}" for number in numbers]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def body(numbers, titles, key):
    lines = ["## Summary", "",
             "A rollup: the pull requests below, merged onto `master` one at a time with merge commits, so that one run of the "
             "full suite tests them together and the merge queue then admits them together.", ""]
    lines += [f"- #{number} {titles[number]}" for number in numbers]
    lines += ["",
              "**Merging:** add this to the merge queue once its run is green. It must land as a merge commit (not squashed or "
              "rebased), which is what the queue does: the pull requests above are then marked as merged, and their commit "
              "hashes are kept. Nothing else which affects the build or the tests should reach `master` first, or the record "
              "which this run makes will no longer match.", ""]
    if key:
        lines += [f"Content key: `{key}`", ""]
    lines += ["## Type of change", "- [ ] Bug fix", "- [ ] New feature", "- [ ] Docs / tooling",
              "- [x] Other: a rollup of the pull requests listed above", "",
              "## How to test", "",
              f"- This pull request carries `{LABEL_FULL}`, so its run is the `full` tier: that run is the test of the pull "
              "requests together.",
              "- If a job fails, the pull request at fault is fixed on its own branch and the rollup built again, and the "
              "full suite runs again.", "",
              "## Checklist",
              "- [x] I ran relevant tests (or explain why not): the checks made by `buildRollup.py` of the merged tree; the "
              "full suite is this pull request's own run.",
              "- [x] I updated documentation/comments if needed",
              "- [ ] If this PR is from a fork: I enabled 'Allow edits from maintainers'", "",
              "Assembled by `buildRollup.py` (galacticusDevTools)."]
    return "\n".join(lines) + "\n"


def command_open(options, path=None):
    path = path or os.path.abspath(options.worktree or options.repository.rstrip(os.sep) + "-rollup")
    if not os.path.isdir(path):
        raise Failure(f"There is no rollup at {path}: run `build` first, or name its worktree with `--worktree`.")
    if merging(path) or git(path, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise Failure(f"There is an unfinished merge, or uncommitted changes, in {path}.", EXIT_CONFLICT)
    git(options.repository, "fetch", "--quiet", options.remote, f"+{options.base}:refs/remotes/{base_ref(options)}")
    if not is_ancestor(path, base_ref(options), "HEAD"):
        raise Failure(f"{options.base} has moved since the rollup was built, so a run of it would test content which the "
                      "merge queue will not form. Run `build --continue` to merge it in, then `open` again.")
    numbers = contained(path, options)
    if not numbers:
        raise Failure(f"The rollup at {path} contains no pull request.")
    branch = git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    print(f"About to push `{branch}` and open a pull request rolling up {series(numbers)}.")
    print("That starts the full suite: about 100 runner-hours, and about six hours.")
    if not options.yes:
        if not sys.stdin.isatty():
            raise Failure("Not confirmed: run this interactively, or add `--yes` if you were asked to start the run.")
        if input("Proceed? [y/N] ").strip().lower() not in ("y", "yes"):
            raise Failure("Nothing was pushed.")
    titles = {number: pull_request(options, number)["title"] for number in numbers}
    _, key = predict(path, options)
    git(path, "push", "--quiet", "--set-upstream", options.remote, branch)
    # A label is read when a run begins, and adding one begins no run. So the pull request is opened as a draft (which runs
    # nothing), given the label which asks for the full suite, and only then marked as ready, which begins the run.
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as stream:
        stream.write(body(numbers, titles, key))
    try:
        created = api(options, "pulls", "-f", f"title=chore(rollup): land {series(numbers)}", "-f", f"head={branch}", "-f",
                      f"base={options.base}", "-F", f"body=@{stream.name}", "-F", "draft=true")
    finally:
        os.unlink(stream.name)
    number, url = created["number"], created["html_url"]
    api(options, f"issues/{number}/labels", "-f", f"labels[]={LABEL_FULL}")
    verify = f"    {os.path.basename(sys.argv[0])} verify {number}"
    if gh(options, "pr", "ready", str(number), check=False).returncode != 0:
        print(f"Opened {url} as a DRAFT, labeled `{LABEL_FULL}`, but it could not be marked as ready for review from here.\n"
              "Mark it as ready for review yourself: that is what starts the full suite. Then, as below.")
    else:
        print(f"Opened {url}")
    print(f"Until it has merged, let nothing else which affects the build or the tests reach {options.base}.\n"
          f"When its run is green, add it to the merge queue; when it has merged, run\n{verify}")
    return 0


# --- After the merge -----------------------------------------------------------------------------------------------------------


def remote_branch(options, branch):
    """Return the commit at the head of `branch` on GitHub, or `None` if there is no such branch."""
    result = gh(options, "api", API + "git/ref/heads/" + urllib.parse.quote(branch, safe="/"), check=False)
    if result.returncode == 0:
        return json.loads(result.stdout)["object"]["sha"]
    if "HTTP 404" in result.stderr:
        return None
    raise Failure(f"The branch `{branch}` could not be looked up:\n{result.stderr.strip()}")


def delete_branch(options, pull):
    """Delete the branch of a pull request which has landed, as GitHub does for a pull request which it merges itself.

    GitHub deletes the branch of a merged pull request (if the repository is set to), but not of one which it only marks as
    merged because a rollup containing it was merged. A branch is left alone if it is in a fork, if it is the base branch, if it
    has been pushed to since (it then holds commits which are not in the base branch), or if an open pull request is based on
    it: deleting the branch through the API would close that pull request, where GitHub's own deletion retargets it.
    Return a description of what was done.
    """
    branch = pull["branch"]
    if pull["fork"]:
        return f"branch `{branch}` kept: it is in a fork"
    if branch == options.base:
        return f"branch `{branch}` kept: it is the base branch"
    head = remote_branch(options, branch)
    if head is None:
        return f"branch `{branch}` already deleted"
    if head != pull["head"]:
        return f"branch `{branch}` kept: it has been pushed to since (it is at {head[:8]}, not {pull['head'][:8]})"
    dependents = api(options, "pulls?state=open&per_page=100&base=" + urllib.parse.quote(branch, safe=""))
    if dependents:
        return f"branch `{branch}` kept: open pull requests are based on it ({series(sorted(p['number'] for p in dependents))})"
    result = gh(options, "api", "--method", "DELETE", API + "git/refs/heads/" + urllib.parse.quote(branch, safe="/"),
                check=False)
    if result.returncode != 0:
        return f"branch `{branch}` could NOT be deleted: {result.stderr.strip() or result.stdout.strip()}"
    return f"branch `{branch}` deleted"


def command_verify(options):
    rollup = pull_request(options, options.rollup)
    if rollup["state"] != "MERGED":
        raise Failure(f"#{rollup['number']} has not merged: it is {rollup['state'].lower()}.")
    git(options.repository, "fetch", "--quiet", options.remote, f"+{options.base}:refs/remotes/{base_ref(options)}")
    head = rollup["head"]
    if not is_ancestor(options.repository, head, base_ref(options)):
        raise Failure(f"#{rollup['number']} is marked as merged, but its head {head[:8]} is not in {base_ref(options)}: it "
                      "was squashed or rebased, so the pull requests in it have not been merged.")
    subjects = git(options.repository, "log", "--first-parent", "--format=%s", "--max-count=500",
                   f"{rollup['merge']}^1..{head}" if rollup["merge"] else head).stdout.splitlines()
    numbers = sorted({int(match.group(1)) for match in map(SUBJECT_PATTERN.match, subjects) if match})
    if not numbers:
        raise Failure(f"No pull request merged by this script was found in #{rollup['number']}.")
    missing = 0
    for number in numbers:
        pull = pull_request(options, number)
        landed = is_ancestor(options.repository, pull["head"], base_ref(options))
        problems = ([] if landed else [f"its head {pull['head'][:8]} is NOT in {options.base}"]) + \
                   ([] if pull["state"] == "MERGED" else [f"it is marked as {pull['state'].lower()}, not merged"])
        missing += bool(problems)
        if problems:
            print(f"#{number}: " + "; ".join(problems))
        elif options.keep_branches:
            print(f"#{number}: merged, and in {options.base}")
        else:
            print(f"#{number}: merged, and in {options.base}; " + delete_branch(options, pull))
    if missing:
        raise Failure(f"{missing} of the {len(numbers)} pull requests in #{rollup['number']} did not land as expected. One "
                      "pushed to after the rollup was built has commits which the rollup does not contain.")
    print(f"All {len(numbers)} pull requests in #{rollup['number']} are in {options.base}.")
    path = options.repository.rstrip(os.sep) + "-rollup"
    if os.path.isdir(path):
        print(f"The rollup's worktree is no longer needed: `git worktree remove {path}`, then delete its local branch.")
    return 0


def main(arguments=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repository", default=os.environ.get("GALACTICUS_EXEC_PATH") or os.getcwd(),
                        help="the Galacticus checkout to work from (default: $GALACTICUS_EXEC_PATH, or the current directory)")
    common.add_argument("--remote", default="origin", help="the git remote of the Galacticus repository (default: origin)")
    common.add_argument("--base", default="master", help="the branch which the rollup is to be merged into (default: master)")
    common.add_argument("--repo", default="", help="OWNER/NAME of the repository on GitHub, if `gh` can not tell")
    chosen = argparse.ArgumentParser(add_help=False)
    chosen.add_argument("pulls", nargs="*", type=int, metavar="PR", help="pull requests to roll up, in the order to merge them "
                        f"(default: every open one labeled `{LABEL_ROLLUP}`, by number)")
    chosen.add_argument("--label", default=LABEL_ROLLUP, help=f"the label which selects pull requests (default: {LABEL_ROLLUP})")
    chosen.add_argument("--include-unpassed", action="store_true",
                        help="include pull requests whose own CI/CD run has not passed (drafts among them)")
    chosen.add_argument("--exclude", action="append", type=int, default=[], metavar="PR",
                        help="leave this pull request out, whatever its label (may be given more than once)")
    placed = argparse.ArgumentParser(add_help=False)
    placed.add_argument("--worktree", help="the directory of the rollup's worktree (default: <repository>-rollup)")
    placed.add_argument("--yes", action="store_true", help="do not ask before pushing and starting the full suite")
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", parents=[common, chosen], help="show what would be rolled up (changes nothing)")
    builder = commands.add_parser("build", parents=[common, chosen, placed], help="merge the pull requests onto the base branch")
    builder.add_argument("--branch", help="the name of the rollup's branch (default: rollup/<today's date>)")
    builder.add_argument("--continue", dest="resume", action="store_true",
                         help="carry on with a rollup begun earlier (after resolving a conflict, say)")
    builder.add_argument("--skip-checks", action="store_true", help="do not check the merged tree")
    builder.add_argument("--open", action="store_true", help="go on to open the pull request, as `open` does")
    commands.add_parser("open", parents=[common, placed], help="push the rollup and open its pull request")
    verifier = commands.add_parser("verify", parents=[common], help="check that a merged rollup landed every pull request")
    verifier.add_argument("rollup", type=int, metavar="PR", help="the rollup's own pull request")
    verifier.add_argument("--keep-branches", action="store_true",
                          help="do not delete the branches of the pull requests which landed")
    options = parser.parse_args(arguments)
    options.repository = os.path.abspath(options.repository)
    try:
        options.repository = git(options.repository, "rev-parse", "--show-toplevel").stdout.strip()
        return {"list": command_list, "build": command_build, "open": command_open, "verify": command_verify}[
            options.command](options)
    except Failure as failure:
        print(f"buildRollup: {failure}", file=sys.stderr)
        return failure.status


if __name__ == "__main__":
    sys.exit(main())
