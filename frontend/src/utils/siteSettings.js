import { useEffect, useSyncExternalStore } from 'react';

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api';
const MAX_AGE_MS = 5 * 60 * 1000;
const TIMEOUT_MS = 5000;

const DEFAULTS = {
  recording_points: 5,
  survey_points: 3,
  point_value: 10,
  recording_enabled: true,
  require_full_watch: true,
  survey_enabled: true,
  max_devices: 5,
};

let current = null;
let loadedAt = 0;
let pending = null;
const listeners = new Set();

const publish = (settings) => {
  current = settings;
  listeners.forEach((listener) => listener());
};

const subscribe = (listener) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

const fetchSettings = async () => {
  try {
    const response = await fetch(`${API_BASE_URL}/site-settings/`, {
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!response.ok) throw new Error(`Status ${response.status}`);
    const settings = await response.json();
    loadedAt = Date.now();
    publish({ ...DEFAULTS, ...settings });
  } catch (error) {
    console.error('Could not load the site settings:', error);
    if (!current) publish(DEFAULTS);
  } finally {
    pending = null;
  }
};

const loadSiteSettings = () => {
  if (Date.now() - loadedAt < MAX_AGE_MS) return;
  pending ??= fetchSettings();
};

export const updateSiteSettings = (settings) => {
  loadedAt = Date.now();
  publish({ ...DEFAULTS, ...settings });
};

export const useSiteSettings = () => {
  const settings = useSyncExternalStore(subscribe, () => current);
  useEffect(loadSiteSettings, []);
  return { ...(settings ?? DEFAULTS), isLoaded: settings !== null };
};
