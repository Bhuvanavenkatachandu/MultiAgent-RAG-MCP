export type ThemeId = 'paper' | 'ink';

export interface ThemeMeta {
  id: ThemeId;
  name: string;
  dark: boolean;
}

export const THEMES: ThemeMeta[] = [
  { id: 'paper', name: 'Paper', dark: false },
  { id: 'ink', name: 'Ink', dark: true },
];

export const DEFAULT_THEME: ThemeId = 'paper';

// Earlier versions stored one of six theme names; keep those saved choices working.
const LEGACY_DARK = new Set(['obsidian', 'graphite', 'midnight']);
const LEGACY_LIGHT = new Set(['aurora', 'sage', 'ember']);

export function getTheme(id: string | null | undefined): ThemeMeta {
  return THEMES.find((theme) => theme.id === id) ?? THEMES[0];
}

export function isThemeId(value: unknown): value is ThemeId {
  return typeof value === 'string' && THEMES.some((theme) => theme.id === value);
}

/** Resolves a stored value (including legacy theme names) to a current theme id, or null. */
export function resolveStoredTheme(value: unknown): ThemeId | null {
  if (isThemeId(value)) return value;
  if (typeof value === 'string' && LEGACY_DARK.has(value)) return 'ink';
  if (typeof value === 'string' && LEGACY_LIGHT.has(value)) return 'paper';
  return null;
}
