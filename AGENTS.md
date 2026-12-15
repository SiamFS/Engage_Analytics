# AGENTS.md — EngageAnalytics (h3cker)

Video emotion analytics for ad effectiveness. Viewers watch ads (optionally with
webcam on); webcam recordings are stored on Backblaze B2; a GitHub job runs a
facial-emotion model and produces per-video + per-viewer analytics.

## Stack
- Backend: Django 5 + DRF, Firebase auth, PostgreSQL, Backblaze B2 (S3 API), Firestore.
- Frontend: React 18 + Vite + Tailwind + Flowbite, Firebase, recharts.
- Deploy: Render (free tier); emotion batch on GitHub Actions.

## Repo layout
- `backend/` Django project (`backend/` settings, `api/` app: models, views,
  serializers, services/, management/commands/, tests/).
- `frontend/src/` React (`components/`, `contexts/AuthProvider`, `utils/`,
  `Routes/`, `firebase/`).
- Emotion model: open-source `trpakov/vit-face-expression` (ONNX), run locally by
  `api/services/emotion_model.py`. `onnxruntime` is only in
  `requirements-analysis.txt`, with mediapipe, OpenCV, numpy and Pillow: too big for Render's
  512 MB. Import them inside functions, never at the top of a module the web server loads.

## Common commands
Backend (venv):
  pip install -r requirements-analysis.txt   # Render uses requirements.txt only
  python manage.py migrate
  python manage.py runserver
  pytest            # pytest-django; ENVIRONMENT=TEST uses sqlite
Frontend:
  npm install
  npm run dev / build / lint

## Key flows
- Auth: Firebase id-token -> `Authorization: Bearer` ->
  `backend/authentication.py` verifies + get_or_creates `User` (keyed by
  `firebase_uid`). Roles: admin / company / user.
- Uploads: backend mints B2 presigned URLs (`services/storage_service.py`);
  client uploads directly to blob; `WebcamRecording` tracks each recording.
  **Recording completion is signaled by `PATCH .../webcam-upload/<id>/complete/`
  (sets `upload_status=completed`) — nothing auto-sets this.** The server first checks that the
  file is in storage (409 when missing). The body carries `time_map`: pairs of
  [recording second, ad second], so frames land on the right ad second after a pause or seek.
- Points: a recording pays once per viewer and ad, a survey pays once (amounts: see Site settings). Never for the
  uploader's own ad, never for a hidden ad. Show `points_awarded` from the response.
- Face videos, thumbnails and viewer ids go to admins only; companies get charts.
- Video uploads: `Video.upload_status` is `pending` until
  `POST /api/videos/<id>/upload/complete/` confirms the file in storage; public lists only
  show `completed`. Files above 20 MB use numbered parts
  (`services/multipart_upload_service.py`, `frontend/src/utils/multipartUpload.js`).
  Limit 100 MB, MP4/WebM. Size constants exist on both sides: change them together.
- View links: the DB stores unsigned object URLs. Serializers sign them per response with
  `StorageService.video_view_url` (3 h) or `recording_view_url` (15 min). Never return a
  stored URL directly, and check `Video.is_viewable_by(user)` before returning `video_url`.
- Emotion analytics: `management/commands/run_emotion_analysis.py` (also callable
  from `POST /api/admin/run-emotion-analysis/`) downloads recordings, samples
  frames, crops faces (mediapipe), runs the ONNX model, stores
  `EmotionFrame`, aggregates `VideoEmotionSummary`. The daily run is off by default: admin "Run now"
  dispatches `.github/workflows/emotion-analysis.yml` for the selected video
  (needs `GITHUB_ANALYSIS_TOKEN` on Render). See `docs/EMOTION_ANALYSIS.md`.

## Site settings
- One row, `SiteSettings.load()`: points, point value, webcam recording, survey, skip rule, device
  limit, analysis values. Admins change them at `/dashboard/settings` (`/api/admin/settings/`).
  Never hard-code these numbers; read them from the database without caching.
- `GET /api/site-settings/` is public and has only what visitors may see. The frontend reads it with
  `useSiteSettings()`.
- `daily_analysis` is not in the database: the switch enables or disables
  `.github/workflows/emotion-daily.yml` on GitHub.

## Conventions
- Backend logic lives in `api/services/` (one class per domain); views are thin
  DRF generics; serializers in `api/serializers.py`; permissions in
  `api/permissions.py`.
- Always create + run migrations for model changes.
- No code comments unless explicitly requested.
- Match existing style; keep functions small and typed where the codebase is.

## Dashboard sidebar & layout
- Layout: `DashboardLayout.jsx` renders `NavigationBar` (fixed top) +
  `DashboardSideNavbar` (fixed left) + `<Outlet />`. Content area margin
  adjusts based on sidebar collapsed/expanded state (`md:ml-64` / `md:ml-16`).
- Sidebar is collapsed by default on desktop, expands on hover (temporary) or
  via mobile toggle button (persistent). Uses `isOpen` (mobile toggle) and
  `isHovering` (desktop hover) states.

## Dashboard sidebar nav items
- Defined in `frontend/src/components/Shared/DashboardSideNavbar/DashboardSideNavbar.jsx`
  via `getNavItems(role)`. Three role branches: `admin`, `company`, `user`.
- **Admin**: Dashboard, Upload Video, Manage Videos, User Management, Webcam
  Recordings, Video Analytics, Settings.
- **Company**: Dashboard, Upload Video, Manage Videos, Video Analytics.
- **User**: Dashboard, Watch History, Liked Videos, Video Analytics.
- Analytics page at `/dashboard/detailed-analytics` is accessible to all roles
  (admins see all ads; everyone else only their own, from `GET /api/user/videos/`).
- Add new items by pushing to the relevant array; import the icon from lucide-react.

## Download utilities
- Use `triggerDownload(url, filename)` function (defines a temp `<a>` with
  `download` attribute, clicks it, removes it). Cross-origin blob URLs may
  display inline instead of downloading; the `download` attribute is best-effort.
- Defined inline in `RecordedVideos.jsx` and `DetailedAnalytics.jsx`.
- Backend returns `recording_url` in the emotion recordings API response
  (`GET /api/video/<id>/emotion/recordings/`) so the frontend can offer direct
  download links per recording.

## Recording overlay (WebcamRecorder)
- Located in `frontend/src/components/Shared/VideoPlayer/WebcamRecorder.jsx`.
- Recording indicator can be toggled on/off via Eye/EyeOff button. Preference
  persisted in `localStorage` under key `wc_recording_indicator_visible`.
- The component only connects tested modules in `frontend/src/utils/`: `recordingSession` (parts;
  a camera switch or unplug starts a new part), `adTimeline` (`time_map`), `recordingUpload`
  (sends parts, retries), `faceGate` (when to block) and `playbackGate` (pauses and resumes the ad).
- While an ad is being recorded, `watchGuard` lets the viewer go back but not past the furthest
  watched second. `VideoPlayer` also checks it on `seeking`, so media keys cannot skip.
- `VISION_VERSION` in `FaceTracker.js` must match the exact `@mediapipe/tasks-vision` version.
- Indicator auto-hides when video controls hide (`showControls` prop, controlled
  by VideoPlayer's 3s idle timer). Reappears on mouse move or when recording is
  active.
- In fullscreen mode, indicator repositions to `bottom-4 left-4` (avoids browser
  chrome overlap). Detected via `fullscreenchange` event.
- All recording state indicators (Recording red dot, Paused yellow dot, Switch
  camera button) are rendered by WebcamRecorder. VideoPlayer no longer has a
  duplicate "Recording paused" indicator.

## Emotion analysis (backend)
- `GET /api/video/<id>/emotion/recordings/?limit=&offset=` returns per-recording entry with
  `recording_id`, `filename`, `distribution`, `timeline`, `duration`, and for admins only
  `recording_url`, `thumbnail_url` and `viewer_id`.
- Chrome recordings have no length and may report 1000 fps: read frames by `CAP_PROP_POS_MSEC`.
- Faces: full-range model first, then close-range with a stricter score. MediaPipe ignores its
  own `min_detection_confidence`, so `_face_boxes` checks the score.
- No face found = `analysis_status="completed"` with no frames. "Run now" always tries a failed
  recording again.
- The video summary gives every viewer equal weight and is rebuilt when a recording is deleted.
- Viewer identity (`viewer_id`) is revealed to admins (fixed: was incorrectly
  checking Django's `is_superuser` field which is always False with Firebase auth).
- Use DRF serializers for new response fields; avoid manual dict construction.
- `WebcamRecording` model has `thumbnail_url` field (nullable) for preview.

## Deleting recordings
- **Backend**: `DELETE /api/admin/webcam-recordings/<id>/` (admin only, destroys
  the `WebcamRecording` + cascade deletes `EmotionFrame` rows).
- **Frontend**: Delete button with confirmation modal in both `RecordedVideos.jsx`
  (admin management table) and `DetailedAnalytics.jsx` (per-person breakdown).
  Calls `VideoService.adminDeleteWebcamRecording(recordingId)`.

## Testing
- Backend unit tests in `api/tests/` (mock the model + frame extraction).
- Cover: aggregation math, idempotent rerun, API permission rules.

## Deployment (Render free)
- Single instance; keep the web service awake via an external uptime ping
  (django-crontab needs the process alive).
- Release command: `python manage.py crontab add`.
- Env: copy `.env.example` -> `.env`; set every var in Render dashboard.
- Build command: `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
- Start command: `gunicorn backend.wsgi`

## Health check
- `GET /api/ping/` (and site root `/`) — zero-dependency keep-alive endpoint:
  no auth, no throttle, no DB/Firebase/storage calls; always 200 while the
  process is up. Point UptimeRobot here (HTTP(s), 5min interval).
- `GET /api/health/` reports DB connectivity + Firebase Auth readiness
  (200 healthy / 503 degraded; never 500). Also auth- and throttle-free.
- `gunicorn.conf.py` binds `$PORT`, gthread 1 worker x 3 threads, timeout 120;
  Render start command: `gunicorn -c gunicorn.conf.py backend.wsgi`.

## CI/CD
- `.github/workflows/ci.yml`: on push/PR to `main`; `test-backend` (pytest on ephemeral
  PG) and `test-frontend` (vitest + build). Needs no secrets. Never add `B2_*`,
  `DATABASE_URL` or Firebase secrets to it.
- CI does not deploy. Deploy from the Render dashboard.
- `pre_delete` file-cleanup hooks in `apps.py` must keep `weak=False`; with
  `DEBUG=False` Django otherwise drops them and files are never deleted.

## Migrations
- Migration `0010_uuid_indexes_and_duration.py` adds:
  - `Video.uuid` / `WebcamRecording.uuid` (UUIDField, unique, db_index)
  - `Video.duration_seconds` (FloatField; old `duration` property proxies to it)
  - `db_index` on `category`, `visibility`, `views` (Video) and `recording_date`,
    `upload_status`, `analysis_status` (WebcamRecording)
  - Composite indexes: `visibility+auto_private_after`, `upload_status+analysis_status`,
    `recorder+-recording_date`, `video+viewer` (EmotionFrame), `-started_at`
- Run `python manage.py migrate` after pulling new code (auto-run in CI/CD).

## Phase 0 — `admin_password` removed
- `AdminActionSerializer` no longer has `admin_password` field (was dead code,
  never validated). `VideoService.adminPromoteToAdmin(userId)` takes one param.
- `AdminRoleManagement.jsx` uses a confirmation modal instead of password prompt.

## Caching
- **Frontend `VideoService._cache`**: static in-memory cache with TTL.
  - `videoFeed` — TTL 60s; cleared on view/like/detail-navigate to force fresh data.
  - `videoDetails` — TTL 120s; LRU eviction (max 50 entries); stale entries serve as
    fallback on fetch errors.
  - `adminVideos` — TTL 30s.
  - On fetch error, returns stale cache if available instead of empty array.
- **Backend `api/services/cache_service.py`**: Django `LocMemCache` (swap to Redis
  in production by changing `CACHES['default']['BACKEND']` + setting `REDIS_URL`).
  - `CacheService.cached_feed()` — 60s TTL for public feed.
  - `CacheService.cached_featured()` — 120s TTL for carousel.
  - `CacheService.cached_recommendations()` — 120s TTL per user.
  - `CacheService.cached_trending()` — 60s TTL.
  - `CacheService.invalidate_feed()` / `invalidate_recommendations()` — clear
    cache on mutation.

## DB optimizations applied
- `select_related('uploader')` on all video list views (fixed 13+ N+1 hotspots).
- `select_related('video__uploader')` on webcam recording views (fixed second-level
  N+1).
- `prefetch_related('emotion_frames')` on `VideoEmotionRecordingsView`.
- `_aggregate_video` runs 1 query instead of 4.
- `VideoFeedView.queryset` changed from class attribute to `get_queryset()` method
  (fixes stale `timezone.now()` bug — expired videos now actually expire).
- `UserHistoryAPI` now uses `annotate(Max('viewed_at'))` instead of broken
  `DISTINCT + ORDER BY` (crashed on PostgreSQL).
- Duplicate index on `VideoShare.share_token` removed.
- Home page (`LoggedInView`) deduplicates videos across all four sections
  (featured → recent → trending → recommended) to avoid showing the same video in
  multiple rows.

## Gotchas
- `upload_status` is NOT auto-set; the completion endpoint is required or the
  analysis cron never fires.
- Faces are analysed on the GitHub runner and not sent to any inference API. The repo is
  public, so job logs are public: never log viewer data or signed URLs.
- B2 setup lives in `docs/B2_SETUP.md`. Buckets need the "keep only last version"
  lifecycle rule (otherwise deletes free no space) and a CORS rule per frontend origin.
- `StorageService` ignores URLs whose host is not `B2_ENDPOINT_URL`; old Azure rows are
  removed with `python manage.py purge_legacy_media` (dry run unless `--confirm`).
- Render free = 0.1 CPU / 512 MB; never run the emotion model there.
- `ApiService` aborts an in-flight request when the same endpoint is called again, so never
  call one endpoint in parallel.
- Vitest fails with "failed to find the runner" when the drive letter is lowercase (`f:`).
  Run it from `F:`.
- `VideoService._cache` is static and shared across components. On mutation
  (delete, edit, toggle like), manually clear affected cache entries. The
  `inProgress` dedup caches rejected Promises — callers get the cached rejection
  on retry.
- `window.addEventListener('error', ...)` must be registered inside a component
  `useEffect` with cleanup (never at module scope). The old module-level handler
  in WebcamRecorder leaked on every import.
- VideoPlayer's main effect must NOT depend on `currentTime` — it causes
  event listener churn on every frame. Use refs for values needed in event
  handlers (`isPlayingRef`, `webcamPermissionRef`) and isolate `beforeunload`
  into its own effect.
- The model files come from the GitHub Release `emotion-model-v1` (Hugging Face is the backup) and are
  checked by SHA-256 in `api/services/emotion_model_files.py`. Never switch the model automatically.
- If the model cannot load, the run fails before claiming recordings, so they stay `pending`.
- `DashboardHome.jsx` route links must match actual routes in `Routes.jsx`.
  The old `/dashboard/admin/users`, `/dashboard/admin/videos`,
  `/dashboard/admin/settings` routes do not exist and cause blank pages.
- Recording overlay visibility toggle state is persisted in localStorage under
  `wc_recording_indicator_visible`. Clear it if the toggle behavior breaks.
- When adding new recording-related API response fields, update both the view
  dict construction and the frontend consumption site. Prefer DRF serializers
  over manual dict construction for new endpoints.

- The "Fill demo admin" button on the login page shows only when `VITE_DEMO_ADMIN_EMAIL` and
  `VITE_DEMO_ADMIN_PASSWORD` are set. Vite puts both in the public bundle: testing only.

## Pagination conventions
- **Backend**: Use `safe_int_param(limit, default, 1, max)` + `safe_int_param(offset, 0, 0)` for list views that need pagination. Slice with `qs[offset:offset+limit]`. All unbounded list views now accept `limit`/`offset` params: `VideoFeedView`, `VideoManagementView`, `WebcamRecordingsView`, `VideoSearchView`.
- **Frontend**: `getVideoFeed` loads all pages of 100, `getVideoEmotionRecordings` loads 20 at a time. The Video.jsx page uses client-side `slice()` pagination (`12 VIDEOS_PER_PAGE`). Admin list pages fetch all data at once.
- Always clamp `limit` between 1 and a reasonable max (50–200). `offset` is always `max(0, offset)`.

## Frontend request lifecycle
- `ApiService` supports `AbortController` — each `get/post/etc` creates a controller keyed by endpoint. `cancelRequest(endpoint)` or `cancelAll()` aborts in-flight fetches. `_activeControllers` is a `Map<endpoint, AbortController>`.
- **IntersectionObserver**: Always clean up in a `useEffect` return (disconnect + null). The Video.jsx infinite scroll pattern uses a `useRef` observer + `useCallback` ref callback + cleanup effect.

## Lazy loading
- All `<img>` tags in scrollable lists (grids, admin tables, watch history, liked videos) use `loading="lazy"`.
- Hero billboard image loads eagerly (above the fold, LCP-critical).
- All pages except home and sign-in use `lazyPage` in `Routes.jsx`. `React.lazy` + `Suspense` also used in: `Home.jsx` (LoggedInView / NotLoggedInView), `Video.jsx` (AdCard), `Dashboard.jsx` (AdminDashboard).

## Upload feedback UI (WebcamRecorder)
- Upload overlay shows three states: **progress** (animated bar + percentage), **success** (green checkmark + points + "Continue" button), **error** (red icon + error message + "Continue" + "Retry" buttons).
- `uploadComplete` state keeps overlay visible after upload succeeds (instead of dismissing it).
- Error state also keeps overlay visible until "Continue" or "Retry".
- "Continue" closes the overlay and calls `onUploadFlowDone`, which opens the survey when
  `GET /api/feedback/pending/?video=<id>` answers `can_submit: true`. It opens for every unanswered ad. The uploader can answer for their own
  ad, but earns 0 points and is left out of survey analytics.
- `CheckCircle` icon imported from lucide-react for success display.
- `pendingSegmentsRef` stores the recorded parts so they can be retried on failure.
- Error overlay shows the actual `error.message` from the catch block (not a generic message).
- Retry continues where it stopped: saved parts and uploaded files are not sent again.
- Backend interaction endpoints (`view/`, `like/`, `share/`, `webcam-upload/`) use `videos/<int:video_id>/` — require integer PK, not UUID. VideoDetail passes `video?.id` (int PK from API response), not URL param `id` (UUID).
See `.kilo/plans/1783710159599-emotion-analysis-pipeline.md` for the full,
implementation-ready plan (models, endpoints, frontend, validation).
