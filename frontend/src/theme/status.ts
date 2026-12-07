import {
  IconAlertCircle,
  IconAlertOctagon,
  IconAlertTriangle,
  IconAlphabetLatin,
  IconBan,
  IconCheck,
  IconCircleCheck,
  IconCircleDashed,
  IconCircleX,
  IconClock,
  IconEarOff,
  IconEdit,
  IconFileAlert,
  IconFileOff,
  IconFileText,
  IconGauge,
  IconHelpCircle,
  IconLoader2,
  IconMicrophone,
  IconMinus,
  IconMusic,
  IconPencil,
  IconPhoto,
  IconPlayerPause,
  IconPlayerPlay,
  IconRefreshAlert,
  IconWorld,
  IconX,
  type Icon,
} from '@tabler/icons-react';
import type { ToneToken } from './tokens';

export interface StatusStyle {
  tone: ToneToken;
  icon: Icon;
}

/**
 * Status presentation (03-ui.md §4.3): every value has a colour token and an icon; the text label
 * is the i18n key `enums:<domain>.<value>`. Status is never shown by colour alone.
 */
export const statusStyles = {
  jobStatus: {
    queued: { tone: 'neutral', icon: IconClock },
    running: { tone: 'accent', icon: IconPlayerPlay },
    paused: { tone: 'warning', icon: IconPlayerPause },
    completed: { tone: 'success', icon: IconCheck },
    failed: { tone: 'danger', icon: IconAlertTriangle },
    cancelled: { tone: 'neutral', icon: IconBan },
  },
  stageStatus: {
    pending: { tone: 'neutral', icon: IconCircleDashed },
    running: { tone: 'accent', icon: IconLoader2 },
    completed: { tone: 'success', icon: IconCircleCheck },
    skipped: { tone: 'neutral', icon: IconMinus },
    failed: { tone: 'danger', icon: IconCircleX },
  },
  generationStatus: {
    none: { tone: 'neutral', icon: IconCircleDashed },
    queued: { tone: 'neutral', icon: IconClock },
    running: { tone: 'accent', icon: IconPlayerPlay },
    generated: { tone: 'success', icon: IconCheck },
    out_of_date: { tone: 'warning', icon: IconRefreshAlert },
    failed: { tone: 'danger', icon: IconAlertTriangle },
  },
  textTrack: {
    full: { tone: 'success', icon: IconFileText },
    forced_only: { tone: 'warning', icon: IconFileAlert },
    image_only: { tone: 'info', icon: IconPhoto },
    none: { tone: 'neutral', icon: IconFileOff },
    unknown: { tone: 'neutral', icon: IconHelpCircle },
  },
  titleFlag: {
    needsWhisper: { tone: 'info', icon: IconMicrophone },
    foreign: { tone: 'accent', icon: IconWorld },
    blocklisted: { tone: 'danger', icon: IconBan },
  },
  outputStatus: {
    ok: { tone: 'success', icon: IconCheck },
    missing: { tone: 'danger', icon: IconFileOff },
    modified: { tone: 'warning', icon: IconEdit },
    out_of_date: { tone: 'warning', icon: IconRefreshAlert },
  },
  trackVerdict: {
    accepted: { tone: 'success', icon: IconCheck },
    rejected: { tone: 'danger', icon: IconX },
  },
  healthCheck: {
    ok: { tone: 'success', icon: IconCircleCheck },
    warning: { tone: 'warning', icon: IconAlertTriangle },
    error: { tone: 'danger', icon: IconAlertCircle },
  },
  cueFlag: {
    low_confidence: { tone: 'warning', icon: IconGauge },
    source_fixed: { tone: 'info', icon: IconPencil },
    translit_mismatch: { tone: 'warning', icon: IconAlphabetLatin },
    contamination_suspect: { tone: 'danger', icon: IconAlertOctagon },
    music: { tone: 'neutral', icon: IconMusic },
    sdh_stripped: { tone: 'neutral', icon: IconEarOff },
    needs_gloss: { tone: 'warning', icon: IconEdit },
  },
} satisfies Record<string, Record<string, StatusStyle>>;

export type StatusDomain = keyof typeof statusStyles;

const UNKNOWN: StatusStyle = { tone: 'neutral', icon: IconHelpCircle };

/** Style for a value; values the UI does not know yet (newer server) fall back to neutral. */
export function statusStyle(domain: StatusDomain, value: string): StatusStyle {
  return (statusStyles[domain] as Record<string, StatusStyle>)[value] ?? UNKNOWN;
}
