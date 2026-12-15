export const UPLOAD_SESSION_MAX_AGE_MS = 50 * 60 * 1000;

export async function getUploadSession(current, blob, createSession, now = Date.now()) {
  if (current && current.blob === blob && now - current.issuedAt < UPLOAD_SESSION_MAX_AGE_MS) {
    return current;
  }
  const session = await createSession();
  return { ...session, blob, issuedAt: now };
}
