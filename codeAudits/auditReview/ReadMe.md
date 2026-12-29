# Reviewing a worktree in Emacs

`auditReview` opens every file changed in a git worktree in a new Emacs, with
[`diff-hl`](https://github.com/dgutov/diff-hl) marking the changes since the branch left
`origin/master`. The worktree can be on another machine: run the command on your own
computer, and the files are opened, and saved, over ssh.

```
auditReview obshpc F-0603                       # a directory in /scratch/$USER/auditReview or ~/Galacticus/auditReview there
auditReview desktop /home/me/some/worktree      # or any path
auditReview local F-0603                        # a worktree on this machine
auditReview -l obshpc F-0603                    # just list the changed files
auditReview -b HEAD obshpc F-0603               # mark only what has not been committed
```

Committed and uncommitted changes are marked alike. Files that git does not track yet are
opened too, but `diff-hl` can not mark them: all of such a file is new. The first buffer,
`*review*`, lists the files (Return opens one) and the keys:

| In a file | |
|---|---|
| click a mark, or `C-x v *` | show what this change replaced, below it. Then `n` and `p` go to the next and previous change, and `q` closes it |
| `C-x v ]`, `C-x v [` | go to the next or previous change |
| `C-x v =` | show the diff of the whole file since the base, at this change. Best for a change longer than the window |
| `M-x audit-review-diff` | show the diff of all files, ignoring changes of spacing |

Beware of `r` in the display of a change: it reverts that change in the file (after asking).

## Setting up

On the computer where you run Emacs:

1. Install `diff-hl` (`M-x package-install RET diff-hl`), if you do not have it.
2. Link the command into a directory on your `PATH`:
   `ln -s /path/to/galacticusDevTools/codeAudits/auditReview/auditReview ~/.local/bin/`
3. If logging in needs a second factor, set `ControlMaster`, `ControlPath` and
   `ControlPersist` for the host in `~/.ssh/config`. Emacs then shares that connection.

Set `AUDIT_REVIEW_PATH` to look for worktrees in other directories (separated by colons, on
the remote machine), and `AUDIT_REVIEW_EMACS` to use another Emacs.

To show the diff of a change by clicking its mark in any Emacs, not only during a review, add
this to your `~/.emacs`, after `diff-hl` is loaded:

```elisp
(global-diff-hl-show-hunk-mouse-mode 1)
```

## Notes

* These settings apply only to the Emacs which the command starts. Use another for files of
  other repositories: the base commit does not exist there, so their changes are not marked.
* `auditReview.el` also works around a fault in `diff-hl` (seen in 1.11.1). When several
  remote files are opened at once, one can get the marks of another.

Tests: `python3 -m pytest codeAudits/auditReview/tests` (the part which needs Emacs with
`diff-hl` is skipped if they are not installed).
