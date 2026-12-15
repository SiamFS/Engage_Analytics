import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';

const setEmail = vi.fn();
const setPassword = vi.fn();

vi.mock('../../Authcommon/useAuth', () => ({
  useLoginForm: () => ({ email: '', password: '', setEmail, setPassword, setShowPassword: vi.fn(), handleEmailLogin: vi.fn() }),
  useGoogleAuth: () => ({ handleGoogleLogin: vi.fn(), setCachedGoogleAccount: vi.fn() }),
}));

const open = async (email, password) => {
  vi.stubEnv('VITE_DEMO_ADMIN_EMAIL', email);
  vi.stubEnv('VITE_DEMO_ADMIN_PASSWORD', password);
  const { default: Login } = await import('../Login');
  render(<MemoryRouter><Login /></MemoryRouter>);
};

describe('demo admin button', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.clearAllMocks();
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllEnvs();
  });

  it('is hidden when no demo account is set', async () => {
    await open('', '');
    expect(screen.queryByText('Fill demo admin')).toBeNull();
  });

  it('fills both fields with one click', async () => {
    await open('demo@example.test', 'demo-password');
    fireEvent.click(screen.getByText('Fill demo admin'));
    expect(setEmail).toHaveBeenCalledWith('demo@example.test');
    expect(setPassword).toHaveBeenCalledWith('demo-password');
  });
});
