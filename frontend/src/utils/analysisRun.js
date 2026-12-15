const STALE_AFTER_MS = 60 * 60 * 1000;

export const isActiveRun = (run, now = Date.now()) =>
  run?.status === 'running' && now - new Date(run.started_at).getTime() < STALE_AFTER_MS;

export const runProgressText = (run) => {
  if (!run) return 'No runs yet';
  const processed = run.processed || 0;
  const total = run.total || 0;
  if (run.status === 'idle') return 'No runs yet';
  if (run.status === 'running') {
    if (total === 0) return 'Starting… usually takes 1 to 2 minutes';
    if (processed >= total) return 'Saving results…';
    return `Analysing ${processed + 1} of ${total}`;
  }
  if (run.status === 'failed') return `Last run failed: ${run.error || 'Unknown error'}`;
  if (total === 0) return 'Last run: no new recordings';
  return `Last run: ${processed} of ${total} processed`;
};
