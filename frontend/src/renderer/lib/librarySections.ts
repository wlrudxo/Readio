import { t } from "../i18n";
export const LIBRARY_SECTIONS = [
  { key: "studio", get label() { return t("app.studio"); }, sourceKind: "project", get description() { return t("librarySections.createAndEditBookAudio"); } },
  { key: "audiobooks", get label() { return t("app.audiobooks"); }, sourceKind: "package", get description() { return t("librarySections.readAndListenToImportedAudiobooks"); } },
] as const;

export function librarySectionForTab(tab: unknown) {
  return LIBRARY_SECTIONS.find((section) => section.key === tab) ?? LIBRARY_SECTIONS[0];
}
