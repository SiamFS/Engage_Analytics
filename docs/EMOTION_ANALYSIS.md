# Emotion analysis job

`.github/workflows/emotion-analysis.yml` runs `manage.py run_emotion_analysis` on GitHub Actions every day at 06:10 UTC (12:10 in Bangladesh). It first hides expired videos (`check_video_privacy`). Then it downloads new recordings from B2, makes their preview pictures, runs the open-source model `trpakov/vit-face-expression` on the GitHub machine, and writes the results to the production database. No Hugging Face account, token or credits are used.

## GitHub secrets

Repository → Settings → Secrets and variables → Actions:

`SECRET_KEY`, `DATABASE_URL`, `B2_KEY_ID`, `B2_APPLICATION_KEY`, `B2_ENDPOINT_URL`, `B2_VIDEO_BUCKET`, `B2_THUMBNAIL_BUCKET`, `B2_WEBCAM_BUCKET`

Only this workflow may use the B2 and database secrets. Never add them to the test workflows.

## "Run now" button

Render starts the job through the GitHub API. Create a fine-grained personal access token limited to this repository with **Actions: Read and write**, and set it on Render as `GITHUB_ANALYSIS_TOKEN`. Without it the button returns an error, but the daily job still runs.

The job can also be started from the repository's Actions tab. Manual runs always retry failed recordings; the daily run tries a failed recording up to three times.

## Notes

- GitHub disables scheduled workflows in public repositories after 60 days without activity. Re-enable it in the Actions tab.
- The repository is public, so job logs are public. Do not print viewer data or URLs.
- The chart counts every viewer once, however long they watched. Guesses below 40% are left out.
- A recording where no face was found is finished, not failed. The viewer gets a message about it.
- To run locally: `pip install -r requirements-analysis.txt`, then `python manage.py run_emotion_analysis`.
