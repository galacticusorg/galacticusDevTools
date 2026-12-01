# Maintenance

Housekeeping tools for a Galacticus checkout and its CI/CD outputs.

### `backfillBuildProfileHistory.py`

Reconstructs a build history (`dev/bench/meta/buildProfileHistory.json` on
gh-pages, displayed by `buildProfileHistory.html`) from every old version of
the build profile page, `dev/bench/meta/buildProfile.html`, in the history of
the `gh-pages` branch. Each page is attributed to the last first-parent master
commit before it was published. The records are marked `approximate`, since
the old pages measured build time, peak memory and costs from long tasks only.
Used once, to seed the history when it was introduced; kept in case the
history needs to be rebuilt.

```
./backfillBuildProfileHistory.py [--ghPages origin/gh-pages] [--master origin/master] <galacticusCheckout> <output.json>
```

The checkout needs both refs fetched (`git fetch origin gh-pages master`) and
a `scripts/build/buildProfiler.py` new enough to provide `describe_command()`.

### `GPLerize.py`

Adds (or refreshes) the standard Galacticus GPL header on every Fortran
(`.f`, `.f90`, `.inc`) and C/C++ (`.c`, `.cpp`, `.h`) source file in a given
directory. The copyright year range is generated dynamically from 2009 to the
current year, and any pre-existing comment header at the top of the file is
stripped before the new one is written. The original file is preserved as a
`~`-suffixed backup.

```
./GPLerize.py <sourceDir>
```

### `migrateAllParameterFiles.py`

Runs `scripts/aux/parametersMigrate.py` in-place on the default parameter file
(`parameters.xml`, at the root of a Galacticus checkout) and on every XML
parameter file found by walking the `parameters`, `constraints`, and
`testSuite` directories, so that all bundled parameter files are migrated to
the current schema in a single pass. Files that are not Galacticus parameter
files (no top-level `<parameters>` element) and a fixed set of excluded
sub-directories (e.g. `testSuite/outputs`) are skipped. The test suite's
`strictOutdated.xml`, `unstrictOutdated.xml`, and `parameterMigration.xml` are
also skipped: they are deliberately outdated, to exercise the "outdated
parameter file" and migration code paths.

Run from the root of a Galacticus checkout with `GALACTICUS_EXEC_PATH` set to
the Galacticus executable directory.

### `retrieveGHPagesArtifacts.sh`

Pulls validation, benchmark, and build-profile artifacts from a Galacticus
CI/CD run and merges them into a local `gh-pages` checkout, so that a PR's
metric pages can be inspected before the PR is merged and its results are
deployed for real. The set of metrics to update is read from
`scripts/build/ghPagesMetricsManifest.yml` (the same manifest the CI
regenerator uses), so adding a new metric requires no change to this script.
If `GALACTICUS_EXEC_PATH` points at a checkout of Galacticus master, the
manifest, threshold sidecar, and `buildGhPagesIndex.py` indexer are taken from
there and the indexer is run automatically; otherwise the manifest is fetched
from upstream master, the indexer step is skipped, and the script prints the
command needed to regenerate the index manually. Each touched per-metric page
is opened in the default browser at the end of the run. A build summary in the
artifacts is added to the local copy of the build history
(`dev/bench/meta/buildProfileHistory.json`), when `GALACTICUS_EXEC_PATH` points
at a checkout that has `scripts/build/buildProfileHistory.py`.

```
./retrieveGHPagesArtifacts.sh <runID>
```

Run from a directory with the `gh-pages` branch of Galacticus checked out.
Requires the GitHub CLI (`gh`).

### `buildRollup.py`

Builds, opens and verifies a *rollup* pull request for Galacticus. Galacticus'
CI/CD runs in tiers: a pull request runs a cheap subset of the tests, and the
merge queue admits only content for which the full suite has passed (see
"Getting a change onto `master`" in the Galacticus developer guide). A rollup
lets several pull requests share one run of the full suite: it is a branch cut
from `master`, with each pull request's branch merged into it by a merge
commit, whose own pull request runs the full suite and is then queued. Merging
it marks the pull requests which it contains as merged.

```
./buildRollup.py list   [PR ...]      # what would be rolled up, and whether it merges cleanly
./buildRollup.py build  [PR ...]      # merge them onto master in a separate worktree, and check the result
./buildRollup.py open                 # push the rollup, open its pull request, and start the full suite
./buildRollup.py verify <rollup PR>   # once it has merged: did every pull request in it reach master? then delete their branches
```

With no pull request numbers, the open pull requests labeled `ci:rollup` are
used, in order of their numbers. A pull request is left out if its own CI/CD
run has not passed (a draft's never has, since a draft runs nothing) unless
`--include-unpassed` is given. `--exclude <PR>`, which may be repeated, leaves
a pull request out whatever its label: use it for one whose merge conflicts in
a way that needs a compile to resolve (another pull request removed something
it uses, say), and let its own branch merge `master` once the rollup has
landed. A pull request already merged into a rollup can not be excluded from
it: start the rollup again.

* `list` changes nothing: it reports each candidate's CI/CD state, and merges
  them in turn without touching any working tree, to show which would conflict.
* `build` makes a new worktree (`<repository>-rollup`, or `--worktree`) on a new
  branch (`rollup/<date>`, or `--branch`), so the checkout which it is run from
  is not disturbed. Each pull request is merged with `git merge --no-ff`, never
  squashed or rebased. If one conflicts, the merge is left in progress: resolve
  it in the worktree, commit, and run the same command again with `--continue`.
  `--continue` also merges `master` in if it has moved, and picks up new commits
  of pull requests already merged. The merged tree is then checked (the
  whole-repository `pytest` run and the audits which Galacticus' `AGENTS.md`
  lists under "Before you push"; `--skip-checks` omits them), and the tier
  which the planner would give it, and the key of its content, are printed.
  Nothing is pushed.
* `open` refuses if `master` has moved since the build (a run of it would test
  content which the merge queue will not form). It asks for confirmation, as it
  starts about 100 runner-hours of tests (`--yes` answers for you: use it only
  when asked to start the run). It then pushes the branch, opens the pull
  request as a draft, adds the `ci:full` label, and marks it ready for review,
  in that order: a label is read when a run begins, and adding one begins no
  run.
* `verify` checks, after the rollup has merged, that each pull request in it is
  marked as merged and that its head commit is in `master`. One pushed to after
  the rollup was built is not, and is reported. It then deletes the branch of
  each pull request which landed, as GitHub does for a pull request it merges
  itself (it does not for one marked as merged by a rollup). A branch is kept if
  it is in a fork, if it has been pushed to since (so holds commits not in
  `master`), or if an open pull request is based on it (deleting the branch
  through the API would close that pull request, where GitHub's own deletion
  retargets it). `--keep-branches` deletes none.

Run it from a Galacticus checkout, or name one with `--repository` (the default
is `GALACTICUS_EXEC_PATH`, then the current directory). Requires git 2.38 or
later and the GitHub CLI (`gh`), logged in. GitHub is reached through its REST
API (`gh api`), which is all that some environments allow; marking the pull
request ready for review is the one step which needs `gh pr ready`, and where
that fails the script says so and leaves the step to be done by hand.

Its tests (`python3 -m pytest maintenance/tests`) use a stand-in repository and
a stand-in for `gh` (`tests/fakeGh.py`), so they need neither a Galacticus
checkout nor a network.
