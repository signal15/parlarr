import { ActionIcon, Badge, Button, Group, List, Paper, Select, Text, Textarea, TextInput, Title, VisuallyHidden } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconArrowBackUp, IconDeviceFloppy, IconPlus, IconTrash } from '@tabler/icons-react';
import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError } from '../../api/client';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { formatPercent } from '../../lib/format';
import { toneStyle } from '../../theme/tone';
import { useSaveCue, type OutputStyle } from './data';
import { confidenceSteps, diffWords, draftOf, formatCueTime, tokenColor, tokensOf, toUpdate, validate, withText, type CueResource, type Draft } from './edit';
import classes from './review.module.css';

export interface CueCardProps {
  cue: CueResource;
  unspaced: boolean;
  rtl: boolean;
  /** The set's language has a transliteration line (line B). */
  transliterated: boolean;
  /** Output style for the colours; the preview waits for it. */
  style: Pick<OutputStyle, 'palette' | 'naturalColor' | 'glossItalic' | 'sourceBold' | 'spaceUnspacedScripts'> | undefined;
  onDirtyChange: (index: number, dirty: boolean) => void;
  onSaved: (cue: CueResource) => void;
}

const FLAG_TONE: Record<string, 'danger' | 'warning' | 'info' | 'neutral'> = {
  low_confidence: 'warning',
  contamination_suspect: 'danger',
  translit_mismatch: 'warning',
  source_fixed: 'info',
  needs_gloss: 'warning',
};

/** Subtitle or Whisper text against the final source, word by word (03-ui.md §5.6). */
function DiffText({ from, to, unspaced, empty }: { from: string | null | undefined; to: string; unspaced: boolean; empty: string }) {
  const { t } = useTranslation();
  if (!from) return <Text size="sm" c="var(--parlarr-text-dimmed)">{empty}</Text>;
  const parts = diffWords(from, to, unspaced);
  const changed = parts.filter((p) => p.op !== 'same').length;
  const sep = unspaced ? '' : ' ';
  return (
    <Text size="sm" dir="auto" className={classes.diff}>
      {parts.map((p, i) => (
        <span key={i}>
          {i > 0 && sep}
          {p.op === 'same' ? (
            p.text
          ) : p.op === 'added' ? (
            <ins className={classes.added}>
              <VisuallyHidden>{t('review:diff.added')}</VisuallyHidden>
              {p.text}
            </ins>
          ) : (
            <del className={classes.removed}>
              <VisuallyHidden>{t('review:diff.removed')}</VisuallyHidden>
              {p.text}
            </del>
          )}
        </span>
      ))}
      <Text component="span" size="xs" c="var(--parlarr-text-secondary)" className={classes.diffSummary} dir="auto">
        {changed ? t('review:diff.changed', { count: changed }) : t('review:diff.unchanged')}
      </Text>
    </Text>
  );
}

function Confidence({ value }: { value: number | null | undefined }) {
  const { t } = useTranslation();
  if (value === null || value === undefined) return <Text size="xs" c="var(--parlarr-text-secondary)">{t('review:card.noConfidence')}</Text>;
  const steps = confidenceSteps(value);
  const tone = steps <= 2 ? 'danger' : steps === 3 ? 'warning' : 'success';
  const label = t('review:card.confidence', { value: formatPercent(value) });
  return (
    <Group gap={6} wrap="nowrap" role="img" aria-label={label}>
      <span className={classes.meter} aria-hidden>
        {[1, 2, 3, 4].map((step) => (
          <span key={step} style={{ background: step <= steps ? `var(--parlarr-${tone})` : undefined }} />
        ))}
      </span>
      <Text size="sm" ff="monospace" aria-hidden>
        {formatPercent(value)}
      </Text>
    </Group>
  );
}

/** Lines A-D in the palette colours, as the inline renderer draws them (renderer/inline.py). */
function Preview({ tokens, draft, unspaced, rtl, style }: { tokens: string[]; draft: Draft; unspaced: boolean; rtl: boolean; style: NonNullable<CueCardProps['style']> }) {
  const { t } = useTranslation();
  const sep = unspaced && !style.spaceUnspacedScripts ? '' : ' ';
  const palette = style.palette ?? [];
  const coloured = (words: string[]) => words.map((w, i) => <span key={i} style={{ color: tokenColor(palette, i) }}>{(i > 0 ? sep : '') + w}</span>);
  return (
    <figure className={classes.preview} aria-label={t('review:final.preview')}>
      <div dir={rtl ? 'rtl' : 'auto'} style={{ fontWeight: style.sourceBold ? 700 : 400 }} className={classes.lineA}>
        {coloured(tokens)}
      </div>
      {draft.translit && <div className={classes.lineB}>{coloured(tokens.map((_, i) => draft.translit?.[i] ?? ''))}</div>}
      <div className={classes.lineC} style={{ fontStyle: style.glossItalic ? 'italic' : undefined }}>
        {draft.lit.map((pair, i) => (
          <span key={i} style={{ color: pair.token === null ? undefined : tokenColor(palette, pair.token) }}>
            {(i > 0 ? ' ' : '') + pair.gloss}
          </span>
        ))}
      </div>
      <div className={classes.lineD} style={{ color: style.naturalColor }}>
        {draft.natural}
      </div>
    </figure>
  );
}

/**
 * One cue: header, Subtitle / Whisper / Final side by side, the editor (tokens, transliteration,
 * glosses with their token, natural line, timing), the coloured preview, Save and Revert
 * (`Ctrl/Cmd+Enter`, `Esc`). Client checks mirror the server's (lesson 6); 422 details land on
 * the same fields.
 */
export function CueCard({ cue, unspaced, rtl, transliterated, style, onDirtyChange, onSaved }: CueCardProps) {
  const draftFrom = (c: CueResource) => draftOf(c, unspaced, transliterated);
  const palette = style?.palette ?? [];
  const { t } = useTranslation();
  const headingId = useId();
  const save = useSaveCue(cue.cueSetId);
  const [baseline, setBaseline] = useState(cue);
  const [draft, setDraftState] = useState(() => draftFrom(cue));
  const [serverErrors, setServerErrors] = useState<Record<string, string>>({});
  const dirtyOf = (d: Draft) => JSON.stringify(d) !== JSON.stringify(draftFrom(baseline));
  const dirty = dirtyOf(draft);
  // A refetch (cueset.updated) replaces the card's cue unless the user is editing it.
  if (cue !== baseline && !dirty) {
    setBaseline(cue);
    setDraftState(draftFrom(cue));
  }
  // Every edit tells the page from its change handler, not from an effect, so the page's Back
  // guard is armed before the handler returns and a click right after a keystroke is caught (#149).
  // Revert and Save report the clean draft the same way; a card that leaves the page drops out.
  const changeDraft = (next: Draft) => {
    setDraftState(next);
    setServerErrors({});
    onDirtyChange(cue.index, dirtyOf(next));
  };
  useLayoutEffect(() => () => onDirtyChange(cue.index, false), [cue.index, onDirtyChange]);

  const setDraft = (change: Partial<Draft>) => changeDraft({ ...draft, ...change });
  // The draft before the current run of text edits, the links the last text edit produced, and
  // the baseline both were split against.
  const textAnchor = useRef<{ from: Draft; links: string; cue: CueResource } | null>(null);
  const linksOf = (d: Draft) => JSON.stringify([d.text, d.translit, d.lit.map((p) => p.token)]);
  const setText = (text: string) => {
    // Re-split from the draft as it was before this run of typing, not from the previous
    // keystroke: an intermediate state (a word half typed, two words run together, the field
    // cleared) would move links onto the wrong token. Edits that leave the text, transliteration
    // and gloss links alone (natural line, times, gloss wording) keep the run; a transliteration
    // edit, a token pick, an added or removed gloss, revert, save or refetch starts a new one.
    const anchor = textAnchor.current;
    const from = anchor && anchor.cue === baseline && anchor.links === linksOf(draft) ? anchor.from : draft;
    const split = withText(from, text, baseline, unspaced);
    // Links come from the re-split; everything else (natural, times, gloss wording) from the draft.
    const next = { ...draft, text, translit: split.translit, lit: draft.lit.map((p, i) => ({ ...p, token: split.lit[i].token })) };
    textAnchor.current = { from, links: linksOf(next), cue: baseline };
    changeDraft(next);
  };
  const tokens = tokensOf(draft, baseline, unspaced);
  const clientErrors = validate(draft, tokens);
  const errorOf = (path: string) => {
    const e = clientErrors[path];
    return e ? t(e.key, e.params ?? {}) : serverErrors[path];
  };
  const finalSource = unspaced ? tokens.join('') : draft.text;

  const revert = () => changeDraft(draftFrom(baseline));
  const submit = () => {
    if (!dirty || Object.keys(clientErrors).length > 0 || save.isPending) return;
    save.mutate(
      { index: cue.index, update: toUpdate(draft, baseline, unspaced) },
      {
        onSuccess: (saved) => {
          setBaseline(saved);
          setDraftState(draftFrom(saved));
          onDirtyChange(cue.index, false);
          onSaved(saved);
          notifications.show({ message: t('review:toast.saved', { index: saved.index }) });
        },
        onError: (error) => {
          const fields = fieldErrors(error);
          setServerErrors(fields);
          if (!(error instanceof ApiError && error.status === 422) || Object.keys(fields).length === 0)
            notifications.show({ color: 'red', message: errorMessage(error, t), autoClose: error instanceof ApiError && error.status >= 500 ? false : 4000 });
        },
      },
    );
  };
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      submit();
    } else if (event.key === 'Escape' && dirty && (event.target as HTMLElement).getAttribute('aria-expanded') !== 'true') {
      revert();
    }
  };
  const tokenOptions = tokens.map((token, i) => ({ value: String(i), label: `${i + 1} · ${token}` }));
  const translitError = errorOf('translit');

  return (
    <Paper component="article" withBorder radius="md" className={classes.card} tabIndex={-1} data-cue-card={cue.index} data-dirty={dirty || undefined} aria-labelledby={headingId} onKeyDown={onKeyDown}>
      <Group justify="space-between" gap="xs" wrap="wrap" className={classes.cardHeader}>
        <Group gap="xs" wrap="wrap">
          <Title order={2} size="h5" id={headingId}>
            <VisuallyHidden>{t('review:card.label', { index: cue.index })}</VisuallyHidden>
            <span aria-hidden>#{cue.index}</span>
          </Title>
          <Text size="sm" ff="monospace" c="var(--parlarr-text-secondary)">
            {formatCueTime(cue.startMs)}–{formatCueTime(cue.endMs)}
          </Text>
          {(cue.flags ?? []).map((flag) => (
            <Badge key={flag} variant="light" radius="sm" size="sm" style={toneStyle(FLAG_TONE[flag] ?? 'neutral')}>
              {t(`enums:cueFlag.${flag}`, { defaultValue: flag })}
            </Badge>
          ))}
          {cue.edited && (
            <Badge variant="light" radius="sm" size="sm" style={toneStyle('success')}>
              {t('review:card.edited')}
            </Badge>
          )}
          {dirty && (
            <Badge variant="light" radius="sm" size="sm" style={toneStyle('warning')}>
              {t('review:card.unsaved')}
            </Badge>
          )}
        </Group>
        <Confidence value={cue.confidence} />
      </Group>

      <div className={classes.columns}>
        <section className={classes.column} aria-label={t('review:columns.subtitle')}>
          <Text className={classes.columnLabel}>{t('review:columns.subtitle')}</Text>
          <DiffText from={cue.originalText} to={finalSource} unspaced={unspaced} empty={t('review:columns.noSubtitle')} />
        </section>
        <section className={classes.column} aria-label={t('review:columns.whisper')}>
          <Text className={classes.columnLabel}>{t('review:columns.whisper')}</Text>
          <DiffText from={cue.whisperText} to={finalSource} unspaced={unspaced} empty={t('review:columns.noWhisper')} />
        </section>
        <section className={classes.column} aria-label={t('review:columns.final')}>
          <Text className={classes.columnLabel}>{t('review:columns.final')}</Text>
          <Textarea
            label={t(unspaced ? 'review:final.tokensInput' : 'review:final.source')}
            description={t(unspaced ? 'review:final.tokensHint' : 'review:final.sourceHint')}
            value={draft.text}
            onChange={(e) => setText(e.currentTarget.value)}
            error={errorOf('tokens') ?? errorOf('source')}
            autosize
            minRows={1}
            dir="auto"
            size="sm"
          />
          <div className={classes.tokens} role="list" aria-label={t('review:final.tokens')} dir={rtl ? 'rtl' : undefined}>
            {tokens.map((token, i) => (
              <div key={i} role="listitem" className={classes.token}>
                <span className={classes.chip} style={{ borderBottomColor: tokenColor(palette, i) }}>
                  <span className={classes.chipIndex}>{i + 1}</span>
                  {token}
                </span>
                {draft.translit && (
                  <TextInput
                    size="xs"
                    aria-label={t('review:final.translitFor', { number: i + 1, token })}
                    value={draft.translit[i] ?? ''}
                    onChange={(e) => {
                      const next = tokens.map((_, j) => draft.translit?.[j] ?? '');
                      next[i] = e.currentTarget.value;
                      setDraft({ translit: next });
                    }}
                    className={classes.translit}
                  />
                )}
              </div>
            ))}
          </div>
          {translitError && (
            <Text size="xs" c="var(--parlarr-danger)">
              {translitError}
            </Text>
          )}
        </section>
      </div>

      <div className={classes.editor}>
        <section aria-label={t('review:final.glosses')}>
          <Text className={classes.columnLabel}>{t('review:final.glosses')}</Text>
          {draft.lit.length === 0 && (
            <Text size="sm" c="var(--parlarr-text-secondary)">
              {t('review:final.noGlosses')}
            </Text>
          )}
          <div className={classes.glosses}>
            {draft.lit.map((pair, i) => (
              <div key={i} className={classes.glossRow}>
                <span className={classes.swatch} style={{ background: pair.token === null || pair.token >= tokens.length ? 'transparent' : tokenColor(palette, pair.token) }} aria-hidden />
                <TextInput
                  size="xs"
                  aria-label={t('review:final.gloss', { number: i + 1 })}
                  value={pair.gloss}
                  onChange={(e) => setDraft({ lit: draft.lit.map((p, j) => (j === i ? { ...p, gloss: e.currentTarget.value } : p)) })}
                  error={errorOf(`lit.${i}.gloss`)}
                />
                <Select
                  size="xs"
                  aria-label={t('review:final.glossToken', { number: i + 1 })}
                  data={tokenOptions}
                  value={pair.token !== null && pair.token < tokens.length ? String(pair.token) : null}
                  onChange={(value) => setDraft({ lit: draft.lit.map((p, j) => (j === i ? { ...p, token: value === null ? null : Number(value) } : p)) })}
                  error={errorOf(`lit.${i}.token`)}
                  allowDeselect={false}
                  comboboxProps={{ withinPortal: true }}
                />
                <ActionIcon variant="subtle" color="gray" aria-label={t('review:actions.removeGloss', { number: i + 1 })} onClick={() => setDraft({ lit: draft.lit.filter((_, j) => j !== i) })}>
                  <IconTrash size={16} />
                </ActionIcon>
              </div>
            ))}
          </div>
          <Button variant="subtle" size="compact-sm" leftSection={<IconPlus size={14} />} mt={6} onClick={() => setDraft({ lit: [...draft.lit, { gloss: '', token: null }] })}>
            {t('review:actions.addGloss')}
          </Button>
        </section>

        <div className={classes.naturalBlock}>
          <Textarea
            label={t('review:final.natural')}
            value={draft.natural}
            onChange={(e) => setDraft({ natural: e.currentTarget.value })}
            error={errorOf('natural')}
            autosize
            minRows={2}
            size="sm"
          />
          <Group gap="sm" mt="xs" align="flex-start" wrap="nowrap">
            {(['start', 'end'] as const).map((field) => (
              <TextInput
                key={field}
                size="sm"
                label={t(`review:final.${field}`)}
                description={t('review:final.timeHint')}
                value={draft[field]}
                onChange={(e) => setDraft({ [field]: e.currentTarget.value })}
                error={errorOf(field === 'start' ? 'startMs' : 'endMs')}
                classNames={{ input: classes.time }}
                className={classes.timeField}
              />
            ))}
          </Group>
          {(cue.notes ?? []).length > 0 && (
            <>
              <Text className={classes.columnLabel} mt="sm">
                {t('review:final.notes')}
              </Text>
              <List size="sm" spacing={2}>
                {cue.notes?.map((note, i) => <List.Item key={i}>{note}</List.Item>)}
              </List>
            </>
          )}
        </div>

        {style && <Preview tokens={tokens} draft={draft} unspaced={unspaced} rtl={rtl} style={style} />}
      </div>

      <Group justify="flex-end" gap="xs" mt="sm">
        <Button variant="default" size="sm" leftSection={<IconArrowBackUp size={16} />} onClick={revert} disabled={!dirty || save.isPending}>
          {t('review:actions.revert')}
        </Button>
        <Button size="sm" leftSection={<IconDeviceFloppy size={16} />} onClick={submit} disabled={!dirty || Object.keys(clientErrors).length > 0} loading={save.isPending}>
          {t('review:actions.save')}
        </Button>
      </Group>
    </Paper>
  );
}
