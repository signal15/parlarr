import { Center, Image, Paper, Stack, Text, Title } from '@mantine/core';
import { useEffect, type ReactNode } from 'react';
import mark from '../../../assets/brand/parlarr-mark.svg';

interface CenteredCardProps {
  /** Page id of 03-ui.md §2 (`login`, `setup-account`). */
  pageId: string;
  title: string;
  /** Browser tab title. */
  documentTitle: string;
  description?: string;
  width: number;
  children: ReactNode;
}

/** Layout of the pages outside the shell (login, setup): brand mark and a centred card. */
export function CenteredCard({ pageId, title, documentTitle, description, width, children }: CenteredCardProps) {
  useEffect(() => {
    document.title = documentTitle;
  }, [documentTitle]);
  return (
    <Center mih="100dvh" p="md" component="main" data-page-id={pageId}>
      <Stack w="100%" maw={width} gap="lg" align="stretch">
        <Stack align="center" gap="xs">
          <Image src={mark} w={64} h={64} alt="" />
          <Title order={1} ta="center">
            {title}
          </Title>
          {description && (
            <Text size="sm" ta="center" c="var(--parlarr-text-secondary)">
              {description}
            </Text>
          )}
        </Stack>
        <Paper withBorder radius="lg" p="xl" shadow="md">
          {children}
        </Paper>
      </Stack>
    </Center>
  );
}
