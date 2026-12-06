import { SegmentedControl, Tooltip, VisuallyHidden } from '@mantine/core';
import { IconLayoutGrid, IconLayoutList, IconTable } from '@tabler/icons-react';
import { useTranslation } from 'react-i18next';

export type LibraryView = 'poster' | 'table' | 'overview';

const ICONS = { poster: IconLayoutGrid, table: IconTable, overview: IconLayoutList } as const;

interface ViewSwitcherProps {
  value: LibraryView;
  onChange: (view: LibraryView) => void;
}

/** Poster / table / overview switch for list pages (03-ui.md §6.1). */
export function ViewSwitcher({ value, onChange }: ViewSwitcherProps) {
  const { t } = useTranslation();
  return (
    <SegmentedControl
      size="xs"
      value={value}
      onChange={(v) => onChange(v as LibraryView)}
      aria-label={t('common:views.label')}
      data={(Object.keys(ICONS) as LibraryView[]).map((view) => {
        const Icon = ICONS[view];
        const label = t(`common:views.${view}`);
        return {
          value: view,
          label: (
            <Tooltip label={label} withinPortal>
              <span style={{ display: 'inline-flex', padding: '2px 4px' }}>
                <Icon size={16} aria-hidden />
                <VisuallyHidden>{label}</VisuallyHidden>
              </span>
            </Tooltip>
          ),
        };
      })}
    />
  );
}
