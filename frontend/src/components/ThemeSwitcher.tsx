import React from 'react';
import { Moon, Sun } from 'lucide-react';
import { ThemeId, getTheme } from '../theme';

interface ThemeSwitcherProps {
  theme: ThemeId;
  onThemeChange: (theme: ThemeId) => void;
}

/** Two themes, so a single toggle. The label names the theme you will switch to. */
export const ThemeSwitcher: React.FC<ThemeSwitcherProps> = ({ theme, onThemeChange }) => {
  const isDark = getTheme(theme).dark;
  const Icon = isDark ? Sun : Moon;

  return (
    <button
      type="button"
      onClick={() => onThemeChange(isDark ? 'paper' : 'ink')}
      className="inline-flex items-center gap-2 rounded-md px-2 py-1.5 text-meta text-fg-muted hover:bg-surface-2 hover:text-fg"
    >
      <Icon className="h-4 w-4" aria-hidden="true" />
      {isDark ? 'Switch to paper' : 'Switch to ink'}
    </button>
  );
};

export default ThemeSwitcher;
