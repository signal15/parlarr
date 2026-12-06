import {
  ActionIcon,
  Badge,
  Box,
  Button,
  Code,
  Group,
  Input,
  NumberInput,
  PasswordInput,
  Select,
  Switch,
  Text,
  TextInput,
  Tooltip,
} from '@mantine/core';
import { IconArrowDown, IconArrowUp, IconPlus, IconRestore, IconTrash } from '@tabler/icons-react';
import { createContext, useContext, useEffect, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { toneStyle } from '../../theme/tone';
import classes from './settings.module.css';
import {
  errorAt,
  fieldHelp,
  fieldLabel,
  groupFields,
  groupLabel,
  getAt,
  initialValue,
  joinPath,
  kindOf,
  labelPath,
  optionLabel,
  resolve,
  sameValue,
  setAt,
  shown,
  impliedWidget,
  type JsonSchema,
  type Values,
} from './schema';
import type { Widget as WidgetComponent } from './extension';

/** Custom widgets: `widgets/<x-widget>.tsx`, default export (03-ui.md §7.3). No list to edit. */
export const widgets: Record<string, WidgetComponent | undefined> = Object.fromEntries(
  Object.entries(import.meta.glob<{ default: WidgetComponent }>('./widgets/*.tsx', { eager: true })).map(
    ([file, mod]) => [file.slice(file.lastIndexOf('/') + 1, -'.tsx'.length), mod.default],
  ),
);

/** Inputs put the help text under the input and the error right below it (*arr style). */
/** Width of the input box by kind; help and errors below may use the whole column. */
const BOX = {
  short: { wrapper: { maxWidth: 220 } },
  medium: { wrapper: { maxWidth: 380 } },
  long: { wrapper: { maxWidth: 600 } },
};

const ORDER = { inputWrapperOrder: ['input', 'error', 'description'] as ('input' | 'error' | 'description')[] };

interface FormContextValue {
  root: JsonSchema;
  values: Values;
  setField: (path: string, value: unknown) => void;
  errors: Record<string, string>;
  showAdvanced: boolean;
  prefix: string;
  idPrefix: string;
  disabled?: boolean;
  /** Section title: a top-level group with the same name gets no legend of its own. */
  title?: string;
}

const FormContext = createContext<FormContextValue | null>(null);

function useForm(): FormContextValue {
  const context = useContext(FormContext);
  if (!context) throw new Error('SchemaForm fields need a SchemaForm');
  return context;
}

export interface SchemaFormProps {
  /** Root JSON Schema of a settings section or connection kind. */
  schema: JsonSchema;
  value: Values;
  /** Called with the whole new value and the path that changed. */
  onChange: (next: Values, path: string) => void;
  errors?: Record<string, string>;
  showAdvanced: boolean;
  /** i18n prefix of labels and help: `settings:<section>` or `connections:<kind>` (03-ui.md §10). */
  prefix: string;
  /** Prefix of the input ids (unique on the page). */
  idPrefix: string;
  disabled?: boolean;
  /** Section heading shown above the form; a top-level group of the same name gets no legend. */
  title?: string;
}

/** Form generated from a JSON Schema with the `x-*` hints of 01-architecture.md §6.1. */
export function SchemaForm({ schema, value, onChange, errors = {}, showAdvanced, prefix, idPrefix, disabled, title }: SchemaFormProps) {
  const context: FormContextValue = {
    root: schema,
    values: value,
    setField: (path, next) => onChange(setAt(value, path, next), path),
    errors,
    showAdvanced,
    prefix,
    idPrefix,
    disabled,
    title,
  };
  return (
    <FormContext.Provider value={context}>
      <ObjectFields schema={schema} base="" />
    </FormContext.Provider>
  );
}

const fieldId = (idPrefix: string, path: string) => `${idPrefix}-${path.replace(/\./g, '-')}`;

function ObjectFields({ schema, base }: { schema: JsonSchema; base: string }) {
  const { root, values, showAdvanced, prefix, title } = useForm();
  const { t } = useTranslation();
  const properties = schema.properties ?? {};
  const visible = (key: string) => {
    const s = resolve(properties[key], root).schema;
    return shown(s, values) && (!s['x-advanced'] || showAdvanced);
  };
  return (
    <>
      {groupFields(properties, root).map(({ group, keys }) => {
        const shownKeys = keys.filter(visible);
        if (shownKeys.length === 0) return null;
        const fields = shownKeys.map((key) => (
          <Field
            key={key}
            path={joinPath(base, key)}
            raw={properties[key]}
            required={schema.required?.includes(key) ?? false}
            bare={group !== null && keys.length === 1}
          />
        ));
        if (group === null || (base === '' && groupLabel(t, prefix, group) === title)) return (
            <Box key={group ?? ''} mb="sm">
              {fields}
            </Box>
          );
        return (
          <fieldset key={group} className={classes.group}>
            <legend>{groupLabel(t, prefix, group)}</legend>
            {fields}
          </fieldset>
        );
      })}
    </>
  );
}

interface FieldRowProps {
  id: string;
  label: string;
  required?: boolean;
  advanced?: boolean;
  restart?: boolean;
  /** Help under the input (custom widgets and composite fields; Mantine inputs render their own). */
  help?: string;
  /** Small control after the label (Reset to default). */
  action?: ReactNode;
  children: ReactNode;
}

/** One form row: label column on the left (above the input below `sm`), input on the right. */
export function FieldRow({ id, label, required, advanced, restart, help, action, children }: FieldRowProps) {
  const { t } = useTranslation();
  return (
    <div className={classes.row} data-field={id}>
      <div className={classes.labelCol}>
        <div className={classes.labelLine}>
          <label htmlFor={id} id={`${id}-label`} className={classes.label}>
            {label}
            {required && <span aria-hidden> *</span>}
          </label>
          {action}
        </div>
        {advanced && (
          <Text span className={classes.flag} c="var(--parlarr-warning)">
            {t('settings:form.advanced')}
          </Text>
        )}
        {restart && (
          <Text span className={classes.flag} c="var(--parlarr-text-secondary)">
            {t('settings:form.restartRequired')}
          </Text>
        )}
      </div>
      <div className={classes.inputCol}>
        {children}
        {help && <div className={classes.help}>{help}</div>}
      </div>
    </div>
  );
}

interface FieldProps {
  path: string;
  raw: JsonSchema;
  required: boolean;
  /** The only field of its group: an object renders its fields straight under the group legend. */
  bare?: boolean;
}

function Field({ path, raw, required, bare }: FieldProps) {
  const form = useForm();
  const { t } = useTranslation();
  const { root, values, errors, prefix, idPrefix, disabled } = form;
  const { schema, nullable } = resolve(raw, root);
  const kind = kindOf(schema);
  const value = getAt(values, path);
  const set = (next: unknown) => form.setField(path, next);
  const id = fieldId(idPrefix, path);
  const label = fieldLabel(t, prefix, path, schema);
  const help = fieldHelp(t, prefix, path, schema) || undefined;
  const error = errors[path];
  // The default as a hint; an enum default shows its option label, never the raw value.
  const hint = schema.default === undefined || schema.default === null || typeof schema.default === 'object' ? '' : kind === 'enum' ? optionLabel(t, prefix, path, schema.default) : String(schema.default);
  const placeholder = t(`${prefix}.${labelPath(path)}.placeholder`, { defaultValue: hint });
  const canReset = schema.default !== undefined && kind !== 'secret' && !sameValue(value, schema.default) && !disabled;
  const reset = canReset ? (
    <Tooltip label={t('settings:form.resetToDefault')}>
      <ActionIcon
        className={classes.reset}
        variant="subtle"
        color="gray"
        size={22}
        aria-label={t('settings:form.resetToDefaultFor', { label })}
        onClick={() => set(structuredClone(schema.default))}
      >
        <IconRestore size={14} />
      </ActionIcon>
    </Tooltip>
  ) : null;
  const row: Omit<FieldRowProps, 'children'> = { id, label, required, advanced: schema['x-advanced'], restart: schema['x-restart'], action: reset };

  // A widget that is not installed (yet) falls back to the renderer for the field's type.
  const Widget = widgets[schema['x-widget'] ?? ''] ?? widgets[impliedWidget(schema, root) ?? ''];
  if (Widget && kind !== 'secret') {
    return (
      <FieldRow {...row} help={Widget.ownsHelp ? undefined : help}>
        <Box className={classes.wide}>
          <Widget
            schema={schema}
            value={value}
            onChange={set}
            error={errorAt(errors, path)}
            path={path}
            disabled={disabled}
            id={id}
            labelId={`${id}-label`}
            label={label}
            rootSchema={root}
            root={values}
            help={help}
          />
        </Box>
      </FieldRow>
    );
  }

  switch (kind) {
    case 'secret':
      return (
        <FieldRow {...row}>
          <SecretInput id={id} value={value} isSet={getAt(values, `${path}Set`) === true} onChange={set} error={error} help={help} disabled={disabled} />
        </FieldRow>
      );
    case 'enum':
      return (
        <FieldRow {...row}>
          <Select
            {...ORDER}
            id={id}
            data={(schema.enum ?? []).map((option) => ({ value: String(option), label: optionLabel(t, prefix, path, option) }))}
            value={value === null || value === undefined ? null : String(value)}
            onChange={(next) => set(next === null ? null : (schema.enum ?? []).find((option) => String(option) === next))}
            clearable={nullable}
            allowDeselect={nullable}
            placeholder={placeholder}
            error={error}
            description={help}
            disabled={disabled}
            comboboxProps={{ withinPortal: true }}
            styles={BOX.medium}
          />
        </FieldRow>
      );
    case 'string':
      return (
        <FieldRow {...row}>
          <TextInput
            {...ORDER}
            id={id}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => set(nullable && event.currentTarget.value === '' ? null : event.currentTarget.value)}
            placeholder={placeholder}
            maxLength={schema.maxLength}
            error={error}
            description={help}
            disabled={disabled}
            rightSection={schema['x-unit'] ? <Unit unit={schema['x-unit']} /> : undefined}
            styles={BOX.long}
          />
        </FieldRow>
      );
    case 'integer':
    case 'number':
      return (
        <FieldRow {...row}>
          <NumberInput
            {...ORDER}
            id={id}
            value={typeof value === 'number' ? value : ''}
            onChange={(next) => set(next === '' ? null : Number(next))}
            allowDecimal={kind === 'number'}
            min={schema.minimum}
            max={schema.maximum}
            clampBehavior="none"
            hideControls
            placeholder={placeholder}
            error={error}
            description={help}
            disabled={disabled}
            rightSection={schema['x-unit'] ? <Unit unit={schema['x-unit']} /> : undefined}
            rightSectionWidth={schema['x-unit'] ? 48 : undefined}
            styles={BOX.short}
          />
        </FieldRow>
      );
    case 'boolean':
      return (
        <FieldRow {...row}>
          <Switch
            {...ORDER}
            id={id}
            checked={value === true}
            onChange={(event) => set(event.currentTarget.checked)}
            error={error}
            description={help}
            disabled={disabled}
            mt={6}
          />
        </FieldRow>
      );
    case 'object':
      if (nullable) return <NullableObject path={path} schema={schema} row={row} help={help} value={value} set={set} />;
      if (bare) {
        return (
          <>
            {help && <div className={classes.help}>{help}</div>}
            {error && <Input.Error>{error}</Input.Error>}
            <ObjectFields schema={schema} base={path} />
          </>
        );
      }
      return (
        <fieldset className={classes.nested}>
          <legend>{label}</legend>
          {help && <div className={classes.help}>{help}</div>}
          {error && <Input.Error>{error}</Input.Error>}
          <ObjectFields schema={schema} base={path} />
        </fieldset>
      );
    case 'array':
      if (schema.items && kindOf(resolve(schema.items, root).schema) === 'object') {
        return (
          <FieldRow {...row} help={help}>
            <ArrayRows path={path} schema={schema} value={value} set={set} labelId={`${id}-label`} />
          </FieldRow>
        );
      }
      return <Unsupported path={path} value={value} row={row} />;
    default:
      return <Unsupported path={path} value={value} row={row} />;
  }
}

function Unit({ unit }: { unit: string }) {
  const { t } = useTranslation();
  return (
    <Text size="xs" c="var(--parlarr-text-secondary)" pr={8}>
      {t(`settings:units.${unit}`, { defaultValue: unit })}
    </Text>
  );
}

/** Keyword combinations the renderer does not know: read-only JSON and a console warning (§7.2). */
function Unsupported({ path, value, row }: { path: string; value: unknown; row: Omit<FieldRowProps, 'children'> }) {
  const { t } = useTranslation();
  useEffect(() => {
    console.warn(`settings: no renderer for the schema of "${path}"; showing it read-only`);
  }, [path]);
  return (
    <FieldRow {...row} help={t('settings:form.readOnly')}>
      <Code block data-testid={`unsupported-${path}`} className={classes.wide}>
        {JSON.stringify(value ?? null, null, 2)}
      </Code>
    </FieldRow>
  );
}

interface SecretInputProps {
  id: string;
  value: unknown;
  /** The server's `<field>Set` flag. */
  isSet: boolean;
  /** `null` keeps the stored value, `""` clears it, any other string replaces it (03-ui.md §7.4). */
  onChange: (value: string | null) => void;
  error?: string;
  help?: string;
  disabled?: boolean;
}

const SECRET_TONES = { notSet: 'neutral', set: 'success', replaced: 'info', cleared: 'warning' } as const;

/** Write-only input: never shows a stored value; "Set"/"Not set", replace by typing, Clear. */
export function SecretInput({ id, value, isSet, onChange, error, help, disabled }: SecretInputProps) {
  const { t } = useTranslation();
  const typed = typeof value === 'string' && value !== '';
  const cleared = value === '';
  const placeholder = cleared ? t('settings:secret.willClear') : isSet ? t('settings:secret.keep') : t('settings:secret.notSetPlaceholder');
  const status = cleared ? 'cleared' : typed ? 'replaced' : isSet ? 'set' : 'notSet';
  return (
    <Group gap="xs" wrap="wrap" align="flex-start" className={classes.long}>
      <PasswordInput
        {...ORDER}
        id={id}
        flex={1}
        miw={180}
        value={typeof value === 'string' ? value : ''}
        onChange={(event) => onChange(event.currentTarget.value === '' ? (cleared ? '' : null) : event.currentTarget.value)}
        placeholder={placeholder}
        error={error}
        description={help}
        disabled={disabled}
        autoComplete="new-password"
        visibilityToggleButtonProps={{ 'aria-label': t('settings:secret.toggleVisibility') }}
      />
      <Group gap={6} wrap="nowrap" mt={4}>
        {/* A value typed where nothing is stored replaces nothing: no chip. */}
        {!(typed && !isSet) && (
          <Badge variant="light" radius="sm" style={toneStyle(SECRET_TONES[status])} data-testid={`${id}-status`}>
            {t(`settings:secret.status.${status}`)}
          </Badge>
        )}
        {isSet && !typed && (
          <Button variant="subtle" size="compact-sm" onClick={() => onChange(cleared ? null : '')} disabled={disabled}>
            {t(cleared ? 'settings:secret.undoClear' : 'settings:secret.clear')}
          </Button>
        )}
      </Group>
    </Group>
  );
}

interface NullableObjectProps {
  path: string;
  schema: JsonSchema;
  row: Omit<FieldRowProps, 'children'>;
  help?: string;
  value: unknown;
  set: (value: unknown) => void;
}

/** `anyOf: [object, null]`: a switch turns the object on (defaults) or off (`null`). */
function NullableObject({ path, schema, row, help, value, set }: NullableObjectProps) {
  const { root, disabled } = useForm();
  const { t } = useTranslation();
  const on = value !== null && value !== undefined;
  return (
    <>
      <FieldRow {...row}>
        <Switch
          {...ORDER}
          id={row.id}
          checked={on}
          onChange={(event) => set(event.currentTarget.checked ? initialValue({ ...schema, default: undefined }, root) : null)}
          label={t(on ? 'settings:form.customised' : 'settings:form.notCustomised')}
          description={help}
          disabled={disabled}
          mt={6}
        />
      </FieldRow>
      {on && (
        <fieldset className={classes.nested}>
          <legend>{row.label}</legend>
          <ObjectFields schema={schema} base={path} />
        </fieldset>
      )}
    </>
  );
}

interface ArrayRowsProps {
  path: string;
  schema: JsonSchema;
  value: unknown;
  set: (value: unknown) => void;
  labelId: string;
}

/** Array of objects: one sub-form per item with move up/down and remove; Add appends defaults. */
function ArrayRows({ path, schema, value, set, labelId }: ArrayRowsProps) {
  const { root, errors, disabled } = useForm();
  const { t } = useTranslation();
  const items = Array.isArray(value) ? value : [];
  const item = resolve(schema.items as JsonSchema, root).schema;
  const move = (from: number, to: number) => {
    const next = [...items];
    next.splice(to, 0, ...next.splice(from, 1));
    set(next);
  };
  const atMax = schema.maxItems !== undefined && items.length >= schema.maxItems;
  const atMin = schema.minItems !== undefined && items.length <= schema.minItems;
  return (
    <div role="group" aria-labelledby={labelId} className={classes.wide}>
      {items.map((_, i) => (
        <div key={i} className={classes.arrayItem} data-testid={`${path}-row`}>
          <Badge variant="default" radius="sm" w={28} px={0} mt={30} aria-hidden>
            {i + 1}
          </Badge>
          <div className={classes.itemFields}>
            {errors[joinPath(path, i)] && <Input.Error>{errors[joinPath(path, i)]}</Input.Error>}
            <ObjectFields schema={item} base={joinPath(path, i)} />
          </div>
          <Group gap={2} wrap="nowrap" mt={26}>
            <ActionIcon variant="subtle" color="gray" size={30} aria-label={t('settings:form.moveUp', { number: i + 1 })} disabled={disabled || i === 0} onClick={() => move(i, i - 1)}>
              <IconArrowUp size={16} />
            </ActionIcon>
            <ActionIcon
              variant="subtle"
              color="gray"
              size={30}
              aria-label={t('settings:form.moveDown', { number: i + 1 })}
              disabled={disabled || i === items.length - 1}
              onClick={() => move(i, i + 1)}
            >
              <IconArrowDown size={16} />
            </ActionIcon>
            <ActionIcon
              variant="subtle"
              color="gray"
              size={30}
              aria-label={t('settings:form.remove', { number: i + 1 })}
              disabled={disabled || atMin}
              onClick={() => set(items.filter((__, j) => j !== i))}
            >
              <IconTrash size={16} />
            </ActionIcon>
          </Group>
        </div>
      ))}
      {errors[path] && <Input.Error mt={4}>{errors[path]}</Input.Error>}
      <Button
        variant="default"
        size="xs"
        mt="xs"
        leftSection={<IconPlus size={14} />}
        disabled={disabled || atMax}
        onClick={() => set([...items, initialValue(schema.items as JsonSchema, root)])}
      >
        {t('settings:form.add')}
      </Button>
    </div>
  );
}
