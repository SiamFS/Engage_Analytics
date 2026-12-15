import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import DetailedAnalytics from '../DetailedAnalytics';
import ApiService from '../../../../../utils/ApiService';
import { AuthContext } from '../../../../../contexts/AuthProvider/AuthProvider';

vi.mock('../../../../../utils/ApiService', () => ({ default: { get: vi.fn() } }));
vi.mock('../../../../../contexts/AuthProvider/AuthProvider', async () => {
  const { createContext } = await import('react');
  return { AuthContext: createContext(null) };
});

describe('DetailedAnalytics', () => {
  beforeEach(() => vi.resetAllMocks());
  afterEach(cleanup);

  it('lists only the ads of the company itself', async () => {
    ApiService.get.mockImplementation(async (endpoint) => (
      endpoint === 'user/videos/' ? [{ id: 4, title: 'Our own ad' }] : []
    ));
    render(
      <AuthContext.Provider value={{ user: { role: 'company' } }}><DetailedAnalytics /></AuthContext.Provider>,
    );
    await screen.findByText('Our own ad');
    await waitFor(() => expect(ApiService.get.mock.calls.some(([url]) => url.startsWith('video/4/'))).toBe(true));
    expect(ApiService.get.mock.calls.some(([url]) => url.startsWith('video-feed/'))).toBe(false);
  });
});
