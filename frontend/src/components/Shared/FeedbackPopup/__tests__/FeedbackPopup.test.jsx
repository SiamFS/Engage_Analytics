import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import FeedbackPopup from '../FeedbackPopup';
import FeedbackService from '../../../../utils/FeedbackService';

vi.mock('../../../../utils/FeedbackService', () => ({
  default: { getActiveQuestions: vi.fn(), submitFeedback: vi.fn() },
}));

const QUESTIONS = [
  { id: 1, question_text: 'Rate the ad', question_type: 'star_rating', is_required: true, options: [] },
  { id: 2, question_text: 'Rate the music', question_type: 'star_rating', is_required: false, options: [] },
];

const open = async () => {
  render(<FeedbackPopup videoId={9} onClose={vi.fn()} />);
  fireEvent.click(screen.getByText('Rate This Ad'));
};

describe('FeedbackPopup', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    FeedbackService.getActiveQuestions.mockResolvedValue(QUESTIONS);
    FeedbackService.submitFeedback.mockResolvedValue({ points_awarded: 3 });
  });
  afterEach(cleanup);

  it('keeps the stars of each question apart and shows the real points', async () => {
    await open();
    const submit = await screen.findByText('Submit Feedback');
    expect(submit.disabled).toBe(true);
    fireEvent.click(screen.getAllByLabelText('5 stars')[0]);
    fireEvent.click(screen.getAllByLabelText('2 stars')[1]);
    fireEvent.click(submit);
    await screen.findByText(/You earned 3 points!/);
    expect(FeedbackService.submitFeedback).toHaveBeenCalledWith(
      expect.objectContaining({ video: 9, responses: { 1: 5, 2: 2, comment: '' } }),
    );
  });

  it('offers to rate or skip and says how many points it pays', () => {
    const onClose = vi.fn();
    const { rerender } = render(<FeedbackPopup videoId={9} points={3} onClose={onClose} />);
    expect(screen.getByText('Rate This Ad')).toBeTruthy();
    expect(screen.getByText('Skip')).toBeTruthy();
    expect(screen.getByText(/Earn 3 points/)).toBeTruthy();
    rerender(<FeedbackPopup videoId={9} points={0} onClose={onClose} />);
    expect(screen.getByText('Rating this ad earns 0 points.')).toBeTruthy();
  });

  it('says what the recording earned', () => {
    const { rerender } = render(<FeedbackPopup videoId={9} points={3} recordingPoints={5} onClose={vi.fn()} />);
    expect(screen.getByText('Recording saved. You earned 5 points!')).toBeTruthy();
    rerender(<FeedbackPopup videoId={9} points={3} onClose={vi.fn()} />);
    expect(screen.queryByText(/Recording saved/)).toBeNull();
  });

  it('does not promise points that were not paid', async () => {
    FeedbackService.submitFeedback.mockResolvedValue({ points_awarded: 0 });
    await open();
    fireEvent.click((await screen.findAllByLabelText('4 stars'))[0]);
    fireEvent.click(screen.getByText('Submit Feedback'));
    await screen.findByText('Feedback Submitted!');
    expect(screen.queryByText(/You earned/)).toBeNull();
  });

  it('offers another try when the questions do not load', async () => {
    FeedbackService.getActiveQuestions.mockRejectedValueOnce(new Error('offline'));
    await open();
    fireEvent.click(await screen.findByText('Try again'));
    await screen.findByText('Rate the ad');
  });

  it('loads the questions again when the server refuses the answers', async () => {
    FeedbackService.submitFeedback.mockRejectedValueOnce(Object.assign(new Error('Please answer: New'), { status: 400 }));
    await open();
    fireEvent.click((await screen.findAllByLabelText('4 stars'))[0]);
    fireEvent.click(screen.getByText('Submit Feedback'));
    await screen.findByText('Please answer: New');
    await waitFor(() => expect(FeedbackService.getActiveQuestions).toHaveBeenCalledTimes(2));
  });
});
