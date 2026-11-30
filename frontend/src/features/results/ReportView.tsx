import type { Artifact, Report } from '@/services/api'

import { ChartImage } from './ChartImage'

type Paragraph = Report['executive_summary'][number]

function Claims({ ids }: { ids: string[] }) {
  if (!ids.length) return null
  return (
    <span className="ml-1 text-xs text-muted">
      {ids.map((id) => (
        <a key={id} href={`#claim-${id}`} className="mr-1 underline">
          [{id}]
        </a>
      ))}
    </span>
  )
}

function Paragraphs({ items }: { items: Paragraph[] }) {
  return (
    <>
      {items.map((p, i) => (
        <p key={i} className="mb-3 leading-relaxed">
          {p.text}
          <Claims ids={p.claims} />
        </p>
      ))}
    </>
  )
}

/** Only http(s) links are clickable; any other scheme is shown as plain text. */
function EvidenceRef({ kind, value }: { kind: string; value: string }) {
  if (kind === 'url' && /^https?:\/\//i.test(value)) {
    return (
      <a
        href={value}
        target="_blank"
        rel="noopener noreferrer nofollow"
        className="break-all underline"
      >
        {value}
      </a>
    )
  }
  return <span className="break-all">{value}</span>
}

/** The verified report, rendered from its structured form (never from HTML). */
export function ReportView({ report, artifacts }: { report: Report; artifacts: Artifact[] }) {
  const chartArtifact = (chartId: string) =>
    artifacts.find((a) => a.kind === 'CHART_SVG' && a.filename === `chart-${chartId}.svg`)

  return (
    <article className="max-w-3xl">
      <h2 className="mb-4 text-xl font-semibold">Summary</h2>
      <Paragraphs items={report.executive_summary} />
      {report.sections.map((section, i) => (
        <section key={i} className="mt-6">
          <h2 className="mb-3 text-xl font-semibold">{section.heading}</h2>
          <Paragraphs items={section.paragraphs} />
          {section.charts.map((chartId) => {
            const artifact = chartArtifact(chartId)
            return artifact ? (
              <figure key={chartId} className="my-4">
                <ChartImage artifactId={artifact.id} title={`Chart ${chartId}`} />
              </figure>
            ) : null
          })}
        </section>
      ))}
      {report.recommendations.length > 0 ? (
        <section className="mt-6">
          <h2 className="mb-3 text-xl font-semibold">Recommendations</h2>
          <Paragraphs items={report.recommendations} />
        </section>
      ) : null}
      {report.limitations.length > 0 ? (
        <section className="mt-6">
          <h2 className="mb-3 text-xl font-semibold">Limitations</h2>
          <ul className="list-disc space-y-1 pl-5">
            {report.limitations.map((l, i) => (
              <li key={i}>{l}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {report.sources.length > 0 ? (
        <section className="mt-6">
          <h2 className="mb-3 text-xl font-semibold">Sources</h2>
          <ol className="space-y-3 text-sm">
            {report.sources.map((s) => (
              <li key={s.claim} id={`claim-${s.claim}`} className="border-l-2 border-black pl-3">
                <p>
                  <span className="font-medium">[{s.claim}]</span> {s.text}{' '}
                  <span className="text-xs text-muted">({s.confidence})</span>
                </p>
                <ul className="mt-1 space-y-1 text-xs text-muted">
                  {s.evidence.map((e, i) => (
                    <li key={i}>
                      {e.kind}: <EvidenceRef kind={e.kind} value={e.ref} />
                      {e.excerpt ? <q className="ml-1">{e.excerpt}</q> : null}
                    </li>
                  ))}
                </ul>
              </li>
            ))}
          </ol>
        </section>
      ) : null}
    </article>
  )
}
