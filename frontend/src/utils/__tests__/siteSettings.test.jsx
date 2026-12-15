import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';

let module;
const Probe = () => {
  const { survey_points: points, isLoaded } = module.useSiteSettings();
  return <p>{`${points} ${isLoaded}`}</p>;
};
const answer = (data, ok = true) => Promise.resolve({ ok, json: () => Promise.resolve(data) });

describe('siteSettings', () => {
  beforeEach(async () => {
    vi.resetModules();
    vi.stubGlobal('fetch', vi.fn());
    module = await import('../siteSettings');
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('asks the server once for all components', async () => {
    fetch.mockReturnValue(answer({ survey_points: 8 }));
    render(<><Probe /><Probe /></>);
    expect(screen.getAllByText('3 false')).toHaveLength(2);
    await waitFor(() => expect(screen.getAllByText('8 true')).toHaveLength(2));
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('uses the defaults when the server fails and tries again later', async () => {
    fetch.mockReturnValueOnce(answer({}, false)).mockReturnValueOnce(answer({ survey_points: 8 }));
    const first = render(<Probe />);
    await screen.findByText('3 true');
    first.unmount();
    render(<Probe />);
    await screen.findByText('8 true');
  });

  it('shows what the admin just saved', async () => {
    fetch.mockReturnValue(answer({ survey_points: 8 }));
    render(<Probe />);
    await screen.findByText('8 true');
    module.updateSiteSettings({ survey_points: 2 });
    await screen.findByText('2 true');
  });
});
