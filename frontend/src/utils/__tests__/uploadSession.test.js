import { describe, it, expect, vi } from 'vitest';
import { getUploadSession, UPLOAD_SESSION_MAX_AGE_MS } from '../uploadSession';

const create = () => vi.fn().mockResolvedValue({ uploadUrl: 'u', recordingId: 7, filename: 'f' });

describe('getUploadSession', () => {
  it('reuses the same recording when the same blob is retried', async () => {
    const createSession = create();
    const blob = {};
    const first = await getUploadSession(null, blob, createSession, 1000);
    const retry = await getUploadSession(first, blob, createSession, 2000);
    expect(retry).toBe(first);
    expect(createSession).toHaveBeenCalledTimes(1);
  });

  it('requests a new session once the upload link is about to expire', async () => {
    const createSession = create();
    const blob = {};
    const first = await getUploadSession(null, blob, createSession, 0);
    await getUploadSession(first, blob, createSession, UPLOAD_SESSION_MAX_AGE_MS);
    expect(createSession).toHaveBeenCalledTimes(2);
  });

  it('requests a new session for a different recording', async () => {
    const createSession = create();
    const first = await getUploadSession(null, {}, createSession, 0);
    await getUploadSession(first, {}, createSession, 1);
    expect(createSession).toHaveBeenCalledTimes(2);
  });
});
