;;; auditReview.el --- Review the changes in a git worktree  -*- lexical-binding: t; -*-

;; Andrew Benson, Claude (2026)

;;; Commentary:

;; Loaded by the `auditReview' command, which starts an Emacs to review one worktree. See ReadMe.md.

;;; Code:

(require 'tramp)
(require 'diff-mode)
(unless (require 'diff-hl nil t)
  (package-initialize)
  (require 'diff-hl))
(require 'diff-hl-show-hunk)

(defvar audit-review-directory nil "The worktree under review, as a directory name that Emacs can open.")
(defvar audit-review-base nil "The commit which changes are relative to.")
(defvar audit-review-files nil "A list of (STATUS . NAME) for each changed file.")

(defconst audit-review-statuses
  '(("M" . "modified") ("A" . "added") ("?" . "new, not yet in git") ("D" . "deleted") ("T" . "type changed") ("U" . "unmerged")))

(defvar audit-review--updating nil "Whether the marks of a file are being updated.")

(defun audit-review--update (update &rest arguments)
  "Call UPDATE (`diff-hl-update') with ARGUMENTS, unless it is already running: then try again later.
While Emacs waits for a diff over ssh it may start to update the marks of another file. Both use the same buffer for the diff,
so that each file can get the marks of the other.

Also have it mark all changes since the base in the same way. Otherwise those which have been committed get a separate, fainter
mark, set by `diff-hl-highlight-reference-function' (for each buffer, if the marks are in the margin)."
  (if audit-review--updating
      (let ((buffer (current-buffer)))
        (run-with-timer 0.2 nil (lambda () (when (buffer-live-p buffer) (with-current-buffer buffer (diff-hl-update))))))
    (let ((audit-review--updating t)
          (diff-hl-highlight-reference-function nil))
      (apply update arguments))))

(defun audit-review--make-room (&rest _)
  "Scroll the change at point to the top of the window if its diff, which is shown below it, might not be seen otherwise."
  (ignore-errors
    (diff-hl-find-current-hunk)
    (let ((hunk (diff-hl-hunk-overlay-at (point))))
      (when (and hunk (> (count-screen-lines (window-start) (overlay-end hunk)) (/ (window-body-height) 2)))
        (goto-char (overlay-start hunk))
        (recenter 1)))))

(defun audit-review--read (file)
  "Read the null-separated records in FILE, then delete it."
  (prog1 (with-temp-buffer
           (let ((coding-system-for-read 'utf-8)) (insert-file-contents file))
           (split-string (buffer-string) "\0" t))
    (delete-file file)))

(defun audit-review-start (host changes shared)
  "Open the files listed in CHANGES, which are on HOST.
SHARED says whether to use the shared connections of ssh."
  (when shared
    ;; Otherwise TRAMP uses a control path of its own, and so has to log in again. The variable was renamed in Emacs 30.
    (set (if (boundp 'tramp-use-connection-share) 'tramp-use-connection-share 'tramp-use-ssh-controlmaster-options) nil))
  ;; Looking for signs of other version control systems beside each file is slow over ssh.
  (setq vc-handled-backends '(Git))
  (let* ((records (audit-review--read changes))
         (top (pop records)))
    (setq audit-review-base (pop records)
          audit-review-directory (file-name-as-directory (if (string= host "local") top (concat "/ssh:" host ":" top))))
    (let ((branch (pop records))
          (subject (pop records)))
      (while records
        (push (cons (pop records) (pop records)) audit-review-files))
      (setq audit-review-files (nreverse audit-review-files))
      (setq-default diff-hl-reference-revision audit-review-base)
      (setq diff-hl-disable-on-remote nil)
      (advice-add 'diff-hl-update :around #'audit-review--update)
      (advice-add 'diff-hl-show-hunk :before #'audit-review--make-room)
      ;; The usual command compares with the last commit, not with the base.
      (when (fboundp 'diff-hl-diff-reference-goto-hunk)
        (define-key diff-hl-mode-map [remap vc-diff] #'diff-hl-diff-reference-goto-hunk))
      (global-diff-hl-mode 1)
      (global-diff-hl-show-hunk-mouse-mode 1)
      (audit-review--index branch subject)
      (redisplay t)
      (audit-review--open)
      (message "Opened %d changed files" (length audit-review-files)))))

(defun audit-review--open ()
  "Open each changed file which still exists."
  (let ((number 0))
    (dolist (entry audit-review-files)
      (setq number (1+ number))
      (message "Opening %d of %d: %s" number (length audit-review-files) (cdr entry))
      (unless (string= (car entry) "D")
        (condition-case problem
            (find-file-noselect (concat audit-review-directory (cdr entry)))
          (error (message "Could not open %s: %s" (cdr entry) (error-message-string problem))))))))

(defun audit-review--index (branch subject)
  "Show a buffer which lists the changed files on BRANCH, whose last commit is SUBJECT."
  (switch-to-buffer (get-buffer-create "*review*"))
  (let ((inhibit-read-only t))
    (erase-buffer)
    (insert (propertize branch 'face 'bold) "\n" subject "\n"
            audit-review-directory "\nChanges since " (substring audit-review-base 0 10) "\n\n")
    (dolist (entry audit-review-files)
      (insert "  ")
      (if (string= (car entry) "D")
          (insert (cdr entry))
        (insert-text-button (cdr entry) 'follow-link t 'action
                            (lambda (_) (find-file (concat audit-review-directory (cdr entry))))))
      (insert "  (" (or (cdr (assoc (car entry) audit-review-statuses)) (car entry)) ")\n"))
    (insert "\n  ")
    (insert-text-button "Show the whole diff" 'follow-link t 'action (lambda (_) (audit-review-diff)))
    (insert (substitute-command-keys "

In a file:
  click a mark in the margin, or \\<diff-hl-mode-map>\\[diff-hl-show-hunk]   show the diff of this change (then n or p for the next or previous, q to close)
  \\[diff-hl-next-hunk] and \\[diff-hl-previous-hunk]   go to the next or previous change
  C-x v =   show the diff of the whole file, at this change
  M-x audit-review-diff   show the diff of all files, except for changes of spacing\n")))
  (special-mode)
  (setq default-directory audit-review-directory)
  (goto-char (point-min))
  (forward-button 1))

(defun audit-review-diff ()
  "Show the diff of all files since the base, ignoring changes of spacing only."
  (interactive)
  (with-current-buffer (get-buffer-create "*review diff*")
    (let ((inhibit-read-only t))
      (setq default-directory audit-review-directory)
      (erase-buffer)
      (process-file "git" nil t nil "--no-pager" "diff" "--no-color" "--no-ext-diff" "-w" audit-review-base))
    (diff-mode)
    (setq buffer-read-only t)
    (goto-char (point-min))
    (pop-to-buffer (current-buffer))))

(provide 'auditReview)
;;; auditReview.el ends here
