import { describe, expect, it } from 'vitest';

import { getInitialLaunchingState } from './App';
import type { AuthSession } from './services/types';

const session: AuthSession = {
  id: 1,
  username: 'doctor',
  token: 'jwt-token',
  refreshToken: 'refresh-token',
};

describe('App startup gating', () => {
  it('starts in launching mode when a cached auth session exists', () => {
    expect(getInitialLaunchingState(session)).toBe(true);
  });

  it('does not start in launching mode when no auth session exists', () => {
    expect(getInitialLaunchingState(null)).toBe(false);
  });
});
