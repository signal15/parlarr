import { Badge, Box, Collapse, Group, ScrollArea, Text, UnstyledButton } from '@mantine/core';
import { IconChevronRight, IconHeart, IconLogout } from '@tabler/icons-react';
import { useQuery } from '@tanstack/react-query';
import { Fragment, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { NavLink, useLocation, useNavigate } from 'react-router';
import { api, getUrlBase } from '../api/client';
import { keys } from '../api/keys';
import type { HealthCheck, JobSummary, Page } from '../api/shell-types';
import { readStored, writeStored } from '../lib/storage';
import { useSession } from './guards';
import classes from './shell.module.css';
import { DONATE_URL, groupOf, NAV, SOURCE_URL, type NavGroup, type NavItem } from './nav';

const COLLAPSED_KEY = 'parlarr.nav.collapsed';
const QUEUE_PARAMS = { lane: 'media', pageSize: 1 };

/** Queue badge: active generate jobs; hidden at 0 and before the queue API exists. */
function useQueueCount(): number {
  const { data } = useQuery({
    queryKey: keys.queue(QUEUE_PARAMS),
    queryFn: ({ signal }) => api.get<Page<JobSummary>>('/queue', QUEUE_PARAMS, signal),
  });
  return data?.totalRecords ?? 0;
}

/** Status badge: health entries that are not ok, coloured by the worst (hidden on 404 before PR-15). */
function useHealthIssues(): { count: number; worst: 'warning' | 'danger' } {
  const { data } = useQuery({
    queryKey: keys.systemHealth(),
    queryFn: ({ signal }) => api.get<HealthCheck[]>('/system/health', undefined, signal),
  });
  const issues = (data ?? []).filter((h) => h.type !== 'ok');
  return { count: issues.length, worst: issues.some((h) => h.type === 'error') ? 'danger' : 'warning' };
}

function ItemBadge({ count, tone }: { count: number; tone: 'accent' | 'warning' | 'danger' }) {
  if (count <= 0) return null;
  return (
    // Mantine's xs badge text is about 9 px; the type scale floor is xs (11 px).
    <Badge size="xs" fz="xs" fw={600} h={18} radius="sm" variant="filled" style={{ background: `var(--parlarr-${tone}-filled)` }}>
      {count}
    </Badge>
  );
}

interface SidebarProps {
  /** Below `sm` the user menu lives in the drawer footer (03-ui.md §12). */
  showLogout: boolean;
}

/**
 * *arr-style navigation (03-ui.md §3.2): group headers are buttons with `aria-expanded` that open
 * their first page; the active group is expanded unless the user collapsed it (remembered).
 */
export function Sidebar({ showLogout }: SidebarProps) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const session = useSession();
  const activeGroup = groupOf(pathname);
  const [collapsed, setCollapsed] = useState<string[]>(() => readStored<string[]>(COLLAPSED_KEY, []));
  const queueCount = useQueueCount();
  const health = useHealthIssues();

  const setGroupCollapsed = (id: string, value: boolean) => {
    const next = value ? [...collapsed.filter((g) => g !== id), id] : collapsed.filter((g) => g !== id);
    setCollapsed(next);
    writeStored(COLLAPSED_KEY, next);
  };

  const onGroupClick = (group: NavGroup, expanded: boolean) => {
    if (group.id === activeGroup) {
      setGroupCollapsed(group.id, expanded);
    } else {
      setGroupCollapsed(group.id, false);
      navigate(group.items[0].to);
    }
  };

  const badgeFor = (item: NavItem) => {
    if (item.badge === 'queue') return <ItemBadge count={queueCount} tone="accent" />;
    if (item.badge === 'health') return <ItemBadge count={health.count} tone={health.worst} />;
    return null;
  };

  return (
    <Box className={classes.sidebar} component="nav" aria-label={t('nav:label')}>
      <ScrollArea flex={1} type="hover" scrollbarSize={6}>
        <Box py="xs">
          {NAV.map((group) => {
            const expanded = group.id === activeGroup && !collapsed.includes(group.id);
            const panelId = `nav-group-${group.id}`;
            return (
              <div key={group.id} className={classes.group} data-active={group.id === activeGroup || undefined}>
                <UnstyledButton
                  className={classes.groupButton}
                  aria-expanded={expanded}
                  aria-controls={panelId}
                  onClick={() => onGroupClick(group, expanded)}
                >
                  <group.icon size={20} stroke={1.6} aria-hidden />
                  <span>{t(`nav:groups.${group.id}`)}</span>
                  {/* A collapsed group shows its items' badges on the header (Sonarr/Radarr style). */}
                  {!expanded && group.items.map((item) => <Fragment key={item.to}>{badgeFor(item)}</Fragment>)}
                  <IconChevronRight size={14} className={classes.chevron} data-expanded={expanded || undefined} aria-hidden />
                </UnstyledButton>
                <Collapse expanded={expanded} id={panelId} transitionDuration={150}>
                  <ul className={classes.items}>
                    {group.items.map((item) => (
                      <li key={item.to}>
                        <NavLink to={item.to} end className={classes.item}>
                          <span>{t(`nav:items.${item.key}`)}</span>
                          {badgeFor(item)}
                        </NavLink>
                      </li>
                    ))}
                  </ul>
                </Collapse>
              </div>
            );
          })}
        </Box>
      </ScrollArea>
      <Box className={classes.sidebarFooter}>
        {showLogout && (
          <UnstyledButton component="a" href={`${getUrlBase()}/logout`} className={classes.groupButton}>
            <IconLogout size={18} aria-hidden />
            <span>{t('shell:user.logout')}</span>
          </UnstyledButton>
        )}
        {/* Pinned below the scrolling navigation, so it never covers a nav item (issue #210). */}
        <a href={DONATE_URL} target="_blank" rel="noopener noreferrer" aria-label={t('nav:donate.ariaLabel')} className={classes.donate}>
          <IconHeart size={16} stroke={1.6} aria-hidden />
          <span>{t('nav:donate.label')}</span>
        </a>
        <Group px="md" py="xs" gap="sm">
          {session && (
            <Text size="xs" c="var(--parlarr-text-dimmed)">
              {t('nav:version', { version: session.version })}
            </Text>
          )}
          {/* AGPL-3.0 section 13: every user can get the source code (issue #112). */}
          <a href={SOURCE_URL} target="_blank" rel="noopener noreferrer" aria-label={t('nav:source.ariaLabel')} className={classes.source}>
            {t('nav:source.label')}
          </a>
        </Group>
      </Box>
    </Box>
  );
}
