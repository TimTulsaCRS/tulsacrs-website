# tulsacrs.com

Static marketing site for Content Recovery Specialists of Tulsa.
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
/Users/timodell/.hermes/hermes-agent/venv/bin/python -m pytest -q
```

Tests use synthetic SQLite rows and fake FTP. Browser tests need the installed Google Chrome and loopback HTTP; run them outside a sandbox that blocks local binding. The named `test_live_database_feed` also checks the live scanner read-only if present, without printing feed contents. For the approved manual review, keep the feed and screenshots in scratch space, and share only the count, newest event time and feed update time in the PR. Review full-page captures at 1440px and 390px; do not commit them.

## Activation and approvals

1. Install `tools/publish_fires.py` as `~/.hermes/scripts/publish_fires.py` on the scanner host. This does not activate publishing.
2. Wait for the PR to merge. Then, with Tim’s approval, Modell manually deploys **only** `index.html`, `styles.css`, `fires.js`, `fonts/` and the empty `incidents.json` to `/`. Check the homepage and its links. Leave the existing `logo.png`, `/privacy` and `/assets` untouched. `/assets` serves live email signatures; changes to existing assets require Tim’s written approval.
3. Immediately after deployment, the authorized operator runs the installed publisher once and checks that the public `incidents.json` shows a current update time.
4. After Tim approves, enable a no-agent Hermes job to run the installed publisher every 15 minutes and confirm that `updated_at` advances.

Never deploy `tools/`, `tests/`, `docs/`, repository metadata, the scanner database, recordings, transcripts, scratch files, caches, screenshots or photo originals. Do not copy the scanner’s exact addresses or internal links into the site, repository or PR. No step here changes the scanner or its other jobs.

## Approved job-site photos

The six `data-photo` panels are CSS placeholders and load no images today. These are suggested dimensions for the public derivatives; crop to the listed aspect ratios with the subject away from the edges.

| Panel | Filename | Export and crop |
| --- | --- | --- |
| `hero` | `hero.webp` | 1600 × 1200, 4:3 wide scene; keep the subject in the central 8:5 for the shallower mobile crop |
| `about` | `about.webp` | 1280 × 800, 8:5 horizontal view of the local team or work area |
| `packout` | `packout.webp` | 800 × 600, 4:3 crop centered on the packout work |
| `cleaning` | `cleaning.webp` | 800 × 600, 4:3 crop centered on the cleaning work |
| `storage` | `storage.webp` | 800 × 600, 4:3 crop centered on the storage area |
| `packback` | `packback.webp` | 800 × 600, 4:3 crop centered on the return work |

With Tim’s approval, crop/redact customer identifiers, addresses, labels and other private details from the pixels, and export a new WebP without EXIF, GPS or other private metadata. Verify the derivative before adding it. Keep originals and private links out of the repository. In a separate approved asset change, stage only the approved derivatives in a new `photos/` directory, replace the fallback contents of each matching panel with a local `<img>` with descriptive alt text and intrinsic dimensions, and check the crop on desktop and mobile. Update the deployment allowlist separately; do not put the photos under `assets/` or change `logo.png` or `/privacy`.
