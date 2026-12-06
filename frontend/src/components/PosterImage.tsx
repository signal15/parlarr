import { useState } from 'react';
import classes from './components.module.css';

/** Stable 32-bit FNV-1a hash of the title. */
export function titleHash(title: string): number {
  let h = 0x811c9dc5;
  for (const ch of title) h = Math.imul(h ^ (ch.codePointAt(0) ?? 0), 0x01000193);
  return h >>> 0;
}

/** Two hues derived from the title: the placeholder never loads an external image. */
export function placeholderGradient(title: string): string {
  const hue = titleHash(title) % 360;
  return `linear-gradient(160deg, hsl(${hue} 45% 34%), hsl(${(hue + 50) % 360} 55% 18%))`;
}

interface PosterImageProps {
  title: string;
  /** Poster URL (already carrying `apikey`, see `mediaUrl`); null shows the placeholder. */
  src: string | null;
  width: number;
  /** Placeholder shows the title only from this width up (search thumbnails are too small). */
  showTitle?: boolean;
}

/** 2:3 poster, lazy-loaded with explicit size; falls back to a generated gradient (03-ui.md §6.1). */
export function PosterImage({ title, src, width, showTitle = width >= 80 }: PosterImageProps) {
  const [failed, setFailed] = useState(false);
  const height = Math.round((width * 3) / 2);
  if (!src || failed) {
    return (
      <div
        className={classes.posterPlaceholder}
        style={{ width, height, background: placeholderGradient(title) }}
        role="img"
        aria-label={title}
      >
        {showTitle && <span>{title}</span>}
      </div>
    );
  }
  return (
    <img
      className={classes.poster}
      src={src}
      alt={title}
      width={width}
      height={height}
      loading="lazy"
      decoding="async"
      onError={() => setFailed(true)}
    />
  );
}
