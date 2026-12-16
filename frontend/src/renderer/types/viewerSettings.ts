import { t } from "../i18n";
export type ViewerTheme = "paper" | "warm" | "dark";
export type ViewerFontFamily =
  | "default"
  | "noto-sans-jp"
  | "noto-serif-jp"
  | "yu-gothic"
  | "yu-mincho"
  | "meiryo"
  | "biz-udgothic";

export type ViewerSettings = {
  theme: ViewerTheme;
  fontFamily: ViewerFontFamily;
  ttsSegmentsEnabled: boolean;
  segmentStatusEnabled: boolean;
  followPlaybackSegment: boolean;
  fontScale: number;
  lineHeight: number;
  contentMaxWidth: number;
  paragraphSpacing: number;
  ignoreBookStyles: boolean;
  justifyText: boolean;
  showTocChapterTitles: boolean;
};

export const defaultViewerSettings: ViewerSettings = {
  theme: "paper",
  fontFamily: "default",
  ttsSegmentsEnabled: false,
  segmentStatusEnabled: false,
  followPlaybackSegment: false,
  fontScale: 100,
  lineHeight: 1.75,
  contentMaxWidth: 920,
  paragraphSpacing: 12,
  ignoreBookStyles: false,
  justifyText: false,
  showTocChapterTitles: true,
};

export const viewerFontFamilyOptions: Array<{ value: ViewerFontFamily; label: string }> = [
  { value: "default", get label() { return t("viewerSettings.default"); } },
  { value: "noto-sans-jp", label: "Noto Sans JP" },
  { value: "noto-serif-jp", label: "Noto Serif JP" },
  { value: "yu-gothic", label: "Yu Gothic" },
  { value: "yu-mincho", label: "Yu Mincho" },
  { value: "meiryo", label: "Meiryo" },
  { value: "biz-udgothic", label: "BIZ UDGothic" },
];

export const viewerThemeOptions: Array<{ value: ViewerTheme; label: string }> = [
  { value: "paper", get label() { return t("viewerSettings.paper"); } },
  { value: "warm", get label() { return t("viewerSettings.warm"); } },
  { value: "dark", get label() { return t("viewerSettings.dark"); } },
];

export const viewerThemeSurfaceMap: Record<ViewerTheme, { shell: string; panel: string }> = {
  paper: {
    shell: "#f0ece4",
    panel: "#ffffff",
  },
  warm: {
    shell: "#e9dec8",
    panel: "#fbf4e7",
  },
  dark: {
    shell: "#1c1f24",
    panel: "#20242c",
  },
};

export const viewerFontFamilyCssMap: Record<ViewerFontFamily, string> = {
  default:
    '"Pretendard","Hiragino Sans","Yu Gothic","Meiryo","BIZ UDGothic","Noto Sans JP",sans-serif',
  "noto-sans-jp": '"Noto Sans JP","Hiragino Sans","Yu Gothic","Meiryo",sans-serif',
  "noto-serif-jp": '"Noto Serif JP","Yu Mincho","Hiragino Mincho ProN",serif',
  "yu-gothic": '"Yu Gothic","YuGothic","Hiragino Sans","Meiryo",sans-serif',
  "yu-mincho": '"Yu Mincho","YuMincho","Hiragino Mincho ProN",serif',
  meiryo: '"Meiryo","Yu Gothic","Hiragino Sans",sans-serif',
  "biz-udgothic": '"BIZ UDGothic","Yu Gothic","Meiryo",sans-serif',
};

export function cloneViewerSettings(settings: ViewerSettings): ViewerSettings {
  return {
    theme: settings.theme,
    fontFamily: settings.fontFamily,
    ttsSegmentsEnabled: settings.ttsSegmentsEnabled,
    segmentStatusEnabled: settings.segmentStatusEnabled,
    followPlaybackSegment: settings.followPlaybackSegment,
    fontScale: settings.fontScale,
    lineHeight: settings.lineHeight,
    contentMaxWidth: settings.contentMaxWidth,
    paragraphSpacing: settings.paragraphSpacing,
    ignoreBookStyles: settings.ignoreBookStyles,
    justifyText: settings.justifyText,
    showTocChapterTitles: settings.showTocChapterTitles,
  };
}
