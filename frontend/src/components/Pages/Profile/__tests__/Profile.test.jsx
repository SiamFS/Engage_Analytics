import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { updateProfile } from 'firebase/auth';
import Profile from '../Profile';
import ApiService from '../../../../utils/ApiService';
import TokenService from '../../../../utils/TokenService';
import { AuthContext } from '../../../../contexts/AuthProvider/AuthProvider';

vi.mock('firebase/auth', () => ({ updateProfile: vi.fn(), sendEmailVerification: vi.fn() }));
vi.mock('../../../../firebase/firebase.config', () => ({ auth: { currentUser: { getIdToken: async () => 'token' } } }));
vi.mock('../../../../utils/ApiService', () => ({ default: { get: vi.fn(), patch: vi.fn() } }));
vi.mock('../../../../contexts/AuthProvider/AuthProvider', async () => {
  const { createContext } = await import('react');
  return { AuthContext: createContext(null) };
});

beforeEach(() => {
  localStorage.clear();
  ApiService.get.mockResolvedValue({ first_name: 'Test', last_name: 'Viewer', photo_url: '' });
  ApiService.patch.mockResolvedValue({});
  updateProfile.mockResolvedValue();
  vi.spyOn(TokenService, 'setToken').mockReturnValue(true);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('says the profile was saved and loads it again', async () => {
  render(
    <AuthContext.Provider value={{ user: { uid: 'u1', email: 'a@b.test', emailVerified: true } }}>
      <Profile />
    </AuthContext.Provider>,
  );
  await waitFor(() => expect(ApiService.get).toHaveBeenCalled());
  const loads = ApiService.get.mock.calls.length;
  fireEvent.click(await screen.findByText('Edit Profile'));
  fireEvent.click(screen.getByText('Save Changes'));
  await waitFor(() => expect(ApiService.get.mock.calls.length).toBeGreaterThan(loads));
  expect(screen.getByText('Profile updated successfully!')).toBeTruthy();
  expect(screen.queryByText(/Failed to update profile/)).toBeNull();
  expect(ApiService.patch).toHaveBeenCalledTimes(1);
});
