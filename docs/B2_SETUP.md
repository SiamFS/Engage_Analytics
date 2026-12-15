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

7. Remove the parts of abandoned uploads after one day. They are not listed as files but still use storage:

   ```
   b2 bucket update --lifecycle-rule '{"fileNamePrefix":"","daysFromHidingToDeleting":1,"daysFromUploadingToHiding":null,"daysFromStartingToCancelingUnfinishedLargeFiles":1}' <bucket> allPrivate
   ```

## How videos are uploaded and watched

1. `POST /api/upload-video/` saves the video as `pending`, so only its uploader and admins can see it, and returns the upload links.
2. A video of 20 MB or less goes to B2 in one `PUT`. A larger one, up to 100 MB, is cut into 10 MB parts:
   - `POST /api/videos/<id>/upload/start/` opens the upload.
   - `.../upload/parts/` returns a link for each requested part number.
   - The browser sends three parts at a time straight to B2 and retries only the parts that fail.
3. `POST /api/videos/<id>/upload/complete/` checks the file. For parts, the backend asks B2 what has arrived, answers `409` with the missing numbers, or joins them. The video then becomes `completed` and visible.
4. `.../upload/abort/` removes the parts of an unfinished upload.

Upload links last 1 hour. The database stores the plain object address and each response signs a new view link: 3 hours for videos and thumbnails, 15 minutes for webcam recordings.

Deploy the backend and frontend together. An old page never calls `complete`, so its uploads stay hidden. The admin video list marks them "Upload not finished".

## Removing old Azure rows

`python manage.py purge_legacy_media` shows how many videos and recordings still point at Azure. Add `--confirm` to delete them. Deleting a video also deletes its likes, views and history.
