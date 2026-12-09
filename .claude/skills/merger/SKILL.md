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
- Work in a clean checkout of main: `git status --short` must be empty apart from `.claude/` and `store/` noise. Never in another agent's worktree.
- **Local main must equal origin/main**: `git fetch origin && git log --oneline origin/main..main` must print nothing. If it lists commits (the chief's agent/skill edits), stop and ask the chief to push them first. A rebase onto local main carries them into your push unreviewed (PR #52 picked up four chief commits this way, Dec 4).

## Review gate (the chief runs it, before dispatching the merger)
The merger is a subagent and can't start other agents, so the chief runs the `pr-review-toolkit` agents as soon as a PR is opened (pr-check takes ~9 min; the reviews run alongside it), in the background and in parallel (Agent tool, `subagent_type` below). Brief each one: "Review PR #<n> only: `gh pr diff <n>` against main, files via `gh pr view <n> --json files`. Guidelines: CLAUDE.md and `.claude/company-rules.md`. Report only: don't edit files, commit, push, or comment on GitHub (public repo)." Don't use the `review-pr` command for this: it reviews the local working tree, not a PR. Never run `code-simplifier` here (it edits code).

| Agent | When | Blocks the merge |
|---|---|---|
| `pr-review-toolkit:code-reviewer` | every PR | any issue at confidence 80 or more |
| `pr-review-toolkit:silent-failure-hunter` | every PR | CRITICAL or HIGH, unless the fallback is a documented design (CLAUDE.md / `docs/map-data.md`: the map never blocks the hours deploy, `restore()`, names withheld fail-closed, `configure-aws-credentials` `continue-on-error`). Then note it and move on. |
| `pr-review-toolkit:pr-test-analyzer` | `tools/check.py` changes, or the PR touches `tools/map_data.py`, `tools/mapdata_s3.py`, `tools/site_deploy.py` or names/removals code | a gap rated 8 or more on owner names, removals, shooting times or deploy safety; others become a card |
| `pr-review-toolkit:comment-analyzer` | `CLAUDE.md`, a `docs/*.md` file or a skill/agent file changes | never; a wrong CLAUDE.md or docs sentence becomes a card for the same branch |
| `pr-review-toolkit:type-design-analyzer` | new or changed Swift types in `app/widget/` (`HuntAttributes`, `ContentState`, `WidgetModel`) | never; becomes a card |

The verdict goes into the merger brief, one line per PR, naming the head it reviewed: `#<n> <head sha7> review: clear` or `#<n> <head sha7> review: blocked (<agent>: <file:line>, <one line>)`. Give a verdict only for a PR whose body has the branch agent's `Self-review:` line (`engineering.md`); without it, send the PR back for the self-review first (PR 156 landed 5 minutes after it opened, before its self-review had reported). The merger lands a PR only when `gh pr view <n> --json headRefOid` still starts with that sha and its pr-check is green; a newer head (fixes pushed after the review) needs a fresh verdict. A blocked PR goes back to its branch agent with every finding of that round in one brief (the blocking ones, plus the MEDIUMs you want folded), and is reviewed again after the fix.

Re-reviews (round 2 on) cover the delta: brief each agent "Review only `git diff <reviewed sha>..<new head>` of PR #<n> and the code those lines call". From round 2, a finding blocks only when it is CRITICAL or HIGH in the delta, or touches owner names, removals, shooting times or deploy safety at any level. Every other finding goes on one follow-up card for the same card id (as SV2, PL4l, LY4c did), and the PR lands. Dec 7: LY4b went 4 rounds, NS1c 5 and IOS-CP1 3, mostly on MEDIUMs in code that the previous round's fix had just added.

## Per PR (wi_hunting_hours)
1. Rebase on a temp branch cut from the reviewed head, each command as its own call:
   - `git fetch origin eng/<branch>`
   - `git switch -c merge/<card> <reviewed sha>`. It must print `Switched to a new branch`; if it fails, stop and report (Dec 8, PR 150: a failed `git switch <branch>` left the chained rebase running on main).
   - `git rebase --force-rebase origin/main` (always `origin/main`, never local `main`).
   - The PR branch itself stays checked out in its agent's worktree, so `git switch eng/<branch>` always fails in the main checkout.
   - `--force-rebase` matters: branch agents may merge main into an open PR (`engineering.md`), and a plain rebase of a branch already on top of main keeps that merge commit. After it, `git log --merges origin/main..HEAD` must print nothing; main never gets a merge commit.
   - **Rebase only, never `git merge origin/main` into the branch** (dc71456 did, which put a merge commit on main).
   - Conflicts: resolve only the mechanical ones (both sides appended to `CLAUDE.md`, a `docs/*.md` file, `tools/check.py` or `src/template.html`: keep both). Anything that changes behaviour goes back to the branch's agent with the file and hunk.
2. **Build the rebased head, then land it. No local check.py** (owner, Dec 6): `pr-check` already ran the full build + check on the reviewed head, and `site.yml` / `pages.yml` run it again on main and deploy nothing if it fails. Step 7 (next PR only after site.yml is green) is the gate for the rebased combination. The branch stays as it was on GitHub: the rebased commits reach GitHub only through main (step 5). Every push you make is a plain fast-forward push (dx8); a branch that needs rewritten history goes back to its agent, who publishes it as `-vN` (`engineering.md`).
   - `pr-check` must be green on the reviewed head (`gh pr checks <n>`). Then `python build.py` (seconds) on the rebased head; it must exit 0.
   - Build passes, and the rebase stopped at no conflict or only at step 1's mechanical ones: go to step 3. No new branch, no new PR, no second pr-check wait.
   - Build fails, or a conflict that wasn't mechanical: the chief's review verdict no longer covers what would land. Stop, `git rebase --abort` if needed, and send it back to the branch's agent with the failing output or hunk. That agent rebases in its own worktree and opens the next free `<branch>-vN` + a new PR ("Supersedes #<n>"), which goes through pr-check and the review gate again.
   - site.yml goes red on your landed commit (step 6): land nothing more, report it at once with the failing check's last lines, and send it to the branch's agent as a fix-forward PR (never revert by force-push). Nothing deployed, since the deploy runs only after the check passes.
   - The head the chief reviewed is the one you land: no review of your own here (the branch agent self-reviewed and the chief's gate gave the verdict). Exception: `security-review` when the PR touches `.github/workflows/`, `tools/map_data.py`, `tools/mapdata_s3.py`, `tools/site_deploy.py`, names/removals handling, CSP/headers or `site.yaml`/IAM and the chief's verdict doesn't say it ran.
3. `git switch main && git merge --ff-only merge/<card>`. If it isn't a fast-forward, main moved: `git branch -D merge/<card>` and go back to step 1.
4. `python build.py` (seconds). main now holds exactly the source step 2 built. Stage `dist/` and `app/widget/hours.json` only if changed (`git add dist app/widget/hours.json`, never `-A`). Commit `PR <n> merge: rebuild dist for <short title> (<card>)` plus the Co-Authored-By line.
5. `git push origin main`.
   - No rebase was needed (the PR head was main's tip): GitHub marks the PR merged. Check `gh pr view <n> --json state` → `MERGED`.
   - Rebased: GitHub can't see the rewritten commits, so close it yourself: `gh pr close <n> --comment "Landed on main as <dist commit sha>, rebased onto <old main sha>. Build + check passed on the rebased head locally; site.yml / pages.yml re-check main."`
6. Watch **both** deploys from that push: `gh run list -L4 --json databaseId,workflowName,headSha` and filter to your sha. `gh run watch <site id> --exit-status` for `Deploy site to S3` (site.yml, ~10 min: build + check + hours deploy) in the foreground; `Map data` (pages.yml, ~25–30 min when the map builds, seconds when e48 skips it) with `gh run watch <map id> --exit-status` started with `run_in_background`. GitHub Pages no longer deploys (card H7).
7. Next PR once **site.yml** is green: it runs the same build + check as the map run's assemble job, ~15 min earlier, so main is known good. A red `Map data` run stops the batch where it is: land nothing more and report it. A map run that GitHub cancels because a newer push queued behind it is fine (the newer run builds the newer main); report it as superseded. Finish (report) only after every map run you started is green or superseded.

## Branch cleanup
- **Delete each merged remote branch yourself** (owner approved, Dec 6), only `eng/*` branches, only after its commits are on `origin/main` (`git merge-base --is-ancestor <landed sha> origin/main`) and its site.yml run is green:
  1. `git ls-remote --heads origin eng/<branch>`. Empty output: GitHub already deleted it (it auto-deletes branches of PRs it marks merged), and that branch is done.
  2. Otherwise delete it with the bare command as its own Bash call, from the main checkout: `git push origin --delete eng/<branch>`. One branch per call and nothing else in the call: no `cd … &&`, no `-C`, no second branch, no `;` or `|| true`. The force-push hook blocks a second branch in the same command, and the allow rule `Bash(git push origin --delete eng/*)` covers only the bare form; on Dec 7 deletes were blocked four times (PRs 139, 138, 141, 143) while the bare form went through.
- If the bare command is denied, don't reword or retry it: list the branches under `EXCEPTIONS:` as one owner command, e.g. `git push origin --delete eng/h2-site-deploy eng/mbc1-matrix-streaming`.
- Delete your temp branch: `git branch -D merge/<card>`.
- **Remove the landed branch's worktree and local branch** (DX31: 12 were left behind Dec 5-9, three on Dec 9 alone), once that PR's site.yml run is green. Each command is its own call:
  1. `git worktree list --porcelain`: find the `worktree` path whose `branch` line is `refs/heads/eng/<branch>`. None: skip to 4.
  2. A `locked` line means its agent is still running: leave the worktree and the branch, and report `worktree: left (locked)`.
  3. `git -C <path> status --porcelain`.
     - Empty: `git worktree remove <path>`.
     - Only `dist/` or `app/widget/hours.json` lines (the agent's local build; PR 154): `git worktree remove --force <path>`.
     - Any other line is unsaved source: leave it and report the lines as `worktree: left (dirty: <files>)`.
  4. `git rev-parse eng/<branch>` equals the head you landed: `git branch -D eng/<branch>` (`-d` refuses, because the rebased commits on main have new shas). A different sha means commits you didn't land: leave the branch and report it.
- A held PR's branch and worktree stay.

## wi-hours-removals (private repo, Go + CloudFormation)
- **A push to its main is a deploy.** CodePipeline runs SelfUpdate → Build → Deploy (the removals Lambdas, **no approval**) → Site (owner approval, see the `aws-pipeline` skill).
- So merge there only when your brief says so by name, one branch at a time: `git merge --ff-only <branch>` after a rebase, run `make test vet lint` (go test, go vet, cfn-lint on all three templates) locally first.
- There is no PR CI there. Your local tests are the gate.
- Because a push deploys with no approval, **review first**: `code-review medium` on the branch diff and `security-review` (IAM, SES, S3, Lambda URL, removal handling always count). Any correctness or security finding stops the push.
- After the push, report the commit and tell the chief whether `site.yaml` changed. The owner then approves or rejects the Site stage.
- You can't watch the pipeline (no AWS reads in your brief unless it says so). Say "pipeline not observed".

## Report (each PR)
`#<n> <branch> → main <sha> | pr-check <run id> green on PR head | build on rebased head: pass | pages <run id> ok | site <run id> ok | conflicts: none / <files> | worktree: removed / none / left (<why>)`. Then held PRs, branches left for the owner to delete, and `EXCEPTIONS:`.
