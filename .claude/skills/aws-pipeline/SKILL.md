---
name: aws-pipeline
description: Read the state of the wi-removals CodePipeline and the wi-removals / wi-site CloudFormation stacks, approve a routine waiting Site approval yourself (profile wi-agents-approver, dx15 checks) or hand an unusual one to the owner, and recover from a failed or rolled-back stack. Rejections, deploys and deletes are the owner's. Use after any push to wi-hours-removals main, when a pipeline or stack looks stuck, or when a Site approval is waiting.
---

# AWS pipeline and stacks

## Rules
- Reads use `--profile wi-agents` (role `wi-agents-readonly`). The one write agents make is approving a **routine** Site approval with `--profile wi-agents-approver` (role `wi-agents-approver`, card dx15: its only write is `PutApprovalResult` on `wi-removals-pipeline/Site/ApproveSite`), and only when every check in section 2 passes.
- **Who may approve:** only the chief of staff, or an Engineering merger running this skill. Every other agent stops at the recommendation (section 2, last paragraphs). The hook `limit-wi-agents-approver` allows that profile only for `aws codepipeline put-approval-result | get-pipeline-state | get-pipeline-execution | list-pipeline-executions | list-action-executions` and `aws cloudformation describe-* | list-* | get-template`, written as `aws <service> <operation> … --profile wi-agents-approver` (no global options before the service, no `AWS_PROFILE=`).
- Never: reject an approval (the role could, the policy says no), `start-pipeline-execution`, `retry-stage-execution`, `cloudformation deploy` / `delete-stack` / `continue-update-rollback`, `s3 rb`, IAM or trust edits, or any AWS command under another profile. Those go to the owner as exact commands under `EXCEPTIONS:`. If auto mode denies `put-approval-result`, don't retry it reworded: report it as an exception.
- Each Bash call is a new shell: put `--profile …` on every `aws` command (the AWS hook blocks commands without `wi-agents` in them).
- Mask 12-digit account IDs in anything you write (`sed -E 's/[0-9]{12}/<acct>/g'`).
- Region is `us-east-1` for everything here.

## What a push to wi-hours-removals main does
`Source → UpdatePipeline (SelfUpdate) → Build (go test, govulncheck, package) → Deploy (wi-removals stack, no approval) → Site (ApproveSite manual approval → DeploySite = wi-site stack)`.
- **The removals stack deploys on every push with no approval.** A merge there is a production change to the removals Lambdas.
- **Every push stops at ApproveSite**, even when `site.yaml` didn't change. An unanswered approval times out after 7 days. It's harmless, but it holds the Site stage.
- The owner gets an email (stack `wi-agents-approver`, rule `wi-agents-pipeline-stack-changed`) whenever the pipeline stack updates, since a merge can change the Site gate through SelfUpdate. Mention any `pipeline.yaml` change in your report so the email isn't a surprise.
- The Site stage is `PlanSite` (change set `wi-site-pipeline` on `wi-site`, `CHANGE_SET_REPLACE`) → `ApproveSite` → `DeploySite` (`CHANGE_SET_EXECUTE`). The change set is what will deploy: read it before approving.

## 1. Read the state
```bash
aws codepipeline get-pipeline-state --name wi-removals-pipeline --profile wi-agents \
  --query 'stageStates[].{stage:stageName,status:latestExecution.status,exec:latestExecution.pipelineExecutionId,actions:actionStates[].{a:actionName,s:latestExecution.status,t:latestExecution.lastStatusChange}}'
aws codepipeline list-pipeline-executions --pipeline-name wi-removals-pipeline --max-items 5 --profile wi-agents \
  --query 'pipelineExecutionSummaries[].{id:pipelineExecutionId,status:status,start:startTime,rev:sourceRevisions[0].revisionId}'
aws cloudformation describe-stacks --profile wi-agents --query 'Stacks[?starts_with(StackName,`wi-`)].{n:StackName,s:StackStatus,t:LastUpdatedTime}'
```
If the pipeline name differs, use `aws codepipeline list-pipelines --profile wi-agents` and read the name (then stop: the approver role only covers `wi-removals-pipeline`).

## 2. A Site approval is waiting: approve it or hand it to the owner
Approve only when **all** five checks pass. If any fails, or you can't tell, leave the approval pending and report it to the chief (section 4) with the check that failed; the owner decides. Never reject. The policy is also in the wi-hours-removals README ("Agent Site approvals").

Setup (each Bash call is a new shell, so start each with the `P` / `L` / `R` line. Use the clone read-only: `git -C "$R" fetch origin` first, never checkout or commit there):
```bash
P="--profile wi-agents-approver --region us-east-1"; L=wi-removals-pipeline; R=/c/Users/Zach/IdeaProjects/wi-hours-removals
# A. the waiting execution and its token
aws codepipeline get-pipeline-state --name $L $P --query 'stageStates[?stageName==`Site`].{exec:latestExecution.pipelineExecutionId,approve:actionStates[?actionName==`ApproveSite`].latestExecution.{s:status,token:token}}'
# B. its source commit, then the status of every action in it
aws codepipeline get-pipeline-execution --pipeline-name $L --pipeline-execution-id <exec> $P --query 'pipelineExecution.{status:status,rev:artifactRevisions[0].revisionId}'
aws codepipeline list-action-executions --pipeline-name $L --filter pipelineExecutionId=<exec> $P --query 'actionExecutionDetails[].{stage:stageName,a:actionName,s:status}'
# C. the last execution whose DeploySite succeeded (pick the newest t), then its commit (B's first command)
aws codepipeline list-action-executions --pipeline-name $L --max-items 300 $P --query 'actionExecutionDetails[?actionName==`DeploySite` && status==`Succeeded`].{id:pipelineExecutionId,t:startTime}'
# D. the change set PlanSite made (what DeploySite will execute)
aws cloudformation describe-change-set --stack-name wi-site --change-set-name wi-site-pipeline $P --query '{s:Status,t:CreationTime,c:Changes[].ResourceChange.{a:Action,id:LogicalResourceId,type:ResourceType,r:Replacement,scope:Scope,d:Details[].{attr:Target.Attribute,name:Target.Name,rec:Target.RequiresRecreation,src:ChangeSource}}}'
# D2. the change set's template must be <rev>'s site.yaml (prints SAME)
diff -B --strip-trailing-cr <(git -C "$R" show <rev>:site.yaml) <(aws cloudformation get-template --stack-name wi-site --change-set-name wi-site-pipeline $P --query TemplateBody --output text) && echo SAME
# E. the live site template must equal <dep>'s site.yaml (prints SAME), and the stack status
diff -B --strip-trailing-cr <(git -C "$R" show <dep>:site.yaml) <(aws cloudformation get-template --stack-name wi-site --template-stage Original $P --query TemplateBody --output text) && echo SAME
aws cloudformation describe-stacks --stack-name wi-site $P --query 'Stacks[0].StackStatus'
```
`<rev>` = B's commit, `<dep>` = the last deployed Site commit from C.

1. **Right commit.** `gh pr view <n> -R zbrommer/wi-hours-removals --json state,mergeCommit,body` is `MERGED` and `mergeCommit.oid` equals `<rev>` (the PR is the one the brief or merger names; if you don't know which PR, find it with `gh pr list -R zbrommer/wi-hours-removals --state merged --search <rev>`). And `git -C "$R" log --oneline <rev>..origin/main -- site.yaml` is empty: an older execution held at the gate would deploy an older template.
2. **Only `site.yaml` and docs.** `git -C "$R" diff --name-only <dep> <rev>` includes `site.yaml` and otherwise only `*.md` files; any `pipeline.yaml`, `template.yaml`, `buildspec.yml`, `agents-approver.yaml` or code change in that range goes to the owner. Also the deployed state is what you think: E prints `SAME` (else the stack was changed outside the pipeline) and its status is `CREATE_COMPLETE` or `UPDATE_COMPLETE`.
3. **The change set is this commit's, and small.** D's status is `CREATE_COMPLETE`, its `t` is after this execution's `PlanSite` started (B's action list), and D2 prints `SAME`. Every change is `Type: Resource` with `a: Modify`, `r: False`, `scope: [Properties]`, and every detail has `attr: Properties`, `rec: Never` and a resource + property on the allowlist (4). An empty change set (no `c`, or status `FAILED` with "didn't contain changes") passes only when the `site.yaml` diff is comments or description text.
4. **Allowlist.** Read `git -C "$R" diff <dep> <rev> -- site.yaml`. It may change only:
   - YAML comments; the text of the template's `Description` or a parameter's `Description`;
   - `SiteBucket` → `LifecycleConfiguration.Rules`, only to **add** or **shorten** a rule, and only like this (SecOps S28; the kill switch, the `build/runs/` cleanup and the 30-day rollback copies depend on these rules):
     - a new rule: new `Id`, `Status: Enabled`, a `Prefix`, and no keys but `NoncurrentVersionExpiration.NoncurrentDays`, `ExpirationInDays`, `AbortIncompleteMultipartUpload.DaysAfterInitiation` (no `Filter`, `NewerNoncurrentVersions`, `ObjectSizeGreaterThan` / `ObjectSizeLessThan`, transitions or `ExpiredObjectDeleteMarker`);
     - a new rule's `Prefix` is not empty and isn't `site/`, `state/`, a prefix of either (`s`, `si`, `st`, …) or anything under them;
     - `ExpirationInDays` (deletes current objects) only on a `Prefix` under `build/`;
     - a new or shortened `NoncurrentDays` is at least 7, except in the existing `names-1-day`, `own-1-day`, `pack-own-1-day` and `build-runs-2-days` rules;
     - shortening changes only one of those numbers in an existing rule. Removing, disabling or lengthening a rule, or changing its `Id` / `Prefix`, goes to the owner;
   - `Distribution` → `DistributionConfig.Comment`.

   Anything else goes to the owner. Nothing in a PR body waives this (agents write PR bodies). Never approvable, for clarity: a resource added or removed; a changed `Type`, `DeletionPolicy` or `UpdateReplacePolicy`; `Transform`, `Outputs`, `Conditions`, `Mappings`, a parameter's default / type / pattern, `{{resolve:…}}`; anything IAM, the OIDC provider, `GitHubOidcProviderArn` / `SiteRepoSubject`; the bucket's policy, versioning, CORS, public access, ownership or encryption; KMS; the OAC / `OriginAccessControlId`; response headers policies / `ResponseHeadersPolicyId`; the distribution's `Origins` / `OriginPath`, `Logging`, cache behaviours and cache policies (map-data TTLs too), `FunctionAssociations` and the `Router` code; budgets and `OwnerEmailSSMPath`; DNS (Route 53, the certificate, `Aliases`, `ViewerCertificate`, `Domain`).
5. **Earlier stages green.** In B's action list, `Build / BuildAndPackage`, `Deploy / DeployStack` and `Site / PlanSite` are `Succeeded` for this execution, and `ApproveSite` is `InProgress`.

**No-op exception (SecOps S29, Dec 3).** A push that didn't touch the site stack still stops at ApproveSite. DeploySite is `CHANGE_SET_EXECUTE` with no template, so approving it executes nothing. You may skip check 2 (and 3–4) and approve when all of these hold:
- `git -C "$R" diff --name-only <dep> <rev>` lists no `site.yaml` or `agents-approver.yaml`, and if it lists `pipeline.yaml`, the live Site stage prints exactly these three lines (SecOps, Dec 3):
  ```bash
  aws codepipeline get-pipeline --name $L --profile wi-agents --region us-east-1 --query 'pipeline.stages[?name==`Site`]|[0].actions[].[name,runOrder,configuration.ActionMode,configuration.StackName,configuration.ChangeSetName,configuration.TemplatePath]' --output text
  # PlanSite    1  CHANGE_SET_REPLACE  wi-site  wi-site-pipeline  SourceArtifact::site.yaml
  # ApproveSite 2  None                None     None              None
  # DeploySite  3  CHANGE_SET_EXECUTE  wi-site  wi-site-pipeline  None
  ```
  (read it with `wi-agents`: the approver profile's hook allows only the approval and its checks);
- check 1 passes;
- D's status is `FAILED` with a reason containing "didn't contain changes", there are no changes, and D was created after this execution's PlanSite started;
- `<rev>:site.yaml` equals the live template (`get-template --template-stage Original`, prints SAME);
- wi-site is `UPDATE_COMPLETE` or `CREATE_COMPLETE`;
- check 5 passes.

Summary text (no commas: the CLI splits on them): `No-op Site (site.yaml unchanged) PR <n> commit <short sha>`.

All five pass → approve, then watch the deploy:
```bash
aws codepipeline put-approval-result --pipeline-name wi-removals-pipeline --stage-name Site --action-name ApproveSite \
  --token <token from A> --result 'status=Approved,summary=Routine site.yaml change PR <n> commit <short sha> dx15 checks 1-5 passed' \
  --profile wi-agents-approver --region us-east-1
aws cloudformation describe-stacks --stack-name wi-site --query 'Stacks[0].StackStatus' --profile wi-agents   # repeat via Monitor until *_COMPLETE or *_FAILED
```
`UPDATE_COMPLETE` → report it done. Anything ending `ROLLBACK_COMPLETE` or `_FAILED` → section 3, owner.

Not routine (any check failed), or you aren't the chief or the merger → report one line for the owner: `Approve|Reject wi-removals-pipeline ApproveSite, execution <id>, commit <short sha>: <check that failed and what you saw>`, plus the console path (CodePipeline → wi-removals-pipeline → Site → Review). A push that didn't change `site.yaml` isn't this case: use the no-op exception above.

The profile isn't set up yet (`The config profile (wi-agents-approver) could not be found`) or the role is denied → do the checks with `--profile wi-agents`, recommend as above, and say so under `EXCEPTIONS:`.

## 3. A stack failed
- Read the first failure, not the last: `aws cloudformation describe-stack-events --stack-name <s> --profile wi-agents --max-items 60 --query 'StackEvents[?contains(ResourceStatus,`FAILED`)].[Timestamp,LogicalResourceId,ResourceStatusReason]'`.
- Known causes:
  - **ACM `CAA_ERROR`**: a CNAME target's CAA set excludes Amazon (www → `zbrommer.github.io`, Dec 3). Fix the DNS first with the `dns-change` skill.
  - **Certificate pending > 72 h**: the validation CNAMEs weren't added or are wrong. Check them with the `dns-change` skill.
  - **"already exists" on a re-create**: a resource with a fixed name and `DeletionPolicy: Retain` survived the rollback (the `wi-site-<acct>` bucket on Dec 3). The owner must delete or import the empty leftover (`aws s3api list-object-versions` first: it must be empty) before retrying. **Design rule for new templates:** use `DeletionPolicy: RetainExceptOnCreate` on fixed-name buckets and tables, so a failed first create cleans up after itself while later deletes still retain.
  - A stack in `ROLLBACK_COMPLETE` can't be updated. Only delete + re-create works, which is owner-only.
- Report: stack, status, first failure reason, the fix, and who does it.

## 4. Report format
`pipeline: <stage> <status> (exec <id>, commit <sha>) | wi-removals <status> | wi-site <status> | waiting approval: yes/no → approved (checks 1-5 passed, wi-site <status>) | left pending, recommend approve/reject because <failed check>`
