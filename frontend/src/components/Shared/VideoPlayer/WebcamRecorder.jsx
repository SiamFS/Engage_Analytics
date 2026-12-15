import { useRef, useState, useEffect, forwardRef, useImperativeHandle } from 'react';
import PropTypes from 'prop-types';
import { Modal, Button, Alert, Select } from 'flowbite-react';
import { Camera, CameraOff, Info, RefreshCw, SwitchCamera, Eye, EyeOff, ArrowLeft, CheckCircle } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import VideoService from '../../../utils/VideoService';
import { FaceTracker } from '../../../utils/FaceTracker';
import { useToast } from '../../../utils/ToastService';
import { FaceGate } from '../../../utils/faceGate';
import { RecordingSession } from '../../../utils/recordingSession';
import { uploadSegments } from '../../../utils/recordingUpload';
import { useSiteSettings } from '../../../utils/siteSettings';

const STORAGE_KEY = 'wc_recording_indicator_visible';
const CONSENT_KEY = 'wc_webcam_consent';
const FACE_PRE_CHECK_LONG_MS = 5000;
const FACE_PRE_CHECK_SHORT_MS = 2000;
const FACE_PRE_CHECK_DURATION_THRESHOLD = 15;

const VIRTUAL_CAMERA_KEYWORDS = ['obs', 'virtual', 'ndi', 'manycam', 'snap camera', 'epoccam', 'ivcam', 'youcam', 'splitcam', 'mmhmm', 'logi tune'];

const CAMERA_ERRORS = {
  NotAllowedError: 'Camera access is blocked. Allow it in your browser settings and try again.',
  SecurityError: 'Camera access is blocked. Allow it in your browser settings and try again.',
  NotReadableError: 'Camera may be in use by another application.',
  OverconstrainedError: 'This camera is not available any more.',
  NotFoundError: 'No camera found or camera is disabled.',
  AbortError: 'Camera access was aborted.',
};

const computePreCheckMs = (duration) => {
  if (!duration || Number.isNaN(duration) || duration <= 0) return FACE_PRE_CHECK_LONG_MS;
  return duration <= FACE_PRE_CHECK_DURATION_THRESHOLD ? FACE_PRE_CHECK_SHORT_MS : FACE_PRE_CHECK_LONG_MS;
};

const getStoredConsent = () => {
  try { return localStorage.getItem(CONSENT_KEY); } catch { return null; }
};

const setStoredConsent = (value) => {
  try { localStorage.setItem(CONSENT_KEY, value); } catch { /* ignore */ }
};

const stopStream = (stream) => stream?.getTracks().forEach((track) => track.stop());

const listCameras = async () => {
  const devices = await navigator.mediaDevices.enumerateDevices();
  return devices.filter((device) => device.kind === 'videoinput');
};

const isVirtualCamera = ({ label = '' }) =>
  VIRTUAL_CAMERA_KEYWORDS.some((keyword) => label.toLowerCase().includes(keyword));

const queryCameraPermission = async () => {
  try {
    return (await navigator.permissions.query({ name: 'camera' })).state;
  } catch {
    return 'prompt';
  }
};

const WebcamRecorder = forwardRef(({ 
  isVideoPlaying, 
  videoId,
  videoDuration,
  getAdTime,
  onPermissionChange,
  onError,
  showControls,
  onFaceBlockedChange,
  onRecordingAdChange,
  onUploadFlowDone,
}, ref) => {
  const navigate = useNavigate();
  const hasReward = useSiteSettings().recording_points > 0;
  const { toasts, addToast, dismissToast, clearToasts } = useToast();
  const [webcamPermission, setWebcamPermission] = useState('pending'); 
  const [showPermissionModal, setShowPermissionModal] = useState(false);
  const [cameraError, setCameraError] = useState('');
  const [stream, setStream] = useState(null);
  const [recorderState, setRecorderState] = useState('idle');
  const [isFaceBlocked, setIsFaceBlocked] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [isUploading, setIsUploading] = useState(false);
  const [uploadError, setUploadError] = useState(null);
  const [uploadComplete, setUploadComplete] = useState(false);
  const [pointsEarned, setPointsEarned] = useState(0);
  const [videoDevices, setVideoDevices] = useState([]);
  const [selectedDeviceId, setSelectedDeviceId] = useState('');
  const [showDeviceSelector, setShowDeviceSelector] = useState(false);
  const [hasExistingRecording, setHasExistingRecording] = useState(false);
  const [showRecordingIndicator, setShowRecordingIndicator] = useState(() => {
    try {
      const stored = localStorage.getItem(STORAGE_KEY);
      return stored !== null ? stored === 'true' : true;
    } catch {
      return true;
    }
  });

  const webcamRef = useRef(null);
  const streamRef = useRef(null);
  const cameraRequestRef = useRef(0);
  const pendingSegmentsRef = useRef([]);
  const gateToastRef = useRef(null);
  const latestRef = useRef({});
  latestRef.current = { getAdTime, videoDuration, hasExistingRecording, onFaceBlockedChange };

  const [session] = useState(() => new RecordingSession({
    getAdTime: () => latestRef.current.getAdTime(),
    onStateChange: setRecorderState,
  }));

  const [faceGate] = useState(() => new FaceGate((state, previous) => {
    const isBlocked = faceGate.isBlocked;
    setIsFaceBlocked(isBlocked);
    latestRef.current.onFaceBlockedChange?.(isBlocked);

    dismissToast(gateToastRef.current);
    if (state === 'checking') {
      gateToastRef.current = addToast('Position your face in the center of the camera', 'info', 8000);
    } else if (state === 'away') {
      gateToastRef.current = addToast('Face not detected — video paused', 'warning', 0);
    } else if (previous === 'away') {
      gateToastRef.current = addToast('Resumed', 'success', 2000);
    } else if (state === 'skipped') {
      gateToastRef.current = addToast('Face not detected — verification skipped', 'warning', 5000);
    }
  }));

  const [pipPos, setPipPos] = useState({ x: 16, y: 72 });
  const pipPosRef = useRef(pipPos);
  pipPosRef.current = pipPos;
  const dragRef = useRef({ dragging: false, startX: 0, startY: 0, startPosX: 0, startPosY: 0 });

  const handlePipMouseDown = (e) => {
    dragRef.current.dragging = true;
    dragRef.current.startX = e.clientX;
    dragRef.current.startY = e.clientY;
    dragRef.current.startPosX = pipPosRef.current.x;
    dragRef.current.startPosY = pipPosRef.current.y;
    document.body.style.userSelect = 'none';
  };

  useEffect(() => {
    const handleMouseMove = (e) => {
      if (!dragRef.current.dragging) return;
      const dx = e.clientX - dragRef.current.startX;
      const dy = e.clientY - dragRef.current.startY;
      const newX = Math.max(0, Math.min(window.innerWidth - 220, dragRef.current.startPosX + dx));
      const newY = Math.max(0, Math.min(window.innerHeight - 190, dragRef.current.startPosY + dy));
      setPipPos({ x: newX, y: newY });
    };
    const handleMouseUp = () => {
      dragRef.current.dragging = false;
      document.body.style.userSelect = '';
    };
    window.addEventListener('mousemove', handleMouseMove);
    window.addEventListener('mouseup', handleMouseUp);
    return () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
      document.body.style.userSelect = '';
    };
  }, []);

  const closeCamera = () => {
    cameraRequestRef.current += 1;
    session.finishSegment();
    stopStream(streamRef.current);
    streamRef.current = null;
    setStream(null);
  };

  const refreshCameras = async () => {
    const cameras = await listCameras().catch(() => []);
    setVideoDevices(cameras);
    setSelectedDeviceId((current) => (
      cameras.some(({ deviceId }) => deviceId === current) ? current : cameras[0]?.deviceId || ''
    ));
    return cameras;
  };

  const openDeviceSelector = async () => {
    if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
    await refreshCameras();
    setShowDeviceSelector(true);
  };

  const handleCameraLost = () => {
    closeCamera();
    openDeviceSelector();
  };

  const startCamera = async (deviceId = '') => {
    closeCamera();
    const request = cameraRequestRef.current;
    const opened = await navigator.mediaDevices.getUserMedia({
      video: {
        ...(deviceId && { deviceId: { exact: deviceId } }),
        width: { ideal: 640 },
        height: { ideal: 480 },
      },
      audio: false,
    });
    if (request !== cameraRequestRef.current) {
      stopStream(opened);
      return;
    }

    streamRef.current = opened;
    const [track] = opened.getVideoTracks();
    track.onended = handleCameraLost;
    setSelectedDeviceId(track.getSettings().deviceId || deviceId);
    const cameras = await refreshCameras();
    if (request !== cameraRequestRef.current) return;

    if (isVirtualCamera(track)) {
      addToast('Software camera detected — quality may vary', 'warning', 6000);
    }
    setStoredConsent('granted');
    setCameraError('');
    setWebcamPermission('granted');
    setShowPermissionModal(false);
    setShowDeviceSelector(false);
    if (cameras.length > 0) setStream(opened);
  };

  const handleCameraError = (error) => {
    console.error('Camera error:', error);
    const message = CAMERA_ERRORS[error.name] || 'Unknown error accessing webcam.';
    closeCamera();
    setCameraError(message);
    setWebcamPermission('denied');
    setShowDeviceSelector(false);
    if (error.name === 'NotAllowedError') {
      setStoredConsent('denied');
      setShowPermissionModal(true);
    } else {
      addToast(message, 'error', 8000);
    }
  };

  useEffect(() => {
    let isCurrent = true;
    const prepare = async () => {
      const consent = getStoredConsent() || await queryCameraPermission();
      if (!isCurrent) return;
      if (consent === 'granted') {
        await startCamera().catch(handleCameraError);
      } else if (consent === 'denied' && !getStoredConsent()) {
        setStoredConsent('denied');
        setWebcamPermission('denied');
      } else {
        setShowPermissionModal(true);
      }
    };
    prepare();

    return () => {
      isCurrent = false;
      closeCamera();
      session.discard();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    onPermissionChange?.(webcamPermission);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [webcamPermission]);

  useEffect(() => {
    let isCurrent = true;
    setHasExistingRecording(false);
    VideoService.getUserWebcamRecordings(videoId).then((recordings) => {
      if (!isCurrent || !recordings.some((r) => r.upload_status === 'completed')) return;
      session.discard();
      setHasExistingRecording(true);
      addToast('You already recorded this ad', 'info', 4000);
    });
    return () => {
      isCurrent = false;
      session.discard();
    };
  }, [videoId, session, addToast]);

  const pipVisible = webcamPermission === 'granted' && videoDevices.length > 0;

  useEffect(() => {
    const preview = webcamRef.current;
    if (!stream || !pipVisible || !preview) return undefined;

    let isCurrent = true;
    let preCheckTimer = null;
    const tracker = new FaceTracker();
    preview.srcObject = stream;

    tracker.init().then((isReady) => {
      if (!isCurrent) return;
      if (!isReady) {
        addToast('Face verification unavailable — recording still works', 'info', 4000);
        return;
      }
      faceGate.start();
      tracker.start(
        preview,
        (result) => faceGate.result(result, performance.now()),
        () => faceGate.open(),
      );
      preCheckTimer = setTimeout(
        () => faceGate.skipCheck(),
        computePreCheckMs(latestRef.current.videoDuration),
      );
    });

    return () => {
      isCurrent = false;
      clearTimeout(preCheckTimer);
      tracker.destroy();
      faceGate.open();
      preview.srcObject = null;
    };
  }, [stream, pipVisible, faceGate, addToast]);

  const isRecordingAd = Boolean(stream) && !hasExistingRecording;

  useEffect(() => {
    onRecordingAdChange?.(isRecordingAd);
    return () => onRecordingAdChange?.(false);
  }, [isRecordingAd, onRecordingAdChange]);

  const shouldRecord = Boolean(stream) && isVideoPlaying && !isFaceBlocked && !hasExistingRecording;

  useEffect(() => {
    if (shouldRecord && stream.active) {
      session.record(stream);
    } else {
      session.pause();
    }
  }, [shouldRecord, stream, recorderState, session]);

  const uploadPending = async () => {
    setIsUploading(true);
    setUploadProgress(0);
    setUploadError(null);
    try {
      const points = await uploadSegments(pendingSegmentsRef.current, {
        videoId,
        service: VideoService,
        onProgress: setUploadProgress,
      });
      pendingSegmentsRef.current = [];
      setPointsEarned(points);
      setHasExistingRecording(true);
      setUploadComplete(true);
    } catch (error) {
      console.error('Error uploading recording:', error);
      setUploadError(error.message || 'Failed to upload recording. Please try again.');
      onError?.('Upload failed: ' + error.message);
    }
  };

  useImperativeHandle(ref, () => ({
    stopAndUploadRecording: async () => {
      const segments = await session.finish();
      if (latestRef.current.hasExistingRecording || segments.length === 0) {
        onUploadFlowDone?.();
        return;
      }
      pendingSegmentsRef.current = segments;
      await uploadPending();
    },
  }));

  const closeUploadOverlay = () => {
    pendingSegmentsRef.current = [];
    setIsUploading(false);
    setUploadComplete(false);
    setUploadError(null);
    clearToasts();
    onUploadFlowDone?.();
  };

  const isSending = isUploading && !uploadComplete;

  useEffect(() => {
    if (!isSending) return undefined;
    const warn = (event) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [isSending]);

  const toggleRecordingIndicator = () => {
    if (!pipVisible) {
      openDeviceSelector();
      return;
    }
    setShowRecordingIndicator(prev => {
      const next = !prev;
      try {
        localStorage.setItem(STORAGE_KEY, String(next));
      } catch { /* ignore */ }
      return next;
    });
  };

  // Detect fullscreen for repositioning
  const [isFullscreen, setIsFullscreen] = useState(false);
  useEffect(() => {
    const handleChange = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener('fullscreenchange', handleChange);
    return () => document.removeEventListener('fullscreenchange', handleChange);
  }, []);

  return (
    <>
      {/* Webcam PiP preview — top-left, below navbar in normal mode */}
      {pipVisible && (
        <div
          className={`${isFullscreen ? 'absolute' : 'fixed'} z-50`}
          style={{ top: pipPos.y, left: pipPos.x }}
          onMouseDown={handlePipMouseDown}
        >
          <div className={`transition-all duration-300 ${showRecordingIndicator ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}>
            <div className="relative rounded-lg overflow-hidden border-2 border-surface-500 shadow-lg bg-black" style={{ width: '160px', height: '120px' }}>
              <video
                ref={webcamRef}
                autoPlay
                playsInline
                muted
                className="w-full h-full object-cover"
              />
              {hasExistingRecording && (
                <div className="absolute top-1 left-1 right-1 flex items-center bg-brand-600/80 px-1.5 py-0.5 rounded text-xs text-white">
                  <CameraOff size={10} className="mr-1 shrink-0" />
                  <span className="truncate">Already recorded</span>
                </div>
              )}
              {!hasExistingRecording && recorderState === 'recording' && (
                <div className="absolute top-1 left-1 flex items-center bg-red-600/80 px-1.5 py-0.5 rounded text-xs text-white">
                  <div className="h-2 w-2 bg-red-500 rounded-full mr-1 animate-pulse" />
                  REC
                </div>
              )}
              {!hasExistingRecording && recorderState === 'paused' && (
                <div className="absolute top-1 left-1 flex items-center bg-yellow-600/80 px-1.5 py-0.5 rounded text-xs text-white">
                  <div className="h-2 w-2 bg-yellow-400 rounded-full mr-1" />
                  PAUSED
                </div>
              )}
              {videoDevices.length > 1 && showRecordingIndicator && (
                <button 
                  onClick={openDeviceSelector}
                  className="absolute bottom-1 right-1 bg-gray-900/70 backdrop-blur-sm p-1 rounded-full text-white hover:bg-gray-800/80 transition-colors"
                  title="Change camera"
                  type="button"
                >
                  <SwitchCamera size={14} />
                </button>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Eye toggle — above the controls bar at top-right */}
      <button
        onClick={toggleRecordingIndicator}
        className={`absolute top-4 right-4 z-30 flex items-center bg-gray-900/80 backdrop-blur-sm p-2 rounded-full text-white hover:bg-gray-800/80 transition-all duration-300 ${showControls || pipVisible ? 'opacity-100' : 'opacity-0 pointer-events-none'}`}
        title={showRecordingIndicator ? 'Hide camera preview' : 'Show camera preview'}
        type="button"
      >
        {showRecordingIndicator ? <EyeOff size={14} /> : <Eye size={14} />}
      </button>
      
      {/* Info banner — click to open permission modal */}
      {webcamPermission === 'denied' && isVideoPlaying && (
        <button
          onClick={() => setShowPermissionModal(true)}
          className="absolute bottom-0 left-0 right-0 z-20 px-4 py-2 bg-surface/80 backdrop-blur-sm border-t border-elevated-border hover:bg-surface-600 transition-colors cursor-pointer text-left"
          type="button"
        >
          <p className="text-gray-300 text-xs text-center">
            <CameraOff size={12} className="inline mr-1" />
            Webcam off — enable camera access to {hasReward ? 'get your rewards' : 'record your reactions'}
          </p>
        </button>
      )}

      {/* Toast notifications overlay — max 2 visible, auto-dismiss sticky toasts */}
      {toasts.length > 0 && (
        <div className="absolute bottom-20 left-1/2 -translate-x-1/2 z-50 flex flex-col gap-1.5 items-center pointer-events-none max-w-[90%]">
          {toasts.slice(0, 2).map(t => (
            <div
              key={t.id}
              className={`px-3 py-1.5 rounded-lg shadow-lg text-xs font-medium text-white truncate max-w-full ${
                t.type === 'success' ? 'bg-green-600/90' :
                t.type === 'warning' ? 'bg-yellow-600/90' :
                t.type === 'error' ? 'bg-red-600/90' :
                'bg-brand-600/90'
              }`}
              onClick={() => dismissToast(t.id)}
              role="alert"
            >
              {t.message}
            </div>
          ))}
          {toasts.length > 2 && (
            <div className="text-xs text-gray-400">+{toasts.length - 2} more</div>
          )}
        </div>
      )}

      {/* Upload overlay — progress, success, error */}
      {isUploading && (
        <div className="fixed inset-0 bg-black/80 flex flex-col items-center justify-center z-50">
          <div className="max-w-md w-full p-6 bg-gray-800 rounded-lg">
            {uploadComplete ? (
              <div className="flex flex-col items-center">
                <div className="w-16 h-16 bg-green-900/40 rounded-full flex items-center justify-center mb-4">
                  <CheckCircle className="text-green-400" size={36} />
                </div>
                <h3 className="text-xl font-semibold text-white mb-2">Upload Complete</h3>
                <p className="text-gray-400 mb-6 text-center">
                  Your webcam recording has been uploaded successfully.
                  {pointsEarned > 0 && ` You earned ${pointsEarned} points!`}
                </p>
                <Button
                  color="blue"
                  onClick={closeUploadOverlay}
                  className="min-w-[180px]"
                >
                  <ArrowLeft className="mr-2 h-4 w-4" />
                  Continue
                </Button>
              </div>
            ) : uploadError ? (
              <div className="flex flex-col items-center">
                <div className="w-16 h-16 bg-red-900/40 rounded-full flex items-center justify-center mb-4">
                  <CameraOff className="text-red-400" size={36} />
                </div>
                <h3 className="text-xl font-semibold text-white mb-2">Upload Failed</h3>
                <p className="text-gray-400 mb-2 text-center">{uploadError}</p>
                <p className="text-gray-500 mb-6 text-sm text-center">
                  Press Retry to keep your recording{hasReward && ' and earn your reward'}.
                </p>
                <div className="flex gap-3">
                  <Button
                    color="gray"
                    onClick={closeUploadOverlay}
                  >
                    <ArrowLeft className="mr-2 h-4 w-4" />
                    Continue
                  </Button>
                  <Button
                    color="blue"
                    onClick={uploadPending}
                  >
                    <RefreshCw className="mr-2 h-4 w-4" />
                    Retry
                  </Button>
                </div>
              </div>
            ) : (
              <>
                <h3 className="text-xl font-semibold text-white mb-4">Uploading Recording</h3>
                <div className="mb-4">
                  <div className="h-2 w-full bg-elevated rounded-full overflow-hidden">
                    <div 
                      className="h-full bg-brand-500 transition-all duration-300"
                      style={{ width: `${uploadProgress}%` }}
                    />
                  </div>
                  <p className="text-white mt-2 text-center">{Math.round(uploadProgress)}%</p>
                </div>
                <Alert color="warning">
                  <div className="flex items-center">
                    <Info className="h-4 w-4 mr-2" />
                    <span>Please don&apos;t close this window until upload completes</span>
                  </div>
                </Alert>
              </>
            )}
          </div>
        </div>
      )}
      
      {/* Permission request modal — close navigates to home + persists deny */}
      <Modal
        show={showPermissionModal}
        onClose={() => {
          setStoredConsent('denied');
          setShowPermissionModal(false);
          navigate('/');
        }}
        size="md"
        dismissible
        theme={{ content: { inner: 'relative flex max-h-[90dvh] flex-col rounded-lg bg-gray-800 shadow' } }}
      >
        <Modal.Header className="bg-elevated text-white border-b border-elevated-border">
          <p className="text-white">
          Webcam Recording
          </p>
        </Modal.Header>
        <Modal.Body className="bg-gray-800 text-gray-300">
          <div className="flex flex-col items-center">
            <Camera size={48} className="text-brand-400 mb-4" />
            <p className="mb-4 text-center">
              Enable your webcam to {hasReward ? 'earn rewards' : 'record your reactions'} while watching.
              Your reactions help creators understand what works.
            </p>
            {hasReward && (
              <Alert color="warning" className="mb-4 w-full">
                <p>Without your webcam, you won&apos;t earn any rewards during playback.</p>
              </Alert>
            )}
            {cameraError && <p className="text-red-400 text-sm text-center">{cameraError}</p>}
          </div>
        </Modal.Body>
        <Modal.Footer className="bg-elevated border-t border-elevated-border">
          <div className="flex justify-center w-full">
            <Button
              color="blue"
              onClick={() => startCamera().catch(handleCameraError)}
              className="min-w-[180px]"
            >
              <Camera className="mr-2 h-4 w-4" />
              Allow Webcam
            </Button>
          </div>
        </Modal.Footer>
      </Modal>
      
      {/* Camera device selector modal */}
      <Modal
        show={showDeviceSelector}
        onClose={() => setShowDeviceSelector(false)}
        size="md"
        dismissible
        theme={{ content: { inner: 'relative flex max-h-[90dvh] flex-col rounded-lg bg-gray-800 shadow' } }}
      >
        {videoDevices.length > 0 && (
          <div className="bg-elevated text-white border-b border-elevated-border px-6 py-4 text-lg font-semibold">
            Select Camera
          </div>
        )}
        <Modal.Body className="bg-gray-800 text-gray-300">
          <div className="flex flex-col">
            {videoDevices.length > 0 ? (
              <>
                <p className="mb-4">
                  Please select which camera you want to use for recording:
                </p>
                <div className="mb-4">
                  <Select
                    id="camera-selector"
                    value={selectedDeviceId}
                    onChange={(e) => setSelectedDeviceId(e.target.value)}
                    className="bg-surface-600 text-white border-surface-500"
                  >
                    {videoDevices.map((device, index) => (
                      <option key={device.deviceId} value={device.deviceId}>
                        {device.label || `Camera ${index + 1}`}
                      </option>
                    ))}
                  </Select>
                </div>
              </>
            ) : (
              <div className="text-center py-4">
                <CameraOff size={48} className="mx-auto text-gray-500 mb-4" />
                <p className="text-gray-300 mb-2">
                  No cameras detected. Without a webcam, your emotional reactions won&apos;t be recorded.
                </p>
                <Button
                  color="dark"
                  onClick={() => navigate('/')}
                  className="mt-4"
                >
                  <ArrowLeft className="mr-2 h-5 w-5" />
                  Go to Home
                </Button>
              </div>
            )}
          </div>
        </Modal.Body>
        {videoDevices.length > 0 && (
          <Modal.Footer className="bg-elevated border-t border-elevated-border">
            <div className="flex justify-center w-full">
              <Button
                color="blue"
                onClick={() => startCamera(selectedDeviceId).catch(handleCameraError)}
                disabled={!selectedDeviceId}
                className="min-w-[200px]"
              >
                <Camera className="mr-2 h-4 w-4" />
                Use Selected Camera
              </Button>
            </div>
          </Modal.Footer>
        )}
      </Modal>
      
    </>
  );
});

WebcamRecorder.displayName = 'WebcamRecorder';

WebcamRecorder.propTypes = {
  isVideoPlaying: PropTypes.bool.isRequired,
  videoId: PropTypes.oneOfType([PropTypes.string, PropTypes.number]).isRequired,
  videoDuration: PropTypes.number,
  getAdTime: PropTypes.func.isRequired,
  onPermissionChange: PropTypes.func,
  onError: PropTypes.func,
  showControls: PropTypes.bool,
  onFaceBlockedChange: PropTypes.func,
  onRecordingAdChange: PropTypes.func,
  onUploadFlowDone: PropTypes.func,
};

export default WebcamRecorder;