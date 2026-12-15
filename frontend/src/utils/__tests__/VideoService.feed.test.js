import { beforeEach, describe, expect, it, vi } from 'vitest';
import VideoService from '../VideoService';
import ApiService from '../ApiService';

vi.mock('../ApiService', () => ({ default: { get: vi.fn() } }));

const batch = (from, count) => Array.from({ length: count }, (_, i) => ({ id: from + i }));

describe('getVideoFeed', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    VideoService.clearCache();
    VideoService._cache.videoFeedTime = 0;
  });

  it('loads every page once and drops repeated videos', async () => {
    ApiService.get.mockResolvedValueOnce(batch(0, 100)).mockResolvedValueOnce(batch(99, 30));
    expect(await VideoService.getVideoFeed()).toHaveLength(129);
    expect(ApiService.get.mock.calls.map(([url]) => url)).toEqual([
      'video-feed/?limit=100&offset=0', 'video-feed/?limit=100&offset=100',
    ]);
  });

  it('stops after one page when there are few videos', async () => {
    ApiService.get.mockResolvedValueOnce(batch(0, 6));
    expect(await VideoService.getVideoFeed()).toHaveLength(6);
    expect(ApiService.get).toHaveBeenCalledTimes(1);
  });
});
