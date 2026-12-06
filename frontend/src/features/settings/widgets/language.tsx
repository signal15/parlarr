import { Select } from '@mantine/core';
import { useTranslation } from 'react-i18next';
import { languageLabel, useLanguages } from '../queries';
import type { WidgetProps } from '../extension';

/**
 * `x-widget: language`: searchable select from `GET /languages`. `ui.uiLanguage` offers only the
 * languages the UI ships catalogues for (03-ui.md §10: English until another one exists).
 */
export default function LanguageWidget({ id, value, onChange, error, disabled, path, rootSchema }: WidgetProps) {
  const { t, i18n } = useTranslation();
  const languages = useLanguages();
  const uiLanguages = rootSchema['x-section'] === 'ui' && path === 'uiLanguage' ? Object.keys(i18n.options.resources ?? {}) : null;
  const data = (languages.data ?? [])
    .filter((language) => !uiLanguages || uiLanguages.includes(language.code))
    .map((language) => ({ value: language.code, label: languageLabel(language) }));
  return (
    <Select
      id={id}
      maw={380}
      data={data}
      value={typeof value === 'string' && value ? value : null}
      onChange={(next) => next && onChange(next)}
      searchable
      allowDeselect={false}
      nothingFoundMessage={t('settings:widgets.language.nothingFound')}
      placeholder={languages.isPending ? t('common:states.loading') : t('settings:widgets.language.placeholder')}
      error={error ?? (languages.isError ? t('settings:widgets.language.loadFailed') : undefined)}
      disabled={disabled || languages.isPending}
    />
  );
}
