import { useQueries, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useBlocker } from 'react-router';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { ConfirmModal } from '../../components/ConfirmModal';
import { ErrorState } from '../../components/ErrorState';
import { keys } from '../../api/keys';
import { errorMessage, fieldErrors } from '../../lib/errors';
import { useSettingsSchema } from '../settings/queries';
import { deref, placeErrors, sameValue, toPayload, validate, visiblePaths, type JsonSchema, type Values } from '../settings/schema';
import { SchemaForm } from '../settings/SchemaForm';
import type { CheckResult } from '../settings/types';
import { StepError, StepHeader, StepSkeleton, WizardFooter, type StepProps } from './frame';

/**
 * A copy of a section schema reduced to some fields, given as dotted paths ("remote.baseUrl"), so
 * a wizard step renders and validates only those with the Settings form (03-ui.md §7). Property
 * order follows the schema; nested objects are reduced the same way.
 */
export function pickFields(root: JsonSchema, paths: string[]): JsonSchema {
  const narrow = (schema: JsonSchema, wanted: string[]): JsonSchema => {
    const children = new Map<string, string[]>();
    for (const path of wanted) {
      const [head, ...rest] = path.split('.');
      children.set(head, [...(children.get(head) ?? []), ...(rest.length ? [rest.join('.')] : [])]);
    }
    const properties: Record<string, JsonSchema> = {};
    for (const [key, prop] of Object.entries(schema.properties ?? {})) {
      const sub = children.get(key);
      if (sub) properties[key] = sub.length ? narrow(deref(prop, root), sub) : prop;
    }
    return { ...schema, properties, required: schema.required?.filter((key) => key in properties) };
  };
  return narrow(root, paths);
}

export interface SectionSpec {
  name: string;
  /** Dotted paths of the fields this step shows; a function picks them from the current values. */
  fields: string[] | ((values: Values) => string[]);
  /** Adjusts the reduced schema (e.g. hides an option the server cannot offer). */
  adjust?: (schema: JsonSchema) => JsonSchema;
}

/**
 * Settings sections edited by one wizard step: loads the schema and the saved values, keeps the
 * edits, validates the step's fields and saves with the same PUT bodies as Settings (the whole
 * section, untouched secrets omitted).
 */
export function useSections(specs: SectionSpec[]) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const schema = useSettingsSchema();
  const queries = useQueries({
    queries: specs.map(({ name }) => ({
      queryKey: keys.settings(name),
      queryFn: ({ signal }: { signal: AbortSignal }) => api.get<Values>(`/settings/${name}`, undefined, signal),
    })),
  });
  const [drafts, setDrafts] = useState<Record<string, Values>>({});
  const [errors, setErrors] = useState<Record<string, Record<string, string>>>({});

  const roots: Record<string, JsonSchema> = {};
  const picked: Record<string, JsonSchema> = {};
  const saved: Record<string, Values> = {};
  const values: Record<string, Values> = {};
  specs.forEach((spec, i) => {
    const root = schema.data?.sections.find((section) => section.name === spec.name)?.schema as JsonSchema | undefined;
    const data = queries[i]?.data;
    if (!root || !data) return;
    roots[spec.name] = root;
    saved[spec.name] = data;
    values[spec.name] = drafts[spec.name] ?? data;
    const reduced = pickFields(root, typeof spec.fields === 'function' ? spec.fields(values[spec.name]) : spec.fields);
    picked[spec.name] = spec.adjust ? spec.adjust(reduced) : reduced;
  });
  const ready = specs.every(({ name }) => values[name]);
  const dirty = specs.some(({ name }) => drafts[name] && saved[name] && !sameValue(drafts[name], saved[name]));
  const error = schema.error ?? queries.find((q) => q.error)?.error ?? null;

  const setValue = (name: string, next: Values, path?: string) => {
    setDrafts((current) => ({ ...current, [name]: next }));
    if (path === undefined) return;
    setErrors((current) => ({
      ...current,
      [name]: Object.fromEntries(Object.entries(current[name] ?? {}).filter(([key]) => key !== path && !key.startsWith(`${path}.`))),
    }));
  };

  const payload = (name: string) => toPayload(roots[name], roots[name], values[name]);

  /** Client-side checks of the shown fields; `extra` adds step rules (`{ section: { path: message } }`). */
  const check = (extra: Record<string, Record<string, string> | undefined> = {}): boolean => {
    const found: Record<string, Record<string, string>> = {};
    for (const { name } of specs) {
      // Every picked field is validated, x-advanced ones too: the step chose to offer them.
      const own = { ...validate(picked[name], values[name], true, t), ...extra[name] };
      if (Object.keys(own).length) found[name] = own;
    }
    setErrors(found);
    return Object.keys(found).length === 0;
  };

  /** PUTs every section of the step; a 422 lands on the fields, other errors are returned as text. */
  const save = async (): Promise<{ ok: boolean; message?: string }> => {
    for (const { name } of specs) {
      try {
        const result = await api.put<Values>(`/settings/${name}`, payload(name));
        queryClient.setQueryData(keys.settings(name), result);
        setDrafts((current) => Object.fromEntries(Object.entries(current).filter(([key]) => key !== name)));
      } catch (caught) {
        const fields = fieldErrors(caught);
        if (!Object.keys(fields).length) return { ok: false, message: errorMessage(caught, t) };
        // Errors of fields this step does not show go to the step's alert instead.
        const { placed, unplaced } = placeErrors(fields, visiblePaths(picked[name], values[name], true));
        setErrors((current) => ({ ...current, [name]: placed }));
        return { ok: false, message: unplaced.length ? unplaced.join(' ') : undefined };
      }
    }
    return { ok: true };
  };

  /** `POST /settings/{name}/test` with the unsaved values; failures become a failed result. */
  const test = async (name: string): Promise<CheckResult> => {
    try {
      return await api.post<CheckResult>(`/settings/${name}/test`, payload(name));
    } catch (caught) {
      const fields = fieldErrors(caught);
      if (Object.keys(fields).length) setErrors((current) => ({ ...current, [name]: fields }));
      return { ok: false, message: errorMessage(caught, t), details: {} };
    }
  };

  return { ready, error, dirty, retry: () => void (schema.isError ? schema.refetch() : queries.forEach((q) => q.isError && q.refetch())), picked, saved, values, errors, setValue, check, save, test };
}

export type Sections = ReturnType<typeof useSections>;

/**
 * The Settings form for the step's fields of one section (labels and widgets as in Settings).
 * Picked fields marked x-advanced show only with `showAdvanced`, with the Settings "Advanced" label.
 */
export function SectionForm({ sections, name, disabled, showAdvanced = false }: { sections: Sections; name: string; disabled?: boolean; showAdvanced?: boolean }) {
  const { t } = useTranslation();
  return (
    <SchemaForm
      schema={sections.picked[name]}
      value={sections.values[name]}
      onChange={(next, path) => sections.setValue(name, next, path)}
      errors={sections.errors[name] ?? {}}
      showAdvanced={showAdvanced}
      prefix={`settings:${name}`}
      idPrefix={`setup-${name}`}
      title={t(`settings:${name}.title`, { defaultValue: name })}
      disabled={disabled}
    />
  );
}

interface SectionStepProps extends StepProps {
  sections: Sections;
  /** Step rules on top of the schema checks. */
  extra?: () => Record<string, Record<string, string> | undefined>;
  /** Shown above the footer (e.g. Test results), after the forms. */
  children: ReactNode;
  /** Shows Skip (steps 3–5). */
  skippable?: boolean;
  /** The step's last connection Test failed: Next asks before saving and continuing. */
  testFailed?: boolean;
}

/**
 * Frame of a step that edits settings sections: header, loading and error states, the forms,
 * and a footer whose Next validates, saves every section and continues.
 */
export function SectionStep({ step, onNext, onBack, sections, extra, children, skippable, testFailed }: SectionStepProps) {
  const { t } = useTranslation();
  const [saving, setSaving] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  const [failure, setFailure] = useState<string | null>(null);
  // Back and the stepper ask before discarding edits; Next (after saving) and Skip do not.
  const leaving = useRef(false);
  const blocker = useBlocker(({ currentLocation, nextLocation }) => sections.dirty && !leaving.current && currentLocation.pathname !== nextLocation.pathname);
  useEffect(() => {
    if (!sections.dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [sections.dirty]);
  const leave = (outcome: 'done' | 'skipped') => {
    leaving.current = true;
    onNext(outcome);
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!sections.ready || saving) return;
    setFailure(null);
    if (!sections.check(extra?.())) return focusInvalid(event.currentTarget as HTMLFormElement);
    // After a failed Test, saving and moving on needs a confirmation (issue #100); Skip does not.
    if (testFailed) setConfirming(true);
    else void saveAndContinue();
  };

  const saveAndContinue = async () => {
    setConfirming(false);
    setSaving(true);
    const result = await sections.save();
    setSaving(false);
    if (result.ok) leave('done');
    else {
      setFailure(result.message ?? null);
      if (formRef.current) focusInvalid(formRef.current);
    }
  };

  let body: ReactNode;
  if (sections.error) body = <ErrorState error={sections.error} onRetry={sections.retry} section />;
  else if (!sections.ready) body = <StepSkeleton />;
  else body = children;

  return (
    <form ref={formRef} onSubmit={submit} noValidate>
      <StepHeader step={step} />
      <StepError message={failure} />
      {body}
      <WizardFooter step={step} onBack={onBack} onSkip={skippable ? () => leave('skipped') : undefined} busy={saving} nextDisabled={!sections.ready} />
      <ConfirmModal
        opened={blocker.state === 'blocked'}
        title={t('settings:guard.title')}
        message={t('setup:guard.message')}
        confirmLabel={t('settings:guard.discard')}
        danger
        onConfirm={() => blocker.proceed?.()}
        onClose={() => blocker.reset?.()}
      />
      <ConfirmModal
        opened={confirming}
        title={t('setup:testFailed.title')}
        message={t('setup:testFailed.message', { tab: t(`setup:steps.${step}.settingsTab`) })}
        confirmLabel={t('setup:testFailed.confirm')}
        onConfirm={() => void saveAndContinue()}
        onClose={() => setConfirming(false)}
      />
    </form>
  );
}

/** Moves focus to the first invalid field after the errors render. */
export function focusInvalid(form: HTMLFormElement) {
  requestAnimationFrame(() => form.querySelector<HTMLElement>('[aria-invalid="true"], [role="alert"]')?.focus());
}
