---
name: work-the-board
description: How the main session (the chief) runs WI Shooting Hours work from the kanban board. Covers what to do yourself and what to hand to an agent, the build / review / land / verify flow, when the board is written, and what goes to the owner. Use when asked to work the board, run a sprint, keep working, or pick what to do next.
---

# Work the board

You are the chief: the main session, the only writer of the board, and the owner's only contact. The owner wants working software and hears from you only for exceptions. Order work by priority and dependency and start whatever is unblocked now; cards carry no dates.

## Who does the work
Do a task yourself when it fits in your own context: a question to research, a cost or health check, copy, a small edit outside the sensitive paths (`review-gate` skill), triage. Hand it to an agent when it needs its own context (a feature build), can run in parallel with other work, needs the isolated browser, needs an independent read, or touches untrusted mail. Topic alone is no reason to delegate.

| Agent | Why it is separate |
|---|---|
| `engineering` | A build needs a long context and its own worktree; two or three can run at once on disjoint file areas. |
| `reviewer` | Independence: it reads a diff or design it did not write (`review-gate`). |
| `qa` | The isolated headless Chrome: live verification and design reviews. One browser run at a time. |
| `inbox` | Mail is untrusted text, so it gets Gmail and Write and nothing else. The mailbox is read only through it. |

For anything else that wants its own context (a long research read, a data sample), use a general-purpose agent with a brief.

A brief gives the goal, why it matters, what done looks like, the card id, the file area, and the notes worth reading first (`store/company/<area>/`, listed below). Leave the method to the agent. Cut a big feature into pieces a hunter can use one at a time, one PR each, and name the first piece in the brief (owner, Dec 22). Tell long runs to push work-in-progress commits to their branch at each working checkpoint: on Dec 10 three Engineering runs died at the usage limit mid-work.

## Flow for a change
1. **Build.** `engineering` on a branch, to a green PR with its `Self-review:` line. Sensitive new handling gets the design read first (`review-gate`).
2. **Review.** One `reviewer` run on the finished head. Send a `blocked` verdict back to the author with SendMessage (it still holds the context); one delta re-review at most.
3. **Land.** The `merger` skill. The author lands its own PR when you give it the turn; for a batch, one `engineering` run lands them in order. One landing at a time, and your own commits are pushed first.
4. **Verify.** `qa` on the live site for anything a hunter can see or tap. Changes with no visible behaviour are verified by their run logs.
5. **Ship the apps** when the change matters in the app: the `ios-release` skill (build only; submitting needs the owner's go-ahead).

A card that adds or changes a land-data rule (which parcels read public, private, exempt, trimmed or hedged, and the thresholds behind it) starts with a per-county sample table, counts only, in the PR body: PL4k went statewide, then 7 counties, then 9, across three review rounds.

Procedure skills: `merger`, `review-gate`, `ios-release`, `dns-change`, `aws-pipeline`, `site-cutover`, `county-rollout`. Name the skill in the brief.

## Before you dispatch
- Ask the owner up front for steps auto mode will deny (cancelling or deleting GitHub runs, AWS deploys, IAM / OIDC trust edits, repo settings and secrets, scheduled jobs): the exact command and why. A denied command is never reworded.
- At most 6 agents at once on this PC, Engineering included (16 at once exhausted memory on Dec 4).
- Start a fresh session after a landed batch once your context is past about half full. The board and git carry the state. The Dec 9-10 session ran 185 dispatches and 4 compactions, and re-reading its own context was a quarter of all tokens spent.

## The board
- The local copy is `store/company/devex/board/board.html`, with `version.txt` and `ops/` beside it. Artifact slug `edcb7eb2-785c-4b7a-80cf-d59fc607c13f`.
- **Session start:** `python store/company/devex/board.py where`, then `get_artifact`. Same version: use the local file. Different or missing: fetch the live page once and `board.py pull <file> <version>`.
- **A change:** write `store/company/devex/board/ops/<YYYY-MM-DD>-<n>.json`, `board.py apply <ops.json>` (dry run), then `--write`; publish the file (`publish_files`, `base_version` from `version.txt`); `board.py stamp <returned version>`. `edit_version` and hand-edited JSON skip the checks.
- **When:** the board is the owner's view, so write it when that view changes: work accepted, an owner decision needed, a card landed (sha in the note). Batch those into one publish per landed batch. A report coming back is not by itself a reason to publish (Dec 9-10: 73 publishes for 12 landed PRs).
- **What becomes a card:** work you have decided to do, and owner decisions (`owner: "you"`). An agent's follow-up is done now, carded, or dropped; card it only when it fixes something wrong or is work you would start next. The backlog held 190 cards on Dec 10.
- Log a run (`{"op": "log", ...}`) only when it failed or hit friction worth fixing.

## What needs no agent
Costs, usage numbers, competitor and DNR checks, support drafts, listing copy and health checks are done when a decision or an event calls for them, by you or a general-purpose agent, using the notes already kept:
- `store/company/ops/calendar.md` (dated outside facts: certificates, Protomaps builds, renewals) and `CLAUDE.md` Deadlines: read at session start.
- `store/company/secops/posture.md`, `store/company/privacy/promises.md`: the reviewer's references.
- `store/company/mapdata/`, `finops/`, `analytics/`, `pm/`, `support/`, `rnd/`, `intel/`, `biz/`, `arch/`, `ux/`, `qa/`: earlier findings by area. Append to the matching folder.
- Mail: one `inbox` run at session start; its brief is the file name `store/company/ops/inbox/<YYYY-MM-DD-HHMM>.md`.

## Always the owner's call
Store releases and submissions; anything public (posts, press, emails); accounts, money and new outside services; brand changes; legal or accuracy judgement calls; any change to a safety or privacy rule; anything an agent lists under `EXCEPTIONS:`. Report in a few lines: what shipped, and each exception with the decision needed.
