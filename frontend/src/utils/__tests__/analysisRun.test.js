import { describe, expect, it } from 'vitest';
import { isActiveRun, runProgressText } from '../analysisRun';

describe('runProgressText', () => {
  it.each([
    [null, 'No runs yet'],
    [{ status: 'idle', processed: 0, total: 0 }, 'No runs yet'],
    [{ status: 'running', processed: 0, total: 0 }, 'Starting… usually takes 1 to 2 minutes'],
    [{ status: 'running', processed: 0, total: 3 }, 'Analysing 1 of 3'],
    [{ status: 'running', processed: 3, total: 3 }, 'Saving results…'],
    [{ status: 'failed', error: 'no model' }, 'Last run failed: no model'],
    [{ status: 'done', processed: 0, total: 0 }, 'Last run: no new recordings'],
    [{ status: 'done', processed: 2, total: 2 }, 'Last run: 2 of 2 processed'],
  ])('%j shows "%s"', (run, text) => {
    expect(runProgressText(run)).toBe(text);
  });
});

describe('isActiveRun', () => {
  const now = Date.parse('2026-01-01T12:00:00Z');

  it('is true while a recent run is going', () => {
    expect(isActiveRun({ status: 'running', started_at: '2026-01-01T11:59:00Z' }, now)).toBe(true);
  });

  it('ignores finished runs and runs that stopped without finishing', () => {
    expect(isActiveRun({ status: 'done', started_at: '2026-01-01T11:59:00Z' }, now)).toBe(false);
    expect(isActiveRun({ status: 'running', started_at: '2026-01-01T10:00:00Z' }, now)).toBe(false);
    expect(isActiveRun(null, now)).toBe(false);
  });
});
