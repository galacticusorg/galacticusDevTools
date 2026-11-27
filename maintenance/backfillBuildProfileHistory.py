#!/usr/bin/env python3
# Build an initial build history for Galacticus' build profile pages from the old pages committed to gh-pages.
# Andrew Benson (26-November-2026)
#
# Usage: backfillBuildProfileHistory.py [--ghPages REF] [--master REF] <galacticusCheckout> <output.json>
#
# CI/CD publishes `dev/bench/meta/buildProfile.html` to gh-pages on each build of master, and (since the build history
# was added) appends a summary of the build to `dev/bench/meta/buildProfileHistory.json`. This script reconstructs
# summaries of the builds from before then, by reading every version of the profile page in the history of the gh-pages
# branch, and writes them as a history file which `buildProfileHistory.html` can display.
#
# Each page is attributed to the last first-parent master commit before the page was published (master CI runs cancel
# earlier ones, so the run which published a page is almost always that of the newest commit). Records are marked
# `approximate`: the old pages found the build time, peak memory and costs from long tasks (>= 20 s) only, so their
# build times and peak memories are underestimates, and they record neither the job limit nor the time by kind of task.
#
# The checkout must have both refs fetched (`git fetch origin gh-pages master`), and must be new enough to have
# `scripts/build/buildProfiler.py` with `describe_command()`, which is used to name tasks as current builds do.
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone

PAGE_PATH = 'dev/bench/meta/buildProfile.html'

parser = argparse.ArgumentParser(description="Reconstruct a build history from the old build profile pages on gh-pages.")
parser.add_argument('checkout', help="Path to a Galacticus checkout")
parser.add_argument('output', help="Path to the history file to write")
parser.add_argument('--ghPages', default='origin/gh-pages', help="The gh-pages ref to read pages from")
parser.add_argument('--master', default='origin/master', help="The master ref to attribute pages to commits of")
args = parser.parse_args()

sys.path.insert(0, os.path.join(args.checkout, 'scripts', 'build'))
import buildProfiler  # noqa: E402


def git(*arguments):
    return subprocess.run(['git', '-C', args.checkout, *arguments], capture_output=True, text=True, check=True).stdout


# First-parent master commits, with their dates, oldest first.
commits = sorted(
    ((datetime.fromisoformat(date), sha) for sha, date in (line.split() for line in git('log', '--first-parent', '--format=%H %cI', args.master).splitlines() if line.strip())),
    key=lambda item: item[0])


def commit_before(date):
    chosen = None
    for when, sha in commits:
        if when > date:
            break
        chosen = sha
    return chosen


def normalize(description):
    """Return (name, kind) for a task description from an old page."""
    description = description.strip()
    if re.match(r'^Galacticus\.(md5s|parameters)\.o \(compile\)$', description):
        return 'Galacticus.exe', 'link'  # Old pages named the link step by the first object on its command line.
    m = re.match(r'^(.*) \((compile|preprocess|source digests|parameter dependencies)\)$', description)
    if m:
        kind = {'source digests': 'sourceDigests', 'parameter dependencies': 'parameterDependencies'}.get(m.group(2), m.group(2))
        return m.group(1), kind
    if re.match(r'^\w+$', description):
        return description, description  # A build script, named by itself (e.g. moduleDependencies).
    return buildProfiler.describe_command(description)


def summarize(text, published):
    """Return a build summary reconstructed from an old page, or None if the page holds no usable data."""
    total = re.search(r'Total compile time = (\d+) seconds', text)
    if not total:
        return None
    memory = re.search(r'Estimated peak memory usage = ([\d.]+) MB', text)
    # Durations: from the JavaScript task list, or from the static chart rows (a count of the colored cells).
    durations = {}
    js = re.search(r'var tasks = (\[.*\]);\s*\n', text)
    if js:
        for task in json.loads(js.group(1)):
            durations[task['description']] = task['end'] - task['start'] + 1
    else:
        for row in re.finditer(r"<tr><th class=\"headcol(?:bold)?\">(.*?)</th>'(.*?)chartContent \+= '</tr>'", text, re.S):
            durations[row.group(1)] = sum(int(n) for n in re.findall(r'<td style="[^"]*"/>\'\.repeat\((\d+)\)', row.group(2)))
    tasks = []
    for description, cost, peak in re.findall(
            r'<tr><td>([^<]*)</td><td>\s*([\d.]+)</td><td>\(\s*[\d.]+%\)</td>(?:<td>([^<]*)</td>)?</tr>', text):
        description = description.replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')
        name, kind = normalize(description)
        peak_kb = int(float(peak.split()[0]) * 1024) if peak and peak.split()[0] != 'n/a' else -1
        tasks.append([name, kind, float(durations.get(description, 0)), float(cost), peak_kb])
    if not tasks:
        return None
    return {
        'schema':         1,
        'source':         'backfill',
        'approximate':    True,
        'commit':         commit_before(published),
        'date':           published.astimezone(timezone.utc).isoformat(timespec='seconds'),
        'runUrl':         None,
        'jobs':           None,
        'memoryLimitKB':  None,
        'wallTime':       float(total.group(1)),
        'taskSeconds':    None,
        'tasks':          None,
        'runningMaximum': None,
        'memoryPeakKB':   int(float(memory.group(1)) * 1024) if memory else -1,
        'kinds':          None,
        'taskColumns':    ['name', 'kind', 'duration', 'cost', 'memoryKB'],
        'taskList':       sorted(tasks, key=lambda task: task[3], reverse=True)[:100],
    }


builds = []
for line in git('log', '--format=%H %cI', args.ghPages, '--', PAGE_PATH).splitlines():
    sha, date = line.split()
    try:
        text = git('show', f'{sha}:{PAGE_PATH}')
    except subprocess.CalledProcessError:
        continue  # The page was deleted in this commit.
    summary = summarize(text, datetime.fromisoformat(date))
    if summary is None:
        print(f"skip (no data): {sha[:10]} {date}", file=sys.stderr)
        continue
    builds.append(summary)
builds.sort(key=lambda build: datetime.fromisoformat(build['date']))

with open(args.output, 'w') as f:
    json.dump({'schema': 1, 'builds': builds}, f, separators=(',', ':'))
print(f"{len(builds)} builds written to {args.output} ({os.path.getsize(args.output) / 1e6:.2f} MB)")
