import { ActionIcon, Button, Group, Loader, Menu, Tooltip, UnstyledButton } from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconDots, type Icon } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import classes from './components.module.css';

export interface ToolbarAction {
  key: string;
  label: string;
  icon: Icon;
  onClick?: () => void;
  loading?: boolean;
  disabled?: boolean;
  /** Filled accent button that keeps its label on mobile (Save with unsaved changes). */
  primary?: boolean;
}

interface PageToolbarProps {
  /** Page actions, left (Sync, Select, Generate…). */
  actions?: ToolbarAction[];
  /** View, sort, filter and options controls, right. */
  children?: ReactNode;
  /** Shows a small loader while a background refetch runs (03-ui.md §4.1). */
  refreshing?: boolean;
}

const MOBILE_VISIBLE = 2;

/**
 * Sticky 48 px toolbar in the *arr style: icon-over-label buttons on the left, controls on the
 * right. Below `sm` actions become icon buttons and the overflow goes into a "More" menu.
 */
export function PageToolbar({ actions = [], children, refreshing }: PageToolbarProps) {
  const { t } = useTranslation();
  const mobile = useMediaQuery('(max-width: 48em)');
  const overflow = mobile && actions.length > MOBILE_VISIBLE + 1;
  const visible = overflow ? actions.slice(0, MOBILE_VISIBLE) : actions;
  const hidden = overflow ? actions.slice(MOBILE_VISIBLE) : [];

  return (
    <div className={classes.toolbar} role="toolbar" aria-label={t('common:toolbar.label')}>
      <Group gap={mobile ? 4 : 2} wrap="nowrap">
        {visible.map((action) =>
          mobile && action.primary ? (
            <Button
              key={action.key}
              size="compact-md"
              leftSection={<action.icon size={18} stroke={1.6} aria-hidden />}
              onClick={action.onClick}
              loading={action.loading}
              disabled={action.disabled}
              mx={4}
            >
              {action.label}
            </Button>
          ) : mobile ? (
            <Tooltip key={action.key} label={action.label}>
              <ActionIcon
                variant="subtle"
                color="gray"
                size={40}
                aria-label={action.label}
                onClick={action.onClick}
                loading={action.loading}
                disabled={action.disabled}
              >
                <action.icon size={20} stroke={1.6} />
              </ActionIcon>
            </Tooltip>
          ) : (
            <UnstyledButton
              key={action.key}
              className={classes.toolbarButton}
              onClick={action.onClick}
              disabled={action.disabled || action.loading}
              data-loading={action.loading || undefined}
              data-primary={action.primary || undefined}
            >
              {action.loading ? <Loader size={18} /> : <action.icon size={20} stroke={1.6} aria-hidden />}
              <span>{action.label}</span>
            </UnstyledButton>
          ),
        )}
        {hidden.length > 0 && (
          <Menu position="bottom-start">
            <Menu.Target>
              <ActionIcon variant="subtle" color="gray" size={40} aria-label={t('common:actions.more')}>
                <IconDots size={20} />
              </ActionIcon>
            </Menu.Target>
            <Menu.Dropdown>
              {hidden.map((action) => (
                <Menu.Item
                  key={action.key}
                  leftSection={<action.icon size={16} />}
                  onClick={action.onClick}
                  disabled={action.disabled || action.loading}
                >
                  {action.label}
                </Menu.Item>
              ))}
            </Menu.Dropdown>
          </Menu>
        )}
      </Group>
      <Group gap="xs" wrap="nowrap">
        {refreshing && <Loader size={14} role="status" aria-label={t('common:states.refreshing')} />}
        {children}
      </Group>
    </div>
  );
}
