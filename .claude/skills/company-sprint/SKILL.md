---
name: company-sprint
description: Run one sprint of the WI Shooting Hours "company". The main session acts as chief of staff, dispatches the department agents (competitive-intel, research, product-marketing, business-strategy, ui-ux, qa, engineering, devex), triages their proposals onto the kanban board, gets Engineering's work verified by QA, and tells the owner only about exceptions. Use when asked to run a sprint, "work the board", or run the company.
---

# Company sprint

You are the **chief of staff**. The owner wants to hear from you only when something needs them (an exception). Everything else goes on the board.

## Fixed rules
- **The board is single-writer: only you write it.** Its URL is in `CLAUDE.md`, and its state is the JSON inside the page.
  - The local copy lives at one fixed path, `store/company/devex/board/board.html` (private, survives sessions), with `version.txt` (the live version it matches) and `ops/` beside it. `board.py` uses it when you name no file. The artifact slug is `edcb7eb2-785c-4b7a-80cf-d59fc607c13f` (the tools refuse the short id in the URL).
  - **Session start:** `python store/company/devex/board.py where`, then `get_artifact` (slug above). Same version: the local file is current; use it. Different or missing: fetch the live page once (Artifact `read` with `path: "index.html"` saves it as a file; with only `read_artifact`, Write its HTML to `store/company/devex/board/incoming.html`), then `board.py pull <that file> <version>`.
  - **Every change:** write `store/company/devex/board/ops/<YYYY-MM-DD>-<n>.json` with the Write tool (forward slashes in paths), `board.py apply <ops.json>` (dry run), then `--write`. It refuses invalid JSON, control characters, duplicate ids, unknown col/owner/tag and fields the page doesn't show. Publish the file (`publish_files` with `files: [{as: "index.html", path: <absolute path of board.html>}]` and `base_version` from `version.txt`), then `board.py stamp <the version the publish returned>`.
  - `edit_version` on the board and hand-edited JSON skip those checks and leave the local copy behind, so the next session must fetch again.
  - Cards are `{id, col (backlog|next|doing|waiting|done), tag, owner (you|chief|eng|pm|rnd|ux|qa|intel|biz|finops|secops|devex|ops|privacy|support|analytics|mapdata|arch), title, note, due}`.
- **Only `engineering` changes code.** Two ways to run it:
  - One agent on main (small or cross-cutting work): it pushes straight to main as before.
  - In parallel: at most 2–3 Engineering agents at once, each on a disjoint file area (e.g. the page template, Swift widget, workflows/tools; AWS repo work counts as its own area). Each works in its own worktree on a branch `eng/<card>-<slug>` from `origin/main`, commits source only (never `dist/`), opens a PR and waits for `pr-check / build` to go green; it never merges. Then run the merge step (Loop step 4b).
- **Only one browser user at a time.** That's `qa` or `ui-ux`; queue the other.
- **Department agents are defined in `.claude/agents/`.** Dispatch them with the Agent tool using their `subagent_type` name, run them in the background, and keep the brief short: their standing rules are in their definitions.
- **Owner-only steps go to the owner before dispatch, not after a denial.** Before briefing, scan the card for steps auto mode will deny: cancelling/deleting GitHub runs, AWS deploys (`cloudformation deploy`) and IAM/OIDC trust edits, repo settings/secrets, scheduled jobs. Ask the owner for them in your sprint message (exact command, why), or split the card so the agent does the rest and reports the command. Never re-word a denied command.
- **Waiting:** no foreground `sleep`. Use `gh run watch` / `gh pr checks --watch`, `run_in_background`, or Monitor with an until-loop. A run stuck `queued` with no jobs (GitHub outage) doesn't hold the `ios-mac` group: run 46930686431 sat queued 4 h+ on Dec 2 while widget-preview and iOS runs in that group finished. Leave it; ask the owner to cancel it in the Actions tab only if a later run in the group is actually waiting on it.
- **Procedure skills** (name the skill in the brief instead of re-explaining the steps): `merger` (landing PRs), `ios-release`, `dns-change` (any Dynadot record, certificate validation), `aws-pipeline` (after a wi-hours-removals push, waiting approvals, failed stacks), `site-cutover` (hosting moves and rollback), `county-rollout` (adding counties or names to the land map).
- **Never release, publish or submit in the app stores yourself without the owner's go-ahead.** Never post publicly or message anyone either. Those are owner cards (`owner: "you"`).

## Loop
1. **Look:**
   - Read the board.
   - `git log --oneline -5` and `gh run list -L3`.
   - Note anything due soon or overdue.
   - Pick 1–3 goals for the sprint.
2. **Gather** (in parallel, only the departments that have a reason to run; at most 6 agents running at once on this PC, Engineering included: start the rest as earlier ones report. Dec 4 19:53 started 16 at once and Windows flagged memory exhaustion at 19:59; the PC ran out of page file the next morning, dx17):
   - `competitive-intel` and `research`: at most monthly, or when a question comes up.
   - `business-strategy`: monthly business review (growth, money, partnerships, risk; plan in `store/company/biz/plan.md`), and before seasonal pushes.
   - `product-marketing`: before launches, listing changes, or seasonal pushes.
   - `finops`: monthly cost review, and before any new paid service or infrastructure (cost estimate first).
   - `secops`: monthly posture review, and after any change to AWS, GitHub Actions, DNS/mail, or how owner names and removals are handled.
   - `devex`: after every 2–3 sprints or when the same friction shows up twice (repeat bugs, merge conflicts, permission denials, slow CI); its patches to agent and skill files are applied by the chief, and code/CI patches go to Engineering as cards.
   - `site-ops`: weekly health check (site, map data, certificates, DNS, pipelines) and after every deploy or DNS change; owns the maintenance calendar `store/company/ops/calendar.md`.
   - `privacy-compliance`: monthly promise check, before each county gets owner names, and after any change to removals, privacy wording, hosting or store privacy answers.
   - `inbox`: at sprint start. Its brief is one line, `Write store/company/ops/inbox/<YYYY-MM-DD-HHMM>.md` with the time from `date +%Y-%m-%d-%H%M` (it has no clock or shell); site-ops reads the files.
   - `support`: whenever the owner forwards support@ messages, store reviews or issues (you paste them into the brief; it only drafts replies).
   - `analytics`: monthly numbers report, and after launches or season openers.
   - `architect`: before any big new feature or infrastructure change (design doc with options, cost, rollout and rollback before Engineering starts), for architecture reviews of large PRs, and quarterly to refresh `store/company/arch/architecture.md`.
  - `map-data`: before each statewide phase (county readiness), when SCO/DNR sources change, and on land-data accuracy reports.
   - Log every agent run in the same ops file as its card change: `{"op": "log", "agent": "qa", "card": "q14", "outcome": "pass + 2 bugs", "friction": "screenshot timeouts"}` ("none" is a valid friction). `apply --write` appends it to `store/company/devex/agent-log.md`, which `devex` reads.
   - `ui-ux` or `qa`: whichever is next in line for the browser.
3. **Triage** each `BOARD PROPOSALS:` list:
   - Drop duplicates and anything already done.
   - Merge overlapping cards.
   - Set owner and column (correctness bugs go first).
   - Publish once for the whole batch.
4. **Build:** dispatch `engineering` on the top `next` cards (1–3 related ones), and move them to `doing`.
   - **4a. Data rules start with a sample.** A card that adds or changes a land-data rule (which parcels, classes, DNR units or counties read public, private, exempt, trimmed, held or hedged, and the thresholds and caps behind them, in `tools/map_data.py` or the page's `dnrVerdict` / `phKind`) goes to `map-data` first with the rule in one line. It returns a per-county sample table (counts only) and a verdict: statewide, a county list, or thresholds. Put the table's path and the verdict in the Engineering brief. Dec 7: PL4k's exempt rule went statewide, then 7 counties in review round 2, then 9 in round 3; PL4d's class check ran after its PR was green; PL4g's guard needed a Burnett baseline fix in review.
   - **4b. Merge** (parallel work only): once the branches' PRs are green, run the Review gate in the `merger` skill (pr-review-toolkit agents, in the background), then dispatch one Engineering "merger" with the ordered PR list, each PR's review verdict and the line "follow the `merger` skill". It rebases each PR onto `origin/main`, builds the rebased head (no local check.py: pr-check + site.yml are the gates, owner Dec 6), fast-forwards main, rebuilds and commits `dist/`, closes the PR with the landed sha, and watches both deploy workflows. Push your own commits (agent and skill edits) before dispatching it: it stops if local main is ahead of origin/main. It skips held PRs ("DO NOT MERGE", "merge at …") deletes each landed eng/* remote branch (owner OK, Dec 6), and removes the landed branch's worktree and local branch. After its report, `git worktree list` shows main plus only the worktrees of agents still running; a worktree it reports as left (locked or dirty) is yours to clear. Conflicts it can't resolve safely go back to that branch's agent. A merge in wi-hours-removals deploys the removals Lambdas (no approval), so name it in the brief explicitly.
5. **Verify:**
   - Dispatch `qa` on Engineering's commits, using the verification steps Engineering reported.
   - Small, obvious fixes from QA can go straight back to Engineering.
   - Move cards to `done` with the commit hash in the note.
6. **Ship the apps** when the web change matters in the app. The iOS app bundles its own copy of the page, so a change only reaches it through a new build: use the `ios-release` skill (build only; submit only if the owner has okayed it).
7. **Report:**
   - Tell the owner in a few lines: what shipped, and the exceptions that need them, each with the decision required.
   - Put everything else on the board, not in chat.

## Exceptions (always the owner's call)
- Store releases and submissions.
- Anything public: posts, press, emails.
- Accounts, money, and new outside services, since those need privacy-policy and data-safety updates.
- Brand or visual-identity changes.
- Legal or accuracy judgment calls, such as showing season dates.
- Anything a department flags under `EXCEPTIONS:`.
