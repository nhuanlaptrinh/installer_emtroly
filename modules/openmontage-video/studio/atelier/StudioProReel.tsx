import React from "react";
import {
  AbsoluteFill,
  Img,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { TransitionSeries, linearTiming } from "@remotion/transitions";
import { fade } from "@remotion/transitions/fade";
import { slide } from "@remotion/transitions/slide";
import { wipe } from "@remotion/transitions/wipe";
import {
  BrandConfig,
  BrandWatermark,
  CaptionCue,
  DEFAULT_STUDIO_THEME,
  FONT_MONO,
  FONT_SANS,
  FramedShowcaseVisual,
  MediaBackdrop,
  StudioAtmosphere,
  StudioCaptions,
  StudioTheme,
  hexAlpha,
  isUserRealVideoFile,
  useStudioFonts,
} from "./StudioShared";

export type StudioSceneKind =
  | "hero_cinematic"
  | "split_showcase"
  | "workflow_steps"
  | "metric_chart"
  | "terminal_ui"
  | "before_after"
  | "broll_quote_focus"
  | "cta_outro";

export interface StepNodeItem {
  num: string;
  title: string;
  desc: string;
}

export interface ChartBarItem {
  label: string;
  value: number;
  displayValue?: string;
}

export interface StudioSceneSpec {
  id: string;
  kind: StudioSceneKind;
  eyebrow?: string;
  headline: string;
  highlight?: string;
  subtext?: string;
  narration?: string;
  videoFile?: string;
  isUserVideo?: boolean;
  imageFile?: string;
  imageDataUrl?: string;
  badgeText?: string;
  steps?: StepNodeItem[];
  bullets?: string[];
  statValue?: string;
  statNumeric?: number;
  statPrefix?: string;
  statSuffix?: string;
  statLabel?: string;
  chartBars?: ChartBarItem[];
  terminalTitle?: string;
  terminalLines?: string[];
  beforeLabel?: string;
  beforeText?: string;
  afterLabel?: string;
  afterText?: string;
  ctaButton?: string;
  transition?: "slide" | "wipe" | "fade";
}

export interface StudioProReelProps {
  aspectRatio: "16:9" | "9:16" | "1:1";
  durationSeconds: number;
  sceneDurations: number[];
  scenes: StudioSceneSpec[];
  theme: StudioTheme;
  brand?: BrandConfig;
  captionStyle?: "karaoke_glow" | "pop_hormozi" | "editorial_clean" | "none";
  captions: CaptionCue[];
}

export const DEFAULT_STUDIO_PRO_PROPS: StudioProReelProps = {
  aspectRatio: "16:9",
  durationSeconds: 18,
  sceneDurations: [3.6, 4.2, 3.8, 3.4, 3.0],
  theme: DEFAULT_STUDIO_THEME,
  captionStyle: "karaoke_glow",
  brand: {
    brandName: "Studio Pro",
    defaultCta: "Áp dụng ngay hôm nay",
  },
  scenes: [
    {
      id: "sc1",
      kind: "hero_cinematic",
      eyebrow: "TỰ ĐỘNG HÓA THỰC CHIẾN",
      headline: "Biến Quy Trình Thủ Công Thành",
      highlight: "Hệ Thống Tự Chạy",
      subtext: "Tiết kiệm 80% thời gian lặp lại mỗi ngày với luồng AI chuẩn xác",
      badgeText: "AI WORKFLOW 2.0",
      transition: "slide",
    },
    {
      id: "sc2",
      kind: "workflow_steps",
      eyebrow: "LỘ TRÌNH TRIỂN KHAI",
      headline: "Ba Mắt Xích Cốt Lõi",
      steps: [
        { num: "01", title: "Chuẩn hóa đầu vào", desc: "Gom biểu mẫu và dữ liệu về một nguồn sạch" },
        { num: "02", title: "Kích hoạt tác nhân AI", desc: "Tự phân loại, kiểm lỗi và tổng hợp tức thì" },
        { num: "03", title: "Báo cáo tự động", desc: "Gửi kết quả thẳng về Telegram hoặc Dashboard" },
      ],
      transition: "wipe",
    },
    {
      id: "sc3",
      kind: "metric_chart",
      eyebrow: "ĐO LƯỜNG HIỆU QUẢ",
      headline: "Tốc Độ Xử Lý Tăng Vọt",
      statValue: "4.5×",
      statNumeric: 4.5,
      statSuffix: "×",
      statLabel: "Hiệu suất vận hành trung bình sau 2 tuần",
      chartBars: [
        { label: "Thủ công", value: 24, displayValue: "24%" },
        { label: "Bán tự động", value: 58, displayValue: "58%" },
        { label: "Chuẩn AI Pro", value: 94, displayValue: "94%" },
      ],
      transition: "slide",
    },
    {
      id: "sc4",
      kind: "before_after",
      eyebrow: "ĐỐI CHIẾU THỰC TẾ",
      headline: "Khác Biệt Trước Và Sau",
      beforeLabel: "CÁCH CŨ TỐN SỨC",
      beforeText: "Copy-paste rời rạc hàng giờ, dễ sót việc và trễ hạn báo cáo",
      afterLabel: "LUỒNG MỚI TỰ ĐỘNG",
      afterText: "Hệ thống chạy ngầm chính xác 24/7, nhân sự tập trung việc giá trị cao",
      transition: "fade",
    },
    {
      id: "sc5",
      kind: "cta_outro",
      eyebrow: "BẮT ĐẦU NGAY",
      headline: "Sẵn Sàng Bứt Phá",
      highlight: "Hiệu Suất Mới?",
      subtext: "Chọn đúng một việc lặp lại hôm nay và tự động hóa ngay lập tức",
      ctaButton: "Triển khai ngay hôm nay",
    },
  ],
  captions: [],
};

const BRIGHT_VIDEO_TEXT_SHADOW =
  "0 3px 18px rgba(0, 0, 0, 0.92), 0 1px 4px rgba(0, 0, 0, 0.96)";

const EyebrowPill: React.FC<{ text?: string; color: string; solidBackdrop?: boolean }> = ({
  text,
  color,
  solidBackdrop = false,
}) => {
  if (!text) return null;
  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        alignSelf: "flex-start",
        gap: 10,
        padding: "8px 18px",
        borderRadius: 999,
        background: solidBackdrop ? "rgba(6, 11, 22, 0.80)" : hexAlpha(color, 0.14),
        border: `1.5px solid ${hexAlpha(color, solidBackdrop ? 0.58 : 0.42)}`,
        backdropFilter: solidBackdrop ? "blur(8px)" : undefined,
        marginBottom: 20,
      }}
    >
      <span
        style={{
          width: 9,
          height: 9,
          borderRadius: 99,
          background: color,
          boxShadow: `0 0 12px ${color}`,
        }}
      />
      <span
        style={{
          fontFamily: FONT_SANS,
          fontSize: 16,
          fontWeight: 800,
          letterSpacing: 1.4,
          textTransform: "uppercase",
          color,
        }}
      >
        {text}
      </span>
    </div>
  );
};

// 1. HERO CINEMATIC SCENE
const HeroCinematicScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const hasFullBg = Boolean(scene.videoFile);
  const isBrightUserVideo = isUserRealVideoFile(scene.videoFile, scene.isUserVideo);

  const titleEnter = spring({ frame: frame - 2, fps, config: { damping: 15, stiffness: 120 } });
  const hiSweep = spring({ frame: frame - 10, fps, config: { damping: 18, stiffness: 110 } });
  const subEnter = spring({ frame: frame - 14, fps, config: { damping: 18, stiffness: 110 } });

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      {hasFullBg ? (
        <MediaBackdrop
          videoFile={scene.videoFile}
          isUserVideo={scene.isUserVideo}
          theme={theme}
          scrimStrength={theme.isLight ? 0.78 : 0.66}
        />
      ) : (
        <MediaBackdrop
          imageFile={scene.imageFile}
          imageDataUrl={scene.imageDataUrl}
          theme={theme}
          scrimStrength={theme.isLight ? 0.86 : 0.78}
        />
      )}

      <AbsoluteFill
        style={{
          padding: portrait ? "128px 62px 230px" : "92px 96px 136px",
          flexDirection: portrait ? "column" : "row",
          alignItems: "center",
          justifyContent: "space-between",
          gap: portrait ? 36 : 56,
        }}
      >
        <div
          style={{
            flex: 1.15,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            width: "100%",
            opacity: titleEnter,
            transform: `translateY(${interpolate(titleEnter, [0, 1], [34, 0])}px)`,
          }}
        >
          <EyebrowPill
            text={scene.eyebrow}
            color={theme.primary}
            solidBackdrop={isBrightUserVideo}
          />

          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 62 : 66,
              fontWeight: 800,
              lineHeight: 1.18,
              letterSpacing: -1.1,
              color: isBrightUserVideo ? "#FFFFFF" : theme.text,
              textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
              textWrap: "balance",
            }}
          >
            {scene.headline}{" "}
            {scene.highlight && (
              <span
                style={{
                  position: "relative",
                  display: "inline-block",
                  padding: "4px 18px 10px",
                  marginTop: 6,
                  lineHeight: 1.18,
                  color: theme.isLight ? "#FFFFFF" : "#070D19",
                  textShadow: "none",
                  zIndex: 1,
                }}
              >
                <span
                  style={{
                    position: "absolute",
                    inset: 0,
                    borderRadius: 14,
                    background: `linear-gradient(95deg, ${theme.accent} 0%, ${theme.primary} 100%)`,
                    transform: `scaleX(${hiSweep})`,
                    transformOrigin: "left center",
                    zIndex: -1,
                    boxShadow: `0 10px 30px ${hexAlpha(theme.accent, 0.35)}`,
                  }}
                />
                {scene.highlight}
              </span>
            )}
          </div>

          {scene.subtext && (
            <p
              style={{
                marginTop: 26,
                fontFamily: FONT_SANS,
                fontSize: portrait ? 30 : 27,
                fontWeight: isBrightUserVideo ? 600 : 500,
                lineHeight: 1.46,
                color: isBrightUserVideo ? "#F8FAFC" : theme.muted,
                textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
                maxWidth: portrait ? 920 : 760,
                opacity: subEnter,
                transform: `translateY(${interpolate(subEnter, [0, 1], [18, 0])}px)`,
              }}
            >
              {scene.subtext}
            </p>
          )}
        </div>

        {/* Side / Bottom Framed Visual Showcase when not already full-bleed B-Roll */}
        {!hasFullBg && (
          <div style={{ flex: 0.95, display: "flex", justifyContent: "center" }}>
            <FramedShowcaseVisual
              videoFile={scene.videoFile}
              isUserVideo={scene.isUserVideo}
              imageFile={scene.imageFile}
              imageDataUrl={scene.imageDataUrl}
              badgeText={scene.badgeText || scene.eyebrow}
              theme={theme}
              portrait={portrait}
              tiltDeg={-4}
            />
          </div>
        )}
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 2. SPLIT SHOWCASE SCENE (Visual + Animated Key Takeaways)
const SplitShowcaseScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const headIn = spring({ frame: frame - 2, fps, config: { damping: 16, stiffness: 125 } });
  const isBrightUserVideo = isUserRealVideoFile(scene.videoFile, scene.isUserVideo);
  const bullets =
    scene.bullets && scene.bullets.length > 0
      ? scene.bullets
      : scene.subtext
      ? [scene.subtext]
      : ["Tập trung đúng điểm nghẽn quan trọng nhất", "Chuẩn hóa thành quy trình đo lường được"];

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.9 : 0.84}
        zoomDirection="out"
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "122px 60px 230px" : "88px 92px 136px",
          flexDirection: portrait ? "column" : "row-reverse",
          alignItems: "center",
          justifyContent: "space-between",
          gap: portrait ? 34 : 58,
        }}
      >
        <div
          style={{
            flex: 1.05,
            display: "flex",
            flexDirection: "column",
            width: "100%",
            opacity: headIn,
            transform: `translateX(${interpolate(headIn, [0, 1], [32, 0])}px)`,
          }}
        >
          <EyebrowPill
            text={scene.eyebrow || "TRỌNG TÂM"}
            color={theme.accent}
            solidBackdrop={isBrightUserVideo}
          />
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 54 : 52,
              fontWeight: 800,
              lineHeight: 1.16,
              color: isBrightUserVideo ? "#FFFFFF" : theme.text,
              textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
              marginBottom: 26,
            }}
          >
            {scene.headline}{" "}
            {scene.highlight && <span style={{ color: theme.primary }}>{scene.highlight}</span>}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
            {bullets.slice(0, 3).map((b, idx) => {
              const bIn = spring({
                frame: frame - 8 - idx * 6,
                fps,
                config: { damping: 16, stiffness: 130 },
              });
              return (
                <div
                  key={idx}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 16,
                    padding: "16px 22px",
                    borderRadius: 18,
                    background: theme.surface,
                    border: `1px solid ${hexAlpha(theme.primary, 0.24)}`,
                    backdropFilter: "blur(10px)",
                    opacity: bIn,
                    transform: `translateY(${interpolate(bIn, [0, 1], [22, 0])}px)`,
                  }}
                >
                  <div
                    style={{
                      width: 34,
                      height: 34,
                      borderRadius: 10,
                      background: hexAlpha(theme.secondary, 0.18),
                      border: `1.5px solid ${theme.secondary}`,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      fontFamily: FONT_MONO,
                      fontSize: 16,
                      fontWeight: 800,
                      color: theme.secondary,
                      flexShrink: 0,
                    }}
                  >
                    ✓
                  </div>
                  <span
                    style={{
                      fontFamily: FONT_SANS,
                      fontSize: portrait ? 27 : 24,
                      fontWeight: 600,
                      color: theme.text,
                      lineHeight: 1.38,
                    }}
                  >
                    {b}
                  </span>
                </div>
              );
            })}
          </div>
        </div>

        <div style={{ flex: 0.95, display: "flex", justifyContent: "center" }}>
          <FramedShowcaseVisual
            videoFile={scene.videoFile}
            isUserVideo={scene.isUserVideo}
            imageFile={scene.imageFile}
            imageDataUrl={scene.imageDataUrl}
            badgeText={scene.badgeText || scene.eyebrow}
            theme={theme}
            portrait={portrait}
            tiltDeg={4}
          />
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 3. ANIMATED WORKFLOW PIPELINE SCENE
const WorkflowStepsScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const steps = (scene.steps && scene.steps.length > 0
    ? scene.steps
    : DEFAULT_STUDIO_PRO_PROPS.scenes[1].steps!
  ).slice(0, 4);

  // Active step highlights progressively across the scene's timeline
  const progressRatio = interpolate(frame, [6, Math.max(24, durationInFrames - 12)], [0, steps.length], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const accents = [theme.primary, theme.accent, theme.secondary, theme.danger];
  const isBrightUserVideo = isUserRealVideoFile(scene.videoFile, scene.isUserVideo);

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.88 : 0.80}
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "118px 58px 230px" : "86px 88px 136px",
          flexDirection: "column",
          justifyContent: "center",
        }}
      >
        <div style={{ marginBottom: portrait ? 34 : 40 }}>
          <EyebrowPill
            text={scene.eyebrow || "QUY TRÌNH THỰC THI"}
            color={theme.primary}
            solidBackdrop={isBrightUserVideo}
          />
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 54 : 52,
              fontWeight: 800,
              color: isBrightUserVideo ? "#FFFFFF" : theme.text,
              textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
              lineHeight: 1.15,
            }}
          >
            {scene.headline}{" "}
            {scene.highlight && <span style={{ color: theme.accent }}>{scene.highlight}</span>}
          </div>
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: portrait ? "column" : "row",
            gap: portrait ? 22 : 26,
            alignItems: "stretch",
            position: "relative",
          }}
        >
          {steps.map((st, idx) => {
            const cardIn = spring({
              frame: frame - 2 - idx * 4,
              fps,
              config: { damping: 16, stiffness: 155 },
            });
            const isActive = progressRatio >= idx && progressRatio < idx + 1.15;
            const col = accents[idx % accents.length];
            return (
              <div
                key={idx}
                style={{
                  flex: 1,
                  background: theme.surface,
                  borderRadius: 24,
                  padding: portrait ? "28px 32px" : "34px 30px",
                  border: `1.5px solid ${isActive ? col : hexAlpha(col, 0.28)}`,
                  boxShadow: isActive
                    ? `0 24px 54px rgba(0,0,0,0.42), 0 0 32px ${hexAlpha(col, 0.28)}`
                    : "0 16px 38px rgba(0,0,0,0.28)",
                  backdropFilter: "blur(12px)",
                  opacity: cardIn,
                  transform: `translateY(${interpolate(cardIn, [0, 1], [30, 0])}px) scale(${
                    isActive ? 1.02 : 1
                  })`,
                  position: "relative",
                  overflow: "hidden",
                }}
              >
                <div
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    right: 0,
                    height: 5,
                    background: `linear-gradient(90deg, ${col} 0%, transparent 100%)`,
                  }}
                />
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    marginBottom: 16,
                  }}
                >
                  <span
                    style={{
                      fontFamily: FONT_MONO,
                      fontSize: 20,
                      fontWeight: 800,
                      color: col,
                      padding: "6px 14px",
                      borderRadius: 10,
                      background: hexAlpha(col, 0.16),
                    }}
                  >
                    {st.num || `0${idx + 1}`}
                  </span>
                  <span
                    style={{
                      fontFamily: FONT_MONO,
                      fontSize: 18,
                      color: isActive ? col : theme.muted,
                    }}
                  >
                    {idx < steps.length - 1 ? "━━▶" : "★"}
                  </span>
                </div>

                <div
                  style={{
                    fontFamily: FONT_SANS,
                    fontSize: portrait ? 33 : 29,
                    fontWeight: 800,
                    color: theme.text,
                    lineHeight: 1.24,
                    marginBottom: 10,
                  }}
                >
                  {st.title}
                </div>
                <div
                  style={{
                    fontFamily: FONT_SANS,
                    fontSize: portrait ? 25 : 22,
                    fontWeight: 500,
                    color: theme.muted,
                    lineHeight: 1.44,
                  }}
                >
                  {st.desc}
                </div>
              </div>
            );
          })}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 4. LIVE ANIMATED METRIC COUNTER + BAR CHART SCENE
const MetricChartScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const counterSpring = spring({ frame: frame - 4, fps, config: { damping: 20, stiffness: 85 } });
  const rawStat = scene.statValue || "3.5×";
  const numMatch = /^([^\d+-]*)([+-]?\d+(?:[.,]\d+)?)(.*)$/.exec(rawStat.trim());

  let animatedStatDisplay = rawStat;
  if (scene.statNumeric !== undefined) {
    const val = scene.statNumeric * counterSpring;
    const formatted = Number.isInteger(scene.statNumeric) ? Math.round(val).toString() : val.toFixed(1);
    animatedStatDisplay = `${scene.statPrefix || ""}${formatted}${scene.statSuffix || ""}`;
  } else if (numMatch) {
    const target = parseFloat(numMatch[2].replace(",", "."));
    const val = target * counterSpring;
    const hasDecimal = numMatch[2].includes(".") || numMatch[2].includes(",");
    const formatted = hasDecimal ? val.toFixed(1) : Math.round(val).toString();
    animatedStatDisplay = `${numMatch[1]}${formatted}${numMatch[3]}`;
  }

  const bars =
    scene.chartBars && scene.chartBars.length > 0
      ? scene.chartBars
      : [
          { label: "Trước đây", value: 28, displayValue: "28%" },
          { label: "Tiêu chuẩn", value: 56, displayValue: "56%" },
          { label: "Tối ưu mới", value: 92, displayValue: "92%" },
        ];
  const maxVal = Math.max(10, ...bars.map((b) => Number(b.value || 0)));

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.9 : 0.82}
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "122px 58px 230px" : "88px 92px 136px",
          flexDirection: portrait ? "column" : "row",
          alignItems: "center",
          justifyContent: portrait ? "center" : "space-between",
          gap: portrait ? 34 : 48,
        }}
      >
        {/* Left: Live Counter Card */}
        <div
          style={{
            flex: portrait ? "none" : 0.95,
            width: "100%",
            background: theme.surface,
            borderRadius: 30,
            padding: portrait ? "40px 38px" : "48px 44px",
            border: `1.5px solid ${hexAlpha(theme.accent, 0.38)}`,
            boxShadow: `0 28px 64px rgba(0,0,0,0.42), 0 0 40px ${hexAlpha(theme.accent, 0.14)}`,
            backdropFilter: "blur(12px)",
          }}
        >
          <EyebrowPill text={scene.eyebrow || "SỐ LIỆU ĐỘT PHÁ"} color={theme.accent} />
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 108 : 114,
              fontWeight: 800,
              lineHeight: 1.0,
              letterSpacing: -2.5,
              background: `linear-gradient(110deg, ${theme.accent} 0%, ${theme.primary} 100%)`,
              WebkitBackgroundClip: "text",
              WebkitTextFillColor: "transparent",
              marginBottom: 18,
            }}
          >
            {animatedStatDisplay}
          </div>
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 32 : 30,
              fontWeight: 700,
              color: theme.text,
              lineHeight: 1.3,
              marginBottom: 12,
            }}
          >
            {scene.statLabel || scene.headline}
          </div>
          {scene.subtext && (
            <div style={{ fontSize: 22, color: theme.muted, lineHeight: 1.42 }}>{scene.subtext}</div>
          )}
        </div>

        {/* Right: Animated Bar Chart */}
        <div
          style={{
            flex: portrait ? "none" : 1.05,
            width: "100%",
            background: theme.surface,
            borderRadius: 30,
            padding: portrait ? "36px 36px" : "42px 44px",
            border: `1px solid ${hexAlpha(theme.primary, 0.28)}`,
            backdropFilter: "blur(12px)",
          }}
        >
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 34 : 32,
              fontWeight: 800,
              color: theme.text,
              marginBottom: 28,
            }}
          >
            {scene.headline}
          </div>

          <div style={{ display: "flex", flexDirection: "column", gap: 22 }}>
            {bars.slice(0, 4).map((bar, idx) => {
              const grow = spring({
                frame: frame - 2 - idx * 4,
                fps,
                config: { damping: 16, stiffness: 150 },
              });
              const pct = Math.max(8, Math.min(100, (bar.value / maxVal) * 100)) * grow;
              const isHighlight = idx === bars.length - 1;
              return (
                <div key={idx} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <span
                      style={{
                        fontFamily: FONT_SANS,
                        fontSize: 23,
                        fontWeight: isHighlight ? 800 : 600,
                        color: isHighlight ? theme.text : theme.muted,
                      }}
                    >
                      {bar.label}
                    </span>
                    <span
                      style={{
                        fontFamily: FONT_MONO,
                        fontSize: 22,
                        fontWeight: 800,
                        color: isHighlight ? theme.accent : theme.primary,
                      }}
                    >
                      {bar.displayValue || `${Math.round(bar.value * grow)}%`}
                    </span>
                  </div>
                  <div
                    style={{
                      height: 22,
                      borderRadius: 99,
                      background: hexAlpha(theme.primary, 0.12),
                      overflow: "hidden",
                    }}
                  >
                    <div
                      style={{
                        width: `${pct}%`,
                        height: "100%",
                        borderRadius: 99,
                        background: isHighlight
                          ? `linear-gradient(90deg, ${theme.primary} 0%, ${theme.accent} 100%)`
                          : hexAlpha(theme.primary, 0.62),
                        boxShadow: isHighlight ? `0 0 18px ${hexAlpha(theme.accent, 0.45)}` : "none",
                      }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 5. TERMINAL / AUTOMATION UI SCENE
const TerminalUiScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const winIn = spring({ frame: frame - 3, fps, config: { damping: 16, stiffness: 120 } });
  const lines =
    scene.terminalLines && scene.terminalLines.length > 0
      ? scene.terminalLines
      : [
          "$ workflow start --auto-verify",
          "✓ Đã đồng bộ dữ liệu nguồn tự động",
          "✓ Phân tích & lọc nội dung trọng tâm (0.8s)",
          "★ Xuất kết quả hoàn chỉnh 100% không lỗi!",
        ];

  const isBrightUserVideo = isUserRealVideoFile(scene.videoFile, scene.isUserVideo);

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.9 : 0.82}
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "132px 58px 250px" : "88px 92px 136px",
          flexDirection: portrait ? "column" : "row",
          alignItems: "center",
          justifyContent: portrait ? "center" : "space-between",
          gap: portrait ? 38 : 44,
        }}
      >
        <div style={{ flex: portrait ? "none" : 0.9, width: "100%" }}>
          <EyebrowPill
            text={scene.eyebrow || "HỆ THỐNG THỰC THI"}
            color={theme.secondary}
            solidBackdrop={isBrightUserVideo}
          />
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 54 : 52,
              fontWeight: 800,
              color: isBrightUserVideo ? "#FFFFFF" : theme.text,
              textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
              lineHeight: 1.15,
              marginBottom: 20,
            }}
          >
            {scene.headline}{" "}
            {scene.highlight && <span style={{ color: theme.secondary }}>{scene.highlight}</span>}
          </div>
          {scene.subtext && (
            <p
              style={{
                fontSize: portrait ? 28 : 25,
                fontWeight: isBrightUserVideo ? 600 : 400,
                color: isBrightUserVideo ? "#F8FAFC" : theme.muted,
                textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
                lineHeight: 1.45,
              }}
            >
              {scene.subtext}
            </p>
          )}
        </div>

        {/* Animated Terminal / Code Window */}
        <div
          style={{
            flex: portrait ? "none" : 1.1,
            width: "100%",
            minHeight: portrait ? 320 : undefined,
            borderRadius: 26,
            background: "rgba(9, 15, 29, 0.94)",
            border: `1.5px solid ${hexAlpha(theme.primary, 0.42)}`,
            boxShadow: "0 32px 70px rgba(0,0,0,0.55)",
            backdropFilter: "blur(14px)",
            overflow: "hidden",
            opacity: winIn,
            transform: `translateY(${interpolate(winIn, [0, 1], [28, 0])}px)`,
          }}
        >
          <div
            style={{
              padding: "16px 24px",
              background: "rgba(30, 41, 59, 0.65)",
              borderBottom: "1px solid rgba(148, 163, 184, 0.16)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
            }}
          >
            <div style={{ display: "flex", gap: 9 }}>
              <span style={{ width: 12, height: 12, borderRadius: 6, background: "#FB7185" }} />
              <span style={{ width: 12, height: 12, borderRadius: 6, background: "#FACC15" }} />
              <span style={{ width: 12, height: 12, borderRadius: 6, background: "#34D399" }} />
            </div>
            <span style={{ fontFamily: FONT_MONO, fontSize: 15, color: "#94A3B8" }}>
              {scene.terminalTitle || "automation-pipeline.sh"}
            </span>
          </div>

          <div style={{ padding: "28px 30px", display: "flex", flexDirection: "column", gap: 18 }}>
            {lines.slice(0, 5).map((ln, idx) => {
              const startF = 3 + idx * 7;
              const charsToShow = Math.max(0, Math.floor((frame - startF) * 3.8));
              if (frame < startF) return null;
              const shown = ln.slice(0, charsToShow);
              const isSuccess = ln.startsWith("✓") || ln.startsWith("★");
              const isCmd = ln.startsWith("$") || ln.startsWith(">");
              return (
                <div
                  key={idx}
                  style={{
                    fontFamily: FONT_MONO,
                    fontSize: portrait ? 23 : 21,
                    fontWeight: isSuccess ? 700 : 500,
                    color: isSuccess ? "#34D399" : isCmd ? "#38BDF8" : "#E2E8F0",
                    lineHeight: 1.45,
                  }}
                >
                  {shown}
                  {charsToShow < ln.length && frame % 12 < 7 && (
                    <span
                      style={{
                        display: "inline-block",
                        width: 10,
                        height: 22,
                        background: theme.accent,
                        marginLeft: 4,
                        verticalAlign: "middle",
                      }}
                    />
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 6. HIGH-CONTRAST BEFORE / AFTER TRANSFORMATION SCENE
const BeforeAfterScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const leftIn = spring({ frame: frame - 3, fps, config: { damping: 16, stiffness: 120 } });
  const rightIn = spring({ frame: frame - 10, fps, config: { damping: 15, stiffness: 125 } });
  const isBrightUserVideo = isUserRealVideoFile(scene.videoFile, scene.isUserVideo);

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.9 : 0.8}
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "120px 58px 230px" : "86px 92px 136px",
          flexDirection: "column",
          justifyContent: "center",
        }}
      >
        <div style={{ marginBottom: 34 }}>
          <EyebrowPill
            text={scene.eyebrow || "ĐỐI CHIẾU THỰC TẾ"}
            color={theme.accent}
            solidBackdrop={isBrightUserVideo}
          />
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 54 : 52,
              fontWeight: 800,
              color: isBrightUserVideo ? "#FFFFFF" : theme.text,
              textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
            }}
          >
            {scene.headline}
          </div>
        </div>

        <div
          style={{
            display: "flex",
            flexDirection: portrait ? "column" : "row",
            gap: 28,
            alignItems: "stretch",
          }}
        >
          {/* BEFORE */}
          <div
            style={{
              flex: 1,
              borderRadius: 26,
              padding: portrait ? "34px 34px" : "42px 38px",
              background: theme.isLight ? "rgba(254, 226, 226, 0.72)" : "rgba(30, 17, 28, 0.82)",
              border: `1.5px solid ${hexAlpha(theme.danger, 0.42)}`,
              backdropFilter: "blur(10px)",
              opacity: leftIn,
              transform: `translateX(${interpolate(leftIn, [0, 1], [-28, 0])}px)`,
            }}
          >
            <div
              style={{
                display: "inline-block",
                padding: "6px 14px",
                borderRadius: 99,
                background: hexAlpha(theme.danger, 0.18),
                color: theme.danger,
                fontFamily: FONT_SANS,
                fontSize: 16,
                fontWeight: 800,
                letterSpacing: 1.1,
                marginBottom: 18,
              }}
            >
              ✕ {scene.beforeLabel || "CÁCH CŨ THỦ CÔNG"}
            </div>
            <div
              style={{
                fontFamily: FONT_SANS,
                fontSize: portrait ? 31 : 28,
                fontWeight: 600,
                lineHeight: 1.42,
                color: theme.isLight ? "#450A0A" : "#E2E8F0",
              }}
            >
              {scene.beforeText || "Mất nhiều giờ xử lý lặp lại, rời rạc và khó kiểm soát chất lượng"}
            </div>
          </div>

          {/* AFTER */}
          <div
            style={{
              flex: 1.08,
              borderRadius: 26,
              padding: portrait ? "34px 34px" : "42px 38px",
              background: theme.isLight
                ? "rgba(209, 250, 229, 0.85)"
                : `linear-gradient(145deg, ${hexAlpha(theme.secondary, 0.22)} 0%, rgba(12, 24, 42, 0.90) 100%)`,
              border: `2px solid ${theme.secondary}`,
              boxShadow: `0 24px 60px rgba(0,0,0,0.38), 0 0 36px ${hexAlpha(theme.secondary, 0.24)}`,
              backdropFilter: "blur(12px)",
              opacity: rightIn,
              transform: `translateX(${interpolate(rightIn, [0, 1], [28, 0])}px)`,
            }}
          >
            <div
              style={{
                display: "inline-block",
                padding: "6px 14px",
                borderRadius: 99,
                background: hexAlpha(theme.secondary, 0.22),
                color: theme.secondary,
                fontFamily: FONT_SANS,
                fontSize: 16,
                fontWeight: 800,
                letterSpacing: 1.1,
                marginBottom: 18,
              }}
            >
              ★ {scene.afterLabel || "SAU KHI TỐI ƯU"}
            </div>
            <div
              style={{
                fontFamily: FONT_SANS,
                fontSize: portrait ? 32 : 30,
                fontWeight: 800,
                lineHeight: 1.38,
                color: theme.text,
              }}
            >
              {scene.afterText || "Tự động hóa trơn tru, nhanh gấp nhiều lần và kết quả đồng nhất"}
            </div>
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 7. CINEMATIC B-ROLL + EDITORIAL FOCUS QUOTE SCENE
const BrollQuoteFocusScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  portrait: boolean;
}> = ({ scene, theme, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cardIn = spring({ frame: frame - 3, fps, config: { damping: 16, stiffness: 115 } });
  const lineGrow = spring({ frame: frame - 11, fps, config: { damping: 18, stiffness: 95 } });

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.72 : 0.56}
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "136px 64px 240px" : "96px 120px 148px",
          justifyContent: "center",
          alignItems: "center",
        }}
      >
        <div
          style={{
            maxWidth: portrait ? 940 : 1320,
            padding: portrait ? "42px 44px" : "48px 64px",
            borderRadius: 32,
            background: theme.isLight ? "rgba(255,255,255,0.86)" : "rgba(6, 11, 22, 0.72)",
            border: `1.5px solid ${hexAlpha(theme.primary, 0.36)}`,
            backdropFilter: "blur(14px)",
            boxShadow: "0 30px 70px rgba(0,0,0,0.48)",
            textAlign: "center",
            opacity: cardIn,
            transform: `scale(${interpolate(cardIn, [0, 1], [0.94, 1])})`,
          }}
        >
          {scene.eyebrow && (
            <div style={{ display: "flex", justifyContent: "center" }}>
              <EyebrowPill text={scene.eyebrow} color={theme.accent} />
            </div>
          )}
          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 54 : 58,
              fontWeight: 800,
              lineHeight: 1.2,
              color: theme.text,
            }}
          >
            “{scene.headline}{" "}
            {scene.highlight && <span style={{ color: theme.accent }}>{scene.highlight}</span>}”
          </div>
          <div
            style={{
              width: `${Math.round(280 * lineGrow)}px`,
              height: 5,
              borderRadius: 99,
              background: `linear-gradient(90deg, ${theme.primary}, ${theme.accent})`,
              margin: "26px auto 0",
            }}
          />
          {scene.subtext && (
            <div
              style={{
                marginTop: 18,
                fontFamily: FONT_SANS,
                fontSize: portrait ? 27 : 25,
                fontWeight: 500,
                color: theme.muted,
              }}
            >
              {scene.subtext}
            </div>
          )}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// 8. BRANDED STUDIO CTA OUTRO SCENE
const CtaOutroScene: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  brand?: BrandConfig;
  portrait: boolean;
}> = ({ scene, theme, brand, portrait }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const enter = spring({ frame: frame - 2, fps, config: { damping: 15, stiffness: 120 } });
  const btnPulse = 1 + 0.025 * Math.sin(frame / 8);

  const brandName = (brand?.brandName || "").trim();
  const handle = (brand?.channelHandle || "").trim();
  const ctaText = scene.ctaButton || brand?.defaultCta || "Áp dụng ngay hôm nay";
  const isBrightUserVideo = isUserRealVideoFile(scene.videoFile, scene.isUserVideo);

  return (
    <AbsoluteFill>
      <StudioAtmosphere theme={theme} intensity={1.25} />
      <MediaBackdrop
        videoFile={scene.videoFile}
        isUserVideo={scene.isUserVideo}
        imageFile={scene.imageFile}
        imageDataUrl={scene.imageDataUrl}
        theme={theme}
        scrimStrength={theme.isLight ? 0.84 : 0.74}
      />

      <AbsoluteFill
        style={{
          padding: portrait ? "130px 64px 230px" : "92px 110px 140px",
          alignItems: "center",
          justifyContent: "center",
          textAlign: "center",
        }}
      >
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            maxWidth: portrait ? 920 : 1260,
            opacity: enter,
            transform: `translateY(${interpolate(enter, [0, 1], [28, 0])}px)`,
          }}
        >
          {brand?.logoPublicFile && brand?.logoPosition === "outro_only" ? (
            <div style={{ marginBottom: 28 }}>
              <Img
                src={staticFile(brand.logoPublicFile)}
                style={{
                  height: Math.max(60, (brand.logoHeight || 58) * 1.25),
                  width: "auto",
                  maxWidth: 340,
                  objectFit: "contain",
                  display: "block",
                  filter:
                    "drop-shadow(0 10px 24px rgba(0, 0, 0, 0.52)) drop-shadow(0 0 14px rgba(106, 255, 189, 0.24))",
                }}
              />
            </div>
          ) : (
            <div style={{ display: "flex", justifyContent: "center" }}>
              <EyebrowPill
                text={scene.eyebrow || brandName || "TỔNG KẾT & HÀNH ĐỘNG"}
                color={theme.accent}
                solidBackdrop={isBrightUserVideo}
              />
            </div>
          )}

          <div
            style={{
              fontFamily: FONT_SANS,
              fontSize: portrait ? 62 : 68,
              fontWeight: 800,
              lineHeight: 1.22,
              letterSpacing: -1.1,
              color: isBrightUserVideo ? "#FFFFFF" : theme.text,
              textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
              textWrap: "balance",
            }}
          >
            {scene.headline}
            {scene.highlight && (
              <span
                style={{
                  display: "inline-block",
                  marginLeft: 12,
                  padding: "6px 4px 4px",
                  lineHeight: 1.24,
                  ...(isBrightUserVideo
                    ? {
                        color: theme.accent,
                        textShadow: BRIGHT_VIDEO_TEXT_SHADOW,
                      }
                    : {
                        background: `linear-gradient(95deg, ${theme.primary} 0%, ${theme.accent} 100%)`,
                        WebkitBackgroundClip: "text",
                        WebkitTextFillColor: "transparent",
                      }),
                }}
              >
                {scene.highlight}
              </span>
            )}
          </div>

          {scene.subtext && (
            <p
              style={{
                marginTop: 22,
                fontFamily: FONT_SANS,
                fontSize: portrait ? 30 : 27,
                fontWeight: isBrightUserVideo ? 600 : 500,
                color: isBrightUserVideo ? "#F8FAFC" : theme.muted,
                textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
                maxWidth: 920,
                lineHeight: 1.44,
              }}
            >
              {scene.subtext}
            </p>
          )}

          {/* Animated CTA Button Pill */}
          <div
            style={{
              marginTop: 34,
              padding: portrait ? "18px 38px" : "16px 40px",
              borderRadius: 999,
              background: `linear-gradient(95deg, ${theme.primary} 0%, ${theme.accent} 100%)`,
              color: "#060B16",
              fontFamily: FONT_SANS,
              fontSize: portrait ? 27 : 25,
              fontWeight: 800,
              boxShadow: `0 18px 44px ${hexAlpha(theme.primary, 0.38)}`,
              transform: `scale(${btnPulse})`,
              display: "inline-flex",
              alignItems: "center",
              gap: 12,
            }}
          >
            <span>{ctaText}</span>
            <span>➔</span>
          </div>

          {(brandName || handle) && (
            <div
              style={{
                marginTop: 24,
                fontFamily: FONT_SANS,
                fontSize: 19,
                fontWeight: 700,
                color: isBrightUserVideo ? "#F8FAFC" : theme.muted,
                textShadow: isBrightUserVideo ? BRIGHT_VIDEO_TEXT_SHADOW : "none",
                letterSpacing: 0.6,
              }}
            >
              {[brandName, handle].filter(Boolean).join("  ·  ")}
            </div>
          )}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

const SceneDispatcher: React.FC<{
  scene: StudioSceneSpec;
  theme: StudioTheme;
  brand?: BrandConfig;
  portrait: boolean;
}> = ({ scene, theme, brand, portrait }) => {
  switch (scene.kind) {
    case "hero_cinematic":
      return <HeroCinematicScene scene={scene} theme={theme} portrait={portrait} />;
    case "workflow_steps":
      return <WorkflowStepsScene scene={scene} theme={theme} portrait={portrait} />;
    case "metric_chart":
      return <MetricChartScene scene={scene} theme={theme} portrait={portrait} />;
    case "terminal_ui":
      return <TerminalUiScene scene={scene} theme={theme} portrait={portrait} />;
    case "before_after":
      return <BeforeAfterScene scene={scene} theme={theme} portrait={portrait} />;
    case "broll_quote_focus":
      return <BrollQuoteFocusScene scene={scene} theme={theme} portrait={portrait} />;
    case "cta_outro":
      return <CtaOutroScene scene={scene} theme={theme} brand={brand} portrait={portrait} />;
    case "split_showcase":
    default:
      return <SplitShowcaseScene scene={scene} theme={theme} portrait={portrait} />;
  }
};

export const StudioProReel: React.FC<StudioProReelProps> = (rawProps) => {
  useStudioFonts();
  const props: StudioProReelProps = { ...DEFAULT_STUDIO_PRO_PROPS, ...rawProps };
  const theme: StudioTheme = { ...DEFAULT_STUDIO_THEME, ...(props.theme || {}) };
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const portrait = props.aspectRatio === "9:16";

  const scenes = props.scenes && props.scenes.length > 0 ? props.scenes : DEFAULT_STUDIO_PRO_PROPS.scenes;
  const rawDurs =
    props.sceneDurations && props.sceneDurations.length === scenes.length
      ? props.sceneDurations
      : scenes.map(() => (props.durationSeconds || 18) / scenes.length);

  // Transition overlap compensation: adding TRANS_FRAMES to scenes 0..N-2 guarantees
  // TransitionSeries total frames == exact spoken narration frames with ZERO audio drift!
  const TRANS_FRAMES = 10;
  const exactFrames = rawDurs.map((d) => Math.max(24, Math.round(d * fps)));
  const sumExact = exactFrames.reduce((a, b) => a + b, 0);
  if (durationInFrames > sumExact && exactFrames.length > 0) {
    exactFrames[exactFrames.length - 1] += durationInFrames - sumExact;
  }

  const progress = Math.min(100, Math.max(0, (frame / Math.max(1, durationInFrames - 1)) * 100));

  return (
    <AbsoluteFill style={{ backgroundColor: theme.bg, fontFamily: FONT_SANS }}>
      <TransitionSeries>
        {scenes.map((sc, idx) => {
          const isLast = idx === scenes.length - 1;
          const seqFrames = exactFrames[idx] + (isLast ? 0 : TRANS_FRAMES);
          const transKind = sc.transition || (idx % 3 === 0 ? "slide" : idx % 3 === 1 ? "wipe" : "fade");
          const presentation =
            transKind === "wipe"
              ? wipe({ direction: "from-right" })
              : transKind === "fade"
              ? fade()
              : slide({ direction: "from-right" });

          return (
            <React.Fragment key={sc.id || idx}>
              <TransitionSeries.Sequence durationInFrames={seqFrames}>
                <SceneDispatcher scene={sc} theme={theme} brand={props.brand} portrait={portrait} />
              </TransitionSeries.Sequence>
              {!isLast && (
                <TransitionSeries.Transition
                  presentation={presentation as any}
                  timing={linearTiming({ durationInFrames: TRANS_FRAMES })}
                />
              )}
            </React.Fragment>
          );
        })}
      </TransitionSeries>

      <BrandWatermark brand={props.brand} portrait={portrait} />

      {/* Top-right Broadcast Scene Counter Pill */}
      <div
        style={{
          position: "absolute",
          top: portrait ? 56 : 42,
          right: portrait ? 44 : 60,
          zIndex: 45,
          display: "inline-flex",
          alignItems: "center",
          gap: 9,
          padding: "8px 18px",
          borderRadius: 999,
          background: "rgba(6, 12, 26, 0.76)",
          backdropFilter: "blur(16px) saturate(155%)",
          border: `1.5px solid ${hexAlpha(theme.primary, 0.44)}`,
          boxShadow: "0 10px 28px rgba(0, 0, 0, 0.42), inset 0 1px 0 rgba(255,255,255,0.14)",
          fontFamily: FONT_MONO,
          fontSize: portrait ? 19 : 17,
          fontWeight: 700,
          letterSpacing: 1.2,
          color: "#F0F9FF",
          pointerEvents: "none",
        }}
      >
        <span
          style={{
            width: 8,
            height: 8,
            borderRadius: "50%",
            background: theme.accent,
            boxShadow: `0 0 10px ${theme.accent}`,
          }}
        />
        <span>
          {(() => {
            let acc = 0;
            let activeIdx = 0;
            for (let i = 0; i < exactFrames.length; i++) {
              if (frame >= acc) activeIdx = i;
              acc += exactFrames[i];
            }
            const curStr = String(activeIdx + 1).padStart(2, "0");
            const totStr = String(scenes.length).padStart(2, "0");
            return `${curStr} / ${totStr} · STUDIO`;
          })()}
        </span>
      </div>

      <StudioCaptions
        captions={props.captions || []}
        styleMode={props.captionStyle || "karaoke_glow"}
        theme={theme}
        portrait={portrait}
      />

      {/* Sleek Studio Progress Bar */}
      <div
        style={{
          position: "absolute",
          bottom: 0,
          left: 0,
          right: 0,
          height: 6,
          background: "rgba(255,255,255,0.1)",
          zIndex: 60,
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${progress}%`,
            background: `linear-gradient(90deg, ${theme.primary} 0%, ${theme.accent} 55%, ${theme.secondary} 100%)`,
          }}
        />
      </div>
    </AbsoluteFill>
  );
};
