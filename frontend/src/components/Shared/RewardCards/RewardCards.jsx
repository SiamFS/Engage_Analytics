import { Award, Camera, ThumbsUp } from 'lucide-react';
import { useSiteSettings } from '../../../utils/siteSettings';

const RewardCards = () => {
  const {
    recording_points: recordingPoints,
    survey_points: surveyPoints,
    point_value: pointValue,
    recording_enabled: isRecordingEnabled,
    survey_enabled: isSurveyEnabled,
  } = useSiteSettings();

  return (
    <div className="max-w-4xl mx-auto flex flex-wrap justify-center gap-6 [&>div]:w-full md:[&>div]:w-[calc((100%-3rem)/3)]">
      {isRecordingEnabled && recordingPoints > 0 && (
        <div className="card-base bg-elevated border-elevated-border p-6 text-center">
          <div className="w-12 h-12 bg-brand-500/20 rounded-xl flex items-center justify-center mx-auto mb-4">
            <Camera size={24} className="text-brand-400" />
          </div>
          <h3 className="text-lg font-semibold text-white mb-2">Watch with Webcam</h3>
          <p className="text-gray-400 text-sm mb-3">Earn <span className="text-yellow-400 font-bold">{recordingPoints} points</span> for each video you watch with your webcam enabled.</p>
          <p className="text-xs text-gray-500">One-time reward per video.</p>
        </div>
      )}
      {isSurveyEnabled && surveyPoints > 0 && (
        <div className="card-base bg-elevated border-elevated-border p-6 text-center">
          <div className="w-12 h-12 bg-purple-500/20 rounded-xl flex items-center justify-center mx-auto mb-4">
            <ThumbsUp size={24} className="text-purple-400" />
          </div>
          <h3 className="text-lg font-semibold text-white mb-2">Rate Ads</h3>
          <p className="text-gray-400 text-sm mb-3">Earn <span className="text-yellow-400 font-bold">{surveyPoints} points</span> for sharing your feedback on advertisements.</p>
          <p className="text-xs text-gray-500">Optional — submit after watching the ad.</p>
        </div>
      )}
      {pointValue > 0 && (
        <div className="card-base bg-elevated border-elevated-border p-6 text-center">
          <div className="w-12 h-12 bg-green-500/20 rounded-xl flex items-center justify-center mx-auto mb-4">
            <Award size={24} className="text-green-400" />
          </div>
          <h3 className="text-lg font-semibold text-white mb-2">Redeem Rewards</h3>
          <p className="text-gray-400 text-sm mb-3">Convert your points at a rate of <span className="text-green-400 font-bold">{pointValue} BDT per point</span>.</p>
          <p className="text-xs text-gray-500">Track your earnings on the dashboard.</p>
        </div>
      )}
    </div>
  );
};

export default RewardCards;
