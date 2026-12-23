"""Mine GitHub issues from energy measurement / estimation tools.

Run:  GITHUB_TOKEN= (add your token) python3 mining_script.py

Everything downloaded is cached in data/raw/. Re-running continues where it
stopped and never changes the sample. To mine again from zero, delete data/.
"""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

# SETTINGS

TOKEN = os.getenv("GITHUB_TOKEN")
if not TOKEN:
    raise ValueError("GITHUB_TOKEN is not set")


# MAXIMUM number of issues per repo. Only issues that match a keyword are used.
# More matches than this: a random selection of them is taken (100 in total).
# Fewer matches: all of them are taken and nothing else is added.
# To get more issues for one tool, raise only its number and re-run. The issues
# we already had stay in the sample.
SAMPLE_SIZES = {
    "sustainable-computing-io/kepler": 100,
    "hubblo-org/scaphandre": 100,
    "mlco2/codecarbon": 100,
    "cloud-carbon-footprint/cloud-carbon-footprint": 100,
}

# Random issues per repo that do NOT match a keyword. Coding these shows how many
# relevant issues the keywords miss. Set to 0 to switch the check off.
CHECK_SIZE = 20

# An issue matches if its title or body contains at least one of these
# (case-insensitive regular expressions).
# Fix this list BEFORE coding and report it in the methodology section.
KEYWORDS = [
    r"power(?!shell|point|ed by)", r"energy", r"watts?$", r"joules?$", r"[kmg]?wh$",
    r"(?<=\d) ?[km]?w$",  # values such as 10W or 5 kW
    r"consumption", r"carbon", r"co2", r"emission", r"footprint", r"intensity", r"pue$",
    r"rapl", r"msr$", r"nvml", r"dcgm", r"tdp$", r"hwmon", r"redfish", r"ipmi",
    r"measur", r"estimat", r"accura", r"inaccura", r"attribut",
]
# A keyword must start a word; "$" means it must also end one. Digits and "_"
# count as word breaks, so 5kWh and container_joules_total both match.
KEYWORD_RE = re.compile(
    r"(?<![a-z])(?:"
    + "|".join(k[:-1] + r"(?![a-z])" if k.endswith("$") else k for k in KEYWORDS)
    + ")",
    re.IGNORECASE,
)
# Tool names and links are ignored, otherwise false positives would match.
IGNORE_RE = re.compile(
    r"https?://\S+|cloud[-_ ]?carbon[-_ ]?footprint|code[-_ ]?carbon", re.IGNORECASE
)

# Full history, up to and including 22 Dec 2026
CREATED_BEFORE = pd.Timestamp("2026-12-23T00:00:00Z")
SEED = 2

# Accounts with type "Bot" are removed automatically.
# Add bots that run on normal user accounts here.
BOT_LOGINS = {"snyk-bot"}

PER_PAGE = 100
SLEEP_SECONDS = 0.2
MAX_CELL_CHARS = 40_000  # Google Sheets allows 50,000 per cell

DATA = Path("data")
RAW = DATA / "raw"

session = requests.Session()
session.headers.update({
    "Authorization": f"Bearer {TOKEN}",
    "X-GitHub-Api-Version": "2022-11-28",
    "Accept": "application/vnd.github+json",
})



# REQUESTS 

def request_json(method, url, max_retries=8, **kwargs):
    for attempt in range(max_retries + 1):
        backoff = min(10 * (2 ** attempt), 300)
        try:
            response = session.request(method, url, timeout=60, **kwargs)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            print(f"{type(e).__name__}. Retrying in {backoff}s for {url}")
            time.sleep(backoff)
            continue

        remaining = response.headers.get("X-RateLimit-Remaining")
        if response.status_code in (403, 429) and (
            remaining == "0" or "rate limit" in response.text.lower()
        ):
            retry_after = response.headers.get("Retry-After")
            reset = response.headers.get("X-RateLimit-Reset")
            if retry_after is not None:
                wait = int(retry_after) + 5
            elif remaining == "0" and reset is not None:
                wait = max(int(reset) - int(time.time()), 0) + 5
            else:
                wait = min(60 * (2 ** attempt), 900)
            print(f"Rate limited. Sleeping {wait}s")
            time.sleep(wait)
            continue

        if response.status_code in (500, 502, 503, 504):
            print(f"Server error {response.status_code}. Retrying in {backoff}s")
            time.sleep(backoff)
            continue

        response.raise_for_status()
        return response.json()

    raise RuntimeError(f"Too many retries for {url}")


def get_paginated(url, extra_params=None):
    results, page = [], 1
    while True:
        params = {"per_page": PER_PAGE, "page": page, **(extra_params or {})}
        data = request_json("GET", url, params=params)
        results.extend(data)
        if len(data) < PER_PAGE:
            return results
        page += 1
        time.sleep(SLEEP_SECONDS)


# HELPERS

def save_json(obj, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj), encoding="utf-8")
    tmp.replace(path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def repo_dir(repo):
    return RAW / repo.replace("/", "__")


def login_of(item):
    # "user" is null for some deleted accounts
    return (item.get("user") or {}).get("login") or "ghost"


def is_bot(item):
    user = item.get("user") or {}
    return user.get("type") == "Bot" or user.get("login") in BOT_LOGINS


def role_of(item):
    """Role at mining time, not when the issue was written."""
    association = item.get("author_association")
    if association in ("OWNER", "MEMBER", "COLLABORATOR"):
        return "maintainer"
    if association == "CONTRIBUTOR":
        return "contributor"
    return "external"


def cell(text):
    """Make text safe for a spreadsheet cell."""
    text = (text or "").strip()
    if len(text) > MAX_CELL_CHARS:
        text = text[:MAX_CELL_CHARS] + "\n[TRUNCATED, see url]"
    if text.startswith(("=", "+", "-", "@")):
        text = "'" + text
    return text



# STEP 1: list all issues

def fetch_issue_list(repo):
    path = repo_dir(repo) / "issue_list.json"
    if not path.exists():
        print(f"{repo}: fetching issue list...")
        items = get_paginated(
            f"https://api.github.com/repos/{repo}/issues",
            {"state": "all", "sort": "created", "direction": "asc"},
        )
        save_json({
            "mined_at": datetime.now(timezone.utc).isoformat(),
            "items": items,
        }, path)
    return load_json(path)


def build_issue_table(repo):
    raw = fetch_issue_list(repo)
    items = raw["items"]

    # GitHub's issues endpoint also returns PRs. This is the PR filter.
    issues = [i for i in items if "pull_request" not in i]
    human = [i for i in issues if not is_bot(i)]
    in_window = [
        i for i in human if pd.Timestamp(i["created_at"]) < CREATED_BEFORE
    ]
    print(
        f"{repo}: {len(items)} items, {len(issues)} after removing PRs, "
        f"{len(human)} after removing bots, {len(in_window)} before the cutoff"
    )

    rows = []
    for i in in_window:
        rows.append({
            "repo": repo,
            "issue_number": i["number"],
            "title": i["title"],
            "author": login_of(i),
            "author_role": role_of(i),
            "created_at": i["created_at"],
            "closed_at": i.get("closed_at"),
            "state": i["state"],
            "state_reason": i.get("state_reason"),
            "labels": "; ".join(label["name"] for label in i.get("labels", [])),
            "n_comments": i.get("comments", 0),
            "html_url": i["html_url"],
            "body": i.get("body") or "",
            "mined_at": raw["mined_at"],
        })
    if not rows:
        raise RuntimeError(f"No issues left for {repo}, check the filters")
    df = pd.DataFrame(rows)

    for col in ("created_at", "closed_at", "mined_at"):
        df[col] = pd.to_datetime(df[col], utc=True)

    # For survival analysis: open issues are censored at the mining date
    df["is_closed"] = (df["state"] == "closed").astype(int)
    end = df["closed_at"].fillna(df["mined_at"])
    df["duration_days"] = (end - df["created_at"]).dt.total_seconds() / 86400

    text = (df["title"] + "\n" + df["body"]).map(lambda t: IGNORE_RE.sub(" ", t))
    df["keyword_match"] = text.map(lambda t: bool(KEYWORD_RE.search(t)))
    df["keywords_found"] = text.map(
        lambda t: "; ".join(sorted({k.strip().lower() for k in KEYWORD_RE.findall(t)}))
    )
    print(f"{repo}: {df['keyword_match'].sum()} of {len(df)} match a keyword")

    # Fixed random order, then a rank within matching / non-matching issues.
    df = df.sort_values("issue_number").sample(frac=1, random_state=SEED)
    df["group_rank"] = df.groupby("keyword_match").cumcount() + 1

    size = SAMPLE_SIZES[repo]
    main_part = df["keyword_match"] & (df["group_rank"] <= size)
    check_part = ~df["keyword_match"] & (df["group_rank"] <= CHECK_SIZE)
    df["sample_group"] = ""
    df.loc[main_part, "sample_group"] = "main"
    df.loc[check_part, "sample_group"] = "check"
    return df



# STEP 2: details for sampled issues only

CLOSER_QUERY = """
query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) {
    issue(number: $number) {
      timelineItems(last: 50, itemTypes: [CLOSED_EVENT, REOPENED_EVENT]) {
        nodes {
          __typename
          ... on ClosedEvent { closer { __typename } }
        }
      }
    }
  }
}
"""


def fetch_details(repo, number):
    path = repo_dir(repo) / f"issue_{number}.json"
    if path.exists():
        return
    comments = get_paginated(
        f"https://api.github.com/repos/{repo}/issues/{number}/comments"
    )
    owner, name = repo.split("/")
    result = request_json("POST", "https://api.github.com/graphql", json={
        "query": CLOSER_QUERY,
        "variables": {"owner": owner, "name": name, "number": int(number)},
    })
    if result.get("errors"):
        raise RuntimeError(result["errors"])
    events = result["data"]["repository"]["issue"]["timelineItems"]["nodes"]
    save_json({"comments": comments, "events": events}, path)
    time.sleep(SLEEP_SECONDS)


def add_details(row):
    path = repo_dir(row["repo"]) / f"issue_{row['issue_number']}.json"
    details = load_json(path)
    comments = [c for c in details["comments"] if not is_bot(c)]
    closes = [e for e in details["events"] if e["__typename"] == "ClosedEvent"]
    reopens = [e for e in details["events"] if e["__typename"] == "ReopenedEvent"]

    closed_via = ""
    if row["is_closed"]:
        closer = closes[-1].get("closer") if closes else None
        closed_via = closer["__typename"] if closer else "manual"

    return pd.Series({
        "closed_via": closed_via,  # PullRequest, Commit, ProjectV2 or manual
        "times_reopened": len(reopens),
        "n_human_comments": len(comments),
        "n_maintainer_comments": sum(role_of(c) == "maintainer" for c in comments),
        "comments_text": "\n\n---\n\n".join(
            f"[{role_of(c)}] {login_of(c)}, {c['created_at'][:10]}:\n{c.get('body') or ''}"
            for c in comments
        ),
    })



# MAIN

def main():
    DATA.mkdir(exist_ok=True)

    all_issues = pd.concat(
        [build_issue_table(repo) for repo in SAMPLE_SIZES], ignore_index=True
    )
    all_issues.to_csv(DATA / "all_issues.csv", index=False)

    counts = (
        all_issues.assign(year=all_issues["created_at"].dt.year)
        .groupby(["repo", "year", "state", "author_role"])
        .size().rename("n").reset_index()
    )
    counts.to_csv(DATA / "issue_counts.csv", index=False)
    print("\nIssues per repo and author role:")
    print(pd.crosstab(all_issues["repo"], all_issues["author_role"], margins=True))

    sample = all_issues[all_issues["sample_group"] != ""].copy()
    print(f"\nSample: {len(sample)} issues")
    print(pd.crosstab(sample["repo"], sample["sample_group"]))

    failed = []
    for n, (idx, row) in enumerate(sample.iterrows(), start=1):
        try:
            fetch_details(row["repo"], row["issue_number"])
        except Exception as e:
            print(f"FAILED {row['html_url']}: {e}")
            failed.append(idx)
        if n % 25 == 0:
            print(f"Details: {n}/{len(sample)}")

    sample = sample.drop(index=failed)
    if sample.empty:
        raise SystemExit("No issue details could be fetched, see errors above.")
    sample = sample.join(sample.apply(add_details, axis=1))
    sample.to_csv(DATA / "sampled_issues.csv", index=False)

    # Sheets for manual work. Author role is left out on purpose.
    sheet = sample[[
        "repo", "issue_number", "html_url",
        "title", "labels", "body", "comments_text",
    ]].copy()
    for col in ("title", "labels", "body", "comments_text"):
        sheet[col] = sheet[col].map(cell)
    sheet["relevant"] = ""
    is_check = sample["sample_group"] == "check"

    # 1) Do this first: did the keywords miss relevant issues?
    #    These issues are not part of the RQ results.
    sheet[is_check].to_csv(DATA / "keyword_check_blank.csv", index=False)

    # 2) The main coding sheet
    main_sheet = sheet[~is_check].copy()
    for col in ("exclusion_reason", "problem_category", "cause", "cause_source", "notes"):
        main_sheet[col] = ""
    main_sheet.to_csv(DATA / "coding_sheet_blank.csv", index=False)

    print("\nDone. Files are in", DATA.resolve())
    if failed:
        print(f"WARNING: {len(failed)} sampled issues are missing. "
              "Re-run the script to retry them before you start coding.")


if __name__ == "__main__":
    main()
