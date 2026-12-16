import { createRef } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import WebcamRecorder from '../WebcamRecorder';
import { uploadSegments } from '../../../../utils/recordingUpload';

vi.mock('../../../../utils/VideoService', () => ({ default: { getUserWebcamRecordings: async () => [] } }));
vi.mock('../../../../utils/FaceTracker', () => ({ FaceTracker: class {} }));
vi.mock('../../../../utils/recordingUpload', () => ({ uploadSegments: vi.fn() }));
vi.mock('../../../../utils/siteSettings', () => ({ useSiteSettings: () => ({ recording_points: 5 }) }));
vi.mock('../../../../utils/recordingSession', () => ({
  RecordingSession: class {
    finish = async () => [{}];
    finishSegment() {}
    discard() {}
    pause() {}
    record() {}
  },
}));

const finishAd = async () => {
  const ref = createRef();
  const onUploadFlowDone = vi.fn();
  render(
    <MemoryRouter>
      <WebcamRecorder ref={ref} isVideoPlaying={false} videoId={9} getAdTime={() => 0} onUploadFlowDone={onUploadFlowDone} />
    </MemoryRouter>,
  );
  await act(() => ref.current.stopAndUploadRecording());
  return onUploadFlowDone;
};

describe('WebcamRecorder after the ad', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });
  afterEach(cleanup);

  it('goes straight to the survey when the upload worked', async () => {
    uploadSegments.mockResolvedValue(5);
    const onUploadFlowDone = await finishAd();
    expect(onUploadFlowDone).toHaveBeenCalledExactlyOnceWith(5);
    expect(screen.queryByText('Continue')).toBeNull();
    expect(screen.getByText('Recording saved. You earned 5 points!')).toBeTruthy();
  });

  it('promises no points when none were paid', async () => {
    uploadSegments.mockResolvedValue(0);
    await finishAd();
    expect(screen.getByText('Recording saved.')).toBeTruthy();
  });

  it('waits for Retry or Continue when the upload failed', async () => {
    uploadSegments.mockRejectedValueOnce(new Error('No connection')).mockResolvedValueOnce(5);
    const onUploadFlowDone = await finishAd();
    expect(screen.getByText('No connection')).toBeTruthy();
    expect(onUploadFlowDone).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Retry'));
    await waitFor(() => expect(onUploadFlowDone).toHaveBeenCalledExactlyOnceWith(5));
    expect(screen.queryByText('Upload Failed')).toBeNull();
  });
});
