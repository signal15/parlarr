import type { ComponentType } from 'react';
import type { JsonSchema, Values } from './schema';
import type { CheckResult } from './types';

/**
 * Props of a custom widget, `widgets/<x-widget>.tsx` (03-ui.md §7.3). `id` belongs on the first
 * focusable control (the field label points at it); composite widgets wrap their controls in a
 * group labelled by `labelId`.
 */
export interface WidgetProps {
  /** The field's resolved schema (`$ref`s and nullable `anyOf` already unwrapped). */
  schema: JsonSchema;
  value: unknown;
  onChange: (value: unknown) => void;
  error?: string;
  /** Dotted camelCase path in the section ("remote.extraFields"). */
  path: string;
  disabled?: boolean;
  id: string;
  labelId: string;
  label: string;
  /** The section's root schema, for `$ref`s inside `items`. */
  rootSchema: JsonSchema;
  /** Current values of the whole section (sibling fields, e.g. the native language). */
  root: Values;
  /** The field's help text. FieldRow shows it under the widget unless the widget sets `ownsHelp`. */
  help?: string;
}

/** A widget's default export; `ownsHelp` means it shows `help` itself (as a switch description). */
export type Widget = ComponentType<WidgetProps> & { ownsHelp?: boolean };

/**
 * Props of a tab extension, `tabs/<tab>.tsx` exporting `Before`, `After` or `Replace`
 * (03-ui.md §7.6). Values are the unsaved form state, so previews follow every edit.
 */
export interface TabExtensionProps {
  values: Record<string, Values>;
  saved: Record<string, Values>;
  /** Last Test result per section. */
  tests: Record<string, CheckResult | undefined>;
  showAdvanced: boolean;
}

export interface TabExtension {
  Before?: ComponentType<TabExtensionProps>;
  After?: ComponentType<TabExtensionProps>;
  Replace?: ComponentType<TabExtensionProps>;
}
