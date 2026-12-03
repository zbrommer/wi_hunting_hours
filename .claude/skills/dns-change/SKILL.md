---
name: dns-change
description: Plan, check and verify a DNS change for wishootinghours.com at Dynadot (ACM validation CNAMEs, the CloudFront switch and rollback, SES/DKIM/DMARC, CAA). DNS changes are the owner's; this skill prepares the exact records, catches CAA and conflict problems before they bite, gives UI tips if the owner has asked the chief to drive the Dynadot page, and verifies with read-only lookups. Use before and after any DNS record change, certificate validation, or the hosting cutover.
---

# DNS change (Dynadot)

## Rules
- **Changing records is owner-only** (company rules: never change Dynadot on your own). The chief may click through the Dynadot page only when the owner has said so in this conversation, for this exact change list. Agents only prepare and verify.
- Never paste Dynadot passwords, API keys or 2FA codes anywhere. Don't use the Dynadot API or MCP servers: a Dynadot API key can also register, transfer and renew domains, so it is far more access than DNS needs.
- One change list per session, written down before anyone touches the page. That way rollback is just the "before" column.

## 1. Snapshot the current records (read-only)
Windows `nslookup` can't query CAA, and in the agent sandbox hostname DoH endpoints (dns.google, cloudflare-dns.com) don't resolve. Use Cloudflare DoH by IP:
```bash
q(){ curl -sS -m 10 -H 'accept: application/dns-json' "https://1.1.1.1/dns-query?name=$1&type=$2" \
  | python -c 'import sys,json;print(sys.argv[1],sys.argv[2],[a["data"] for a in json.load(sys.stdin).get("Answer",[])])' "$1" "$2"; }
for n in wishootinghours.com www.wishootinghours.com; do for t in A AAAA CNAME CAA MX TXT; do q $n $t; done; done
q _dmarc.wishootinghours.com TXT
```
Expected now (Dec 3, before the cutover):

| Name | Type | Value |
|---|---|---|
| apex | A ×4 | 185.199.108–111.153 (GitHub Pages) |
| www | A ×4 | the same (it was a CNAME to `zbrommer.github.io`, see CAA below) |
| apex | MX 10 | `inbound-smtp.us-east-1.amazonaws.com` (SES inbound: removals@, support@) |
| apex | TXT | `google-site-verification=…` |
| `_dmarc` | TXT | `v=DMARC1; p=none;` |
| 3 × `…._domainkey` | CNAME | SES DKIM (names from the removals stack `make outputs`) |
| apex | CAA | none |

Never remove MX, DKIM, `_dmarc` or the Google TXT as a side effect. They carry removals@ mail and Search Console.

## 2. Pre-flight checks for the new records
- **CAA follows CNAMEs.** A name that CNAMEs to a host with its own CAA inherits that host's CAA set. `zbrommer.github.io` publishes CAA allowing only digicert, letsencrypt and sectigo, so ACM (Amazon) got `CAA_ERROR` for www on the first `wi-site` deploy (H1, Dec 3). Before requesting a certificate, run `q <target> CAA` on every CNAME target in the cert's names. The result must be empty or include `amazon.com` / `amazontrust.com` / `awstrust.com` / `amazonaws.com`. `dxxxx.cloudfront.net` itself has none (fine).
- **ANAME at the apex** (Dynadot's alias) can't coexist with A / AAAA / forwarding in the Domain Record section. Remove the 4 A records in the same save.
- **ACM validation CNAMEs** (`_xxxx.wishootinghours.com` → `_yyyy.acm-validations.aws.`) must be copied exactly, with the trailing label. Dynadot appends the domain to the host field, so enter only `_xxxx`, not the full name. Check afterwards with `q _xxxx.wishootinghours.com CNAME`.
- TTL: lower the records you will switch to the minimum a day before (the cutover plan uses 300 s). Note the old TTLs in the change list.

## 3. If the chief drives the Dynadot page (owner said so)
- The record-type dropdown is an Ant Design select. Clicking by option offset picked TXT / CNAME instead of A on Dec 3. Instead, focus the select, type the type name (e.g. `A`), press Enter, then read the chosen value back from the DOM before saving.
- Screenshots of the page time out often. Verify through JS reads of the form (every row's type, host, value, TTL) and paste that table into the report, not a screenshot.
- Save once, after all rows match the change list. Then reload the page and read the rows again.

## 4. Verify (read-only, after the save)
- `q` each changed name from step 1, plus `nslookup <name> 8.8.8.8`. Dynadot usually serves new records within minutes. Resolvers keep the old TTL.
- Site switch: `curl -sI https://wishootinghours.com/ | grep -iE 'via|x-cache|server'` shows CloudFront. `curl -sI https://www.wishootinghours.com/x?y=1` → 301 to the apex with the path and query. `curl -sI https://wishootinghours.com/.well-known/assetlinks.json` → 200 `application/json`, no redirect.
- Mail: `q wishootinghours.com MX` unchanged. The removals digest still arrives (owner).
- Certificate: `aws acm describe-certificate` (owner's read-only session) → `ISSUED`, or the stack event that waits on it moves on.

## 5. Rollback
- Put the "before" column back (for the hosting cutover: apex A ×4 `185.199.108–111.153`, www the same, ANAME removed). With TTL 300 it's live again in about 5 minutes.
- Report: change list, before/after lookups, time of save, rollback values.
