import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'

import { artifactText } from '@/services/api'

/**
 * A chart SVG shown through <img> from a blob URL. Images never run scripts or load
 * sub-resources, so even a hostile SVG stays inert (the server checks SVGs as well).
 */
export function ChartImage({ artifactId, title }: { artifactId: string; title: string }) {
  const svg = useQuery({
    queryKey: ['artifact-text', artifactId],
    queryFn: () => artifactText(artifactId),
    staleTime: Infinity,
  })
  const url = useMemo(
    () => (svg.data ? URL.createObjectURL(new Blob([svg.data], { type: 'image/svg+xml' })) : null),
    [svg.data],
  )
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url)
    },
    [url],
  )
  if (svg.isError) return <p className="text-sm text-muted">Chart “{title}” could not be loaded.</p>
  if (!url) return <p className="text-sm text-muted">Loading chart…</p>
  return <img src={url} alt={title} className="max-w-full rounded border border-line" />
}
