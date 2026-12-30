#!/usr/bin/env python3
"""Report misaligned code in the changed parts of Galacticus Fortran files.

    alignmentCheck.py [--repo DIR] [--base origin/master] [--all-rules] [--check] [FILE ...]

Galacticus lays its source out in columns, by hand. This tool finds the places where a change
breaks that layout, so that they can be fixed before the change is handed over for review. It
only reports: it never edits a file, and it does not replace the maintainer's eye. It supports
the conventions in `docs/manuals/developer-guide/coding.rst`, and some that are only a habit of
the code base (one column for the trailing `&` of a statement, for example).

With no FILE, it checks every Fortran file that differs from the merge base of `--base` and
`HEAD`, including uncommitted and untracked files, and reports only the blocks which contain a
changed line. With FILEs, it checks the whole of each file.

Andrew Benson, Claude (19-December-2026)
"""

import argparse
import os
import re
import subprocess
import sys

LINE_LENGTH_MAX = 132

# Code may be longer than documentation, but must be readable on a monitor 1920 pixels wide: that is 240 columns at 8 pixels per
# character, less some for line numbers and a scroll bar.
CODE_LENGTH_MAX = 220

SUFFIXES = (".F90", ".Inc")

# Rules which flagged many blocks that the maintainer had left alone. Reported only on request.
ADVISORY = ("slack before &", "assignment =")

DECLARATION = re.compile(
    r"\s*(!\$ )?\s*(integer|logical|double precision|real|complex|character|type\s*\(|class\s*\(|procedure\s*\()", re.I)
USE = re.compile(r"\s*(!\$ )?\s*use\b", re.I)
ASSIGNMENT = re.compile(r"\s*[A-Za-z][\w%]*\s*(\([^=]*\))?[\w% ]*(\([^=]*\))?\s*(=>|=)(?!=)")
KEYWORD = re.compile(r"\s*(if|do|call|where|else|use|write|read|select)\b", re.I)
CALL = re.compile(r"\s*call\s+([\w%]+?)\s*\(", re.I)
ASCII_MATH = re.compile(r"\^[-+]?\d\b|sqrt\(\d\)|\[alpha/Fe\]")
UNBREAKABLE = re.compile(r"<\w+ [^>]*=|https?://\S{60,}")


def mask(line):
    """Blank out strings and drop a trailing comment, keeping every other column in place."""
    result = []
    quote = None
    for index, character in enumerate(line):
        if quote:
            result.append("_")
            if character == quote:
                quote = None
        elif character in "\"'":
            quote = character
            result.append("_")
        elif character == "!" and not re.match(r"\s*!\$ ", line[:index + 3]):
            break
        else:
            result.append(character)
    return "".join(result).rstrip()


def commas(text):
    """Columns of the commas in `text` which are outside any brackets."""
    depth = 0
    columns = []
    for index, character in enumerate(text):
        if character in "([":
            depth += 1
        elif character in ")]":
            depth -= 1
        elif character == "," and depth <= 0:
            columns.append(index)
    return columns


def first_separator(line, start):
    """Column of the first comma after `start` that is followed by another item on the same line."""
    for column in commas(line):
        if column > start and line[column + 1:].strip() not in ("", "&"):
            return column
    return None


def equals_column(line):
    """Column of the `=` of an assignment, ignoring any inside brackets."""
    previous = None
    while previous != line:
        previous = line
        line = re.sub(r"\([^()]*\)", lambda match: "_" * len(match[0]), line)
    return line.find("=")


def indent(line):
    return len(line) - len(line.lstrip())


class Source:
    """The lines of a file, with directive and documentation blocks told apart from code."""

    def __init__(self, text):
        self.lines = text.splitlines()
        self.embedded = []
        self.code = []
        inside = False
        for line in self.lines:
            if re.match(r"\s*!!(\[|\{)", line):
                inside = True
            self.embedded.append(inside)
            self.code.append("" if inside else mask(line))
            if inside and re.match(r"\s*!!(\]|\})", line):
                inside = False
        # A statement is a pair (first line, last line), counted from zero.
        self.statements = []
        index = 0
        while index < len(self.lines):
            if not self.code[index].strip() or self.code[index].lstrip().startswith("#"):
                index += 1
                continue
            last = index
            while self.code[last].endswith("&") and last + 1 < len(self.lines):
                last += 1
            self.statements.append((index, last))
            index = last + 1

    def runs(self, predicate):
        """Runs of two or more adjacent statements whose first line satisfies `predicate`."""
        result = []
        run = []
        for statement in self.statements:
            wanted = predicate(self.code[statement[0]])
            if run and (not wanted or statement[0] - run[-1][1] > 1):
                result.append(run)
                run = []
            if wanted:
                run.append(statement)
        result.append(run)
        return [run for run in result if len(run) > 1]


def check(text):
    """Return a list of (rule, first line, last line, message), with lines counted from one."""
    source = Source(text)
    code = source.code
    found = []

    def report(rule, first, last, message):
        found.append((rule, first + 1, last + 1, message))

    def same_column(rule, run, columns, what):
        columns = sorted({column + 1 for column in columns if column is not None})
        if len(columns) > 1:
            report(rule, run[0][0], run[-1][1], "{} in columns {}".format(what, ", ".join(map(str, columns))))

    # Single lines.
    for index, line in enumerate(source.lines):
        if source.embedded[index]:
            # A line with an escaped ampersand is the code of an embedded constructor, not documentation.
            if len(line) > LINE_LENGTH_MAX and "&amp;" not in line and not UNBREAKABLE.search(line):
                report("long documentation line", index, index, "{} columns".format(len(line)))
        elif len(line) > CODE_LENGTH_MAX:
            report("long code line", index, index, "{} columns".format(len(line)))
        elif re.match(r"\s*!(?![!$+#])", line) and ASCII_MATH.search(line):
            report("ASCII math in comment", index, index, line.strip()[:80])

    # Trailing ampersands: of each statement, and of each constructor embedded in a directive.
    for first, last in source.statements:
        rows = [code[index] for index in range(first, last + 1) if code[index].endswith("&")]
        if len(rows) < 2:
            continue
        if len({len(row) for row in rows}) > 1:
            same_column("ragged &", [(first, last)], [len(row) - 1 for row in rows], "trailing &")
        else:
            spare = min(len(row) - 1 - len(re.sub(r"[ ,]*&$", "", row)) for row in rows)
            if spare > 3:
                report("slack before &", first, last, "{} spaces to spare".format(spare))
    index = 0
    while index < len(source.lines):
        first = index
        while index < len(source.lines) and source.embedded[index] and source.lines[index].rstrip().endswith("&amp;"):
            index += 1
        if index - first > 1:
            same_column("ragged &amp;", [(first, index - 1)],
                        [len(line.rstrip()) - 5 for line in source.lines[first:index]], "trailing &amp;")
        index = max(index, first + 1)

    # Adjacent directives with the same tag and attributes.
    group = []
    for index, line in enumerate(source.lines + [""]):
        match = re.match(r"\s*<(\w+)((?:\s+\w+=\"[^\"]*\")+)\s*/>\s*$", line)
        inside = index < len(source.lines) and source.embedded[index]
        if match and inside:
            names = tuple(re.findall(r"(\w+)=\"", match[2]))
            key = (match[1], names, indent(line))
            columns = [found_.start() for found_ in re.finditer(r"\w+=\"", re.sub(r"\"[^\"]*\"", lambda m: "\"" + "_" * (len(m[0]) - 2) + "\"", line))]
            columns.append(line.rindex("/>"))
        else:
            key = None
        if group and key != group[0][1]:
            if len(group) > 1 and any(len(set(column)) > 1 for column in zip(*(entry[2] for entry in group))):
                report("directive attributes", group[0][0], group[-1][0], "attributes do not line up")
            group = []
        if key:
            group.append((index, key, columns))

    # Module use statements.
    for first, last in source.statements:
        if USE.match(code[first]):
            symbols = re.split(r",\s*only\s*:", "".join(code[index].replace("&", " ") for index in range(first, last + 1)), maxsplit=1)
            symbols = [symbol.strip() for symbol in symbols[1].split(",")] if len(symbols) == 2 else []
            if symbols != sorted(symbols):
                report("unsorted use symbols", first, last, "the order is " + ", ".join(sorted(symbols)))
    for run in source.runs(USE.match):
        same_column("use ::", run, [code[first].find("::") if "::" in code[first] else None for first, _ in run], "::")
        only = {first: re.search(r",\s*only\s*:", code[first]) for first, _ in run}
        same_column("use only", run, [only[first].start() if only[first] else None for first, _ in run], ", only :")
        same_column("use symbols", run,
                    [first_separator(code[index], only[first].end()) for first, last in run if only[first]
                     for index in range(first, last + 1)], "first comma between symbols")

    # Variable declarations.
    for run in source.runs(lambda line: DECLARATION.match(line) and "::" in line):
        same_column("declaration ::", run, [code[first].find("::") for first, _ in run], "::")
        same_column("declaration variables", run,
                    [first_separator(code[index], code[first].find("::")) for first, last in run
                     for index in range(first, last + 1)], "first comma between variables")

    # Assignments with the same indent.
    for run in source.runs(lambda line: ASSIGNMENT.match(line) and not DECLARATION.match(line) and not KEYWORD.match(line)):
        group = [run[0]]
        for statement in run[1:] + [None]:
            if statement and indent(code[statement[0]]) == indent(code[group[-1][0]]):
                group.append(statement)
                continue
            if len(group) > 1:
                same_column("assignment =", group, [equals_column(code[first]) for first, _ in group], "=")
            group = [statement]

    # Adjacent one-line calls to the same procedure.
    group = []
    key = None
    for statement in source.statements + [None]:
        match = statement and statement[0] == statement[1] and CALL.match(code[statement[0]])
        key_new = (match[1], indent(code[statement[0]])) if match else None
        if key_new and key_new == key and statement[0] - group[-1][1] <= 1:
            group.append(statement)
            continue
        if len(group) > 1:
            columns = []
            for first, _ in group:
                opening = code[first].find("(")
                columns.append(commas(code[first][opening + 1:code[first].rfind(")")]))
            if any(len(set(column)) > 1 for column in zip(*columns)):
                report("repeated call arguments", group[0][0], group[-1][1], "commas between arguments do not line up")
        group = [statement] if key_new else []
        key = key_new
    return sorted(found, key=lambda entry: entry[1:3])


def git(repo, *arguments):
    return subprocess.run(["git", "-C", repo, *arguments], check=True, capture_output=True,
                          text=True, errors="replace").stdout


def changed_lines(repo, base):
    """Map each Fortran file that differs from the merge base to the set of its changed lines.

    The value is None for an untracked file, all of which is new."""
    merge_base = git(repo, "merge-base", base, "HEAD").strip()
    changes = {}
    path = None
    for line in git(repo, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/",
                    "--diff-filter=d", merge_base).splitlines():
        if line.startswith("+++ "):
            path = line[6:].rstrip("\t")
        elif line.startswith("@@") and path.endswith(SUFFIXES):
            start, _, count = re.search(r"\+(\d+)(,(\d+))?", line).groups()
            changes.setdefault(path, set()).update(range(int(start), int(start) + int(count or 1)))
    for path in git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
        if path.endswith(SUFFIXES):
            changes[path] = None
    return changes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", metavar="FILE", help="check the whole of these files")
    parser.add_argument("--repo", default=".", help="Galacticus checkout (default: the working directory)")
    parser.add_argument("--base", default="origin/master", help="the branch that the change will merge into")
    parser.add_argument("--all-rules", action="store_true",
                        help="also apply the rules with many false alarms: " + ", ".join(ADVISORY))
    parser.add_argument("--check", action="store_true", help="exit with status 1 if anything is reported")
    arguments = parser.parse_args(argv)
    if arguments.files:
        targets = [(path, path, None) for path in arguments.files]
    else:
        root = git(arguments.repo, "rev-parse", "--show-toplevel").strip()
        targets = [(path, os.path.join(root, path), lines)
                   for path, lines in sorted(changed_lines(root, arguments.base).items())]
    count = 0
    for name, path, lines in targets:
        with open(path, encoding="utf-8", errors="replace") as file:
            text = file.read()
        for rule, first, last, message in check(text):
            if rule in ADVISORY and not arguments.all_rules:
                continue
            if lines is not None and lines.isdisjoint(range(first, last + 1)):
                continue
            count += 1
            print("{}:{}{}: {}: {}".format(name, first, "" if first == last else "-{}".format(last), rule, message))
    print("{} alignment {} in {} {}".format(count, "problem" if count == 1 else "problems", len(targets),
                                            "file" if len(targets) == 1 else "files"))
    return 1 if arguments.check and count else 0


if __name__ == "__main__":
    sys.exit(main())
