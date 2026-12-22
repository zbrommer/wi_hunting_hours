---
name: review-gate
description: The one review every WI Shooting Hours change passes before it lands, and the design read that sensitive work gets before code. Says which diffs are sensitive (owner names, removals, workflows, AWS, privacy wording), what the reviewer checks, what blocks a merge, and the verdict line the merger needs. Use when reviewing a PR or design, when self-reviewing before a push, and when deciding whether a PR may land.
---

# Review gate

Every PR gets one independent review of its finished head, by the `reviewer` agent, before the `merger` skill lands it. The author's own self-review comes first and does not replace it: on Dec 7-9 the independent read found HIGH problems the authors had missed in PRs 134, 152, 155 and 162.

One reviewer reads the whole diff. It replaces the five specialist review agents and the separate SecOps and privacy reads that ran per PR until Dec 10.

## Sensitive diffs
A diff is **sensitive** when it touches any of:
- `.github/workflows/`, or any IAM, OIDC, CloudFormation or bucket-policy text;
- `tools/map_data.py`, `tools/mapdata_s3.py`, `tools/names_publish.py`, `tools/site_deploy.py`, `tools/layers_s3.py`;
- the `names` list in `data/map-counties.json`, `NAMES_LIVE` / `OWN_MERGE` handling, or the removal list;
- owner-name code in `src/map/`, most of it in `names.js` (`napi*`, owner labels, the "Private" path, the removal link);
- `src/privacy.html`, `countEv` in `src/shared.js`, CSP or other security headers, or any new outside request;
- anything in `wi-hours-removals` (a push to its main deploys with no approval).

Sensitive work has two extra rules:
1. **The author never clears its own sensitive diff.** The `reviewer` verdict is required whoever wrote it, the chief included.
2. **New handling gets a design read before code.** When a card changes how names, removals, AWS access or workflow permissions work, the author writes a short design note (what changes, what could leak or fail open, rollback) and the reviewer reads it once: `build`, `build with these changes`, or `don't`. The author folds the changes in and builds. A point still in dispute after that one read goes to the chief, who decides or raises it to the owner.

## What the reviewer checks
1. **Does it do the card's job?** Bugs you are at least 80% sure of, with the input that triggers each.
2. **Silent failures**, over every new `catch` / `except` / `|| echo` / fallback, test, check and log line:
   - Hidden failure: can it hide a real failure while the run stays green? A held, skipped or failed outcome counts nothing as done and logs its own line (a03ee15).
   - Loops: can a retry or cleared cache fire on an event the handler itself triggers (map `idle` after `setData`)?
   - Limits: is every limit both per item and in total, at every zoom or level it applies to?
   - Measured: does a check measure the result, or re-derive it from the same inputs (8fcd5d7)?
   - Parses: does a regex or number parse silently truncate (`\d+` on `28.5`)?
   - Right reason: a test on a **protected area** (next section) has a mutant that turns it red through its assertion, not through a crash, timeout or missing file (d84738c). Other tests need no mutant, and a missing one is not a finding. A pass reads from a positive final line with a count.
   - Real inputs: fixtures copy the real format from a log or the live layer (0680b71, PR 138).
   - Scope: a data rule applies where it was measured. A class, threshold or exception seen in some counties is a county list with its evidence (PL4k).
   - Own guards: for each guard, counter or saved mark the diff adds, what sets it, what clears it and what trips it falsely (page hidden, reload, back/forward, a second tab) (PR 155).
   Documented fallbacks are designs, not findings: the map never blocks the hours deploy, `restore()`, names withheld fail-closed, `configure-aws-credentials` `continue-on-error`.
3. **Words are true.** Every changed sentence in `CLAUDE.md`, `docs/`, the FAQ, the listing and the page copy matches what the code does. New hunting or season wording needs a DNR source in the PR body (PR 152).
4. **Sensitive diffs only: the protections.** Go through "Rules every change keeps" in `CLAUDE.md` (owner names, outside requests and app privacy, workflow security) and, for each rule the diff could touch, name the rule and the line that keeps or breaks it. Then:
   - Names are published only under `NAMES_LIVE` and only for `names` counties; every removal-list problem withholds names; blank, redacted, removed and decoy parcels read "Private" through one path; a removed parcel cannot be told from an unnamed one in any public file, including by comparing two builds (S126).
   - Logs, artifacts, caches, fixtures, PR text and docs carry counts only: no ID, name or per-county removal count.
   - A job that reads the removal list or assumes an AWS role has no `environment:`, a pinned action SHA, no `${{ }}` inside `run:`, and the narrowest `permissions:`.
   - `src/privacy.html`, the store privacy answers and `store/company/privacy/promises.md` still describe what the pages collect and send, and the 10-business-day removal promise still holds with this change.
   - In `wi-hours-removals`: IAM least privilege, the signed approve link (replay, expiry), SES receipt rules, retention, and what each Lambda logs.

A check is done when every item above that the diff can reach has a pass or a finding against it.

## Testing matches risk (owner, Dec 22)
- **Protected areas** keep heavy tests, with mutants: owner names and removals, privacy (what is requested, stored, counted or logged), shooting hours and season dates, deploys, workflows and AWS, and never losing a hunter's saved spots or saying "no public land" on missing data.
- **Everything else** (layout, colours, wording, icons, animation) gets one plain test or a before/after screenshot. Small display bugs that slip through are fixed forward.

## What blocks
- Round 1: any bug at 80% or more; any HIGH or CRITICAL silent failure; any broken protection at any level; a false sentence in `src/privacy.html`; a test gap on owner names, removals, shooting times or deploy safety that would let a real break pass.
- Everything else is a follow-up: list it, and the PR lands.
- **One re-review at most**, on the delta only: `git diff <reviewed sha>..<new head>` and the code those lines call. It blocks only on HIGH or CRITICAL in the delta or on a protection. After it, remaining findings are follow-ups and the fix goes forward on main (owner, Dec 10: few users, fix forward quickly). Dec 7-9: PRs 127, 130 and 155 went four or five rounds, mostly on MEDIUMs in code the previous round's fix had added.

## Verdict
One line per PR, naming the head reviewed. The merger lands only a head that still matches it:

`#<n> <head sha7> review: clear` or `#<n> <head sha7> review: blocked (<file:line>, <one line>)`

Add `sensitive: yes|no`. A PR without the author's `Self-review:` line goes back for it first.

## Self-review (authors, before the push)
Run the `code-review` skill at `medium` **once**, on the finished diff, wait for its findings, fix them, and go through item 2 yourself. Check the fixes yourself; don't run a second pass, because the independent review reads the same head next (owner, Dec 22: FT2 ran 13 passes over about 3 hours). Put `Self-review: code-review medium on <sha7>: <n> findings, <fixed / left: why>` in the PR body.
