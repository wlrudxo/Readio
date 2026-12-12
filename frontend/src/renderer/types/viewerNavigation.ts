export type ViewerNavigationKind = "segment" | "path";

export type ViewerNavigationSource =
  | "restore"
  | "toc"
  | "selection"
  | "search"
  | "playback"
  | "document";

export type ViewerNavigationTarget = {
  kind: ViewerNavigationKind;
  path: string;
  segmentNo: number | null;
  segmentUid?: string | null;
  source: ViewerNavigationSource;
};
