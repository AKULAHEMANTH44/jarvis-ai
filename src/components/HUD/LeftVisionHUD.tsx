import React, { useRef, useEffect, useState } from 'react';
import { HolographicPanel } from '../Common/HolographicPanel';
import { GestureCalibrationSettings, GestureDetectionResult } from '../../types/gesture';
import { Camera, Eye, Sliders, Hand, ShieldAlert, Sparkles, ChevronDown, ChevronUp } from 'lucide-react';
import { audioService } from '../../services/soundFx';
import { CameraPermissionStatus, handTrackingService } from '../../services/handTracking';
import { renderHandSkeletonOverlay } from '../../utils/handSkeletonRenderer';

interface LeftVisionHUDProps {
  isCameraActive: boolean;
  cameraError?: string | null;
  cameraPermissionStatus?: CameraPermissionStatus;
  onToggleCamera: () => void;
  gestureResult: GestureDetectionResult | null;
  calibration: GestureCalibrationSettings;
  onUpdateCalibration: (cal: Partial<GestureCalibrationSettings>) => void;
  onResetCalibration?: () => void;
  onRecalibrateNeutral?: () => void;
  onCaptureVisionFrame?: (dataUrl: string) => void;
  videoRef?: React.RefObject<HTMLVideoElement | null>;
}

export const LeftVisionHUD: React.FC<LeftVisionHUDProps> = ({
  isCameraActive,
  cameraError,
  cameraPermissionStatus,
  onToggleCamera,
  gestureResult,
  calibration,
  onUpdateCalibration,
  onResetCalibration,
  onRecalibrateNeutral,
  onCaptureVisionFrame
}) => {
  const drawerVideoRef = useRef<HTMLVideoElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [showCalibration, setShowCalibration] = useState<boolean>(false);
  const [showGuide, setShowGuide] = useState<boolean>(false);

  useEffect(() => {
    const el = drawerVideoRef.current;
    if (!el) return;
    const stream = handTrackingService.getStream();
    if (isCameraActive && stream) {
      if (el.srcObject !== stream) {
        el.srcObject = stream;
      }
      el.muted = true;
      el.playsInline = true;
      void el.play?.().catch(() => {});
    } else {
      el.srcObject = null;
    }
  }, [isCameraActive]);

  useEffect(() => {
    renderHandSkeletonOverlay(
      canvasRef.current,
      gestureResult,
      isCameraActive,
      calibration.mirrorX
    );
  }, [gestureResult, isCameraActive, calibration.mirrorX]);

  const activeHand = gestureResult?.hands[0];

  return (
    <div className="flex flex-col space-y-3 w-full text-xs">
      {/* 1. Camera & Skeleton Vision Viewport */}
      <HolographicPanel
        title="OPTICAL SENSOR // CV-MK7"
        subtitle={
          cameraPermissionStatus
            ? `MEDIAPIPE HAND LANDMARKER (${cameraPermissionStatus.toUpperCase()})`
            : 'MEDIAPIPE 3D HAND LANDMARKER'
        }
        icon={<Eye className="w-4 h-4 text-cyan-400" />}
        headerRight={
          <button
            onClick={() => {
              audioService.playChirp(isCameraActive ? 800 : 1600);
              onToggleCamera();
            }}
            className={`px-2 py-0.5 rounded font-mono text-[10px] font-bold border transition-all ${
              isCameraActive
                ? 'border-emerald-500/60 text-emerald-300 bg-emerald-950/40 hover:bg-emerald-900/50'
                : 'border-red-500/60 text-red-300 bg-red-950/40 hover:bg-red-900/50'
            }`}
          >
            {isCameraActive ? 'CAM ACTIVE' : 'ENABLE CAM'}
          </button>
        }
      >
        <div className="relative w-full h-44 bg-black/80 rounded border border-cyan-500/30 overflow-hidden flex items-center justify-center">
          <video
            ref={drawerVideoRef}
            className={`absolute inset-0 w-full h-full object-cover ${
              calibration.mirrorX ? 'transform -scale-x-100' : ''
            } opacity-75 filter brightness-110 contrast-110 ${
              isCameraActive ? 'block' : 'hidden'
            }`}
            playsInline
            muted
          />

          <canvas
            ref={canvasRef}
            width={320}
            height={180}
            className="absolute inset-0 w-full h-full pointer-events-none"
          />

          <div className="absolute inset-0 pointer-events-none flex items-center justify-center opacity-25">
            <div className="w-16 h-16 border border-cyan-400/35 rounded-full" />
            <div className="w-1 h-full border-r border-cyan-400/20" />
            <div className="h-1 w-full border-b border-cyan-400/20" />
          </div>

          {!isCameraActive && (
            <div className="flex flex-col items-center justify-center p-4 text-center z-10 space-y-2">
              {cameraError ? (
                <>
                  <ShieldAlert className="w-7 h-7 text-amber-400" />
                  <span className="text-amber-300 font-mono text-[10px] leading-snug max-w-[240px]">
                    {cameraError}
                  </span>
                </>
              ) : (
                <>
                  <Camera className="w-8 h-8 text-cyan-500/50" />
                  <span className="text-cyan-400/80 font-mono text-[11px]">
                    OPTICAL SENSOR OFFLINE
                  </span>
                </>
              )}
              <button
                onClick={() => {
                  audioService.playChirp(1600);
                  onToggleCamera();
                }}
                className="px-3 py-1 bg-cyan-500/20 hover:bg-cyan-500/40 text-white rounded border border-cyan-400 font-orbitron text-[10px] tracking-wider transition-all"
              >
                {cameraError ? 'RETRY PERMISSION' : 'INITIALIZE SENSOR'}
              </button>
            </div>
          )}

          {isCameraActive && gestureResult?.trackingLost && (
            <div className="absolute top-2 left-2 z-20 flex items-center space-x-1.5 bg-amber-950/85 px-2 py-0.5 rounded border border-amber-400/80 font-mono text-[10px] text-amber-200 shadow-[0_0_10px_rgba(255,170,0,0.4)]">
              <span className="w-2 h-2 rounded-full bg-amber-400" />
              <span>TRACKING LOST // STABILIZING</span>
            </div>
          )}

          {isCameraActive && (!gestureResult || gestureResult.hands.length === 0) && (
            <div className="absolute bottom-2 left-2 z-10 flex items-center space-x-1.5 bg-black/70 px-2 py-0.5 rounded border border-cyan-500/30 font-mono text-[10px] text-cyan-300">
              <span className="w-2 h-2 rounded-full bg-amber-400" />
              <span>{gestureResult?.trackingLost ? 'REACQUIRING HAND...' : 'SEARCHING HANDS...'}</span>
            </div>
          )}

          {isCameraActive && (
            <div className="absolute top-2 right-2 z-20 flex items-center gap-1.5">
              <span className="flex items-center space-x-1 bg-rose-950/85 px-1.5 py-0.5 rounded border border-rose-400/70 font-mono text-[9px] text-rose-200 font-bold">
                <span className="w-1.5 h-1.5 rounded-full bg-rose-400 animate-pulse" />
                <span>CAM LIVE</span>
              </span>
              {onCaptureVisionFrame && (
                <button
                  type="button"
                  onClick={() => {
                    const el = drawerVideoRef.current;
                    if (!el || el.videoWidth === 0) return;
                    const c = document.createElement('canvas');
                    c.width = Math.min(1024, el.videoWidth);
                    c.height = Math.max(1, Math.round(c.width * (el.videoHeight / el.videoWidth)));
                    const ctx = c.getContext('2d');
                    if (ctx) {
                      ctx.drawImage(el, 0, 0, c.width, c.height);
                      onCaptureVisionFrame(c.toDataURL('image/png'));
                    }
                  }}
                  className="px-1.5 py-0.5 rounded bg-cyan-950/90 hover:bg-cyan-500/30 border border-cyan-400/70 font-mono text-[9px] text-cyan-100"
                >
                  SNAP
                </button>
              )}
            </div>
          )}

          {isCameraActive && gestureResult && gestureResult.hands.length > 0 && (
            <div className="absolute bottom-2 left-2 z-10 flex items-center space-x-1.5 bg-black/70 px-2 py-0.5 rounded border border-cyan-500/30 font-mono text-[10px] text-cyan-300">
              <span className="w-2 h-2 rounded-full bg-emerald-400" />
              <span>{gestureResult.hands.length} HAND(S) TRACKED</span>
            </div>
          )}
        </div>
      </HolographicPanel>

      {/* 2. Detected Gesture & Telemetry Card */}
      <HolographicPanel
        title="NEURAL GESTURE ENGINE"
        subtitle="REAL-TIME SPATIAL RECOGNITION"
        icon={<Hand className="w-4 h-4 text-cyan-400" />}
      >
        <div className="space-y-2.5">
          <div className="flex items-center justify-between p-2 rounded bg-cyan-950/40 border border-cyan-500/40">
            <div className="flex flex-col">
              <span className="text-[10px] font-mono text-cyan-400/70">ACTIVE GESTURE:</span>
              <span className="font-orbitron font-bold text-sm tracking-wide text-white">
                {gestureResult?.activeGesture || 'NONE'}
              </span>
            </div>
            <div className="flex flex-col items-end">
              <span className="text-[10px] font-mono text-cyan-400/70">CONFIDENCE:</span>
              <span className="font-mono font-bold text-xs text-emerald-400">
                {gestureResult?.confidence ? `${Math.round(gestureResult.confidence * 100)}%` : '--'}
              </span>
            </div>
          </div>

          <div className="text-[11px] font-mono text-cyan-300/90 italic bg-black/40 px-2 py-1 rounded border border-cyan-500/20">
            {gestureResult?.description || 'Awaiting input...'}
          </div>

          {activeHand && (
            <div className="grid grid-cols-3 gap-1.5 font-mono text-[10px]">
              <div className="bg-cyan-950/30 p-1.5 rounded border border-cyan-500/20 text-center">
                <span className="text-cyan-400/70 block">POS X</span>
                <span className="text-white font-bold">{activeHand.centroid.x.toFixed(2)}</span>
              </div>
              <div className="bg-cyan-950/30 p-1.5 rounded border border-cyan-500/20 text-center">
                <span className="text-cyan-400/70 block">POS Y</span>
                <span className="text-white font-bold">{activeHand.centroid.y.toFixed(2)}</span>
              </div>
              <div className="bg-cyan-950/30 p-1.5 rounded border border-cyan-500/20 text-center">
                <span className="text-cyan-400/70 block">POS Z</span>
                <span className="text-white font-bold">{activeHand.centroid.z.toFixed(2)}</span>
              </div>
            </div>
          )}

          {activeHand && (
            <div className="space-y-1">
              <div className="flex justify-between text-[10px] font-mono">
                <span className="text-cyan-400/80">PINCH SPAN:</span>
                <span className={activeHand.isPinching ? 'text-amber-300 font-bold' : 'text-cyan-300'}>
                  {activeHand.pinchDistance.toFixed(3)} {activeHand.isPinching && '(PINCH ACQUIRED)'}
                </span>
              </div>
              <div className="w-full h-1.5 bg-black/60 rounded-full overflow-hidden border border-cyan-500/30">
                <div
                  className={`h-full transition-all duration-100 ${
                    activeHand.isPinching ? 'bg-amber-400 shadow-[0_0_8px_#ffaa00]' : 'bg-cyan-400'
                  }`}
                  style={{ width: `${Math.min(100, (activeHand.pinchDistance / 0.25) * 100)}%` }}
                />
              </div>
            </div>
          )}

          {gestureResult?.dispersionControl && (
            <div className="space-y-1 p-1.5 rounded bg-cyan-950/30 border border-cyan-400/30">
              <div className="flex justify-between text-[10px] font-mono">
                <span className="text-cyan-300">TWO-HAND DISPERSION:</span>
                <span className="text-white font-bold">
                  {Math.round(gestureResult.dispersionControl.dispersion * 100)}% ({gestureResult.dispersionControl.phase})
                </span>
              </div>
              <div className="w-full h-1.5 bg-black/60 rounded-full overflow-hidden border border-cyan-500/30">
                <div
                  className="h-full bg-gradient-to-r from-cyan-400 to-white transition-all duration-75"
                  style={{ width: `${Math.round(gestureResult.dispersionControl.dispersion * 100)}%` }}
                />
              </div>
            </div>
          )}

          {activeHand && (
            <div className="flex justify-between text-[10px] font-mono text-cyan-400/80 pt-1 border-t border-cyan-500/20">
              <span>ROLL: {activeHand.wristRotation.roll.toFixed(2)} rad</span>
              <span>PITCH: {activeHand.wristRotation.pitch.toFixed(2)} rad</span>
            </div>
          )}
        </div>
      </HolographicPanel>

      {/* 3. Calibration & Sensitivity Accordion */}
      <HolographicPanel
        title="CALIBRATION // SENSITIVITY"
        icon={<Sliders className="w-4 h-4 text-cyan-400" />}
        headerRight={
          <button
            type="button"
            aria-label="Toggle Calibration Controls"
            aria-expanded={showCalibration}
            onClick={() => {
              audioService.playChirp(1200);
              setShowCalibration(!showCalibration);
            }}
            className="text-cyan-400 hover:text-white"
          >
            {showCalibration ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
        }
      >
        {showCalibration ? (
          <div className="space-y-2.5 pt-1">
            <div>
              <div className="flex justify-between text-[10px] font-mono">
                <span>PINCH SENSITIVITY</span>
                <span>{calibration.pinchThreshold.toFixed(3)}</span>
              </div>
              <input
                type="range"
                min="0.02"
                max="0.10"
                step="0.005"
                value={calibration.pinchThreshold}
                onChange={(e) => onUpdateCalibration({ pinchThreshold: parseFloat(e.target.value) })}
                className="w-full accent-cyan-400 h-1 bg-cyan-950 rounded cursor-pointer"
              />
            </div>

            <div>
              <div className="flex justify-between text-[10px] font-mono">
                <span>SMOOTHING FACTOR</span>
                <span>{calibration.smoothingFactor.toFixed(2)}</span>
              </div>
              <input
                type="range"
                min="0.2"
                max="0.9"
                step="0.05"
                value={calibration.smoothingFactor}
                onChange={(e) => onUpdateCalibration({ smoothingFactor: parseFloat(e.target.value) })}
                className="w-full accent-cyan-400 h-1 bg-cyan-950 rounded cursor-pointer"
              />
            </div>

            <div>
              <div className="flex justify-between text-[10px] font-mono">
                <span>PUSH WAVE SENSITIVITY</span>
                <span>{Math.abs(calibration.pushSensitivity).toFixed(3)}</span>
              </div>
              <input
                type="range"
                min="0.015"
                max="0.06"
                step="0.005"
                value={Math.abs(calibration.pushSensitivity)}
                onChange={(e) => onUpdateCalibration({ pushSensitivity: -parseFloat(e.target.value) })}
                className="w-full accent-cyan-400 h-1 bg-cyan-950 rounded cursor-pointer"
              />
            </div>

            <div>
              <div className="flex justify-between text-[10px] font-mono">
                <span>ROTATION SENSITIVITY</span>
                <span>{calibration.rotationSensitivity.toFixed(1)}x</span>
              </div>
              <input
                type="range"
                min="1.5"
                max="9.0"
                step="0.3"
                value={calibration.rotationSensitivity}
                onChange={(e) => onUpdateCalibration({ rotationSensitivity: parseFloat(e.target.value) })}
                className="w-full accent-cyan-400 h-1 bg-cyan-950 rounded cursor-pointer"
              />
            </div>

            <div>
              <div className="flex justify-between text-[10px] font-mono">
                <span>TWO-HAND MAX SPAN</span>
                <span>{calibration.twoHandMaxDist.toFixed(2)}</span>
              </div>
              <input
                type="range"
                min="0.35"
                max="0.90"
                step="0.02"
                value={calibration.twoHandMaxDist}
                onChange={(e) => onUpdateCalibration({ twoHandMaxDist: parseFloat(e.target.value) })}
                className="w-full accent-cyan-400 h-1 bg-cyan-950 rounded cursor-pointer"
              />
            </div>

            <div className="flex items-center justify-between pt-1 border-t border-cyan-500/20 text-[10px] font-mono">
              <span>MIRROR WEBCAM X</span>
              <button
                onClick={() => {
                  audioService.playChirp(1150);
                  onUpdateCalibration({ mirrorX: !calibration.mirrorX });
                }}
                className={`px-2 py-0.5 rounded border text-[9px] ${
                  calibration.mirrorX
                    ? 'border-cyan-400 bg-cyan-500/25 text-white'
                    : 'border-cyan-500/30 text-cyan-400/70'
                }`}
              >
                {calibration.mirrorX ? 'MIRRORED' : 'RAW'}
              </button>
            </div>

            {onRecalibrateNeutral && (
              <button
                onClick={() => {
                  audioService.playChirp(1350);
                  onRecalibrateNeutral();
                }}
                className="w-full py-1 rounded bg-cyan-500/20 hover:bg-cyan-500/35 border border-cyan-400/60 text-[10px] font-mono text-white transition-all text-center"
              >
                RECALIBRATE NEUTRAL ANCHOR
              </button>
            )}

            {onResetCalibration && (
              <button
                onClick={() => {
                  audioService.playChirp(1000);
                  onResetCalibration();
                }}
                className="w-full mt-1 py-1 rounded bg-cyan-950/40 hover:bg-cyan-900/50 border border-cyan-500/30 text-[10px] font-mono text-cyan-300 transition-all text-center"
              >
                RESTORE FACTORY CALIBRATION
              </button>
            )}
          </div>
        ) : (
          <div className="text-[10px] font-mono text-cyan-400/60 cursor-pointer" onClick={() => setShowCalibration(true)}>
            Click to tune pinch, push, and filter smoothing parameters...
          </div>
        )}
      </HolographicPanel>

      {/* 4. Gesture Quick Guide Accordion */}
      <HolographicPanel
        title="GESTURE MANUAL"
        icon={<Sparkles className="w-4 h-4 text-cyan-400" />}
        headerRight={
          <button
            type="button"
            aria-label="Toggle Gesture Manual"
            aria-expanded={showGuide}
            onClick={() => {
              audioService.playChirp(1200);
              setShowGuide(!showGuide);
            }}
            className="text-cyan-400 hover:text-white"
          >
            {showGuide ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
        }
      >
        {showGuide ? (
          <div className="space-y-1.5 text-[10px] font-mono text-cyan-300 max-h-44 overflow-y-auto pr-1">
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">✋ OPEN PALM:</strong> Wake & activate hologram
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">✊ CLOSED FIST:</strong> Pause movement & standby
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">🤏 PINCH (Thumb+Index):</strong> Grab 3D object
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">🫱 MOVE PINCHED:</strong> Translate object in 3D
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">🌐 MOVE HAND (L/R/U/D):</strong> Rotate VISION sphere smoothly
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">🔄 ROTATE WRIST:</strong> Rotate object on 3 axes
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">👐 TWO HANDS SPREAD / CLOSE:</strong> Disperse &amp; reconstruct particles
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">✌️ TWO-FINGER POINT:</strong> Precision 3D laser reticle
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">🤏🤏 DOUBLE PINCH:</strong> Toggle exploded assembly view
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">💨 QUICK SWIPE (L/R):</strong> Switch holographic model
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">⬆️ SWIPE UP:</strong> Scroll through HUD panels &amp; marketplace lists
            </div>
            <div className="border-b border-cyan-500/20 pb-1">
              <strong className="text-white">💥 PUSH FORWARD:</strong> Trigger cinematic energy shockwave
            </div>
            <div className="pb-1">
              <strong className="text-white">↩️ PULL BACK:</strong> Return object to original anchor
            </div>
          </div>
        ) : (
          <div className="text-[10px] font-mono text-cyan-400/60 cursor-pointer" onClick={() => setShowGuide(true)}>
            View complete 13-gesture neural protocol guide...
          </div>
        )}
      </HolographicPanel>
    </div>
  );
};
