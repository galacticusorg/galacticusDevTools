"""Tests for `auditReview`, on a worktree on this machine."""

import os
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
COMMAND = os.path.join(HERE, "..", "auditReview")
ELISP = os.path.join(HERE, "..", "auditReview.el")


def git(directory, *arguments):
    return subprocess.run(["git", "-C", str(directory), "-c", "user.name=T", "-c", "user.email=t@example.test",
                           "-c", "core.hooksPath=/dev/null", *arguments], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def worktree(tmp_path):
    """A branch with committed, uncommitted, untracked, deleted and awkwardly named files."""
    path = tmp_path / "F-0001"
    (path / "sub dir").mkdir(parents=True)
    git(path, "init", "-q", "-b", "master", "--template=")
    (path / "a.txt").write_text("".join(f"{i}\n" for i in range(1, 11)))
    (path / "sub dir" / "it's b.txt").write_text("one\ntwo\nthree\n")
    (path / "gone.txt").write_text("gone\n")
    (path / "same.txt").write_text("same\n")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", "base")
    git(path, "update-ref", "refs/remotes/origin/master", "HEAD")
    git(path, "checkout", "-q", "-b", "fix/test")
    (path / "a.txt").write_text((path / "a.txt").read_text().replace("4\n", "four\n"))
    (path / "new.txt").write_text("new\n")
    git(path, "rm", "-q", "gone.txt")
    git(path, "add", ".")
    git(path, "commit", "-q", "-m", 'fix: a "quoted" $subject')
    (path / "a.txt").write_text((path / "a.txt").read_text().replace("9\n", "nine\n"))
    (path / "sub dir" / "it's b.txt").write_text("one\ntwo\n")
    (path / "untracked.txt").write_text("untracked\n")
    return path


def run(worktree, *arguments, **environment):
    return subprocess.run([COMMAND, *arguments], capture_output=True, text=True,
                          env=dict(os.environ, AUDIT_REVIEW_PATH=f"/nonexistent:{worktree.parent}", **environment))


def listed(output):
    return {tuple(line.strip().split(" ", 1)) for line in output.splitlines()[1:]}


def test_list(worktree):
    result = run(worktree, "-l", "local", "F-0001")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("fix/test: 5 changed file(s)")
    assert listed(result.stdout) == {("M", "a.txt"), ("M", "sub dir/it's b.txt"), ("A", "new.txt"), ("D", "gone.txt"),
                                     ("?", "untracked.txt")}


def test_base(worktree):
    result = run(worktree, "-l", "-b", "HEAD", "local", str(worktree))
    assert listed(result.stdout) == {("M", "a.txt"), ("M", "sub dir/it's b.txt"), ("?", "untracked.txt")}


def test_base_is_where_the_branch_left_master(worktree):
    """What master gained since then is not part of the change."""
    git(worktree, "stash", "-q")
    git(worktree, "checkout", "-q", "master")
    (worktree / "same.txt").write_text("changed on master\n")
    git(worktree, "commit", "-q", "-a", "-m", "other")
    git(worktree, "update-ref", "refs/remotes/origin/master", "HEAD")
    git(worktree, "checkout", "-q", "fix/test")
    assert listed(run(worktree, "-l", "local", "F-0001").stdout) == {
        ("M", "a.txt"), ("A", "new.txt"), ("D", "gone.txt"), ("?", "untracked.txt")}


@pytest.mark.parametrize("arguments, message", [
    (("-l", "local", "F-9999"), "no directory F-9999"),
    (("-l", "-b", "nonesuch", "local", "F-0001"), "no such commit: nonesuch"),
    (("local",), "Usage"),
])
def test_errors(worktree, arguments, message):
    result = run(worktree, *arguments)
    assert result.returncode != 0
    assert message in result.stderr


def has_diff_hl():
    return shutil.which("emacs") is not None and subprocess.run(
        ["emacs", "-Q", "--batch", "--eval", "(progn (package-initialize) (require 'diff-hl))"], capture_output=True).returncode == 0


@pytest.mark.skipif(not has_diff_hl(), reason="needs Emacs with diff-hl")
def test_marks(worktree, tmp_path):
    """Run the command with a batch Emacs, and check the lines which are marked, however diff-hl shows its marks."""
    report = tmp_path / "report.el"
    report.write_text('''
(defun report ()
  (dolist (entry audit-review-files)
    (let ((buffer (find-buffer-visiting (concat audit-review-directory (cdr entry)))))
      (when buffer
        (with-current-buffer buffer
          (diff-hl-margin-local-mode 1)
          (diff-hl-update)
          (princ (format "%s:" (cdr entry)))
          (dolist (overlay (sort (seq-filter (lambda (o) (overlay-get o 'diff-hl-hunk)) (overlays-in (point-min) (point-max)))
                                 (lambda (a b) (< (overlay-start a) (overlay-start b)))))
            (princ (format " %s@%d" (overlay-get overlay 'diff-hl-hunk-type) (line-number-at-pos (overlay-start overlay)))))
          (princ (format " faint=%s" (and (seq-some (lambda (o) (string-match "reference" (format "%S" (overlay-get o 'before-string))))
                                                    (overlays-in (point-min) (point-max))) t)))
          (princ "\\n"))))))
''')
    emacs = tmp_path / "emacs"
    emacs.write_text(f'#!/bin/sh\nshift\nexec emacs -Q --batch "$@" -l {report} --eval "(report)"\n')    # Drops the -nw.
    emacs.chmod(0o755)
    environment = {"AUDIT_REVIEW_EMACS": str(emacs), "DISPLAY": "", "WAYLAND_DISPLAY": ""}
    result = run(worktree, "local", "F-0001", **environment)
    assert result.returncode == 0, result.stderr
    marks = dict(line.split(":", 1) for line in result.stdout.splitlines() if "faint=" in line)
    assert marks == {"a.txt": " change@4 change@9 faint=nil", "sub dir/it's b.txt": " delete@3 faint=nil",
                     "new.txt": " insert@1 faint=nil", "untracked.txt": " faint=nil"}, result.stderr


@pytest.mark.skipif(not has_diff_hl(), reason="needs Emacs with diff-hl")
def test_updates_do_not_overlap():
    """An update which starts while another is running must wait for it."""
    result = subprocess.run(["emacs", "-Q", "--batch", "--eval", "(package-initialize)", "-l", ELISP, "--eval", '''
(let (log)
  (cl-letf (((symbol-function 'diff-hl-update) (lambda () (push 'retry log))))
    (audit-review--update (lambda ()
                            (push 'start log)
                            (audit-review--update (lambda () (push 'overlap log)))
                            (push 'end log)))
    (sleep-for 0.5))
  (princ (format "%S" (nreverse log))))'''], capture_output=True, text=True)
    assert result.stdout == "(start end retry)", result.stderr
