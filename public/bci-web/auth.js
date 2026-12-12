export function extractAuthBootstrap(rawUrl = window.location.href) {
  const url = new URL(rawUrl);
  const token = url.searchParams.get('authToken');
  if (!token) {
    return null;
  }

  return {
    token,
    backendBaseUrl: url.searchParams.get('backendBaseUrl') || '',
    refreshToken: url.searchParams.get('authRefreshToken') || '',
    userId: url.searchParams.get('authUserId') || '',
    username: url.searchParams.get('authUsername') || '',
  };
}