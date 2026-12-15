# Azure Blob → Backblaze B2 Storage Migration Implementation Plan


**Goal:** Replace Azure Blob Storage with Backblaze B2 (free tier, no card) while keeping the existing upload architecture unchanged, and fix the code-logic bugs found in the storage/upload paths.

**Architecture:** Same as today. The backend mints short-lived signed upload URLs (S3 presigned `PUT` instead of Azure SAS); the browser uploads directly to storage; the DB stores a signed read URL (presigned `GET`, 48 h); the backend reads/deletes objects with its own key. Three B2 buckets replace the three Azure containers. Path-style URLs (`https://s3.<region>.backblazeb2.com/<bucket>/<key>?...`) keep the existing "first path segment = container" parsing.

**Tech Stack:** Django 5 + DRF, `boto3` (S3 API against B2), React 18 + Vite, Vitest, pytest-django, B2 CLI (one-off bucket setup only).

**Spec:** Conversation decisions of 2026-12-09: Azure subscription ended; user has no credit card; chose Backblaze B2 because it matches the existing architecture; existing Azure data is **not** migrated (start fresh); design choices listed under "Accepted by design" stay as they are.

## Global Constraints

- Keep the upload flow and endpoints unchanged: `POST videos/<id>/webcam-upload/`, `PATCH videos/<id>/webcam-upload/<rid>/complete/`, `UploadVideoView` response keys `video_upload_url`, `thumbnail_upload_url`, `upload_url`, `recording_id`.
- Upload URL expiry: 1 hour. View URL expiry: 48 hours (S3 SigV4 hard max is 7 days).
- Buckets are **private** (`allPrivate`); all access is via presigned URLs or the backend key.
- New env vars (replace the five `AZURE_*`): `B2_ENDPOINT_URL`, `B2_KEY_ID`, `B2_APPLICATION_KEY`, `B2_VIDEO_BUCKET`, `B2_THUMBNAIL_BUCKET`, `B2_WEBCAM_BUCKET`.
- Settings renamed: `AZURE_SAS_UPLOAD_EXPIRY_HOURS` → `STORAGE_UPLOAD_EXPIRY_HOURS = 1`, `AZURE_SAS_VIEW_EXPIRY_HOURS` → `STORAGE_VIEW_EXPIRY_HOURS = 48`.
- Secrets are never printed in chat, logs, or committed files.
- No code comments unless requested (AGENTS.md). Run backend tests with `pytest`, frontend with `npm test`, `npm run lint`, `npm run build`.

## Current State (before Task 1)

The following is already in the working tree, uncommitted. Task 1 finishes it. Until then the backend is **broken** (settings still define `AZURE_*`, service reads `B2_*`).

- Created `backend/api/services/storage_service.py` (`StorageService`).
- Deleted `azure_storage_service.py` and `test_azure_storage_service.py`.
- Renamed `AzureStorageService` → `StorageService` in `services/__init__.py`, `apps.py`, `admin_views.py`, `webcam_upload_service.py`, `emotion_analysis_service.py`, `video_upload_service.py`, and 3 test files.
- `upload_bytes_to_sas_url` → `upload_bytes_to_presigned_url`.
- Health check key `azure` → `storage`.
- `requirements.txt`: `azure-storage-blob` → `boto3>=1.35,<2`, `requests>=2.32`.
- Side effect: `sed -i` changed line endings (only) in `test_points_service.py`, `test_video_like_service.py`, `test_video_share_service.py`, `test_video_view_service.py`. Restore these with `git checkout -- <file>` in Task 1.

## Code Audit: Bugs and Edge Cases

Severity: **High** = data loss, wrong data, or broken feature. **Med** = wasted quota or a stuck state. **Low** = cosmetic or defensive.

| # | Sev | Where | Bug / edge case | What goes wrong | Fixed in |
|---|---|---|---|---|---|
| 1 | High | `WebcamRecorder.jsx` `retryUpload` → `uploadRecording` → `VideoService.initiateWebcamUpload` | Every **Retry** calls `POST webcam-upload/` again, creating a **new `WebcamRecording` row** each time | Failed attempts leave orphan `pending` rows with no file. They show in the admin recordings list (it doesn't filter by `upload_status`) and count against the viewer. | Task 4 |
| 2 | High | CI `deploy.yml` / `sonarqube.yml` test job | Real storage credentials are injected into the **test** environment | Deleting `Video`/`WebcamRecording` in tests fires the `pre_delete` signals in `apps.py`, which call real storage. With Azure this hit the live account; with B2 it would spend real quota or delete real objects if keys collide. | Task 6 |
| 3 | High | `StorageService.get_client` when env vars are missing | `boto3` with `endpoint_url=None` silently falls back to **AWS S3**, and to any AWS credentials found on the machine | Presigned URLs point at Amazon instead of B2. If no creds, it fails later with a confusing error instead of the existing 503 path. | Task 1 |
| 4 | High | B2 bucket defaults | B2 keeps **all versions**. `delete_object` only adds a "hide" marker | Deleted videos and recordings keep using the 10 GB free storage forever. The storage cap is hit even though the app thinks files are deleted. | Task 6 (lifecycle rule) |
| 5 | Med | Legacy rows (start fresh) | Existing `Video`/`WebcamRecording` rows hold `*.blob.core.windows.net` URLs | Feed shows broken videos. Deleting them makes `StorageService` call B2 with the old Azure container name as a bucket (fails, or hits another user's bucket of the same name). The emotion batch would try to download them and mark them `failed`. | Task 1 (host guard) + Task 5 (purge command) |
| 6 | Med | `webcam_upload_service._trigger_thumbnail_async` | Retry loop only retries on **exception**, but `generate_thumbnail` catches everything and returns `False` | The 0.5/1/2/4 s backoff never runs. One attempt after 0.5 s; if it fails, there's never a thumbnail. | Task 4 |
| 7 | Med | `VideoService.uploadFileToBlob` | No `onabort` / `ontimeout` handlers | If the request is aborted (navigation, `cancelAll()`), the promise never settles and the upload overlay spins forever. | Task 3 |
| 8 | Med | `VideoService.uploadFileToBlob` | `Content-Type` set from `file.type`, which is `''` for some files (e.g. `.mkv`, some Windows codecs) | Object stored without a usable content type; some browsers refuse inline playback. Video blob keys have **no extension** (`title_timestamp_rand`), so there's no fallback from the name. | Task 3 |
| 9 | Med | Object keys with spaces / unicode | Presigned URLs percent-encode the key; the old parser didn't decode | Delete/download would target the wrong key (`my%20file` vs `my file`). Video keys are sanitized, but webcam thumbnail keys embed `recording.filename`. | Task 1 (`unquote`) |
| 10 | Med | B2 CORS | B2 web UI CORS presets allow **downloads only** | Browser `PUT` fails with a CORS error. Must be set with the B2 CLI/API, allowing `s3_put` and `content-type`. | Task 6 |
| 11 | Low | `admin_views.DeleteWebcamRecordingView` | Deletes the file explicitly, then `recording.delete()` fires the `pre_delete` signal which deletes it **again** | Two delete calls per object. Harmless (S3 delete is idempotent), wastes a request. | Task 4 |
| 12 | Low | `WebcamUploadService.mark_upload_complete` | Looks up by `recording_id` + `recorder` but not `video_id` | A client can complete recording X through video Y's URL. No data harm, wrong URL accepted. | Task 4 |
| 13 | Low | Thumbnail key | `get_thumbnail_urls(f"thumb_{id}_...")` adds another `thumb_` prefix | Keys look like `thumb_thumb_12_...jpg`. Cosmetic. | Not fixed (renaming would orphan nothing, but isn't worth the churn) |

### Accepted by design (not changing)

Client-supplied filenames, 48 h read URLs stored in the DB, `Video` row saved before the upload, single-`PUT` upload, best-effort `PATCH .../complete/`.

## Review Focus

1. **Storage not configured** (missing any `B2_*` var): webcam upload returns **503**, video upload returns **500 with the generic message**, `/api/health/` reports `"storage": false` and 503. Never a request to AWS. Test in Task 1.
2. **Key with spaces/unicode** round-trips: `parse_object_url(presigned_url_for("a b/ü.webm"))` returns `(bucket, "a b/ü.webm")`. Test in Task 1.
3. **Foreign host URL** (Azure, example.com): `delete_blob_from_url` / `download_*` return `False`/`None` and make **no** client calls. Test in Task 1.
4. **Retry after a failed webcam upload** reuses the same `recording_id` and creates no second row. Test in Task 4.
5. **Empty `file.type`** uploads with a non-empty `Content-Type`. Test in Task 3.

---

### Task 1: Finish `StorageService` and settings

**Files:**
- Modify: `backend/backend/settings.py:255-271`
- Modify: `backend/api/services/storage_service.py`
- Create: `backend/api/tests/test_services/test_storage_service.py`
- Restore line endings: the 4 test files listed in "Current State"

**Interfaces:**
- Produces (all `@classmethod` on `StorageService`):
  - `is_configured() -> bool` (rename of `_is_configured`, now public; used by health check)
  - `get_client()` raises `RuntimeError("Object storage is not configured")` when `is_configured()` is False
  - `generate_presigned_url(bucket: str, key: str, method: Literal["PUT","GET"], expiry_hours: int) -> str`
  - `get_video_urls(filename) / get_thumbnail_urls(filename) / get_emotion_urls(filename) -> tuple[str, str]` (upload, view)
  - `upload_bytes_to_presigned_url(url: str, data: bytes, content_type: str) -> bool`
  - `parse_object_url(url: str) -> Optional[tuple[str, str]]` returns `None` unless the URL host equals the host of `B2_ENDPOINT_URL`
  - `delete_blob_from_url(url) -> bool`, `download_blob_from_url(url) -> Optional[bytes]`, `download_blob_to_tempfile(url) -> Optional[str]`

- [ ] **Step 1: Restore line-ending-only files**

Run: `git checkout -- backend/api/tests/test_services/test_points_service.py backend/api/tests/test_services/test_video_like_service.py backend/api/tests/test_services/test_video_share_service.py backend/api/tests/test_services/test_video_view_service.py`
Expected: those 4 files no longer appear in `git status`.

- [ ] **Step 2: Write failing tests** in `test_storage_service.py`. Use a `settings` fixture with `B2_ENDPOINT_URL="https://s3.us-east-005.backblazeb2.com"`, fake `B2_KEY_ID`/`B2_APPLICATION_KEY`, buckets `ea-videos`, `ea-thumbs`, `ea-webcam`. Presigning is local computation in boto3, so no network or mocks are needed for URL tests.

```python
def test_video_urls_are_path_style_on_b2(b2_settings):
    up, view = StorageService.get_video_urls("ad_1")
    assert up.startswith("https://s3.us-east-005.backblazeb2.com/ea-videos/ad_1?")
    assert "X-Amz-Expires=3600" in up
    assert "X-Amz-Expires=172800" in view

def test_thumbnail_key_has_thumb_prefix(b2_settings):
    up, _ = StorageService.get_thumbnail_urls("ad_1")
    assert "/ea-thumbs/thumb_ad_1?" in up

def test_emotion_urls_use_webcam_bucket(b2_settings):
    up, _ = StorageService.get_emotion_urls("w.webm")
    assert "/ea-webcam/w.webm?" in up

def test_region_is_parsed_from_endpoint(b2_settings):
    up, _ = StorageService.get_video_urls("k")
    assert "us-east-005" in up

def test_unicode_and_space_key_round_trip(b2_settings):
    _, view = StorageService.get_emotion_urls("a b/ü.webm")
    assert StorageService.parse_object_url(view) == ("ea-webcam", "a b/ü.webm")

@pytest.mark.parametrize("url", [
    "https://acct.blob.core.windows.net/webcam/x.webm?sas",
    "https://example.com/recordings/x.webm",
    "", None,
])
def test_foreign_or_empty_url_is_ignored(b2_settings, url):
    with patch.object(StorageService, "get_client") as gc:
        assert StorageService.parse_object_url(url) is None
        assert StorageService.delete_blob_from_url(url) is False
        assert StorageService.download_blob_from_url(url) is None
        assert StorageService.download_blob_to_tempfile(url) is None
        gc.assert_not_called()

def test_unconfigured_never_falls_back_to_aws(settings):
    settings.B2_ENDPOINT_URL = None
    with pytest.raises(RuntimeError):
        StorageService.get_client()

def test_unconfigured_webcam_upload_returns_503(authenticated_client, test_video, settings):
    settings.B2_KEY_ID = None
    resp = authenticated_client.post(reverse("webcam-upload", kwargs={"video_id": test_video.id}), {"filename": "w.webm"}, format="json")
    assert resp.status_code == 503

def test_delete_calls_delete_object(b2_settings):
    _, view = StorageService.get_video_urls("ad_1")
    with patch.object(StorageService, "get_client") as gc:
        assert StorageService.delete_blob_from_url(view) is True
        gc.return_value.delete_object.assert_called_once_with(Bucket="ea-videos", Key="ad_1")

def test_download_empty_object_returns_none(b2_settings):
    _, view = StorageService.get_emotion_urls("w.webm")
    with patch.object(StorageService, "get_client") as gc:
        gc.return_value.head_object.return_value = {"ContentLength": 0}
        assert StorageService.download_blob_from_url(view) is None

def test_tempfile_removed_on_stream_error(b2_settings):
    _, view = StorageService.get_emotion_urls("w.webm")
    with patch.object(StorageService, "get_client") as gc:
        gc.return_value.get_object.side_effect = Exception("boom")
        assert StorageService.download_blob_to_tempfile(view) is None
```

Put the `test_unconfigured_webcam_upload_returns_503` case in `api/tests/test_views.py::TestWebcamUploadView` instead, where those fixtures live.

- [ ] **Step 3: Run to confirm failure**

Run: `cd backend && pytest api/tests/test_services/test_storage_service.py -v`
Expected: FAIL (settings missing `B2_*`, no host guard, no `RuntimeError`).

- [ ] **Step 4: Implement**
  - `settings.py`: replace the `AZURE_*` block with the six `B2_*` `os.getenv(...)` lines and `STORAGE_UPLOAD_EXPIRY_HOURS = 1`, `STORAGE_VIEW_EXPIRY_HOURS = 48`. Keep the Sentry block where it is (it currently sits between the two Azure sections; move the expiry constants above it).
  - `storage_service.py`: rename `_is_configured` → `is_configured` and include all three buckets in the check; `get_client` raises `RuntimeError` when not configured; `parse_object_url` compares `urlparse(url).hostname` to `urlparse(settings.B2_ENDPOINT_URL).hostname` and returns `None` on mismatch.
  - `views.py` health check: `checks["storage"] = StorageService.is_configured()`.

- [ ] **Step 5: Run the full backend suite**

Run: `cd backend && pytest`
Expected: all pass. The two existing tests patching `StorageService.generate_presigned_url` in `test_views.py` still pass (call count stays 2 per upload).

- [ ] **Step 6: Commit**

```bash
git add backend/
git commit -m "feat: replace Azure Blob with Backblaze B2 (S3 presigned URLs)"
```

### Task 2: Grep gate for leftovers

**Files:** none created; verification only.

- [ ] **Step 1:** Run `git grep -n -i "azure\|x-ms-\|blob.core\|sas_url\|SAS_" -- backend frontend/src ':!backend/api/migrations'`
Expected: only comments in `test_video_upload_service.py` mentioning "Azure". Replace those words with "storage" in the same commit as Task 1 if any remain.

### Task 3: Frontend upload function

**Files:**
- Modify: `frontend/src/utils/VideoService.js:739-805` (`uploadFileToBlob`)
- Modify: `frontend/src/components/Shared/VideoPlayer/WebcamRecorder.jsx:809` (log text)
- Create: `frontend/src/utils/__tests__/VideoService.upload.test.js`

**Interfaces:**
- Produces: `VideoService.uploadFileToBlob(url: string, file: File, onProgress?: (pct:number)=>void): Promise<void>` (same signature as today)

- [ ] **Step 1: Write failing tests** with a fake `XMLHttpRequest` (Vitest `vi.stubGlobal`):

```js
it('does not send x-ms-blob-type', ...)            // setRequestHeader never called with 'x-ms-blob-type'
it('falls back to application/octet-stream when file.type is empty', ...)
it('rejects on abort', ...)                         // trigger xhr.onabort → promise rejects /aborted/i
it('rejects on timeout', ...)                       // trigger xhr.ontimeout → rejects /timed out/i
it('surfaces <Message> from an S3 XML error body', ...) // status 403, body <Error><Code>AccessDenied</Code><Message>Signature expired</Message></Error> → rejects containing 'Signature expired'
```

- [ ] **Step 2:** `cd frontend && npm test -- VideoService.upload` → FAIL.
- [ ] **Step 3: Implement:** drop the `x-ms-blob-type` header; `Content-Type` = `file.type || 'application/octet-stream'`; add `xhr.onabort` and `xhr.ontimeout` rejections; replace "Azure" with "storage" in log/error strings (also `WebcamRecorder.jsx:809`). The existing `<Message>` regex already handles S3 error XML.
- [ ] **Step 4:** `npm test && npm run lint && npm run build` → all pass.
- [ ] **Step 5: Commit** `fix: make blob upload provider-neutral and handle abort/timeout`

### Task 4: Upload-flow logic bugs (#1, #6, #11, #12)

**Files:**
- Modify: `frontend/src/components/Shared/VideoPlayer/WebcamRecorder.jsx:775-853`
- Modify: `backend/api/services/webcam_upload_service.py` (`_trigger_thumbnail_async`, `mark_upload_complete`)
- Modify: `backend/api/views.py:642-661` (`WebcamUploadCompleteView`)
- Modify: `backend/api/admin_views.py:252-254`
- Test: `frontend/src/components/Shared/VideoPlayer/__tests__/WebcamRecorder.logic.test.js`, `backend/api/tests/test_services/test_webcam_upload_service.py`, `backend/api/tests/test_views.py`

**Interfaces:**
- Produces: `WebcamUploadService.mark_upload_complete(recording_id: int, user: User, video_id: int) -> Optional[WebcamRecording]` (new `video_id` param; lookup adds `video_id=video_id`)

- [ ] **Step 1: Write failing tests**
  - Frontend: a retry after a failed `uploadFileToBlob` calls `initiateWebcamUpload` **once** in total and `uploadFileToBlob` twice with the same URL. Approach: keep `{uploadUrl, recordingId, issuedAt}` in a ref (`pendingUploadRef`); reuse it on retry if `Date.now() - issuedAt < 50 * 60 * 1000`, otherwise request a new one. Clear the ref on success.
  - Backend: `test_thumbnail_retries_when_generate_returns_false` — patch `generate_thumbnail` with `side_effect=[False, False, True]` and `time.sleep` to no-op; run the thread target synchronously; assert `call_count == 3`.
  - Backend: `test_complete_rejects_mismatched_video` — PATCH `videos/<other_video>/webcam-upload/<rid>/complete/` → 404, recording stays `pending`.
  - Backend: `test_admin_delete_recording_deletes_object_once` — patch `StorageService.delete_blob_from_url`; DELETE the recording; assert it was called exactly once per URL (`recording_url`, `thumbnail_url`).
- [ ] **Step 2:** run the four tests → FAIL.
- [ ] **Step 3: Implement**
  - Thumbnail loop: `if WebcamUploadService.generate_thumbnail(recording_id): break`; drop the trailing `else:` extra call.
  - `mark_upload_complete` takes `video_id`; the view passes it.
  - `DeleteWebcamRecordingView.destroy`: remove the two explicit `delete_blob_from_url` calls; the `pre_delete` signal already does it.
  - WebcamRecorder: `pendingUploadRef` reuse described above.
- [ ] **Step 4:** `cd backend && pytest` and `cd frontend && npm test` → all pass.
- [ ] **Step 5: Commit** `fix: reuse recording on upload retry; fix thumbnail retry and double delete`

### Task 5: Purge legacy Azure rows (start fresh)

**Files:**
- Create: `backend/api/management/commands/purge_legacy_media.py`
- Test: `backend/api/tests/test_purge_legacy_media.py`

**Interfaces:**
- Produces: `python manage.py purge_legacy_media [--confirm]`. Without `--confirm` it is a dry run that prints counts only.

- [ ] **Step 1: Write failing tests**
  - dry run: with one `Video(video_url="https://acct.blob.core.windows.net/v/x?sas")`, one B2-URL `Video`, and one Azure `WebcamRecording` on the B2 video → output contains `videos: 1` and `recordings: 1`; nothing deleted.
  - `--confirm`: the Azure video and the Azure recording are gone; the B2 video and its non-Azure data remain; `StorageService.get_client` never called (host guard from Task 1).
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: Implement:** match `video_url__contains="blob.core.windows.net"` and `recording_url__contains="blob.core.windows.net"`; delete recordings first, then videos (cascade removes likes/views/history/emotion frames for those videos); call `EmotionAnalysisService._aggregate_video(video_id)` for surviving videos that lost recordings.
- [ ] **Step 4:** `pytest api/tests/test_purge_legacy_media.py -v` → PASS.
- [ ] **Step 5: Commit** `feat: add purge_legacy_media command for Azure-era rows`

> Deleting a `Video` cascades to its likes, views, history and feedback. The dry run exists so the user sees the numbers first. Run `--confirm` on Render only after the user approves.

### Task 6: Config, CI, docs, and B2 account setup

**Files:**
- Modify: `backend/.env.example` (replace the Azure block with the six `B2_*` vars)
- Modify: `.github/workflows/deploy.yml:39-43`, `.github/workflows/sonarqube.yml:46-50` (**remove** storage vars from the test env, fixes bug #2; tests must not need them)
- Modify: `AGENTS.md` (Stack, Uploads, Deployment env count 22 → 23, add "B2 versions/lifecycle" and "CORS via CLI" to Gotchas), `docs/SETUP.md`, `docs/CONTRIBUTING.md`
- Create: `docs/B2_SETUP.md` (the runbook below)

- [ ] **Step 1:** Make the file edits above. Verify `git grep -n -i azure -- .github backend/.env.example` returns nothing.
- [ ] **Step 2: Write `docs/B2_SETUP.md`** with these exact steps (the user runs them):
  1. Sign up at backblaze.com, B2 Cloud Storage, free; no card.
  2. Create 3 buckets, **Private**, default encryption off: `<prefix>-videos`, `<prefix>-thumbnails`, `<prefix>-webcam`. Bucket names are global, so use a unique prefix.
  3. Each bucket → Lifecycle Settings → **"Keep only the last version of the file"** (fixes bug #4).
  4. Note the **S3 Endpoint** shown on the bucket card (e.g. `s3.us-east-005.backblazeb2.com`) → `B2_ENDPOINT_URL=https://<that>`.
  5. App Keys → Add a New Application Key: access to **all buckets**, **Read and Write**. Copy `keyID` → `B2_KEY_ID`, `applicationKey` → `B2_APPLICATION_KEY` (shown once).
  6. CORS (bug #10; the web UI can't do this): `pip install b2`, `b2 account authorize` (prompts for key ID/key; not stored in the repo), then for each bucket:
     `b2 bucket update --cors-rules '[{"corsRuleName":"app","allowedOrigins":["http://localhost:5173","https://<frontend-domain>"],"allowedOperations":["s3_put","s3_get","s3_head"],"allowedHeaders":["content-type"],"exposeHeaders":["ETag"],"maxAgeSeconds":3600}]' <bucket> allPrivate`
  7. Put the six values in `backend/.env`, Render → Environment (delete the five `AZURE_*`), and GitHub → Settings → Secrets (delete the five `AZURE_*`; no `B2_*` secrets needed in CI after Step 1).
- [ ] **Step 3: Smoke test** (after the user has done Step 2): `cd backend && python manage.py shell -c "from api.services import StorageService as S; u,v=S.get_emotion_urls('smoke.txt'); print(S.upload_bytes_to_presigned_url(u,b'ok','text/plain'), S.download_blob_from_url(v), S.delete_blob_from_url(v))"`
  Expected: `True b'ok' True`. Then in the app: upload an ad (company), play it, record a webcam session, confirm `upload_status=completed` and a thumbnail appears, run "Run now" analysis on it.
- [ ] **Step 4: Commit** `chore: B2 config, CI env cleanup, setup docs`

---

## Rollout order

1. Tasks 1–5 (code), all tests green.
2. User does `docs/B2_SETUP.md` steps 1–7.
3. Smoke test (Task 6 Step 3).
4. Push to `main` (CI → Render deploy).
5. `python manage.py purge_legacy_media` (dry run) on Render shell → user reviews counts → `--confirm`.
