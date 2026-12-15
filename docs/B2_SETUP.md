# Backblaze B2 setup

1. Create a B2 account. The region is chosen at sign-up and cannot be changed later.
2. Create three **private** buckets for videos, thumbnails and webcam recordings. Names are global, so add a unique suffix. Leave Object Lock disabled.
3. Set the lifecycle of each bucket to **Keep only the last version of the file**. By default B2 keeps every version, so deleted files still use storage.
4. Create an application key with access to all buckets, **Read and Write**. The key is shown once.
5. Set these in `backend/.env` locally and in the Render dashboard:

   ```
   B2_KEY_ID=
   B2_APPLICATION_KEY=
   B2_ENDPOINT_URL=https://s3.<region>.backblazeb2.com
   B2_VIDEO_BUCKET=
   B2_THUMBNAIL_BUCKET=
   B2_WEBCAM_BUCKET=
   ```

   The emotion-analysis workflow also needs them as GitHub secrets (see `EMOTION_ANALYSIS.md`). Never pass them to the test workflows.
6. Add a CORS rule so browsers can upload. This needs the B2 CLI, run once per bucket and again whenever the frontend domain changes:

   ```
   b2 bucket update --cors-rules '[{"corsRuleName":"engage-app","allowedOrigins":["https://h3cker.onrender.com","http://localhost:3000"],"allowedOperations":["s3_put","s3_get","s3_head"],"allowedHeaders":["content-type","range"],"exposeHeaders":["ETag"],"maxAgeSeconds":3600}]' <bucket> allPrivate
   ```

## Removing old Azure rows

`python manage.py purge_legacy_media` shows how many videos and recordings still point at Azure. Add `--confirm` to delete them. Deleting a video also deletes its likes, views and history.
