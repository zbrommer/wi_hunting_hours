---
name: aws-pipeline
description: Read the state of the wi-removals CodePipeline and the wi-removals / wi-site CloudFormation stacks, decide whether a waiting Site approval should be approved or rejected, and recover from a failed or rolled-back stack. Agents only read and recommend; approvals, deploys and deletes are the owner's. Use after any push to wi-hours-removals main, when a pipeline or stack looks stuck, or before asking the owner to approve.
---

# AWS pipeline and stacks

## Rules
- Agents use **read-only** calls in the owner's CLI session: `get-*`, `list-*`, `describe-*`. Never `put-approval-result`, `start-pipeline-execution`, `cloudformation deploy` / `delete-stack` / `continue-update-rollback`, `s3 rb`, IAM or trust edits. Those go to the owner as exact commands under `EXCEPTIONS:`.
- Mask 12-digit account IDs in anything you write (`sed -E 's/[0-9]{12}/<acct>/g'`).
- Region is `us-east-1` for everything here.

## What a push to wi-hours-removals main does
`Source → UpdatePipeline (SelfUpdate) → Build (go test, govulncheck, package) → Deploy (wi-removals stack, no approval) → Site (ApproveSite manual approval → DeploySite = wi-site stack)`.
- **The removals stack deploys on every push with no approval.** A merge there is a production change to the removals Lambdas.
- **Every push stops at ApproveSite**, even when `site.yaml` didn't change. An unanswered approval times out after 7 days. It's harmless, but it holds the Site stage.

## 1. Read the state
```bash
aws codepipeline get-pipeline-state --name wi-removals-pipeline \
  --query 'stageStates[].{stage:stageName,status:latestExecution.status,exec:latestExecution.pipelineExecutionId,actions:actionStates[].{a:actionName,s:latestExecution.status,t:latestExecution.lastStatusChange}}'
aws codepipeline list-pipeline-executions --pipeline-name wi-removals-pipeline --max-items 5 \
  --query 'pipelineExecutionSummaries[].{id:pipelineExecutionId,status:status,start:startTime,rev:sourceRevisions[0].revisionId}'
aws cloudformation describe-stacks --query 'Stacks[?starts_with(StackName,`wi-`)].{n:StackName,s:StackStatus,t:LastUpdatedTime}'
```
If the pipeline name differs, use `aws codepipeline list-pipelines` and read the name.

## 2. Approve or reject a waiting Site approval (recommendation for the owner)
1. Find the execution waiting at ApproveSite and its source commit (`rev` above).
2. In `C:\Users\Zach\IdeaProjects\wi-hours-removals`: `git diff --name-only <last deployed site commit> <rev> -- site.yaml`. The last deployed commit is the newest execution where DeploySite `Succeeded`.
3. Recommend:
   - **Reject** when `site.yaml` is unchanged.
   - **Approve** only when the waiting execution's `rev` is the newest commit with the wanted `site.yaml`. CodePipeline deploys the template from *that execution's* source. An older execution held at the gate would deploy an older `site.yaml`, so reject it and let the newest one reach the gate.
   - Also check: `make lint` passed for that commit, and the change matches what the brief or card said.
4. Give the owner one line: `Approve|Reject wi-removals-pipeline ApproveSite, execution <id>, commit <short sha>: <why>`, plus the console path (CodePipeline → wi-removals-pipeline → Site → Review).

## 3. A stack failed
- Read the first failure, not the last: `aws cloudformation describe-stack-events --stack-name <s> --max-items 60 --query 'StackEvents[?contains(ResourceStatus,`FAILED`)].[Timestamp,LogicalResourceId,ResourceStatusReason]'`.
- Known causes:
  - **ACM `CAA_ERROR`**: a CNAME target's CAA set excludes Amazon (www → `zbrommer.github.io`, Dec 3). Fix the DNS first with the `dns-change` skill.
  - **Certificate pending > 72 h**: the validation CNAMEs weren't added or are wrong. Check them with the `dns-change` skill.
  - **"already exists" on a re-create**: a resource with a fixed name and `DeletionPolicy: Retain` survived the rollback (the `wi-site-<acct>` bucket on Dec 3). The owner must delete or import the empty leftover (`aws s3api list-object-versions` first: it must be empty) before retrying. **Design rule for new templates:** use `DeletionPolicy: RetainExceptOnCreate` on fixed-name buckets and tables, so a failed first create cleans up after itself while later deletes still retain.
  - A stack in `ROLLBACK_COMPLETE` can't be updated. Only delete + re-create works, which is owner-only.
- Report: stack, status, first failure reason, the fix, and who does it.

## 4. Report format
`pipeline: <stage> <status> (exec <id>, commit <sha>) | wi-removals <status> | wi-site <status> | waiting approval: yes/no → recommend approve/reject because …`
