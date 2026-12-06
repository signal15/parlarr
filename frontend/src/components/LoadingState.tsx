import { Box, Group, Skeleton, Stack } from '@mantine/core';
import { useTranslation } from 'react-i18next';

interface LoadingStateProps {
  /** Shape of the content that is loading (03-ui.md §4.1). */
  variant: 'table' | 'posters' | 'detail';
}

/** First-load skeletons shaped like the content; `data-loading` lets screenshots wait for data. */
export function LoadingState({ variant }: LoadingStateProps) {
  const { t } = useTranslation();
  return (
    <Box data-loading aria-busy="true" aria-label={t('common:states.loading')} role="status">
      {variant === 'table' && (
        <Stack gap={4}>
          {Array.from({ length: 8 }, (_, i) => (
            <Skeleton key={i} h={32} radius="sm" />
          ))}
        </Stack>
      )}
      {variant === 'posters' && (
        <Box style={{ display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fill, minmax(110px, 1fr))' }}>
          {Array.from({ length: 12 }, (_, i) => (
            <Skeleton key={i} radius="md" style={{ aspectRatio: '2 / 3' }} />
          ))}
        </Box>
      )}
      {variant === 'detail' && (
        <Stack gap="lg">
          <Group wrap="nowrap" align="flex-start">
            <Skeleton w={100} h={150} radius="sm" />
            <Stack flex={1} gap="sm">
              <Skeleton h={24} w="60%" />
              <Skeleton h={14} w="40%" />
              <Skeleton h={14} w="80%" />
            </Stack>
          </Group>
          {Array.from({ length: 3 }, (_, i) => (
            <Skeleton key={i} h={120} radius="md" />
          ))}
        </Stack>
      )}
    </Box>
  );
}
