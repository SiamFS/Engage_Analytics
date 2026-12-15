import { getUploadSession } from './uploadSession';

const RETRY_DELAYS_MS = [1000, 3000];
const FILE_MISSING = [404, 409];

const isTemporary = (error) => !error.status || error.status === 429 || error.status >= 500;

async function withRetry(action, wait) {
  for (const delay of RETRY_DELAYS_MS) {
    try {
      return await action();
    } catch (error) {
      if (!isTemporary(error)) throw error;
      await wait(delay);
    }
  }
  return action();
}

function newFilename(videoId, blob) {
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
  const randomId = Math.random().toString(36).substring(2, 10);
  return `webcam-${videoId}-${timestamp}-${randomId}.${blob.type === 'video/mp4' ? 'mp4' : 'webm'}`;
}

async function sendFile(segment, { videoId, service, onProgress }) {
  segment.session = await getUploadSession(segment.session, segment.blob, async () => {
    const filename = newFilename(videoId, segment.blob);
    const response = await service.initiateWebcamUpload(videoId, filename);
    return { uploadUrl: response.upload_url, recordingId: response.recording_id, filename };
  });
  const { uploadUrl, filename } = segment.session;
  const file = new File([segment.blob], filename, { type: segment.blob.type });
  await service.uploadFileToBlob(uploadUrl, file, onProgress);
  segment.isUploaded = true;
}

async function confirm(segment, { videoId, service, wait }) {
  try {
    const result = await withRetry(
      () => service.markWebcamUploadComplete(videoId, segment.session.recordingId, segment.timeMap),
      wait,
    );
    segment.points = result?.points_awarded || 0;
    segment.isSaved = true;
  } catch (error) {
    if (FILE_MISSING.includes(error.status)) {
      segment.isUploaded = false;
      segment.session = null;
    }
    throw error;
  }
}

export async function uploadSegments(segments, {
  videoId,
  service,
  onProgress = () => {},
  wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
}) {
  const total = segments.reduce((sum, { blob }) => sum + blob.size, 0);
  let sent = 0;
  for (const segment of segments) {
    const report = (percent) => onProgress(((sent + segment.blob.size * percent / 100) / total) * 100);
    if (!segment.isUploaded) await sendFile(segment, { videoId, service, onProgress: report });
    if (!segment.isSaved) await confirm(segment, { videoId, service, wait });
    report(100);
    sent += segment.blob.size;
  }
  return segments.reduce((sum, { points }) => sum + points, 0);
}
