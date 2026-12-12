export type PlaybackAdvanceMode = "single" | "continue" | "repeat";

export type PlaybackPanelViewModel = {
  bookTitle: string;
  bookAuthor: string | null;
  coverUrl: string | null;
  currentSegmentNo: number | null;
  currentSegmentUid: string | null;
  viewerFontFamily: string;
  playbackModeLabel: string;
  segmentLabel: string;
  progressLabel: string;
  chapterLabel: string;
  currentText: string;
  subtitleText: string;
  previousText: string;
  nextText: string;
  speakerLabel: string;
  chapterTitle: string;
  topLine: string;
  timeLabel: string;
  progressRatio: number;
  isPlaying: boolean;
  isLoading: boolean;
  canPlay: boolean;
  currentTimeSec: number;
  durationSec: number;
  chapterTimeSec: number;
  chapterDurationSec: number;
  playbackRate: number;
  volume: number;
  canBookmark: boolean;
  isBookmarked: boolean;
  bookmarkLoading: boolean;
  bookRemainingLabel: string;
  sleepChoice: string;
  sleepRemainingSec: number;
};

export type CompactPlaybackSnapshot = PlaybackPanelViewModel;

export type CompactPlaybackCommand =
  | "toggle"
  | "previous"
  | "next"
  | "seek-back"
  | "seek-forward"
  | "seek-ratio"
  | "toggle-mode"
  | "toggle-bookmark"
  | "select-previous-text"
  | "select-next-text"
  | "rate"
  | "volume"
  | "sleep";

export type CompactPlaybackCommandPayload = CompactPlaybackCommand | {
  command?: CompactPlaybackCommand;
  ratio?: number;
  value?: number;
  choice?: string;
};

export type SegmentAudioPlayerItem = {
  segment_uid?: string | null;
  segment_no?: number;
  chapter_uid?: string | null;
  chapter_index?: number | null;
  chapter_title?: string | null;
  chapter_href?: string | null;
  text: string;
  speaker?: string | null;
  speaker_name?: string | null;
  skip_tts?: boolean;
  pause_ms?: number | null;
  has_segment_audio?: boolean;
  duration_ms?: number | null;
  start_ms?: number | null;
  end_ms?: number | null;
  audio_segment_path?: string | null;
};
