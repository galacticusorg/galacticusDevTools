"""Tests for `alignmentCheck.py`. Run with `python3 -m pytest codeAudits/tests`.

Each rule is given a block which breaks it and the same block aligned, so that a rule which never fires can't pass."""
import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import alignmentCheck  # noqa: E402

CASES = {
    "ragged &": ("a=+b &\n  & +c &\n  & +d\n",
                 "a=+b   &\n  & +c &\n  & +d\n"),
    "ragged &amp;": ("!![\n thing( &amp;\n &amp; b=c, &amp;\n &amp; )\n!!]\n",
                     "!![\n thing(     &amp;\n &amp; b=c, &amp;\n &amp; )\n!!]\n"),
    "declaration ::": ("integer :: i\ndouble precision :: x\n", "integer          :: i\ndouble precision :: x\n"),
    "declaration variables": ("integer :: i, j\ninteger :: long, k\n", "integer :: i   , j\ninteger :: long, k\n"),
    "use ::": ("use, intrinsic :: A, only : b\nuse :: C, only : d\n",
               "use, intrinsic :: A, only : b\nuse            :: C, only : d\n"),
    "use only": ("use :: Error, only : b\nuse :: C, only : d\n", "use :: Error, only : b\nuse :: C    , only : d\n"),
    "use symbols": ("use :: A, only : b, c\nuse :: D, only : long, m\n", "use :: A, only : b   , c\nuse :: D, only : long, m\n"),
    "unsorted use symbols": ("use :: A, only : b, c, &\n  &              D\n", "use :: A, only : D, b, &\n  &              c\n"),
    "long code line": ("a=" + "b" * 219 + "\n", "a=" + "b" * 218 + "\n"),
    "repeated call arguments": ("call Assert('a',b,c)\ncall Assert('long',b,c)\n", "call Assert('a'   ,b,c)\ncall Assert('long',b,c)\n"),
    "directive attributes": ('!![\n<objectDestructor name="a"/>\n<objectDestructor name="long"/>\n!!]\n',
                             '!![\n<objectDestructor name="a"   />\n<objectDestructor name="long"/>\n!!]\n'),
    "long documentation line": ("!!{RST\n" + "word " * 30 + "\n!!}\n", "!!{RST\n" + "word " * 26 + "\n!!}\n"),
    "ASCII math in comment": ("! Scales as H^2.\n", "! Scales as H².\n"),
    "slack before &": ("a=+b        &\n  & +c      &\n  & +d\n",
                       "a=+b   &\n  & +c &\n  & +d\n"),
    "assignment =": ("a=1\nlong=2\n", "a   =1\nlong=2\n"),
}


def rules(text):
    return {entry[0] for entry in alignmentCheck.check(text)}


@pytest.mark.parametrize("rule", CASES)
def test_rule(rule):
    misaligned, aligned = CASES[rule]
    assert rule in rules(misaligned)
    assert rules(aligned) == set()


@pytest.mark.parametrize("text", [
    # Commas and ampersands inside strings and brackets are not separators.
    "call Assert('a,b',f(1,2),c)\ncall Assert('a;b',f(1;2),c)\n".replace(";", "_"),
    # A different procedure, and a blank line, each end a run.
    "call Assert('a',b,c)\ncall Other ('long',b,c)\n",
    "integer :: i\n\ndouble precision :: x\n",
    # The code of an embedded constructor may be long, as may a URL.
    "!![\n &amp; a=" + " " * 140 + ", &amp;\n!!]\n",
    "!!{RST\n`paper <https://example.test/" + "x" * 130 + ">`_\n!!}\n",
])
def test_not_reported(text):
    assert rules(text) == set()


def git(repo, *arguments):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.test", *arguments],
                   check=True, capture_output=True)


def test_only_changed_blocks_are_reported(tmp_path, capsys):
    old = "integer :: i\ndouble precision :: x\n"
    git(tmp_path, "init", "-q", "-b", "master", "--template=")  # No template, as it may install hooks.
    (tmp_path / "old.F90").write_text(old + "\ncall a()\n")
    (tmp_path / "notes.md").write_text("x\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "base")
    run = lambda *extra: alignmentCheck.main(["--repo", str(tmp_path), "--base", "master", "--check", *extra])
    assert run() == 0
    # A change elsewhere in the file does not report the block that was already misaligned.
    git(tmp_path, "checkout", "-q", "-b", "fix")
    (tmp_path / "old.F90").write_text(old + "\ncall b()\n")
    git(tmp_path, "commit", "-q", "-a", "-m", "change")
    assert run() == 0
    # Uncommitted and untracked lines are checked.
    (tmp_path / "old.F90").write_text(old + "\ncall b()\n! H^2\n")
    (tmp_path / "new.F90").write_text(old)
    capsys.readouterr()
    assert run() == 1
    output = capsys.readouterr().out
    assert "old.F90:5: ASCII math in comment" in output
    assert "new.F90:1-2: declaration ::" in output
    assert "2 alignment problems in 2 files" in output


def test_advisory_rules_are_optional(tmp_path):
    path = tmp_path / "a.F90"
    path.write_text("a=1\nlong=2\n")
    assert alignmentCheck.main(["--check", str(path)]) == 0
    assert alignmentCheck.main(["--check", "--all-rules", str(path)]) == 1
