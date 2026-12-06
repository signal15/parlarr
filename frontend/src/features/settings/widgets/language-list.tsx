import { MultiSelect } from '@mantine/core';
import { useTranslation } from 'react-i18next';
import { languageLabel, useLanguages } from '../queries';
import type { WidgetProps } from '../extension';

/** `x-widget: language-list`: searchable multi-select of ISO codes from `GET /languages`. */
export default function LanguageListWidget({ id, value, onChange, error, disabled }: WidgetProps) {
  const { t } = useTranslation();
  const languages = useLanguages();
  return (
    <MultiSelect
      id={id}
      maw={720}
      data={(languages.data ?? []).map((language) => ({ value: language.code, label: languageLabel(language) }))}
      value={Array.isArray(value) ? value.map(String) : []}
      onChange={onChange}
      searchable
      clearable
      nothingFoundMessage={t('settings:widgets.language.nothingFound')}
      placeholder={languages.isPending ? t('common:states.loading') : t('settings:widgets.language.placeholderMany')}
      error={error ?? (languages.isError ? t('settings:widgets.language.loadFailed') : undefined)}
      disabled={disabled || languages.isPending}
    />
  );
}
