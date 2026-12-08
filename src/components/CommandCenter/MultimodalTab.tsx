import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Camera,
  CheckCircle2,
  Eye,
  Image as ImageIcon,
  Loader2,
  Mic,
  RefreshCw,
  Shield,
  ShieldAlert,
  Square,
  Trash2,
  Upload,
  Volume2,
  AlertTriangle
} from 'lucide-react';
import {
  localBrainClient,
  MultimodalPermissionKey,
  MultimodalReasonResponse,
  MultimodalStatusResponse,
  VisionAnalyzeResponse
} from '../../services/localBrainClient';
import { handTrackingService } from '../../services/handTracking';
import { speechService, VoiceLifecycleState } from '../../services/speechService';

interface MultimodalTabProps {
  sessionId: string;
  backendReachable: boolean;
}

const ALLOWED_IMAGE_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
  'image/bmp'
]);

const MAX_IMAGE_BYTES = 10 * 1024 * 1024;

export const MultimodalTab: React.FC<MultimodalTabProps> = ({ sessionId, backendReachable }) => {
  const [mmStatus, setMmStatus] = useState<MultimodalStatusResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [voiceState, setVoiceState] = useState<VoiceLifecycleState>(speechService.getLifecycleState());

  // Image input & preview state
  const [imagePreviewUrl, setImagePreviewUrl] = useState<string | null>(null);
  const [imageBase64, setImageBase64] = useState<string | null>(null);
  const [imageSource, setImageSource] = useState<'upload' | 'camera_frame' | 'screenshot'>('upload');
  const [imageName, setImageName] = useState<string>('');
  const [visionMode, setVisionMode] = useState<'auto' | 'metadata' | 'ocr' | 'vqa'>('auto');
  const [maxResolution, setMaxResolution] = useState<number>(1024);
  const [question, setQuestion] = useState<string>('');
  const [projectId, setProjectId] = useState<string>('');

  const [busy, setBusy] = useState(false);
  const [visionResult, setVisionResult] = useState<VisionAnalyzeResponse | null>(null);
  const [reasonResult, setReasonResult] = useState<MultimodalReasonResponse | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [checkingModelId, setCheckingModelId] = useState<string | null>(null);
  const [cleanupNotice, setCleanupNotice] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const refresh = useCallback(async () => {
    if (!backendReachable) {
      setMmStatus(null);
      return;
    }
    setLoading(true);
    try {
      const st = await localBrainClient.getMultimodalStatus();
      setMmStatus(st);
    } finally {
      setLoading(false);
    }
  }, [backendReachable]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const id = window.setInterval(() => {
      setVoiceState(speechService.getLifecycleState());
    }, 500);
    return () => window.clearInterval(id);
  }, []);

  const handleTogglePermission = async (key: MultimodalPermissionKey) => {
    if (!mmStatus) return;
    const next = !mmStatus.privacy.permissions[key];
    const updated = await localBrainClient.setMultimodalPermission(key, next);
    if (updated) {
      setMmStatus((prev) => (prev ? { ...prev, privacy: updated } : prev));
    }
  };

  const handleFileChange = (file: File | null) => {
    if (!file) return;
    setErrorMsg(null);
    setVisionResult(null);
    setReasonResult(null);

    if (!ALLOWED_IMAGE_TYPES.has(file.type)) {
      setErrorMsg('Unsupported file type. Use PNG, JPEG, WEBP, GIF, or BMP (SVG/HTML blocked).');
      return;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      setErrorMsg('Image exceeds 10 MB safety limit.');
      return;
    }

    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = typeof reader.result === 'string' ? reader.result : '';
      if (!dataUrl.startsWith('data:image/')) {
        setErrorMsg('Failed to read image bytes.');
        return;
      }
      setImagePreviewUrl(dataUrl);
      setImageBase64(dataUrl);
      setImageSource('upload');
      setImageName(file.name);
    };
    reader.onerror = () => setErrorMsg('Unable to read selected image file.');
    reader.readAsDataURL(file);
  };

  const handleCaptureCameraFrame = () => {
    setErrorMsg(null);
    if (!mmStatus?.privacy.permissions.camera) {
      setErrorMsg('Grant explicit Camera permission below before capturing a frame.');
      return;
    }
    const stream = handTrackingService.getStream();
    if (!stream) {
      setErrorMsg('Optical camera sensor is offline. Enable camera in the Vision HUD first.');
      return;
    }
    const track = stream.getVideoTracks()[0];
    if (!track) {
      setErrorMsg('No active video track found.');
      return;
    }
    const video = document.createElement('video');
    video.srcObject = stream;
    video.muted = true;
    video.playsInline = true;
    void video
      .play()
      .then(() => {
        const w = Math.min(maxResolution, video.videoWidth || 640);
        const ratio = video.videoWidth > 0 ? video.videoHeight / video.videoWidth : 0.75;
        const h = Math.max(1, Math.round(w * ratio));
        const canvas = document.createElement('canvas');
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext('2d');
        if (ctx) {
          ctx.drawImage(video, 0, 0, w, h);
          const dataUrl = canvas.toDataURL('image/png');
          setImagePreviewUrl(dataUrl);
          setImageBase64(dataUrl);
          setImageSource('camera_frame');
          setImageName(`camera-frame-${w}x${h}.png`);
        }
        video.srcObject = null;
      })
      .catch(() => setErrorMsg('Could not capture frame from active camera stream.'));
  };

  const handleAnalyzeImage = async () => {
    if (!imageBase64 || busy) return;
    setBusy(true);
    setErrorMsg(null);
    setReasonResult(null);
    try {
      const res = await localBrainClient.analyzeVision({
        image_base64: imageBase64,
        source: imageSource,
        mode: visionMode,
        question: question.trim(),
        max_resolution: maxResolution
      });
      setVisionResult(res);
      if (!res.ok) {
        setErrorMsg(res.error || 'Vision analysis failed. No cloud fallback was used.');
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleMultimodalReason = async () => {
    const cleanQ = question.trim();
    if (!cleanQ || busy) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await localBrainClient.reasonMultimodal({
        question: cleanQ,
        session_id: sessionId,
        project_id: projectId.trim() || null,
        image_base64: imageBase64 || undefined,
        image_source: imageSource,
        vision_mode: visionMode,
        max_resolution: maxResolution
      });
      setReasonResult(res);
      if (res.vision) setVisionResult(res.vision);
      if (!res.ok) {
        setErrorMsg(res.error || 'Multimodal reasoning could not complete locally.');
      }
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const handleCancelAndInterrupt = async () => {
    speechService.interruptAndCancel();
    await localBrainClient.cancelMultimodal();
    setBusy(false);
    setVoiceState(speechService.getLifecycleState());
    await refresh();
  };

  const handleCleanup = async () => {
    setImagePreviewUrl(null);
    setImageBase64(null);
    setImageName('');
    setVisionResult(null);
    setReasonResult(null);
    const out = await localBrainClient.cleanupMultimodalMedia(sessionId);
    if (out) {
      setCleanupNotice(
        `Cleaned ${out.removed_temp_files} temp file(s) and ${out.cleared_session_visuals} session visual record(s).`
      );
      window.setTimeout(() => setCleanupNotice(null), 4000);
    }
    await refresh();
  };

  const handleHealthCheck = async (modelId: string) => {
    setCheckingModelId(modelId);
    try {
      await localBrainClient.runMultimodalHealthCheck(modelId);
      await refresh();
    } finally {
      setCheckingModelId(null);
    }
  };

  const perms = mmStatus?.privacy.permissions;
  const isRecordingMic = Boolean(mmStatus?.privacy.recording_indicators.microphone || voiceState === 'LISTENING');
  const isRecordingCam = Boolean(mmStatus?.privacy.recording_indicators.camera);

  return (
    <div className="space-y-3 text-[11px] font-mono text-cyan-100">
      {/* Top Status & Voice Activity Strip */}
      <div className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg bg-black/50 border border-cyan-500/25">
        <div className="flex items-center gap-2">
          <span className="px-2 py-0.5 rounded border border-emerald-500/40 bg-emerald-950/40 text-emerald-300 text-[10px] font-bold">
            LOCAL_ONLY
          </span>
          <span className="flex items-center gap-1.5 text-[10px] text-cyan-200">
            {voiceState === 'SPEAKING' ? (
              <Volume2 className="w-3.5 h-3.5 text-cyan-300" />
            ) : (
              <Mic className="w-3.5 h-3.5 text-cyan-400" />
            )}
            VOICE: <strong className="text-white">{voiceState}</strong>
          </span>
          {/* Compact Voice Activity Visualizer */}
          <div className="flex items-end gap-0.5 h-3.5 px-1" aria-label="Voice activity indicator">
            {[0.4, 0.9, 0.6, 1.0, 0.5].map((scale, idx) => (
              <span
                key={idx}
                className={`w-0.5 rounded-full transition-all duration-150 ${
                  voiceState === 'LISTENING'
                    ? 'bg-emerald-400 animate-pulse'
                    : voiceState === 'SPEAKING'
                    ? 'bg-cyan-300 animate-pulse'
                    : voiceState === 'PROCESSING'
                    ? 'bg-amber-400 animate-pulse'
                    : 'bg-cyan-800'
                }`}
                style={{
                  height:
                    voiceState === 'LISTENING' || voiceState === 'SPEAKING'
                      ? `${Math.round(scale * 14)}px`
                      : voiceState === 'PROCESSING'
                      ? '7px'
                      : '3px'
                }}
              />
            ))}
          </div>
          {(isRecordingMic || isRecordingCam) && (
            <span className="px-1.5 py-0.5 rounded bg-rose-600/30 border border-rose-400/60 text-rose-200 text-[9px] font-bold">
              ● REC {isRecordingMic ? 'MIC' : ''}{isRecordingMic && isRecordingCam ? '+' : ''}{isRecordingCam ? 'CAM' : ''}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => void handleCancelAndInterrupt()}
            className="px-2 py-1 rounded border border-rose-500/40 bg-rose-950/30 text-rose-200 hover:bg-rose-900/40 text-[10px] flex items-center gap-1"
            title="Interrupt speech and cancel active vision/voice jobs"
          >
            <Square className="w-2.5 h-2.5" /> Interrupt
          </button>
          <button
            type="button"
            onClick={() => void handleCleanup()}
            className="px-2 py-1 rounded border border-cyan-500/30 bg-black/50 text-cyan-200 hover:bg-cyan-500/15 text-[10px] flex items-center gap-1"
            title="Clean temporary uploaded images and session visual cache"
          >
            <Trash2 className="w-3 h-3" /> Cleanup
          </button>
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={loading || !backendReachable}
            className="p-1 rounded border border-cyan-500/30 hover:bg-cyan-500/15 text-cyan-200"
            title="Refresh multimodal status"
          >
            <RefreshCw className={`w-3 h-3 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {!backendReachable && (
        <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-400/40 text-amber-200 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
          <span>Python Local AI Backend is offline. Start uvicorn locally to run multimodal analysis.</span>
        </div>
      )}

      {errorMsg && (
        <div role="alert" className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-400/40 text-rose-200 flex items-start gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5 text-rose-400" />
          <span>{errorMsg}</span>
        </div>
      )}

      {cleanupNotice && (
        <div className="p-2 rounded-lg bg-emerald-500/10 border border-emerald-400/40 text-emerald-200 text-[10px]">
          {cleanupNotice}
        </div>
      )}

      {/* Explicit Permission Prompts */}
      <div className="p-2.5 rounded-lg bg-[#04101f]/80 border border-cyan-500/20 space-y-2">
        <div className="flex items-center justify-between text-[10px] text-cyan-300">
          <span className="flex items-center gap-1.5 font-bold">
            <Shield className="w-3.5 h-3.5" /> EXPLICIT PRIVACY PERMISSIONS (NO BACKGROUND RECORDING)
          </span>
          <span className="text-cyan-400/60">
            Temp files: {mmStatus?.privacy.temp_media_files ?? 0}
          </span>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-1.5">
          {(['microphone', 'camera', 'screenshot', 'wake_word'] as MultimodalPermissionKey[]).map((key) => {
            const granted = Boolean(perms?.[key]);
            return (
              <button
                key={key}
                type="button"
                disabled={!backendReachable || !mmStatus}
                onClick={() => void handleTogglePermission(key)}
                className={`px-2 py-1.5 rounded border text-[10px] uppercase tracking-wider transition ${
                  granted
                    ? 'border-emerald-400/60 bg-emerald-500/15 text-emerald-200 font-bold'
                    : 'border-cyan-500/25 bg-black/50 text-cyan-400/80 hover:border-cyan-400/50'
                }`}
              >
                {key.replace('_', ' ')}: {granted ? 'ON' : 'OFF'}
              </button>
            );
          })}
        </div>
      </div>

      {/* Vision Input, Preview & Multimodal Question */}
      <div className="grid grid-cols-1 md:grid-cols-12 gap-3">
        <div className="md:col-span-5 p-2.5 rounded-lg bg-black/45 border border-cyan-500/25 space-y-2">
          <div className="flex items-center justify-between text-[10px] text-cyan-300 font-bold">
            <span className="flex items-center gap-1">
              <ImageIcon className="w-3.5 h-3.5" /> IMAGE / FRAME INPUT
            </span>
            <select
              value={maxResolution}
              onChange={(e) => setMaxResolution(Number(e.target.value))}
              aria-label="Max image resolution"
              className="bg-black/70 border border-cyan-500/30 rounded px-1.5 py-0.5 text-[9px] text-cyan-200"
            >
              <option value={512}>Max 512px</option>
              <option value={768}>Max 768px</option>
              <option value={1024}>Max 1024px</option>
              <option value={1536}>Max 1536px</option>
            </select>
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif,image/bmp"
            onChange={(e) => handleFileChange(e.target.files?.[0] || null)}
            className="hidden"
          />

          {imagePreviewUrl ? (
            <div className="relative rounded border border-cyan-400/40 overflow-hidden bg-black/80">
              <img
                src={imagePreviewUrl}
                alt="Selected visual input preview"
                className="w-full h-32 object-contain"
              />
              <div className="px-2 py-1 bg-black/75 text-[9px] text-cyan-300 flex items-center justify-between">
                <span className="truncate">{imageName}</span>
                <span className="uppercase text-cyan-400/75">{imageSource}</span>
              </div>
            </div>
          ) : (
            <div className="h-32 rounded border border-dashed border-cyan-500/35 flex flex-col items-center justify-center text-cyan-400/60 text-[10px] p-2 text-center">
              <Eye className="w-5 h-5 mb-1 opacity-60" />
              <span>Upload PNG/JPEG/WEBP/GIF/BMP or capture an authorized camera frame</span>
            </div>
          )}

          <div className="flex gap-1.5">
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              className="flex-1 py-1.5 rounded border border-cyan-400/50 bg-cyan-500/15 hover:bg-cyan-500/25 text-white text-[10px] flex items-center justify-center gap-1"
            >
              <Upload className="w-3 h-3" /> Upload Image
            </button>
            <button
              type="button"
              onClick={handleCaptureCameraFrame}
              className="flex-1 py-1.5 rounded border border-cyan-500/35 bg-black/60 hover:bg-cyan-500/15 text-cyan-200 text-[10px] flex items-center justify-center gap-1"
            >
              <Camera className="w-3 h-3" /> Grab Cam
            </button>
          </div>
        </div>

        <div className="md:col-span-7 p-2.5 rounded-lg bg-black/45 border border-cyan-500/25 space-y-2">
          <div className="grid grid-cols-2 gap-2">
            <label className="text-[10px] text-cyan-400/80">
              Vision Mode
              <select
                value={visionMode}
                onChange={(e) => setVisionMode(e.target.value as 'auto' | 'metadata' | 'ocr' | 'vqa')}
                className="mt-1 w-full bg-black/70 border border-cyan-500/30 rounded px-2 py-1 text-cyan-100"
              >
                <option value="auto">Auto (VLM → OCR → Metadata)</option>
                <option value="metadata">Metadata Only</option>
                <option value="ocr">Local OCR Text</option>
                <option value="vqa">Local VLM Q&amp;A</option>
              </select>
            </label>
            <label className="text-[10px] text-cyan-400/80">
              Project Memory Scope (optional)
              <input
                type="text"
                value={projectId}
                onChange={(e) => setProjectId(e.target.value)}
                placeholder="e.g. jarvis-core"
                className="mt-1 w-full bg-black/70 border border-cyan-500/30 rounded px-2 py-1 text-cyan-100"
              />
            </label>
          </div>

          <textarea
            rows={2}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask a question about the image or project context..."
            className="w-full bg-black/70 border border-cyan-500/30 rounded p-2 text-cyan-50 placeholder:text-cyan-500/40"
          />

          <div className="flex gap-2">
            <button
              type="button"
              disabled={!backendReachable || !imageBase64 || busy}
              onClick={() => void handleAnalyzeImage()}
              className="flex-1 py-1.5 rounded border border-cyan-400/60 bg-cyan-500/15 hover:bg-cyan-500/25 disabled:opacity-40 text-white font-bold flex items-center justify-center gap-1.5"
            >
              {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Eye className="w-3.5 h-3.5" />}
              Inspect Image
            </button>
            <button
              type="button"
              disabled={!backendReachable || !question.trim() || busy}
              onClick={() => void handleMultimodalReason()}
              className="flex-1 py-1.5 rounded bg-cyan-500 hover:bg-cyan-400 disabled:opacity-40 text-slate-950 font-bold flex items-center justify-center gap-1.5"
            >
              {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
              Reason Locally
            </button>
          </div>

          {visionResult && (
            <div className="p-2 rounded bg-[#03101d] border border-cyan-500/30 space-y-1 text-[10px]">
              <div className="flex flex-wrap items-center justify-between gap-1">
                <span className="font-bold text-cyan-200">
                  VISION CAPABILITY: {visionResult.capability_level || visionResult.error_code || 'NONE'}
                </span>
                <span className="text-cyan-400/70">
                  {visionResult.metadata
                    ? `${visionResult.metadata.format.toUpperCase()} · ${visionResult.metadata.width}×${visionResult.metadata.height} · ${(visionResult.metadata.size_bytes / 1024).toFixed(1)} KB`
                    : ''}
                </span>
              </div>
              {visionResult.limitation_note && (
                <p className="text-amber-200/90">{visionResult.limitation_note}</p>
              )}
              {visionResult.ocr?.text && (
                <div className="p-1.5 rounded bg-black/60 border border-cyan-500/20 whitespace-pre-wrap text-cyan-100">
                  <strong className="text-cyan-400">OCR:</strong> {visionResult.ocr.text}
                </div>
              )}
              {visionResult.vlm?.answer && (
                <div className="p-1.5 rounded bg-black/60 border border-emerald-500/30 text-emerald-100">
                  <strong className="text-emerald-300">VLM:</strong> {visionResult.vlm.answer}
                </div>
              )}
              {visionResult.privacy?.sensitive_content_detected && (
                <p className="text-rose-300 font-bold">
                  Sensitive content detected ({visionResult.privacy.sensitive_reasons.join(', ')}) — auto memory save blocked.
                </p>
              )}
            </div>
          )}

          {reasonResult && reasonResult.reply && (
            <div className="p-2 rounded bg-emerald-950/25 border border-emerald-500/35 text-emerald-100 whitespace-pre-wrap">
              <div className="text-[9px] text-emerald-300 mb-1">
                MULTIMODAL REPLY · {reasonResult.model_id} · LOCAL_ONLY · NO CLOUD FALLBACK
              </div>
              {reasonResult.reply}
            </div>
          )}
        </div>
      </div>

      {/* Multimodal Model Capability Registry */}
      <div className="p-2.5 rounded-lg bg-[#04101f]/80 border border-cyan-500/20 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px]">
          <span className="font-bold text-cyan-300">
            LOCAL MULTIMODAL MODEL REGISTRY (NO AUTO-DOWNLOAD)
          </span>
          <span className="text-cyan-400/70">
            Verified Ready: {mmStatus?.models_summary.verified_ready_count ?? 0} / {mmStatus?.models_summary.total_models ?? 0}
          </span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-[10px] border-collapse">
            <thead>
              <tr className="border-b border-cyan-500/20 text-cyan-400/75">
                <th className="py-1 pr-2">Model</th>
                <th className="py-1 pr-2">Type</th>
                <th className="py-1 pr-2">Runtime</th>
                <th className="py-1 pr-2">Health Check</th>
                <th className="py-1">Action</th>
              </tr>
            </thead>
            <tbody>
              {(mmStatus?.models_summary.models || []).map((m) => (
                <tr key={m.model_id} className="border-b border-cyan-500/10">
                  <td className="py-1.5 pr-2 text-white">{m.name}</td>
                  <td className="py-1.5 pr-2 uppercase text-cyan-300">{m.model_type}</td>
                  <td className="py-1.5 pr-2 text-cyan-200/80">{m.runtime}</td>
                  <td className="py-1.5 pr-2">
                    <span
                      className={`px-1.5 py-0.5 rounded border text-[9px] uppercase ${
                        m.ready
                          ? 'border-emerald-400/50 bg-emerald-950/40 text-emerald-300'
                          : m.installed
                          ? 'border-amber-400/50 bg-amber-950/40 text-amber-200'
                          : 'border-zinc-600 bg-zinc-900/50 text-zinc-400'
                      }`}
                    >
                      {m.ready ? 'READY (VERIFIED)' : `${m.availability} / ${m.inference_health_status}`}
                    </span>
                  </td>
                  <td className="py-1.5">
                    <button
                      type="button"
                      disabled={checkingModelId === m.model_id}
                      onClick={() => void handleHealthCheck(m.model_id)}
                      className="px-2 py-0.5 rounded border border-cyan-500/30 hover:bg-cyan-500/15 text-[9px] text-cyan-200"
                    >
                      {checkingModelId === m.model_id ? 'Checking...' : 'Probe'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {mmStatus?.resources && (
          <div className="text-[9px] text-cyan-400/65 flex flex-wrap justify-between gap-2 pt-1">
            <span>{mmStatus.resources.hardware_profile}</span>
            <span>
              Camera sample: {mmStatus.resources.target_camera_sample_hz} Hz · Max concurrent: V={mmStatus.resources.limits.max_concurrent_vision}, A={mmStatus.resources.limits.max_concurrent_voice}
            </span>
          </div>
        )}
      </div>
    </div>
  );
};
