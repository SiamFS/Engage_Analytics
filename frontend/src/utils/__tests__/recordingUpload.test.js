import { beforeEach, describe, expect, it, vi } from 'vitest';
import { uploadSegments } from '../recordingUpload';

const failure = (status) => Object.assign(new Error(`status ${status}`), { status });
const segment = (text = 'data', type = 'video/webm') => ({ blob: new Blob([text], { type }), timeMap: [[0, 0]] });

describe('uploadSegments', () => {
  let service, options, nextId;

  beforeEach(() => {
    nextId = 0;
    service = {
      initiateWebcamUpload: vi.fn(async () => { nextId += 1; return { upload_url: `u${nextId}`, recording_id: nextId }; }),
      uploadFileToBlob: vi.fn(async (_url, _file, progress) => progress(100)),
      markWebcamUploadComplete: vi.fn(async () => ({ points_awarded: 0 })),
    };
    options = { videoId: 9, service, wait: vi.fn(async () => {}) };
  });

  it('sends every part with its own timeline and adds up the points', async () => {
    service.markWebcamUploadComplete.mockResolvedValueOnce({ points_awarded: 5 });
    const progress = [];
    const points = await uploadSegments([segment('aa'), segment('bb', 'video/mp4')], {
      ...options, onProgress: (p) => progress.push(p),
    });
    expect(points).toBe(5);
    expect(service.markWebcamUploadComplete.mock.calls).toEqual([[9, 1, [[0, 0]]], [9, 2, [[0, 0]]]]);
    expect(service.uploadFileToBlob.mock.calls.map(([, file]) => file.name.split('.').pop())).toEqual(['webm', 'mp4']);
    expect(progress).toEqual([50, 50, 100, 100]);
  });

  it('retries only the confirmation when the server is briefly away', async () => {
    service.markWebcamUploadComplete.mockRejectedValueOnce(failure(503)).mockRejectedValueOnce(new Error('offline'));
    await uploadSegments([segment()], options);
    expect(service.markWebcamUploadComplete).toHaveBeenCalledTimes(3);
    expect(service.uploadFileToBlob).toHaveBeenCalledTimes(1);
  });

  it('continues where it stopped when the viewer presses Retry', async () => {
    const segments = [segment('a'), segment('b')];
    service.markWebcamUploadComplete.mockResolvedValueOnce({ points_awarded: 5 });
    service.uploadFileToBlob.mockImplementationOnce(async () => {}).mockRejectedValueOnce(new Error('offline'));
    await expect(uploadSegments(segments, options)).rejects.toThrow('offline');
    expect(await uploadSegments(segments, options)).toBe(5);
    expect(service.initiateWebcamUpload).toHaveBeenCalledTimes(2);
    expect(service.uploadFileToBlob).toHaveBeenCalledTimes(3);
    expect(service.markWebcamUploadComplete).toHaveBeenCalledTimes(2);
  });

  it('does not send the file again when only the confirmation failed', async () => {
    const segments = [segment()];
    service.markWebcamUploadComplete
      .mockRejectedValueOnce(failure(500)).mockRejectedValueOnce(failure(500)).mockRejectedValueOnce(failure(500));
    await expect(uploadSegments(segments, options)).rejects.toThrow('500');
    await uploadSegments(segments, options);
    expect(service.uploadFileToBlob).toHaveBeenCalledTimes(1);
  });

  it.each([404, 409])('sends the file again after %i', async (status) => {
    const segments = [segment()];
    service.markWebcamUploadComplete.mockRejectedValueOnce(failure(status));
    await expect(uploadSegments(segments, options)).rejects.toThrow();
    expect(service.markWebcamUploadComplete).toHaveBeenCalledTimes(1);
    await uploadSegments(segments, options);
    expect(service.uploadFileToBlob).toHaveBeenCalledTimes(2);
  });
});
