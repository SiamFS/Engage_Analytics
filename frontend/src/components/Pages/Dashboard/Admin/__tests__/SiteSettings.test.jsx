import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import SiteSettings from '../SiteSettings';
import ApiService from '../../../../../utils/ApiService';

vi.mock('../../../../../utils/ApiService', () => ({ default: { get: vi.fn(), patch: vi.fn() } }));

const DEFAULTS = {
  recording_points: 5, survey_points: 3, point_value: 10, recording_enabled: true,
  require_full_watch: true, survey_enabled: true, max_devices: 5, frames_per_second: 1,
  max_frames: 600, min_confidence: 40, notification_days: 90,
};
const SETTINGS = {
  ...DEFAULTS,
  daily_analysis: false,
  defaults: DEFAULTS,
  limits: {
    recording_points: [0, 100], survey_points: [0, 100], point_value: [0, 1000], max_devices: [1, 20],
    frames_per_second: [1, 3], max_frames: [60, 1800], min_confidence: [20, 80], notification_days: [7, 365],
  },
  updated_by: null,
  updated_at: '2026-12-16T00:00:00Z',
};

const open = async (settings = SETTINGS) => {
  ApiService.get.mockResolvedValue(settings);
  ApiService.patch.mockImplementation(async (_, changes) => ({ ...settings, ...changes }));
  render(<SiteSettings />);
  await screen.findByText('Points');
};
const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const saveButton = () => screen.getByRole('button', { name: 'Save' });

describe('SiteSettings', () => {
  beforeEach(() => vi.resetAllMocks());
  afterEach(cleanup);

  it('sends only what changed', async () => {
    await open();
    expect(saveButton().disabled).toBe(true);
    type('Points for rating an ad', '7');
    fireEvent.click(screen.getByRole('switch', { name: 'Analyse new recordings every day' }));
    fireEvent.click(saveButton());
    await screen.findByText('Settings saved.');
    expect(ApiService.patch).toHaveBeenCalledWith('admin/settings/', { survey_points: 7, daily_analysis: true });
    expect(saveButton().disabled).toBe(true);
  });

  it.each(['', '-1', '2.5', '101'])('does not save the value "%s"', async (value) => {
    await open();
    type('Points for rating an ad', value);
    expect(screen.getByText('Enter a whole number from 0 to 100.')).toBeTruthy();
    expect(saveButton().disabled).toBe(true);
  });

  it('asks before the value of a point changes', async () => {
    await open();
    type('Value of one point (BDT)', '20');
    fireEvent.click(saveButton());
    expect(ApiService.patch).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByText('Change value'));
    await waitFor(() => expect(ApiService.patch).toHaveBeenCalledWith('admin/settings/', { point_value: 20 }));
  });

  it('keeps the typed values when saving fails', async () => {
    await open();
    ApiService.patch.mockRejectedValue(new Error('GitHub did not accept the daily run change.'));
    type('Points for rating an ad', '7');
    fireEvent.click(saveButton());
    await screen.findByText('GitHub did not accept the daily run change.');
    expect(screen.getByLabelText('Points for rating an ad').value).toBe('7');
  });

  it('locks the daily switch when GitHub cannot be reached', async () => {
    await open({ ...SETTINGS, daily_analysis: null });
    expect(screen.getByRole('switch', { name: 'Analyse new recordings every day' }).disabled).toBe(true);
    fireEvent.click(screen.getByText('Reset to default'));
    expect(saveButton().disabled).toBe(true);
  });

  it('goes back to the defaults, saved only after Save', async () => {
    await open({ ...SETTINGS, survey_points: 50 });
    fireEvent.click(screen.getByText('Reset to default'));
    expect(ApiService.patch).not.toHaveBeenCalled();
    fireEvent.click(saveButton());
    await waitFor(() => expect(ApiService.patch).toHaveBeenCalledWith('admin/settings/', { survey_points: 3 }));
  });
});
