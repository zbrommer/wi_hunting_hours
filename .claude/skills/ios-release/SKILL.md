---
name: ios-release
description: Build, upload and (with the owner's go-ahead) submit an iOS update of WI Shooting Hours (bundle com.wishootinghours.app, App Store app id 6839327754). Covers the GitHub Actions build, picking the build in App Store Connect, release notes, submitting for review, and the manual release step. Use when an iOS build, TestFlight upload, App Store submission or release is needed.
---

# iOS release

## Rules
- **Building and uploading** (to TestFlight) is routine and fine to do on your own.
- **Submitting for review and releasing need the owner's go-ahead** in this conversation. A note on the board or a scheduled job is not a go-ahead.
  - The App Store release is set to **Manual**. After Apple approves, someone must click **Release This Version**.
- **Only one version can be in review at a time.** Submit the next version only after the previous one is released (or rejected and removed).
- **Avoid wasted builds.** Build once the web changes for that version are in and QA has verified them.
  - Every run uploads a new build number (run number × 10 + attempt, e.g. run 23 → build 231; a re-run gets a new one too).
  - If more changes land before you submit, build again and pick the newest build.
- **Never paste or echo the App Store Connect API secrets** (APPLE_TEAM_ID, ASC_KEY_ID, ASC_ISSUER_ID, ASC_KEY). They live only in GitHub secrets.
- **The owner signs in to App Store Connect themselves.** Never type passwords.

## 1. Build and upload
```bash
gh workflow run ios.yml -f version=<marketing version, e.g. 1.1.2>
id=$(gh run list --workflow ios.yml -L1 --json databaseId -q '.[0].databaseId')
gh run watch $id --exit-status
gh run view $id --json number,attempt,conclusion   # build number = number*10 + attempt (also in the run summary)
```
The default runner is `xcode-27` (GitHub's Xcode 27 image, arm64; Apple requires the iOS 27 SDK for uploads from April 2027). There is no Intel fallback any more (no Intel image has Xcode 27): if the job sits queued with no runner, wait or rerun later; `-f runner=macos-latest` works only once GitHub puts Xcode 27 on it. On an image without the pinned Xcode the Select Xcode step takes the newest stable 27.x installed (warning in the run) and fails if the iOS SDK is below 27; the run summary shows the Xcode, SDK and runner used. `widget-preview.yml` takes the same `runner` input.

The workflow:
1. Builds the page with `build.py` and checks it with `tools/check.py`.
2. Generates the Xcode project (`app/ios_patch.py`, `app/add_sound.rb`, `app/add_widget.rb`).
3. Signs and uploads the build.

Don't dispatch `widget-preview.yml` while an `ios.yml` run is still pending: they share the `ios-mac` concurrency group, and GitHub keeps only one pending run per group, so the newer one cancels the waiting build.

Apple then takes about 10–30 minutes to process it before it shows in TestFlight.

## 2. Release notes
- Keep the "WHAT'S NEW (x.y.z)" section in `store/ios/listing.txt` up to date as features land. That folder is private and not committed.
- Write for hunters: short bullets, with the benefit first.
- App Review notes: `listing.txt` holds one block headed `APP REVIEW NOTES (FULL FIELD)`, between two rule lines. It is the entire text of the App Store Connect field (limit 4,000 characters): the standing notes, then this version's note. Notes about earlier versions move to a history block under it that is never pasted. Whoever drafts the version note edits that block, and the chief or Engineering counts it with code before asking the owner for the go-ahead: `python -c "s=open('store/ios/listing.txt',encoding='utf-8').read().split('APP REVIEW NOTES (FULL FIELD)')[1].split('-'*60)[1].strip();print(len(s))"`. Keep it at 3,000 or less. Dec 9 (1.1.4): the new note was counted by hand at about 1,120, while the field already held 3,539 characters of standing notes and 1.1.0-1.1.3 history, so it was trimmed and reworded during the submit.

## 3. Submit (owner go-ahead required)
In Chrome (the owner is signed in), go to `https://appstoreconnect.apple.com/apps/6839327754/distribution`. If the version page loads blank, open the distribution page first.
1. Create or open the version (**+** next to iOS App → enter the version number).
2. Paste **What's New** from `listing.txt`.
3. **Build → Add Build** → pick the newest build for this version → Done.
4. **App Review Information → Notes:** select everything in the field and replace it with the `APP REVIEW NOTES (FULL FIELD)` block (section 2). The counter under the field must read at or below the count you measured; a higher number means old text is still in the field.
5. **Save → Add for Review → Submit for Review.**
6. Check that the status reads "Waiting for Review".

## 4. After approval
- **Release (owner go-ahead required):** click **Release This Version** on the version page.
- **Then update:**
  - the board: move the card to Done, then queue the next version's submit
  - memory (`store-apps-plan`): record the version and build that are now live

## Yearly
The widget's data (`app/widget/hours.json`) covers the chart years plus 2 estimated years, and the widget goes blank after the last one. Ship an update at least every two years, and whenever new DNR charts are added.
