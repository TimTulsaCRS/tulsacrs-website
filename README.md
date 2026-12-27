# tulsacrs.com

Simple homepage for Content Recovery Specialists of Tulsa: who we are, where to find us, one rotating job-site photo, and a plain list of recent scanner-reported fire calls. The header's contact button goes to the corporate Tulsa page.
The homepage runs from the Porkbun web root (`/`) without a build step, tracker, or external asset requests. This repo does not auto-deploy.

## Scanner feed

`tools/publish_fires.py` opens the scanner SQLite database read-only and uses one snapshot. It selects qualifying structure-fire calls whose last observation was at least 30 minutes ago, whether or not the scanner marked them posted. After filtering, a case-folded address with collapsed whitespace starts a repeat group at its first observation. Observations at most 24 hours after that anchor are part of the same group; the first observation beyond 24 hours starts a new group. Missing and blank addresses are never grouped. The publisher keeps up to five events, newest first by group start time.

The public JSON has only `updated_at`, the event times, and areas. The update time is the start of the newest recording with an analysis, not the time the file was published. The publisher reduces recognized street addresses to a street or a hundred block, and uses “Location not reported” for unrecognized shapes. The committed JSON is the empty, unavailable sentinel; never replace it in the repo with a live export.

The browser checks the feed on load and every five minutes, and displays times in Tulsa time (CST/CDT). After three hours without an update it shows “Updates paused.” Failed refreshes keep the last displayed calls and update time, but missing, invalid or too-far-future update times clear the display. These are scanner-reported calls, not confirmed fires; they may be incomplete and are not for emergencies. Call 911 in an emergency.

## Local checks

Use Python 3.10 or newer for the publisher. For a local export, **always use `--out`** and keep the result outside the checkout. The default database is `~/Projects/sds200-recorder/pipeline-data/pipeline.sqlite3`; `--db` overrides it. For example, with a synthetic fixture database:

```sh
scratch=$(mktemp -d)
python3 tools/publish_fires.py --db "/path/to/synthetic scanner.sqlite3" --out "$scratch/incidents.json"
```

`--out` alone never contacts FTP. `--upload`, or running without `--out`, writes only `incidents.json` to `/` over verified FTPS and compares a download to the uploaded bytes. The authorized job gets `PORKBUN_FTP_PASSWORD` from its environment; never place it in commands, logs or files in the repo. Do not run an upload as a local check.

```sh
$HOME/.hermes/hermes-agent/venv/bin/python -m pytest -q
```

Tests use synthetic SQLite rows and fake FTP. Browser tests need the installed Google Chrome and loopback HTTP; run them outside a sandbox that blocks local binding. The hero rotation test also needs Python `websockets` 15 (already in the above venv) for Chrome DevTools over loopback and takes about 19 seconds with Chrome's real clock. The named `test_live_database_feed` also checks the live scanner read-only if present, without printing feed contents. For manual homepage review, use a made-up feed and take full-page captures at 1440px and 390px with the empty photo manifest. Keep the feed and screenshots in scratch space; do not commit them.

For the approved SDLC v2 `/helloworld` package, the offline check entry point is:

```sh
python3 tools/check_offline.py
```

## Hello World release command

`tools/publish_helloworld.py` publishes only `SDLC_SOURCE/helloworld/index.html` to `/helloworld/index.html` over verified FTPS, then verifies the uploaded bytes and a fresh public `/helloworld` response. `PORKBUN_FTP_PASSWORD` must already be set in the environment; do not pass it on the command line.

```sh
SDLC_SOURCE=/path/to/approved/checkout python3 tools/publish_helloworld.py
```

The same command performs the first-release undo when `SDLC_SOURCE` is a valid checkout of this site without `helloworld/index.html`. Undo uses the release receipt in `~/.local/state/tulsacrs-website/helloworld-release.json`, removes only the owned `/helloworld/index.html`, removes `/helloworld` only if empty, and then requires fresh public 404 responses for both `/helloworld` and `/helloworld/`.

## Manual homepage deploy

After Tim confirms the contact address, the PR merges, and Tim approves the deploy, Modell manually uploads **only** `index.html`, `styles.css`, `fires.js`, `hero.js` and `photos/` to `/` by FTP. Check the homepage, its links, and that the existing fire feed still displays. **Do not upload the committed `incidents.json`**; it would overwrite the live feed. Leave `logo.png`, `fonts/`, `/privacy` and `/assets` untouched. `/assets` serves live email signatures; changes to existing assets require Tim’s written approval.

## Publisher activation (separate approval)

1. Install `tools/publish_fires.py` as `~/.hermes/scripts/publish_fires.py` on the scanner host. This does not activate publishing.
2. When activating the publisher, the authorized operator runs it once and checks that the public `incidents.json` shows a current update time.
3. After Tim approves, enable a no-agent Hermes job to run the installed publisher every 15 minutes and confirm that `updated_at` advances.

The homepage deploy neither activates nor changes the publisher or its schedule.

Never deploy `tools/`, `tests/`, `docs/`, repository metadata, the scanner database, recordings, transcripts, scratch files, caches, screenshots or photo originals. Do not copy the scanner’s exact addresses or internal links into the site, repository or PR. No step here changes the scanner or its other jobs.

## Approved job-site photos

The homepage ships with an empty `photos/hero.json`, so it shows a branded panel. To add a photo with Tim’s approval:

1. Export a WebP derivative around 1600 × 1200 pixels. Keep the subject in the center so it fits both the wide 3:1 desktop crop and the 4:3 phone crop.
2. Remove customer identifiers, addresses, labels and other private details from the pixels. Strip EXIF, GPS and other private metadata. Verify the export and keep originals and private links out of the repo.
3. Place the derivative directly in `photos/` under a simple `.webp` filename (no subfolders). Add an entry in `photos/hero.json` in the desired display order, for example `{"src":"photos/packing-team.webp","alt":"CRS team wrapping a chair for packout"}`. Use nonblank alt text describing what the photo shows.
4. Check the crop on desktop and mobile. Include only the approved derivatives and updated manifest in the asset change.
