import { useEffect, useState } from 'react';
import PropTypes from 'prop-types';
import { Modal } from 'flowbite-react';
import { AlertCircle, CheckCircle, Loader2, RotateCcw, Save, Settings } from 'lucide-react';
import ApiService from '../../../../utils/ApiService';
import { updateSiteSettings } from '../../../../utils/siteSettings';

const ENDPOINT = 'admin/settings/';

const SECTIONS = [
  {
    title: 'Automatic jobs',
    fields: [
      {
        name: 'daily_analysis',
        label: 'Analyse new recordings every day',
        help: 'Runs on GitHub around 12:10 in Bangladesh. When off, use "Run analysis now" for each video.',
      },
    ],
  },
  {
    title: 'Points',
    fields: [
      { name: 'recording_points', label: 'Points for a webcam recording', help: 'Paid once per viewer and ad.' },
      { name: 'survey_points', label: 'Points for rating an ad', help: 'Paid once per viewer and ad.' },
      { name: 'point_value', label: 'Value of one point (BDT)', help: 'Also changes the value of points people already have.' },
    ],
  },
  {
    title: 'Viewers',
    fields: [
      { name: 'recording_enabled', label: 'Webcam recording', help: 'When off, ads play without the camera.' },
      { name: 'require_full_watch', label: 'No skipping ahead while recording', help: 'Viewers can always go back.' },
      { name: 'survey_enabled', label: 'Survey after an ad', help: 'When off, nobody is asked to rate an ad.' },
      { name: 'max_devices', label: 'Devices per account', help: 'People who already use more devices stay signed in.' },
    ],
  },
  {
    title: 'Analysis',
    note: 'Used from the next analysis. More pictures are more exact, but slower.',
    fields: [
      { name: 'frames_per_second', label: 'Pictures checked per second' },
      { name: 'max_frames', label: 'Most pictures per recording', help: 'Longer recordings are cut off here.' },
      { name: 'min_confidence', label: 'How sure the model must be (%)', help: 'Less certain pictures are left out of the charts.' },
      { name: 'notification_days', label: 'Keep notifications (days)', help: 'Older ones are removed after an analysis.' },
    ],
  },
];

const NAMES = SECTIONS.flatMap(({ fields }) => fields.map(({ name }) => name));

const isValid = (value, [min, max]) => /^\d+$/.test(value) && Number(value) >= min && Number(value) <= max;

const getChanges = (saved, draft) => Object.fromEntries(
  NAMES.filter((name) => String(draft[name]) !== String(saved[name]))
    .map((name) => [name, saved.limits[name] ? Number(draft[name]) : draft[name]]),
);

const Switch = ({ id, label, isOn, isDisabled, onChange }) => (
  <button
    id={id}
    type="button"
    role="switch"
    aria-checked={isOn}
    aria-label={label}
    disabled={isDisabled}
    onClick={() => onChange(!isOn)}
    className={`relative w-11 h-6 shrink-0 rounded-full transition-colors focus-visible:ring-2 focus-visible:ring-brand-400 disabled:opacity-40 disabled:cursor-not-allowed ${
      isOn ? 'bg-brand-600' : 'bg-surface-500'
    }`}
  >
    <span
      className={`absolute top-0.5 left-0.5 w-5 h-5 rounded-full bg-white shadow transition-transform ${
        isOn ? 'translate-x-5' : 'translate-x-0'
      }`}
    />
  </button>
);

Switch.propTypes = {
  id: PropTypes.string.isRequired,
  label: PropTypes.string.isRequired,
  isOn: PropTypes.bool.isRequired,
  isDisabled: PropTypes.bool,
  onChange: PropTypes.func.isRequired,
};

const SettingRow = ({ field, value, limits, onChange }) => {
  const isUnavailable = value === null;
  const hasError = Boolean(limits) && !isValid(String(value), limits);

  return (
    <div className="flex items-center justify-between gap-4 px-5 py-4">
      <div className="min-w-0">
        <label htmlFor={field.name} className="text-sm font-medium text-white">{field.label}</label>
        {field.help && <p className="text-xs text-gray-400 mt-0.5">{field.help}</p>}
        {isUnavailable && <p className="text-xs text-yellow-400 mt-1">GitHub cannot be reached right now, so this cannot be changed.</p>}
        {hasError && <p className="text-xs text-red-400 mt-1">Enter a whole number from {limits[0]} to {limits[1]}.</p>}
      </div>
      {limits ? (
        <input
          id={field.name}
          type="number"
          inputMode="numeric"
          min={limits[0]}
          max={limits[1]}
          value={value}
          aria-invalid={hasError}
          onChange={(e) => onChange(field.name, e.target.value)}
          className={`w-24 shrink-0 bg-surface-600 text-gray-200 border rounded-lg px-3 py-2 text-sm text-right outline-none focus:ring-2 focus:ring-brand-500/50 ${
            hasError ? 'border-red-500' : 'border-surface-500 focus:border-brand-500'
          }`}
        />
      ) : (
        <Switch
          id={field.name}
          label={field.label}
          isOn={Boolean(value)}
          isDisabled={isUnavailable}
          onChange={(isOn) => onChange(field.name, isOn)}
        />
      )}
    </div>
  );
};

SettingRow.propTypes = {
  field: PropTypes.shape({
    name: PropTypes.string.isRequired,
    label: PropTypes.string.isRequired,
    help: PropTypes.string,
  }).isRequired,
  value: PropTypes.oneOfType([PropTypes.bool, PropTypes.number, PropTypes.string]),
  limits: PropTypes.arrayOf(PropTypes.number),
  onChange: PropTypes.func.isRequired,
};

const SiteSettings = () => {
  const [saved, setSaved] = useState(null);
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState('');
  const [isSaving, setIsSaving] = useState(false);
  const [isDone, setIsDone] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);

  const show = (settings) => {
    setSaved(settings);
    setDraft(Object.fromEntries(NAMES.map((name) => [name, settings[name]])));
  };

  const load = async () => {
    setError('');
    try {
      show(await ApiService.get(ENDPOINT));
    } catch (err) {
      if (err.name !== 'AbortError') setError(err.message || 'Failed to load the settings');
    }
  };

  useEffect(() => {
    load();
  }, []);

  if (!saved) {
    return (
      <div className="max-w-2xl mx-auto px-4 py-20 text-center">
        {error ? (
          <>
            <p className="text-red-300">{error}</p>
            <button type="button" onClick={load} className="mt-4 px-4 py-2 bg-surface-600 text-gray-200 rounded-lg hover:bg-surface-500">
              Retry
            </button>
          </>
        ) : (
          <Loader2 size={32} className="mx-auto text-gray-400 animate-spin" aria-label="Loading" />
        )}
      </div>
    );
  }

  const changes = getChanges(saved, draft);
  const hasChanges = Object.keys(changes).length > 0;
  const hasErrors = Object.entries(saved.limits).some(([name, limits]) => !isValid(String(draft[name]), limits));

  const change = (name, value) => {
    setIsDone(false);
    setDraft((previous) => ({ ...previous, [name]: value }));
  };

  const resetToDefault = () => {
    setIsDone(false);
    setDraft({
      ...saved.defaults,
      daily_analysis: saved.daily_analysis === null ? null : false,
    });
  };

  const save = async () => {
    setShowConfirm(false);
    setIsSaving(true);
    setError('');
    try {
      const settings = await ApiService.patch(ENDPOINT, changes);
      show(settings);
      updateSiteSettings(settings);
      setIsDone(true);
    } catch (err) {
      setError(err.message || 'Failed to save the settings');
    } finally {
      setIsSaving(false);
    }
  };

  const handleSave = () => {
    if ('point_value' in changes) setShowConfirm(true);
    else save();
  };

  return (
    <div className="max-w-2xl mx-auto px-4 py-6">
      <div className="flex items-center gap-2 mb-1">
        <Settings size={24} className="text-brand-400" />
        <h1 className="text-2xl font-bold text-white">Settings</h1>
      </div>
      <p className="text-sm text-gray-400 mb-6">
        {saved.updated_by
          ? `Last changed by ${saved.updated_by} on ${new Date(saved.updated_at).toLocaleString()}.`
          : 'Nothing has been changed yet.'}
      </p>

      <div className="space-y-6">
        {SECTIONS.map(({ title, note, fields }) => (
          <section key={title} className="bg-elevated rounded-xl border border-elevated-border shadow-md">
            <div className="px-5 py-4 border-b border-elevated-border">
              <h2 className="text-lg font-medium text-white">{title}</h2>
              {note && <p className="text-sm text-gray-400 mt-1">{note}</p>}
            </div>
            <div className="divide-y divide-elevated-border">
              {fields.map((field) => (
                <SettingRow
                  key={field.name}
                  field={field}
                  value={draft[field.name]}
                  limits={saved.limits[field.name]}
                  onChange={change}
                />
              ))}
            </div>
          </section>
        ))}
      </div>

      <div className="sticky bottom-0 mt-6 py-4 bg-surface flex flex-wrap items-center justify-end gap-3">
        <div className="mr-auto text-sm" aria-live="polite">
          {error && <p className="text-red-300 flex items-center gap-2"><AlertCircle size={16} className="shrink-0" />{error}</p>}
          {!error && isDone && <p className="text-green-300 flex items-center gap-2"><CheckCircle size={16} className="shrink-0" />Settings saved.</p>}
          {!error && !isDone && hasChanges && <p className="text-yellow-300">You have unsaved changes.</p>}
        </div>
        <button
          type="button"
          onClick={resetToDefault}
          disabled={isSaving}
          className="inline-flex items-center gap-2 px-4 py-2.5 bg-surface-600 hover:bg-surface-500 text-gray-200 text-sm font-medium rounded-lg transition-colors disabled:opacity-50"
        >
          <RotateCcw size={16} />
          Reset to default
        </button>
        <button
          type="button"
          onClick={handleSave}
          disabled={!hasChanges || hasErrors || isSaving}
          className="inline-flex items-center gap-2 px-6 py-2.5 bg-brand-600 hover:bg-brand-700 text-white text-sm font-medium rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {isSaving ? <Loader2 size={16} className="animate-spin" /> : <Save size={16} />}
          {isSaving ? 'Saving...' : 'Save'}
        </button>
      </div>

      <Modal
        show={showConfirm}
        onClose={() => setShowConfirm(false)}
        size="md"
        dismissible
        theme={{ content: { inner: 'relative flex max-h-[90dvh] flex-col rounded-lg bg-gray-800 shadow' } }}
      >
        <Modal.Body className="bg-gray-800 rounded-lg">
          <h2 className="text-lg font-semibold text-white mb-2">Change the value of a point?</h2>
          <p className="text-sm text-gray-300 mb-6">
            One point goes from {saved.point_value} BDT to {draft.point_value} BDT. This also counts for points people already have.
          </p>
          <div className="flex justify-end gap-3">
            <button type="button" onClick={() => setShowConfirm(false)} className="px-4 py-2 bg-surface-600 hover:bg-surface-500 text-gray-200 text-sm rounded-lg">
              Cancel
            </button>
            <button type="button" onClick={save} className="px-4 py-2 bg-brand-600 hover:bg-brand-700 text-white text-sm rounded-lg">
              Change value
            </button>
          </div>
        </Modal.Body>
      </Modal>
    </div>
  );
};

export default SiteSettings;
