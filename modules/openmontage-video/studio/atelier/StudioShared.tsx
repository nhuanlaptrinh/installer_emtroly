import React from "react";
import {
  AbsoluteFill,
  Img,
  OffthreadVideo,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useDelayRender,
  useVideoConfig,
} from "remotion";

const LOCAL_SANS_FAMILY = "BeVietnamProStudio";

let fontsLoadedOnce = false;
let fontsLoadPromise: Promise<void> | null = null;

function ensureBundledFontsLoaded(): Promise<void> {
  if (
    fontsLoadedOnce ||
    typeof window === "undefined" ||
    typeof FontFace === "undefined" ||
    !document?.fonts
  ) {
    fontsLoadedOnce = true;
    return Promise.resolve();
  }
  if (!fontsLoadPromise) {
    fontsLoadPromise = (async () => {
      try {
        const specs: Array<[string, string]> = [
          [staticFile("_fonts/BeVietnamPro-Regular.ttf"), "400"],
          [staticFile("_fonts/BeVietnamPro-Regular.ttf"), "500"],
          [staticFile("_fonts/BeVietnamPro-Bold.ttf"), "600"],
          [staticFile("_fonts/BeVietnamPro-Bold.ttf"), "700"],
          [staticFile("_fonts/BeVietnamPro-Bold.ttf"), "800"],
        ];
        await Promise.race([
          Promise.all(
            specs.map(async ([url, weight]) => {
              const face = new FontFace(LOCAL_SANS_FAMILY, `url(${url})`, {
                style: "normal",
                weight,
              });
              const loaded = await face.load();
              document.fonts.add(loaded);
            })
          ),
          new Promise((resolve) => setTimeout(resolve, 2500)),
        ]);
      } catch {
        // Gracefully fall back to system Vietnamese fonts if _fonts/ was not staged
      } finally {
        fontsLoadedOnce = true;
      }
    })();
  }
  return fontsLoadPromise;
}

export function useStudioFonts(): void {
  const { delayRender, continueRender } = useDelayRender();
  const [fontHandle] = React.useState<number | null>(() => {
    if (fontsLoadedOnce || typeof window === "undefined") {
      return null;
    }
    return delayRender("Loading bundled Vietnamese BeVietnamPro fonts");
  });

  React.useLayoutEffect(() => {
    if (fontHandle === null) {
      return;
    }
    let released = false;
    const release = () => {
      if (released) return;
      released = true;
      try {
        continueRender(fontHandle);
      } catch {
        // Ignore if already cleared
      }
      if (typeof window !== "undefined") {
        const win = window as unknown as {
          remotion_delayRenderTimeouts?: Record<number, { timeout?: ReturnType<typeof setTimeout> }>;
          remotion_delayRenderHandles?: number[];
          remotion_renderReady?: boolean;
        };
        const entry = win.remotion_delayRenderTimeouts?.[fontHandle];
        if (entry?.timeout) {
          clearTimeout(entry.timeout);
          delete win.remotion_delayRenderTimeouts![fontHandle];
        }
        if (Array.isArray(win.remotion_delayRenderHandles)) {
          win.remotion_delayRenderHandles = win.remotion_delayRenderHandles.filter(
            (h) => h !== fontHandle
          );
          if (win.remotion_delayRenderHandles.length === 0) {
            win.remotion_renderReady = true;
          }
        }
      }
    };
    void ensureBundledFontsLoaded().finally(release);
    return release;
  }, [continueRender, fontHandle]);
}

export const FONT_SANS = `"${LOCAL_SANS_FAMILY}", "Be Vietnam Pro", "Segoe UI", system-ui, sans-serif`;
export const FONT_MONO = `"JetBrains Mono", "Cascadia Mono", Consolas, monospace`;

export interface StudioTheme {
  id: string;
  bg: string;
  bgSecondary: string;
  surface: string;
  surfaceSolid: string;
  primary: string;
  accent: string;
  secondary: string;
  danger: string;
  text: string;
  muted: string;
  isLight?: boolean;
}

export interface BrandConfig {
  brandName?: string;
  channelHandle?: string;
  defaultCta?: string;
  logoPublicFile?: string;
  logoPosition?: "top_left" | "top_right" | "outro_only" | "hidden";
  logoHeight?: number;
  logoCornerRadius?: number;
}

export interface WordToken {
  text: string;
  startSec: number;
  endSec: number;
}

export interface CaptionCue {
  startSec: number;
  endSec: number;
  text: string;
  words?: WordToken[];
}

export const DEFAULT_STUDIO_THEME: StudioTheme = {
  id: "cyber_tech",
  bg: "#060B16",
  bgSecondary: "#0D172A",
  surface: "rgba(15, 25, 45, 0.82)",
  surfaceSolid: "#111D35",
  primary: "#38BDF8",
  accent: "#FACC15",
  secondary: "#10B981",
  danger: "#FB7185",
  text: "#F8FAFC",
  muted: "#94A3B8",
  isLight: false,
};

export function hexAlpha(hex: string, alpha: number): string {
  const clean = (hex || "#38BDF8").replace("#", "");
  const full =
    clean.length === 3
      ? clean
          .split("")
          .map((c) => c + c)
          .join("")
      : clean.padEnd(6, "0").slice(0, 6);
  const num = parseInt(full, 16);
  const r = (num >> 16) & 255;
  const g = (num >> 8) & 255;
  const b = num & 255;
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export const StudioAtmosphere: React.FC<{ theme: StudioTheme; intensity?: number }> = ({
  theme,
  intensity = 1,
}) => {
  useStudioFonts();
  const frame = useCurrentFrame();
  const driftX = Math.sin(frame / 52) * 42;
  const driftY = Math.cos(frame / 64) * 30;
  const gridAlpha = theme.isLight ? 0.045 : 0.055;

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at ${22 + driftX * 0.15}% ${24 + driftY * 0.15}%, ${hexAlpha(
          theme.primary,
          0.18 * intensity
        )} 0%, transparent 52%), radial-gradient(circle at ${80 - driftX * 0.12}% ${76 - driftY * 0.12}%, ${hexAlpha(
          theme.accent,
          0.14 * intensity
        )} 0%, transparent 48%), linear-gradient(145deg, ${theme.bg} 0%, ${theme.bgSecondary} 55%, ${theme.bg} 100%)`,
        overflow: "hidden",
      }}
    >
      {/* Subtle architectural perspective grid */}
      <div
        style={{
          position: "absolute",
          inset: -60,
          transform: `translate3d(${(frame * 0.35) % 64}px, ${(frame * 0.2) % 64}px, 0)`,
          backgroundImage: `linear-gradient(${
            theme.isLight ? `rgba(15,23,42,${gridAlpha})` : `rgba(148,163,184,${gridAlpha})`
          } 1px, transparent 1px), linear-gradient(90deg, ${
            theme.isLight ? `rgba(15,23,42,${gridAlpha})` : `rgba(148,163,184,${gridAlpha})`
          } 1px, transparent 1px)`,
          backgroundSize: "64px 64px",
          maskImage: "radial-gradient(ellipse at center, rgba(0,0,0,0.85) 20%, transparent 82%)",
          WebkitMaskImage: "radial-gradient(ellipse at center, rgba(0,0,0,0.85) 20%, transparent 82%)",
        }}
      />

      {/* Ambient floating bokeh particles */}
      {[0, 1, 2, 3, 4, 5].map((i) => {
        const px = (14 + i * 16 + Math.sin(frame / (38 + i * 7) + i) * 6) % 96;
        const py = (18 + ((i * 27) % 68) + Math.cos(frame / (44 + i * 5) + i * 2) * 5) % 92;
        const sz = 8 + (i % 3) * 5;
        const col = i % 2 === 0 ? theme.primary : theme.accent;
        return (
          <div
            key={i}
            style={{
              position: "absolute",
              left: `${px}%`,
              top: `${py}%`,
              width: sz,
              height: sz,
              borderRadius: "50%",
              background: col,
              opacity: (0.14 + 0.08 * Math.sin(frame / 20 + i)) * intensity,
              boxShadow: `0 0 18px ${col}`,
            }}
          />
        );
      })}
    </AbsoluteFill>
  );
};

export function isUserRealVideoFile(videoFile?: string, isUserVideo?: boolean): boolean {
  return Boolean(
    isUserVideo ||
      (videoFile && /^(?:user_broll_|user_clip|user_video|aroll|screen|source)/i.test(videoFile))
  );
}

export const MediaBackdrop: React.FC<{
  videoFile?: string;
  imageFile?: string;
  imageDataUrl?: string;
  isUserVideo?: boolean;
  theme: StudioTheme;
  scrimStrength?: number;
  zoomDirection?: "in" | "out";
}> = ({
  videoFile,
  imageFile,
  imageDataUrl,
  isUserVideo,
  theme,
  scrimStrength = 0.68,
  zoomDirection = "in",
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const hasVideo = Boolean(videoFile);
  const preserveNaturalVideo = hasVideo && isUserRealVideoFile(videoFile, isUserVideo);
  const imgSrc = (imageFile ? staticFile(imageFile) : "") || imageDataUrl || "";

  if (!hasVideo && !imgSrc) {
    return null;
  }

  const scale = interpolate(
    frame,
    [0, Math.max(30, durationInFrames)],
    zoomDirection === "in" ? [1.02, 1.11] : [1.11, 1.02],
    { extrapolateRight: "clamp" }
  );
  const panX = interpolate(frame, [0, Math.max(30, durationInFrames)], [-12, 12], {
    extrapolateRight: "clamp",
  });

  const baseBg = theme.isLight ? "248, 250, 252" : "6, 11, 22";

  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      {hasVideo ? (
        <OffthreadVideo
          muted
          src={staticFile(videoFile!)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            transform: `scale(${scale})`,
            filter: preserveNaturalVideo
              ? "none"
              : theme.isLight
              ? "contrast(1.04) saturate(1.05) brightness(0.96)"
              : "contrast(1.08) saturate(1.08) brightness(0.84)",
          }}
        />
      ) : (
        <Img
          src={imgSrc}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            transform: `scale(${scale}) translateX(${panX}px)`,
            filter: theme.isLight
              ? "contrast(1.04) saturate(1.05)"
              : "contrast(1.08) saturate(1.1) brightness(0.86)",
          }}
        />
      )}

      {/* Keep user self-recorded videos at 100% natural brightness with zero dark scrims */}
      {!preserveNaturalVideo && (
        <>
          <AbsoluteFill
            style={{
              background: `linear-gradient(95deg, rgba(${baseBg}, ${Math.min(
                0.94,
                scrimStrength + 0.18
              )}) 0%, rgba(${baseBg}, ${scrimStrength}) 52%, rgba(${baseBg}, ${Math.max(
                0.32,
                scrimStrength - 0.18
              )}) 100%)`,
            }}
          />
          <AbsoluteFill
            style={{
              background: `radial-gradient(circle at center, transparent 40%, rgba(${baseBg}, ${
                scrimStrength * 0.78
              }) 100%)`,
            }}
          />
        </>
      )}
    </AbsoluteFill>
  );
};

export const FramedShowcaseVisual: React.FC<{
  videoFile?: string;
  imageFile?: string;
  imageDataUrl?: string;
  isUserVideo?: boolean;
  badgeText?: string;
  theme: StudioTheme;
  portrait?: boolean;
  tiltDeg?: number;
}> = ({
  videoFile,
  imageFile,
  imageDataUrl,
  isUserVideo,
  badgeText,
  theme,
  portrait = false,
  tiltDeg = -3.5,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const enter = spring({ frame: frame - 3, fps, config: { damping: 16, stiffness: 110 } });
  const zoom = interpolate(frame, [0, 150], [1.01, 1.09], { extrapolateRight: "clamp" });
  const imgSrc = (imageFile ? staticFile(imageFile) : "") || imageDataUrl || "";
  const hasMedia = Boolean(videoFile || imgSrc);
  const preserveNaturalVideo = Boolean(videoFile && isUserRealVideoFile(videoFile, isUserVideo));

  const w = portrait ? 880 : 720;
  const h = portrait ? 470 : 480;

  return (
    <div
      style={{
        width: w,
        height: h,
        borderRadius: 28,
        position: "relative",
        overflow: "hidden",
        opacity: enter,
        transform: `perspective(1300px) rotateY(${tiltDeg * enter}deg) scale(${interpolate(
          enter,
          [0, 1],
          [0.92, 1]
        )})`,
        border: `1.5px solid ${hexAlpha(theme.primary, 0.36)}`,
        boxShadow: `0 32px 72px rgba(0,0,0,0.48), 0 0 42px ${hexAlpha(theme.primary, 0.16)}`,
        background: theme.surfaceSolid,
      }}
    >
      {videoFile ? (
        <OffthreadVideo
          muted
          src={staticFile(videoFile)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            transform: `scale(${zoom})`,
          }}
        />
      ) : imgSrc ? (
        <Img
          src={imgSrc}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            transform: `scale(${zoom})`,
          }}
        />
      ) : (
        /* Dynamic live dashboard illustration when running offline without media keys */
        <AbsoluteFill
          style={{
            padding: 34,
            background: `linear-gradient(145deg, ${theme.surfaceSolid} 0%, ${theme.bg} 100%)`,
            justifyContent: "space-between",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <div style={{ display: "flex", gap: 9 }}>
              <span style={{ width: 12, height: 12, borderRadius: 6, background: "#FB7185" }} />
              <span style={{ width: 12, height: 12, borderRadius: 6, background: "#FACC15" }} />
              <span style={{ width: 12, height: 12, borderRadius: 6, background: "#34D399" }} />
            </div>
            <span
              style={{
                fontFamily: FONT_MONO,
                fontSize: 14,
                color: theme.primary,
                padding: "4px 12px",
                borderRadius: 99,
                background: hexAlpha(theme.primary, 0.14),
              }}
            >
              STUDIO ENGINE · LIVE
            </span>
          </div>

          <div style={{ display: "flex", alignItems: "flex-end", gap: 16, height: 210, padding: "0 12px" }}>
            {[42, 64, 54, 82, 74, 96].map((val, idx) => {
              const barGrow = spring({
                frame: frame - 6 - idx * 3,
                fps,
                config: { damping: 14, stiffness: 120 },
              });
              return (
                <div
                  key={idx}
                  style={{
                    flex: 1,
                    height: `${val * barGrow}%`,
                    borderRadius: "12px 12px 6px 6px",
                    background:
                      idx >= 4
                        ? `linear-gradient(180deg, ${theme.accent} 0%, ${theme.primary} 100%)`
                        : `linear-gradient(180deg, ${hexAlpha(theme.primary, 0.85)} 0%, ${hexAlpha(
                            theme.primary,
                            0.22
                          )} 100%)`,
                    boxShadow: idx >= 4 ? `0 0 22px ${hexAlpha(theme.accent, 0.35)}` : "none",
                  }}
                />
              );
            })}
          </div>

          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              padding: "14px 18px",
              borderRadius: 16,
              background: hexAlpha(theme.primary, 0.1),
              border: `1px solid ${hexAlpha(theme.primary, 0.25)}`,
            }}
          >
            <span style={{ fontSize: 18, fontWeight: 700, color: theme.text }}>
              {badgeText || "Tối ưu quy trình thông minh"}
            </span>
            <span style={{ fontFamily: FONT_MONO, fontSize: 18, fontWeight: 800, color: theme.secondary }}>
              +240%
            </span>
          </div>
        </AbsoluteFill>
      )}

      {hasMedia && !preserveNaturalVideo && (
        <AbsoluteFill
          style={{
            background: "linear-gradient(180deg, rgba(0,0,0,0) 62%, rgba(4,9,20,0.72) 100%)",
          }}
        />
      )}

      {hasMedia && badgeText && (
        <div
          style={{
            position: "absolute",
            left: 22,
            bottom: 20,
            padding: "8px 16px",
            borderRadius: 999,
            background: "rgba(6, 11, 22, 0.80)",
            border: `1px solid ${hexAlpha(theme.primary, 0.45)}`,
            backdropFilter: "blur(8px)",
            display: "flex",
            alignItems: "center",
            gap: 8,
          }}
        >
          <span
            style={{
              width: 8,
              height: 8,
              borderRadius: 99,
              background: theme.secondary,
              boxShadow: `0 0 10px ${theme.secondary}`,
            }}
          />
          <span style={{ fontSize: 15, fontWeight: 700, color: "#F8FAFC", letterSpacing: 0.4 }}>
            {badgeText}
          </span>
        </div>
      )}
    </div>
  );
};

export const BrandWatermark: React.FC<{ brand?: BrandConfig; portrait?: boolean }> = ({
  brand,
  portrait = false,
}) => {
  if (!brand || !brand.logoPublicFile) return null;
  const pos = brand.logoPosition || "top_left";
  if (pos === "hidden" || pos === "outro_only") return null;

  const h = Math.max(36, Math.min(88, Number(brand.logoHeight || 58)));
  const edgeX = portrait ? 44 : 60;
  const edgeY = portrait ? 52 : 38;

  return (
    <div
      style={{
        position: "absolute",
        top: edgeY,
        ...(pos === "top_right" ? { right: edgeX } : { left: edgeX }),
        zIndex: 45,
        display: "flex",
        alignItems: "center",
        pointerEvents: "none",
      }}
    >
      <Img
        src={staticFile(brand.logoPublicFile)}
        style={{
          height: h,
          width: "auto",
          maxWidth: portrait ? 248 : 280,
          objectFit: "contain",
          display: "block",
          filter:
            "drop-shadow(0 8px 20px rgba(0, 0, 0, 0.48)) drop-shadow(0 0 12px rgba(106, 255, 189, 0.22))",
        }}
      />
    </div>
  );
};

export const StudioCaptions: React.FC<{
  captions: CaptionCue[];
  styleMode?: "karaoke_glow" | "pop_hormozi" | "editorial_clean" | "none";
  theme: StudioTheme;
  portrait?: boolean;
}> = ({ captions, styleMode = "karaoke_glow", theme, portrait = false }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  if (styleMode === "none" || !captions || captions.length === 0) return null;

  const currentSec = frame / fps;
  const activeCue = captions.find((c) => currentSec >= c.startSec && currentSec <= c.endSec);
  if (!activeCue) return null;

  const cueProgress = Math.max(0, currentSec - activeCue.startSec);
  const popIn = spring({
    frame: Math.round(cueProgress * fps),
    fps,
    config: { damping: 18, stiffness: 220 },
  });

  if (styleMode === "pop_hormozi") {
    return (
      <div
        style={{
          position: "absolute",
          left: portrait ? 44 : 140,
          right: portrait ? 44 : 140,
          bottom: portrait ? 150 : 62,
          display: "flex",
          justifyContent: "center",
          zIndex: 50,
          transform: `scale(${interpolate(popIn, [0, 1], [0.94, 1])})`,
        }}
      >
        <div
          style={{
            maxWidth: portrait ? 960 : 1420,
            textAlign: "center",
            fontFamily: FONT_SANS,
            fontSize: portrait ? 44 : 38,
            fontWeight: 800,
            lineHeight: 1.32,
            textTransform: "uppercase",
            letterSpacing: 0.4,
          }}
        >
          {activeCue.words && activeCue.words.length > 0
            ? activeCue.words.map((w, idx) => {
                const active = currentSec >= w.startSec && currentSec < w.endSec;
                return (
                  <span
                    key={idx}
                    style={{
                      display: "inline-block",
                      margin: "2px 7px",
                      padding: active ? "2px 12px" : "2px 2px",
                      borderRadius: 10,
                      background: active ? theme.accent : "transparent",
                      color: active ? "#090D16" : "#FFFFFF",
                      transform: active ? "scale(1.08)" : "scale(1)",
                      textShadow: active
                        ? "none"
                        : "0 3px 14px rgba(0,0,0,0.92), 0 1px 3px rgba(0,0,0,0.95)",
                    }}
                  >
                    {w.text}
                  </span>
                );
              })
            : activeCue.text}
        </div>
      </div>
    );
  }

  return (
    <div
      style={{
        position: "absolute",
        left: portrait ? 44 : 140,
        right: portrait ? 44 : 140,
        bottom: portrait ? 162 : 44,
        display: "flex",
        justifyContent: "center",
        zIndex: 50,
      }}
    >
      <div
        style={{
          background:
            styleMode === "editorial_clean" ? "rgba(6, 11, 22, 0.68)" : "rgba(5, 10, 22, 0.84)",
          border: `1.5px solid ${hexAlpha(theme.primary, 0.34)}`,
          borderRadius: 22,
          padding: portrait ? "14px 26px" : "12px 26px",
          maxWidth: portrait ? 960 : 1480,
          boxShadow: "0 18px 44px rgba(0, 0, 0, 0.56), inset 0 1px 0 rgba(255,255,255,0.12)",
          backdropFilter: "blur(18px) saturate(160%)",
          textAlign: "center",
          fontFamily: FONT_SANS,
          fontSize: portrait ? 36 : 30,
          fontWeight: 700,
          lineHeight: 1.36,
          color: "#FFFFFF",
          textWrap: "balance",
        }}
      >
        {activeCue.words && activeCue.words.length > 0 ? (
          activeCue.words.map((w, idx) => {
            const active = currentSec >= w.startSec && currentSec < w.endSec;
            const usePill = active && styleMode === "karaoke_glow";
            return (
              <span
                key={idx}
                style={{
                  display: "inline-block",
                  margin: "0 2px",
                  padding: "2px 8px",
                  borderRadius: 11,
                  border: usePill ? "1px solid rgba(255, 216, 77, 0.48)" : "1px solid transparent",
                  background: usePill ? "rgba(255, 216, 77, 0.20)" : "transparent",
                  color: active ? "#FFD84D" : "#FFFFFF",
                  transform: usePill ? "scale(1.06)" : "scale(1)",
                  textShadow: active
                    ? "0 0 18px rgba(255, 216, 77, 0.48), 0 2px 10px rgba(0, 0, 0, 0.86)"
                    : "0 2px 10px rgba(0, 0, 0, 0.82)",
                }}
              >
                {w.text}
              </span>
            );
          })
        ) : (
          <span>{activeCue.text}</span>
        )}
      </div>
    </div>
  );
};
