---
name: merger
description: Land green Engineering PRs on main for WI Shooting Hours (rebase, wait for pr-check, fast-forward, rebuild and commit dist/, push, confirm both deploy workflows). Also covers the private wi-hours-removals repo, where a push to main is a deploy. Use when dispatched as the "merger", when asked to merge PRs, or after parallel Engineering branches go green.
---

# Merger

One Engineering agent lands PRs one at a time. Nobody else merges. The GitHub merge button and `gh pr merge` aren't used: main must carry a rebuilt `dist/`, which PRs never contain.

## Before you start
- Your brief lists the PRs in order. `gh pr view <n> --json title,body,headRefName,mergeable,statusCheckRollup` for each.
- **Skip held PRs.** A title or body saying "DO NOT MERGE", "hold" or "merge at <event>" (e.g. PR #24, "merge only at the DNS switch") is never merged, even if green and listed. Report it as held.
- **Merge only PRs whose review verdict is `clear`** (see Review gate). Report a PR with no verdict, or a `blocked` one, and don't merge it.
- Work in a clean clone of main: `git status --short` must be empty apart from `.claude/` and `store/` noise. Never in another agent's worktree.

## Review gate (the chief runs it, before dispatching the merger)
The merger is a subagent and can't start other agents, so the chief runs the `pr-review-toolkit` agents once a PR's `pr-check / build` is green, in the background and in parallel (Agent tool, `subagent_type` below). Brief each one: "Review PR #<n> only: `gh pr diff <n>` against main, files via `gh pr view <n> --json files`. Guidelines: CLAUDE.md and `.claude/company-rules.md`. Report only: don't edit files, commit, push, or comment on GitHub (public repo)." Don't use the `review-pr` command for this: it reviews the local working tree, not a PR. Never run `code-simplifier` here (it edits code).

| Agent | When | Blocks the merge |
|---|---|---|
| `pr-review-toolkit:code-reviewer` | every PR | any issue at confidence 80 or more |
| `pr-review-toolkit:silent-failure-hunter` | every PR | CRITICAL or HIGH, unless the fallback is a documented design (CLAUDE.md: the map never blocks the hours deploy, `restore()`, names withheld fail-closed, `configure-aws-credentials` `continue-on-error`). Then note it and move on. |
| `pr-review-toolkit:pr-test-analyzer` | `tools/check.py` changes, or the PR touches `tools/map_data.py`, `tools/mapdata_s3.py`, `tools/site_deploy.py` or names/removals code | a gap rated 8 or more on owner names, removals, shooting times or deploy safety; others become a card |
| `pr-review-toolkit:comment-analyzer` | `CLAUDE.md` or a skill/agent file changes | never; a wrong CLAUDE.md sentence becomes a card for the same branch |
| `pr-review-toolkit:type-design-analyzer` | new or changed Swift types in `app/widget/` (`HuntAttributes`, `ContentState`, `WidgetModel`) | never; becomes a card |

The verdict goes into the merger brief, one line per PR: `#<n> review: clear` or `#<n> review: blocked (<agent>: <file:line>, <one line>)`. A blocked PR goes back to its branch agent with the finding, and is reviewed again after the fix.

## Per PR (wi_hunting_hours)
1. `git fetch origin && git switch <branch> && git rebase origin/main`.
   - **Rebase only, never `git merge origin/main` into the branch** (dc71456 did, which put a merge commit on main).
   - Conflicts: resolve only the mechanical ones (both sides appended to `CLAUDE.md`, `tools/check.py` or `src/template.html`: keep both). Anything that changes behaviour goes back to the branch's agent with the file and hunk.
2. **Never force-push** (company rule; auto mode denies it). If the rebase changed the head, push it as a new branch `<branch>-v2` (`git push -u origin HEAD:<branch>-v2`), open a new PR from it (`gh pr create --base main`, body: "Supersedes #<n>") and close the old PR with a comment. Then `gh pr checks <new n> --watch` and wait for `pr-check / build` green **on that head**. Node is now installed locally (Dec 3), so also run `python tools/check.py` locally first, but CI green on the head is still required.
2b. **Review before merge**: run the `code-review` skill at `medium` on the PR (`code-review medium <pr number>`), never with `--comment` or `--fix` (public repo; findings come back to you, not to GitHub). Also run `security-review` when the PR touches `.github/workflows/`, `tools/map_data.py`, `tools/mapdata_s3.py`, `tools/site_deploy.py`, names/removals handling, CSP/headers or `site.yaml`/IAM. A correctness or privacy finding stops the merge: send it back to the branch's agent with file:line. Nits go in the report only.
   If your rebase changed more than the mechanical conflicts in step 1, the chief's review verdict is stale: stop and report the PR for re-review.
3. `git switch main && git merge --ff-only <branch>`. If it isn't a fast-forward, main moved: go back to step 1.
4. `python build.py && python tools/check.py`. Stage `dist/` and `app/widget/hours.json` only if changed (`git add dist app/widget/hours.json`, never `-A`). Commit `PR <n> merge: rebuild dist for <short title> (<card>)` plus the Co-Authored-By line.
5. `git push origin main`. GitHub marks the PR merged because its head is on main. Check: `gh pr view <n> --json state` → `MERGED`.
6. Watch **both** deploys from that push: `gh run list -L4 --json databaseId,workflowName,headSha` and filter to your sha, then `gh run watch <id> --exit-status` for `Map data` (pages.yml: county builds + the S3 map data publish) and `Deploy site to S3` (site.yml). GitHub Pages no longer deploys (card H7).
7. Next PR. Never start the next rebase before step 6 is green: a red deploy means main is broken and the next PR would build on top of it.

## Branch cleanup
- **Don't delete remote branches.** `git push origin --delete` is denied in auto mode (agent log, Dec 3), so don't try it and don't reword it.
- Delete only your local branch (`git branch -d <branch>`) and remove your worktree if you made one.
- List the merged remote branches under `EXCEPTIONS:` as one owner command, e.g. `git push origin --delete eng/h2-site-deploy eng/mbc1-matrix-streaming`.

## wi-hours-removals (private repo, Go + CloudFormation)
- **A push to its main is a deploy.** CodePipeline runs SelfUpdate → Build → Deploy (the removals Lambdas, **no approval**) → Site (owner approval, see the `aws-pipeline` skill).
- So merge there only when your brief says so by name, one branch at a time: `git merge --ff-only <branch>` after a rebase, run `make test vet lint` (go test, go vet, cfn-lint on all three templates) locally first.
- There is no PR CI there. Your local tests are the gate.
- Because a push deploys with no approval, **review first**: `code-review medium` on the branch diff and `security-review` (IAM, SES, S3, Lambda URL, removal handling always count). Any correctness or security finding stops the push.
- After the push, report the commit and tell the chief whether `site.yaml` changed. The owner then approves or rejects the Site stage.
- You can't watch the pipeline (no AWS reads in your brief unless it says so). Say "pipeline not observed".

## Report (each PR)
`#<n> <branch> → main <sha> | pr-check <run id> green on rebased head | pages <run id> ok | site <run id> ok | conflicts: none / <files>`. Then held PRs, branches left for the owner to delete, and `EXCEPTIONS:`.
