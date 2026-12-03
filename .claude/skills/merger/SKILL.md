---
name: merger
description: Land green Engineering PRs on main for WI Shooting Hours (rebase, wait for pr-check, fast-forward, rebuild and commit dist/, push, confirm both deploy workflows). Also covers the private wi-hours-removals repo, where a push to main is a deploy. Use when dispatched as the "merger", when asked to merge PRs, or after parallel Engineering branches go green.
---

# Merger

One Engineering agent lands PRs one at a time. Nobody else merges. The GitHub merge button and `gh pr merge` aren't used: main must carry a rebuilt `dist/`, which PRs never contain.

## Before you start
- Your brief lists the PRs in order. `gh pr view <n> --json title,body,headRefName,mergeable,statusCheckRollup` for each.
- **Skip held PRs.** A title or body saying "DO NOT MERGE", "hold" or "merge at <event>" (e.g. PR #24, "merge only at the DNS switch") is never merged, even if green and listed. Report it as held.
- Work in a clean clone of main: `git status --short` must be empty apart from `.claude/` and `store/` noise. Never in another agent's worktree.

## Per PR (wi_hunting_hours)
1. `git fetch origin && git switch <branch> && git rebase origin/main`.
   - **Rebase only, never `git merge origin/main` into the branch** (dc71456 did, which put a merge commit on main).
   - Conflicts: resolve only the mechanical ones (both sides appended to `CLAUDE.md`, `tools/check.py` or `src/template.html`: keep both). Anything that changes behaviour goes back to the branch's agent with the file and hunk.
2. `git push --force-with-lease origin <branch>`, then `gh pr checks <n> --watch`. Wait for `pr-check / build` green **on the rebased head**. It is the only Node JS check before main (no Node locally). 4 of 13 PRs on Dec 2 failed first on Node-only tests (runs 46995125646, 46997567839, 46997821099, 47000761073).
3. `git switch main && git merge --ff-only <branch>`. If it isn't a fast-forward, main moved: go back to step 1.
4. `python build.py && python tools/check.py`. Stage `dist/` and `app/widget/hours.json` only if changed (`git add dist app/widget/hours.json`, never `-A`). Commit `PR <n> merge: rebuild dist for <short title> (<card>)` plus the Co-Authored-By line.
5. `git push origin main`. GitHub marks the PR merged because its head is on main. Check: `gh pr view <n> --json state` → `MERGED`.
6. Watch **both** deploys from that push: `gh run list -L4 --json databaseId,workflowName,headSha` and filter to your sha, then `gh run watch <id> --exit-status` for `Deploy to GitHub Pages` (pages.yml) and `Deploy site to S3` (site.yml). After the cutover, only site.yml.
7. Next PR. Never start the next rebase before step 6 is green: a red deploy means main is broken and the next PR would build on top of it.

## Branch cleanup
- **Don't delete remote branches.** `git push origin --delete` is denied in auto mode (agent log, Dec 3), so don't try it and don't reword it.
- Delete only your local branch (`git branch -d <branch>`) and remove your worktree if you made one.
- List the merged remote branches under `EXCEPTIONS:` as one owner command, e.g. `git push origin --delete eng/h2-site-deploy eng/mbc1-matrix-streaming`.

## wi-hours-removals (private repo, Go + CloudFormation)
- **A push to its main is a deploy.** CodePipeline runs SelfUpdate → Build → Deploy (the removals Lambdas, **no approval**) → Site (owner approval, see the `aws-pipeline` skill).
- So merge there only when your brief says so by name, one branch at a time: `git merge --ff-only <branch>` after a rebase, run `make test vet lint` (go test, go vet, cfn-lint on all three templates) locally first.
- There is no PR CI there. Your local tests are the gate.
- After the push, report the commit and tell the chief whether `site.yaml` changed. The owner then approves or rejects the Site stage.
- You can't watch the pipeline (no AWS reads in your brief unless it says so). Say "pipeline not observed".

## Report (each PR)
`#<n> <branch> → main <sha> | pr-check <run id> green on rebased head | pages <run id> ok | site <run id> ok | conflicts: none / <files>`. Then held PRs, branches left for the owner to delete, and `EXCEPTIONS:`.
