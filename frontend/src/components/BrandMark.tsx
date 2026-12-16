import React from 'react';

interface BrandMarkProps {
  /** Pixel size of the square mark. */
  size?: number;
  className?: string;
}

/**
 * AutonomIQ mark: a press registration target (circle, crosshair, centre dot).
 * Printers use it to line up colour plates, which is what the analyst does with data.
 */
export const BrandMark: React.FC<BrandMarkProps> = ({ size = 28, className = '' }) => (
  <svg
    viewBox="0 0 32 32"
    width={size}
    height={size}
    fill="none"
    className={`shrink-0 text-accent ${className}`}
    aria-hidden="true"
  >
    <g stroke="currentColor" strokeWidth="2" strokeLinecap="butt">
      <circle cx="16" cy="16" r="8" />
      <path d="M16 2v28M2 16h28" />
    </g>
    <circle cx="16" cy="16" r="2.6" fill="currentColor" />
  </svg>
);

export default BrandMark;
