import { describe, expect, it } from 'vitest';

import { extractAuthBootstrap } from './auth.js';

describe('bci-web auth bootstrap', () => {
  it('reads auth session from url query', () => {
    const auth = extractAuthBootstrap(
      'tauri://localhost/bci-web/index.html?authToken=jwt&authUserId=7&authUsername=doctor',
    );

    expect(auth).toEqual({
      token: 'jwt',
      backendBaseUrl: '',
      refreshToken: '',
      userId: '7',
      username: 'doctor',
    });
  });

  it('returns null when auth token is missing', () => {
    expect(extractAuthBootstrap('tauri://localhost/bci-web/index.html')).toBeNull();
  });
});
