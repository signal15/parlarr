import { Notifications, notifications } from '@mantine/notifications';
import { act, fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { IconMovie, IconRefresh } from '@tabler/icons-react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/client';
import { renderUi } from '../test/utils';
import { ConfirmModal } from './ConfirmModal';
import { CopyButtonIcon, CopyField } from './CopyField';
import { EmptyState } from './EmptyState';
import { ErrorState } from './ErrorState';
import { LanguageBadge } from './LanguageBadge';
import { LoadingState } from './LoadingState';
import { PageToolbar } from './PageToolbar';
import { placeholderGradient, PosterImage, titleHash } from './PosterImage';
import { ProgressCell } from './ProgressCell';
import { RelativeTime } from './RelativeTime';
import { StatusBadge } from './StatusBadge';
import { ViewSwitcher } from './ViewSwitcher';

describe('StatusBadge', () => {
  it('shows text and an icon, never colour alone', async () => {
    renderUi(<StatusBadge domain="jobStatus" value="failed" />);
    const badge = (await screen.findByText('Failed')).closest('.mantine-Badge-root') as HTMLElement;
    expect(badge.querySelector('svg')).not.toBeNull();
    expect(badge.style.color).toBe('var(--parlarr-danger)');
  });

  it('names the causes of out of date in its title and gives other badges none', async () => {
    renderUi(
      <>
        <StatusBadge domain="generationStatus" value="out_of_date" />
        <StatusBadge domain="outputStatus" value="out_of_date" />
        <StatusBadge domain="jobStatus" value="failed" />
      </>,
    );
    const [generation, output] = (await screen.findAllByText('Out of date')).map((el) => el.closest('.mantine-Badge-root') as HTMLElement);
    expect(generation.title).toMatch(/video changed.*edited or is missing.*cues were edited.*style changed/);
    expect(output.title).toMatch(/video changed.*cues were edited.*style changed/);
    expect((screen.getByText('Failed').closest('.mantine-Badge-root') as HTMLElement).hasAttribute('title')).toBe(false);
  });

  it('falls back to the raw value for values the UI does not know', async () => {
    renderUi(<StatusBadge domain="generationStatus" value="brand_new" />);
    expect(await screen.findByText('brand_new')).toBeInTheDocument();
  });
});

describe('ProgressCell', () => {
  it('labels the bar with stage and percentage and shows the ETA', async () => {
    renderUi(<ProgressCell value={0.42} label="Translating" etaSeconds={245} detail="batch 3/8" running />);
    expect(await screen.findByRole('progressbar', { name: 'Translating, 42%' })).toHaveAttribute('aria-valuenow', '42');
    expect(screen.getByText('42% · batch 3/8')).toBeInTheDocument();
    expect(screen.getByText('~4m 05s')).toBeInTheDocument();
  });

  it('says "Estimating…" while the ETA is unknown', async () => {
    renderUi(<ProgressCell value={0.1} label="Transcribing" etaSeconds={null} />);
    expect(await screen.findByText('Estimating…')).toBeInTheDocument();
  });
});

describe('states', () => {
  it('EmptyState shows the next step', async () => {
    const onClick = vi.fn();
    renderUi(<EmptyState icon={IconMovie} title="No movies" description="Connect Radarr first." action={{ label: 'Sync library', onClick }} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Sync library' }));
    expect(onClick).toHaveBeenCalled();
  });

  it('EmptyState links to where things get created', async () => {
    renderUi(<EmptyState icon={IconMovie} title="No movies" description="d" action={{ label: 'Connect Radarr', to: '/settings/connect' }} />);
    expect(await screen.findByRole('link', { name: 'Connect Radarr' })).toHaveAttribute('href', '/settings/connect');
  });

  it('ErrorState shows the catalogue message, the copyable request id and Retry', async () => {
    const onRetry = vi.fn();
    renderUi(<ErrorState error={new ApiError(503, 'unavailable', 'shutting down', null, 'req-9')} onRetry={onRetry} section />);
    expect(await screen.findByRole('alert')).toHaveTextContent('This section could not be loaded');
    expect(screen.getByText('Parlarr is restarting or shutting down. Try again shortly.')).toBeInTheDocument();
    expect(screen.getByText('req-9')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('LoadingState renders skeletons for each shape', async () => {
    for (const variant of ['table', 'posters', 'detail'] as const) {
      const { unmount } = renderUi(<LoadingState variant={variant} />);
      expect(await screen.findByRole('status', { name: 'Loading…' })).toHaveAttribute('data-loading');
      unmount();
    }
  });
});

describe('ConfirmModal', () => {
  it('does nothing until confirmed and focuses Cancel for destructive actions', async () => {
    const onConfirm = vi.fn();
    const onClose = vi.fn();
    renderUi(
      <ConfirmModal opened title="Delete output" message="Delete Invented Film.fr.learn.ass?" confirmLabel="Delete" danger onConfirm={onConfirm} onClose={onClose} />,
    );
    expect(await screen.findByText('Delete Invented Film.fr.learn.ass?')).toBeInTheDocument();
    expect(onConfirm).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClose).toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});

describe('CopyField', () => {
  it('masks a secret until revealed', async () => {
    renderUi(<CopyField label="API key" value="0123456789abcdef" secret />);
    const input = await screen.findByLabelText('API key');
    expect(input).toHaveValue('•'.repeat(16));
    await userEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(input).toHaveValue('0123456789abcdef');
    expect(screen.getByRole('button', { name: 'Hide' })).toHaveAttribute('aria-pressed', 'true');
  });
});

// Over plain HTTP to a LAN address browsers have no navigator.clipboard; jsdom has none either, nor
// document.execCommand, which these tests stub. Clicks use userEvent.click: userEvent.setup() would
// install a stub clipboard.
describe('CopyButtonIcon without the Clipboard API', () => {
  let copiedTexts: string[];
  let execResult: boolean;

  beforeEach(() => {
    expect(navigator.clipboard).toBeUndefined();
    copiedTexts = [];
    execResult = true;
    // Records what is selected in the focused element when the copy runs, as a browser copies it.
    document.execCommand = vi.fn(() => {
      const area = document.activeElement as HTMLTextAreaElement;
      copiedTexts.push(area.value.slice(area.selectionStart, area.selectionEnd));
      return execResult;
    });
  });

  afterEach(() => {
    Reflect.deleteProperty(document, 'execCommand');
    notifications.clean();
  });

  it('copies through a temporary textarea, shows Copied and gives the focus back', async () => {
    renderUi(<CopyButtonIcon value="invented-key-0123" />);
    await userEvent.click(await screen.findByRole('button', { name: 'Copy' }));
    expect(await screen.findByRole('button', { name: 'Copied' })).toHaveFocus();
    expect(document.execCommand).toHaveBeenCalledWith('copy');
    expect(copiedTexts).toEqual(['invented-key-0123']);
    expect(document.querySelector('textarea')).toBeNull();
  });

  it('shows Copied for two seconds', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderUi(<CopyButtonIcon value="v" />);
      await userEvent.click(await screen.findByRole('button', { name: 'Copy' }));
      await screen.findByRole('button', { name: 'Copied' });
      act(() => vi.advanceTimersByTime(1500));
      expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument();
      act(() => vi.advanceTimersByTime(500));
      expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows a red notification when the copy fails', async () => {
    execResult = false;
    const show = vi.spyOn(notifications, 'show');
    renderUi(
      <>
        <Notifications />
        <CopyButtonIcon value="v" />
      </>,
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Copy' }));
    expect(await screen.findByText('Copy failed: select the text and copy it')).toBeInTheDocument();
    expect(show).toHaveBeenCalledWith(expect.objectContaining({ color: 'red' }));
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument();
    expect(document.querySelector('textarea')).toBeNull();
  });

  it('reports a failure when execCommand throws', async () => {
    // Some browsers throw instead of returning false, e.g. a SecurityError outside a user gesture.
    document.execCommand = vi.fn(() => {
      throw new DOMException('denied', 'SecurityError');
    });
    renderUi(
      <>
        <Notifications />
        <CopyButtonIcon value="v" />
      </>,
    );
    await userEvent.click(await screen.findByRole('button', { name: 'Copy' }));
    expect(await screen.findByText('Copy failed: select the text and copy it')).toBeInTheDocument();
    expect(document.execCommand).toHaveBeenCalledWith('copy');
    expect(screen.getByRole('button', { name: 'Copy' })).toHaveFocus();
    expect(document.querySelector('textarea')).toBeNull();
  });

  it('prefers the Clipboard API and falls back when writeText is refused', async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new DOMException('denied', 'NotAllowedError'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    try {
      renderUi(<CopyButtonIcon value="v" />);
      await userEvent.click(await screen.findByRole('button', { name: 'Copy' }));
      expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();
      expect(writeText).toHaveBeenCalledWith('v');
      expect(document.execCommand).not.toHaveBeenCalled();
      await userEvent.click(screen.getByRole('button', { name: 'Copied' }));
      await vi.waitFor(() => expect(copiedTexts).toEqual(['v']));
      expect(writeText).toHaveBeenCalledTimes(2);
    } finally {
      Reflect.deleteProperty(navigator, 'clipboard');
    }
  });

  it('works for the existing callers', async () => {
    renderUi(
      <>
        <CopyField label="API key" value="0123456789abcdef" secret />
        <ErrorState error={new ApiError(503, 'unavailable', 'shutting down', null, 'req-9')} section />
      </>,
    );
    const [field, error] = await screen.findAllByRole('button', { name: 'Copy' });
    await userEvent.click(field);
    await userEvent.click(error);
    expect(copiedTexts).toEqual(['0123456789abcdef', 'req-9']);
    expect(screen.getAllByRole('button', { name: 'Copied' })).toHaveLength(2);
  });
});

describe('PosterImage', () => {
  it('uses a gradient from the title hash when there is no image', async () => {
    renderUi(<PosterImage title="The Quiet Lighthouse" src={null} width={120} />);
    const placeholder = await screen.findByRole('img', { name: 'The Quiet Lighthouse' });
    expect(placeholder).toHaveTextContent('The Quiet Lighthouse');
    expect(titleHash('a')).toBe(titleHash('a'));
    expect(placeholderGradient('a')).not.toBe(placeholderGradient('b'));
  });

  it('falls back to the placeholder when the image fails', async () => {
    renderUi(<PosterImage title="Le Dernier Croissant" src="/poster.jpg" width={32} />);
    const img = await screen.findByRole('img', { name: 'Le Dernier Croissant' });
    expect(img).toHaveAttribute('loading', 'lazy');
    expect(img).toHaveAttribute('height', '48');
    fireEvent.error(img);
    expect(screen.getByRole('img', { name: 'Le Dernier Croissant' }).tagName).toBe('DIV');
  });
});

describe('small components', () => {
  it('PageToolbar runs actions', async () => {
    const onClick = vi.fn();
    renderUi(<PageToolbar actions={[{ key: 'sync', label: 'Sync library', icon: IconRefresh, onClick }]} refreshing />);
    await userEvent.click(await screen.findByRole('button', { name: 'Sync library' }));
    expect(onClick).toHaveBeenCalled();
    expect(screen.getByRole('toolbar', { name: 'Page actions' })).toBeInTheDocument();
    // A label on a bare span is prohibited ARIA (axe aria-prohibited-attr): the loader needs a role.
    expect(screen.getByRole('status', { name: 'Refreshing' })).toBeInTheDocument();
  });

  it('PageToolbar collapses extra actions into More below sm', async () => {
    const matchMedia = window.matchMedia;
    window.matchMedia = (query: string) => ({ ...matchMedia(query), matches: query.includes('max-width') });
    try {
      const onClick = vi.fn();
      const actions = ['a', 'b', 'c', 'd'].map((key) => ({ key, label: `Action ${key}`, icon: IconRefresh, onClick }));
      renderUi(<PageToolbar actions={actions} />);
      expect(await screen.findByRole('button', { name: 'Action a' })).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Action d' })).not.toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'More' }));
      await userEvent.click(await screen.findByRole('menuitem', { name: 'Action d' }));
      expect(onClick).toHaveBeenCalled();
    } finally {
      window.matchMedia = matchMedia;
    }
  });

  it('ViewSwitcher reports the chosen view', async () => {
    const onChange = vi.fn();
    renderUi(<ViewSwitcher value="poster" onChange={onChange} />);
    await userEvent.click(await screen.findByText('Table'));
    expect(onChange).toHaveBeenCalledWith('table');
  });

  it('LanguageBadge shows the code, the name and the native name as title', async () => {
    renderUi(<LanguageBadge code="fr" name="French" nativeName="français" />);
    expect(await screen.findByText('fr')).toBeInTheDocument();
    expect(screen.getByText('French').closest('[title]')).toHaveAttribute('title', 'français');
  });

  it('RelativeTime uses the ui date settings with the absolute value as title', async () => {
    renderUi(<RelativeTime value="2020-03-04T05:06:00Z" />);
    const time = await screen.findByText('Mar 4 2020 05:06');
    expect(time).toHaveAttribute('dateTime', '2020-03-04T05:06:00.000Z');
    expect(time).toHaveAttribute('title', 'Wednesday, March 4 2020 05:06');
  });
});
