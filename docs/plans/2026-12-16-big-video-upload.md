# Fresh Links and Big Video Upload Implementation Plan


**Goal:** Videos stay watchable through short-lived links, and large videos upload in numbered parts that can be retried one at a time.

**Architecture:** The database remembers the file, not a link. The backend signs a new view link for each response. For files over 20 MB the backend opens a multipart upload on B2 and signs one link per part; the browser sends parts straight to B2; the backend checks and joins them. No video bytes pass through Render.

**Tech Stack:** Django + DRF, boto3 (S3 API on B2), React, Vitest, pytest.

**Spec:** Conversation decisions, 2026-12-16 (3 h video links, 15 min recording links, 1 h upload links).

## Global Constraints

- View links: ad videos and their thumbnails 3 h, reused for 1 h. Webcam recordings and their thumbnails 15 min, never reused.
- Upload links: 1 h. Part size 10 MB. Files of 20 MB or less use the existing single `PUT`.
- Maximum video size: 100 MB (was 500 MB), one constant on each side.
- No Celery, Redis or extra server.
- Existing response keys of `upload-video/` do not change. Webcam recordings keep the single `PUT`.
- Only the uploader or an admin may call the upload endpoints. The client never sends a bucket, key or upload id.

## Facts checked on the real B2 bucket

| Check | Result |
|---|---|
| Parts sent out of order, or the same part sent twice | Accepted |
| Part larger than its signed size | Rejected, 403 |
| Browser from h3cker.onrender.com may send parts | Allowed |
| Server can list received parts and their sizes | Yes |
| Completing twice | Second call fails with `NoSuchUpload` |
| Seeking in the joined file | Works (206) |
| Speed from this PC | 5 MB in 2.7 s |

## Review Focus

1. `complete` succeeds but its response is lost: the retry returns success, not an error.
2. A part link expires during a slow upload: the browser requests a new link and continues.
3. Internet drops at part 7 of 10: "Try again" sends only the missing parts.
4. Company A calls the endpoints for company B's video: 403.
5. B2 free limit reached: a clear message, and the video stays hidden.

---

### Task 1: Fresh view links

**Files:** modify `backend/api/services/storage_service.py`, `serializers.py`, `views.py` (recordings view), `backend/settings.py`. Tests already written: `test_fresh_links.py`, `test_storage_service.py`.

**Interfaces:** `StorageService.video_view_url(url) -> url`, `StorageService.recording_view_url(url) -> url`. Both return the input unchanged when it is empty, not a storage URL, or storage is unconfigured. `get_*_urls(filename)` returns `(upload_url, unsigned_object_url)`.

- [x] Run the two test files. Expected: 13 fail.
- [x] Implement. Settings: `VIDEO_VIEW_EXPIRY_HOURS = 3`, `RECORDING_VIEW_EXPIRY_HOURS = 0.25`, remove `STORAGE_VIEW_EXPIRY_HOURS`. Build the boto3 client once per credential set, because creating it for each link is slow on Render. Use the methods in `VideoSerializer`, `VideoFeedSerializer`, `VideoDetailSerializer`, `WebcamRecordingSerializer` and `VideoEmotionRecordingsView`.
- [x] Run the full backend suite. Expected: all pass. Commit.

### Task 2: Hide videos until their file has arrived

**Files:** modify `models.py`, new migration, `views.py`, `VideoUploadService`, video detail and list views. Test: `test_video_upload_status.py`.

**Interfaces:** `Video.upload_status` (`pending` | `completed`, default `completed`, so existing rows stay visible), `Video.multipart_upload_id` (blank), `Video.upload_size` (nullable). `UploadVideoView` creates rows as `pending`.

- [x] Failing tests: a pending public video is absent from feed, featured, trending, recommendations and search; its detail page is 403 for others and 200 for the uploader and admin; existing rows migrate to `completed`.
- [x] Implement by filtering in `Video._public_available_qs` and every other public list. Run the suite, commit.

### Task 3: Upload endpoints

**Files:** create `backend/api/services/multipart_upload_service.py`; modify `views.py`, `urls.py`, `apps.py`. Test: `test_multipart_upload.py`.

**Interfaces:**
- `POST videos/<id>/upload/start/ {size, content_type}` → `{part_size, part_count}`
- `POST videos/<id>/upload/parts/ {part_numbers}` (at most 10) → `{urls: {number: url}}`
- `POST videos/<id>/upload/complete/` → 200, or 409 `{missing: [numbers]}`
- `POST videos/<id>/upload/abort/` → 204

- [x] Failing tests: size 0, over 100 MB or non-video type → 400; part number 0 or above `part_count` → 400; other company → 403; missing or short part → 409 listing it; complete twice → 200 both times; `NoSuchUpload` with no file → 409; a second `start` aborts the first upload; deleting a video mid-upload aborts it; small single-`PUT` file completes only when the file exists and is not empty.
- [x] Implement. `complete` locks the row, asks B2 which parts exist (never trusts the browser), joins them, checks the final size, then sets `completed` and clears list caches. Sign each part with its exact size. Run the suite, commit.

### Task 4: Upload page

**Files:** create `frontend/src/utils/multipartUpload.js` and its test; modify `VideoService.js`, `UploadVideo.jsx`.

**Interfaces:** `uploadInParts({ file, api, onProgress, signal }) -> Promise<void>`

- [x] Failing tests: parts are cut at the right bytes and the last is shorter; at most 3 run at once; a failed part is retried 5 times with delays of 1, 2, 4, 8 and 16 s; 403 fetches a new link once before counting as a failure; a 409 resends only the missing parts; progress never moves backwards; abort stops all parts.
- [x] Implement. Use parts above 20 MB, otherwise the current `PUT`. Call `complete` after video and thumbnail. "Try again" continues the same upload. Warn before closing the tab. Accept only MP4 and WebM, because AVI does not play in browsers. Run tests, lint, build. Commit.

### Task 5: B2 rule, docs and real test

- [x] Add `daysFromStartingToCancelingUnfinishedLargeFiles: 1` to the rule of each bucket, so abandoned parts are removed. Update `docs/B2_SETUP.md` and `AGENTS.md`.
- [ ] In the browser: upload a 60 MB video, turn Wi-Fi off and on halfway, confirm it finishes, plays and seeks. Delete it and confirm the file is gone.

## Audit of this plan

| # | Problem found | Change made |
|---|---|---|
| 1 | Chunks fix uploading, not watching. A 500 MB video uses the free 1 GB/day after 2 views. | Limit lowered to 100 MB, with a recommended size under 20 MB |
| 2 | A long upload leaves a broken video in the feed. | Task 2 |
| 3 | A lost `complete` response would show an error for a finished upload. | `complete` can be repeated safely |
| 4 | Signing all part links at the start lets late ones expire. | Links requested in groups of at most 10, as needed |
| 5 | Trusting part receipts sent by the browser allows a broken file. | Backend lists the parts itself |
| 6 | Abandoned parts are invisible but use the 10 GB. | Task 5 rule |
| 7 | A new backend with an old cached page never calls `complete`, so new uploads stay hidden. | Deploy both together and refresh. Admins can finish a stuck upload by calling `complete` |
| 8 | The page promises AVI and MOV, which often do not play. | MP4 and WebM only |

**Not covered:** continuing after the browser tab is closed (the upload starts again), automatic compression, and adaptive quality.
