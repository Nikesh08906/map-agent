import { QueryClient } from '@tanstack/react-query'

import { ApiError } from '@/services/http'

export function createQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        // Never retry client errors (auth, validation, not found); retry transient ones twice.
        retry: (failureCount, error) =>
          !(error instanceof ApiError && error.status >= 400 && error.status < 500) &&
          failureCount < 2,
      },
    },
  })
}
