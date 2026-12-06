import { QueryClient } from '@tanstack/react-query';
import { ApiError } from './client';

const isClientError = (error: unknown) => error instanceof ApiError && error.status >= 400 && error.status < 500;

/** TanStack Query defaults of 03-ui.md §1: 30 s stale time, one retry and never on 4xx. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        refetchOnWindowFocus: true,
        retry: (failureCount, error) => failureCount < 1 && !isClientError(error),
      },
      mutations: { retry: false },
    },
  });
}
