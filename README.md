# Mining issues from energy measurement tools

## Why
This script builds our dataset of GitHub issues from Kepler, Scaphandre, CodeCarbon and Cloud Carbon Footprint. We use it to study which measurement problems are reported for these tools, what causes them, and how problems and resolution times differ across tools.

## Approach
For each repository, we list all issues created up to 22 December 2026 and remove pull requests and bot-authored issues. We then keep issues whose title or body matches a measurement-related keyword and randomly select up to 100 per repository (seed = 2). If a repository has fewer matches, we take all of them. To test the keywords, we also draw up to 20 non-matching issues per repository, which are not part of the results.

## Run (linux)
```bash
export GITHUB_TOKEN=your_token     
python mine_issues.py
```
Never put the token in the script or in a shared file. Re-running reuses the data already downloaded.

## Output (`data/`)
| File | Content |
|---|---|
| `coding_sheet_blank.csv` | Main sample, for manual labelling |
| `keyword_check_blank.csv` | Non-matching issues, to test the keywords |
| `sampled_issues.csv` | All variables for the sampled issues |
| `all_issues.csv` | All issues before keyword filtering |
| `issue_counts.csv` | Issues per repository, year, state and author role |

## Variables collected
| Variables | Meaning |
|---|---|
| `repo`, `issue_number`, `html_url` | Identify the issue |
| `title`, `body`, `labels`, `comments_text` | Issue content and discussion |
| `author`, `author_role` | Reporter, and their role at mining time (maintainer, contributor, external) |
| `created_at`, `closed_at`, `state`, `state_reason` | Dates and status |
| `is_closed`, `duration_days` | Closed or not, and days until closing (or until mining if still open) |
| `closed_via`, `times_reopened` | Closed by a PR, commit or manually, and number of reopenings |
| `n_comments`, `n_human_comments`, `n_maintainer_comments` | Amount of discussion |
| `keyword_match`, `keywords_found`, `sample_group` | How the issue was selected |

## Planned use
We will label the issue text to identify problems and causes, then compare problem categories and resolution times across the four tools.

## Columns left empty
`relevant`, `exclusion_reason`, `problem_category`, `cause`, `cause_source` and `notes` are empty on purpose: our team fills them in by hand after reading each issue.