# Emotion analysis job

`.github/workflows/emotion-analysis.yml` runs `manage.py run_emotion_analysis` on GitHub Actions. It starts from the "Run analysis now" button or the repository's Actions tab. It first updates expired videos (`check_video_privacy`). Then it downloads new recordings from B2, makes their preview pictures, runs the open-source model on the GitHub machine, and writes the results to the production database. No Hugging Face account, token or credits are used.

The daily run is a second file, `.github/workflows/emotion-daily.yml` (06:10 UTC, 12:10 in Bangladesh). It only calls the first file. An admin turns it on or off under **Settings > Automatic jobs**; the switch enables or disables that workflow on GitHub, so GitHub's Actions tab always shows the same state. GitHub enables a new schedule by itself, so after the first merge it has to be turned off once.

Pictures per second, the most pictures per recording and how sure the model must be are also on the Settings page. They are read from the database during each run.

## The model

The model is `trpakov/vit-face-expression` (Apache 2.0). Our own copy is in the GitHub Release `emotion-model-v1`. The job downloads it from there and uses Hugging Face only as a backup. `api/services/emotion_model_files.py` holds the fingerprint (SHA-256) of each file, and a file that does not match is never used.

Each run also checks whether the author published a new version and tells admins once. The model is never switched automatically, because a new one can give different scores. To switch: test it, publish the files in a new release, then change the revision, release tag and fingerprints in `emotion_model_files.py`.

## What is saved between runs

The GitHub cache keeps the model, the system libraries and the installed Python packages. Results and recordings are never cached. A new copy is made when `requirements*.txt`, the model fingerprints, the Python version or the GitHub machine version change. GitHub deletes a copy that no run used for 7 days; the next run then installs everything again.

## GitHub secrets

Repository → Settings → Secrets and variables → Actions:

`SECRET_KEY`, `DATABASE_URL`, `B2_KEY_ID`, `B2_APPLICATION_KEY`, `B2_ENDPOINT_URL`, `B2_VIDEO_BUCKET`, `B2_THUMBNAIL_BUCKET`, `B2_WEBCAM_BUCKET`

Only this workflow may use the B2 and database secrets. Never add them to the test workflows.

## "Run now" button

Render starts the job through the GitHub API. Create a fine-grained personal access token limited to this repository with **Actions: Read and write**, and set it on Render as `GITHUB_ANALYSIS_TOKEN`. Without it the button returns an error.

Each run from the button covers the selected video. A run from the Actions tab with an empty video number covers all videos. Both retry failed recordings.

## Notes

- The repository is public, so job logs are public. Do not print viewer data or URLs.
- The chart counts every viewer once, however long they watched. Guesses below 40% are left out.
- A recording where no face was found is finished, not failed. The viewer gets a message about it.
- To run locally: `pip install -r requirements-analysis.txt`, then `python manage.py run_emotion_analysis`.
