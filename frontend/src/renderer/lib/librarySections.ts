export const LIBRARY_SECTIONS = [
  { key: "studio", label: "Studio", sourceKind: "project", description: "음성을 제작하고 수정하는 책" },
  { key: "audiobooks", label: "Audiobooks", sourceKind: "package", description: "가져온 오디오북을 읽고 듣기" },
] as const;

export function librarySectionForTab(tab: unknown) {
  return LIBRARY_SECTIONS.find((section) => section.key === tab) ?? LIBRARY_SECTIONS[0];
}
