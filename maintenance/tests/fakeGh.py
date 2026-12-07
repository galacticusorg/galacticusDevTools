"""A stand-in for the GitHub CLI, for the tests of `buildRollup.py`.

Pull requests are the entries of a JSON file (named by `FAKE_GH_STATE`), every call is logged (to `FAKE_GH_LOG`), and only the
calls which `buildRollup.py` is meant to make are answered: the REST endpoints for listing labeled issues, reading a pull
request, reading the check runs of a commit, opening a pull request and labeling one, listing the open pull requests based on
a branch, reading and deleting a branch, and `gh pr ready`. Setting `FAKE_GH_NO_GRAPHQL` makes `gh pr ready` fail, as it does
where only the REST API may be used. Branches are those of the bare repository named by `FAKE_GH_ORIGIN`, and a branch named
in `FAKE_GH_PROTECTED` (separated by commas) can not be deleted.
"""
import json
import os
import re
import subprocess
import sys
import urllib.parse

PREFIX = "repos/{owner}/{repo}/"


def rest(pull):
    """Return a pull request as the REST API describes one."""
    return {"number": pull["number"], "title": pull["title"], "state": "open" if pull["state"] == "OPEN" else "closed",
            "merged_at": "2026-01-03T00:00:00Z" if pull["state"] == "MERGED" else None, "draft": pull["draft"],
            "merge_commit_sha": pull.get("merge"), "html_url": "https://example.test/galacticus/pull/%d" % pull["number"],
            "head": {"ref": pull["branch"], "sha": pull["head"],
                     "repo": {"full_name": "someone/galacticus" if pull["fork"] else "galacticusorg/galacticus"}},
            "base": {"ref": "master", "repo": {"full_name": "galacticusorg/galacticus"}}}


def fields(arguments):
    """Return the `-f` and `-F` fields of a call, reading the file of a `-F name=@file` field."""
    values = {}
    for flag, value in zip(arguments, arguments[1:]):
        if flag in ("-f", "-F"):
            name, _, text = value.partition("=")
            if flag == "-F" and text.startswith("@"):
                with open(text[1:]) as stream:
                    text = stream.read()
            values[name] = text
    return values


def main():
    arguments = sys.argv[1:]
    with open(os.environ["FAKE_GH_LOG"], "a") as log:
        log.write(json.dumps(arguments) + "\n")
    with open(os.environ["FAKE_GH_STATE"]) as stream:
        pulls = json.load(stream)
    posting = "-f" in arguments or "-F" in arguments
    deleting = "--method" in arguments and arguments[arguments.index("--method") + 1] == "DELETE"
    endpoint = ""
    if arguments[:1] == ["api"]:
        named = [argument for argument in arguments[1:] if argument.startswith(PREFIX)]
        if len(named) != 1:
            sys.exit("unexpected endpoint: " + " ".join(arguments[1:]))
        endpoint = named[0][len(PREFIX):]
    origin = os.environ.get("FAKE_GH_ORIGIN")
    if endpoint.startswith("issues?") and not posting:
        label = re.search(r"labels=([^&]+)", endpoint).group(1)
        if "state=open" not in endpoint:
            sys.exit("closed issues were asked for: " + endpoint)
        listed = [{"number": pull["number"], "pull_request": {}} for pull in pulls.values()
                  if pull["state"] == "OPEN" and label in pull["labels"]]
        # An issue which is not a pull request can carry the label too.
        print(json.dumps(listed + [{"number": 999}]))
    elif re.fullmatch(r"pulls/\d+", endpoint) and not posting:
        print(json.dumps(rest(pulls[endpoint.split("/")[1]])))
    elif re.fullmatch(r"commits/[0-9a-f]+/check-runs\?check_name=CI-Gate&per_page=100", endpoint) and not posting:
        commit = endpoint.split("/")[1]
        print(json.dumps({"check_runs": next(pull["gate"] for pull in pulls.values() if pull["head"] == commit)}))
    elif endpoint == "pulls" and posting:
        given = fields(arguments)
        if given.get("draft") != "true":
            sys.exit("the pull request was not opened as a draft")
        number = max(int(key) for key in pulls) + 1
        pulls[str(number)] = dict(number=number, title=given["title"], body=given["body"], draft=True, fork=False,
                                  branch=given["head"], base=given["base"], head="", state="OPEN", labels=[], gate=[])
        print(json.dumps(rest(pulls[str(number)])))
    elif re.fullmatch(r"issues/\d+/labels", endpoint) and posting:
        pulls[endpoint.split("/")[1]]["labels"].append(fields(arguments)["labels[]"])
        print("[]")
    elif endpoint.startswith("pulls?") and not posting:
        if "state=open" not in endpoint:
            sys.exit("closed pull requests were asked for: " + endpoint)
        base = urllib.parse.unquote(re.search(r"base=([^&]+)", endpoint).group(1))
        print(json.dumps([rest(pull) for pull in pulls.values()
                          if pull["state"] == "OPEN" and pull.get("base", "master") == base]))
    elif endpoint.startswith("git/ref/heads/") and not (posting or deleting):
        branch = urllib.parse.unquote(endpoint[len("git/ref/heads/"):])
        head = subprocess.run(["git", "--git-dir", origin, "rev-parse", "--quiet", "--verify", "refs/heads/" + branch],
                              stdout=subprocess.PIPE, universal_newlines=True)
        if head.returncode != 0:
            print('{"message":"Not Found","status":"404"}')
            sys.exit("gh: Not Found (HTTP 404)")
        print(json.dumps({"ref": "refs/heads/" + branch, "object": {"sha": head.stdout.strip(), "type": "commit"}}))
    elif endpoint.startswith("git/refs/heads/") and deleting:
        branch = urllib.parse.unquote(endpoint[len("git/refs/heads/"):])
        if branch in os.environ.get("FAKE_GH_PROTECTED", "").split(","):
            sys.exit("gh: Reference update failed (HTTP 422)")
        subprocess.run(["git", "--git-dir", origin, "update-ref", "-d", "refs/heads/" + branch], check=True)
    elif arguments[:2] == ["pr", "ready"] and not os.environ.get("FAKE_GH_NO_GRAPHQL"):
        pulls[arguments[2]]["draft"] = False
    elif arguments[:2] == ["pr", "ready"]:
        sys.exit("GraphQL is not available here")
    else:
        sys.exit("unexpected call: gh " + " ".join(arguments))
    with open(os.environ["FAKE_GH_STATE"], "w") as stream:
        json.dump(pulls, stream)


if __name__ == "__main__":
    main()
