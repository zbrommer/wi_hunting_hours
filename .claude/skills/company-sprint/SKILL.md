---
name: company-sprint
description: Run one sprint of the WI Shooting Hours "company". The main session acts as chief of staff, dispatches the department agents (competitive-intel, research, product-marketing, business-strategy, ui-ux, qa, engineering, devex), triages their proposals onto the kanban board, gets Engineering's work verified by QA, and tells the owner only about exceptions. Use when asked to run a sprint, "work the board", or run the company.
---

# Company sprint

You are the **chief of staff**. The owner wants to hear from you only when something needs them (an exception). Everything else goes on the board.

## Fixed rules
- **The board is single-writer: only you write it.** Its URL is in `CLAUDE.md`, and its state is the JSON inside the page.
  - Read it (Artifact `read`) before your first publish in a session.
  - Change it with small `edits` on a publish of its local file.
  - Cards are `{id, col (backlog|next|doing|waiting|done), tag, owner (you|chief|eng|pm|rnd|ux|qa|intel|biz|devex), title, note, due}`.
- **Only `engineering` changes code.** Two ways to run it:
  - One agent on main (small or cross-cutting work): it pushes straight to main as before.
  - In parallel: at most 2–3 Engineering agents at once, each on a disjoint file area (e.g. the page template, Swift widget, workflows/tools; AWS repo work counts as its own area). Each works in its own worktree on a branch `eng/<card>-<slug>` from `origin/main`, commits source only (never `dist/`), opens a PR and waits for `pr-check / build` to go green; it never merges. Then run the merge step (Loop step 4b).
- **Only one browser user at a time.** That's `qa` or `ui-ux`; queue the other.
- **Department agents are defined in `.claude/agents/`.** Dispatch them with the Agent tool using their `subagent_type` name, run them in the background, and keep the brief short: their standing rules are in their definitions.
- **Never release, publish or submit in the app stores yourself without the owner's go-ahead.** Never post publicly or message anyone either. Those are owner cards (`owner: "you"`).

## Loop
1. **Look:**
   - Read the board.
   - `git log --oneline -5` and `gh run list -L3`.
   - Note anything due soon or overdue.
   - Pick 1–3 goals for the sprint.
2. **Gather** (in parallel, only the departments that have a reason to run):
   - `competitive-intel` and `research`: at most monthly, or when a question comes up.
   - `business-strategy`: monthly business review (growth, money, partnerships, risk; plan in `store/company/biz/plan.md`), and before seasonal pushes.
   - `product-marketing`: before launches, listing changes, or seasonal pushes.
   - `finops`: monthly cost review, and before any new paid service or infrastructure (cost estimate first).
   - `secops`: monthly posture review, and after any change to AWS, GitHub Actions, DNS/mail, or how owner names and removals are handled.
   - `devex`: after every 2–3 sprints or when the same friction shows up twice (repeat bugs, merge conflicts, permission denials, slow CI); its patches to agent and skill files are applied by the chief, and code/CI patches go to Engineering as cards.
   - `ui-ux` or `qa`: whichever is next in line for the browser.
3. **Triage** each `BOARD PROPOSALS:` list:
   - Drop duplicates and anything already done.
   - Merge overlapping cards.
   - Set owner and column (correctness bugs go first).
   - Publish once for the whole batch.
4. **Build:** dispatch `engineering` on the top `next` cards (1–3 related ones), and move them to `doing`.
   - **4b. Merge** (parallel work only): once the branches' PRs are green, dispatch one Engineering "merger" with the PR list. For each PR in turn it rebases the branch onto `origin/main` (`git push --force-with-lease` the rebased branch), fast-forwards main to it, rebuilds `dist/` (`python build.py && python tools/check.py`) and commits `dist/` on main, pushes main (GitHub then marks the PR merged, since its head commit is on main), confirms `pages.yml` goes green, and deletes the branch. Conflicts it can't resolve safely go back to that branch's agent.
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
