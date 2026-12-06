import { Box, Title } from '@mantine/core';
import { useEffect, useRef, type ReactNode } from 'react';
import { useNavigationType } from 'react-router';
import { useInstanceName } from '../app/guards';

interface PageProps {
  /** Page id of 03-ui.md §2 (`library-movies`), used as test id and for screenshots. */
  pageId: string;
  title: string;
  /** A `PageToolbar`, shown sticky above the title. */
  toolbar?: ReactNode;
  children?: ReactNode;
}

/**
 * Frame of every page: toolbar, the single `h1`, `document.title` = "<title> · <instance>" and,
 * after in-app navigation, focus on the heading so screen readers announce the new page.
 */
export function Page({ pageId, title, toolbar, children }: PageProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  const navigationType = useNavigationType();
  const instanceName = useInstanceName();

  useEffect(() => {
    document.title = `${title} · ${instanceName}`;
  }, [title, instanceName]);

  // Once per page: a query-string update on the same page (filters, paging, `?job=`) is a REPLACE or
  // PUSH too, and must leave the focus where it is (the filter being typed in, the drawer's opener).
  useEffect(() => {
    if (navigationType !== 'POP') heading.current?.focus({ preventScroll: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageId]);

  return (
    <Box data-page-id={pageId}>
      {toolbar}
      <Box px="lg" pt="lg" pb="xl">
        <Title order={1} ref={heading} tabIndex={-1} mb="md" style={{ outlineOffset: 4 }}>
          {title}
        </Title>
        {children}
      </Box>
    </Box>
  );
}
