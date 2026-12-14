import { useEffect, useState } from 'react'
import { friendlyErrorMessage } from '../../api/client'
import { getPackageVersion, listScheduleRevisions } from '../../api/planning'
import { formatDateTimeShort } from '../../lib/format'
import type { PackageVersion, ScheduleRevisionEntry } from '../../types'
import { LoadingState } from '../ui/States'
import { Tag } from '../ui/StatusBadge'

const SOURCE_LABEL: Record<ScheduleRevisionEntry['source'], string> = {
  LEGACY_SHED_IN: 'Schedule set at Shed In (before PPIO planning)',
  INITIAL_ASSIGNMENT: 'Schedule assigned by PPIO',
  REVISION: 'Schedule revised',
}

/** PPIO Phase 2: the visit's immutable revision history, with every historical work package readable. */
export function RevisionHistory({ visitId }: { visitId: number }) {
  const [entries, setEntries] = useState<ScheduleRevisionEntry[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pkg, setPkg] = useState<PackageVersion | 'loading' | { error: string } | null>(null)

  useEffect(() => {
    listScheduleRevisions(visitId).then(setEntries).catch((err) => setError(friendlyErrorMessage(err)))
  }, [visitId])

  function openPackage(version: number) {
    setPkg('loading')
    getPackageVersion(visitId, version).then(setPkg).catch((err) => setPkg({ error: friendlyErrorMessage(err) }))
  }

  if (error) return <p className="form-error">{error}</p>
  if (!entries) return <LoadingState label="Loading revision history…" />
  if (entries.length === 0) return null

  return (
    <div data-testid="revision-history">
      <h4>Schedule revisions</h4>
      <ol className="revision-history" aria-label="Schedule revision history">
        {entries.map((e) => {
          const changed = e.from[1] !== e.to[1] || e.from[0] !== e.to[0]
          return (
            <li key={e.revision}>
              <strong>Revision {e.revision}: {SOURCE_LABEL[e.source]}</strong>{' '}
              {e.source === 'REVISION' && (changed
                ? <>{e.from[1]} → {e.to[1]}</>
                : <Tag tone="info">effective start corrected</Tag>)}
              {e.source !== 'REVISION' && <>{e.to[1]}</>}
              <div className="cell-subtle">
                {e.effective_from && <>Effective from {formatDateTimeShort(e.effective_from)} · </>}
                {e.recorded_at && <>Recorded {formatDateTimeShort(e.recorded_at)}</>}
                {(e.actor_name || e.actor_role) && <> · by {e.actor_name ?? 'unknown'}{e.actor_section_code ? ` (${e.actor_section_code})` : ''}</>}
              </div>
              {e.reason && <div className="cell-subtle">Reason: {e.reason}</div>}
              {e.to_package_version != null && (
                <button type="button" className="btn btn-secondary btn-small" onClick={() => openPackage(e.to_package_version!)}>
                  View work package v{e.to_package_version}
                </button>
              )}
            </li>
          )
        })}
      </ol>
      {pkg === 'loading' && <LoadingState label="Loading work package…" />}
      {pkg && pkg !== 'loading' && 'error' in pkg && <p className="form-error">{pkg.error}</p>}
      {pkg && pkg !== 'loading' && !('error' in pkg) && (
        <div className="revision-impact" data-testid="package-view">
          <h4>
            Work package v{pkg.version} {pkg.active ? <Tag tone="success">current</Tag> : <Tag tone="neutral">historical</Tag>}
            {pkg.superseded_at && <span className="cell-muted"> superseded {formatDateTimeShort(pkg.superseded_at)}</span>}
          </h4>
          <table className="data-table">
            <thead><tr><th scope="col">Stage</th><th scope="col">Section</th><th scope="col">Item</th><th scope="col">Lineage</th></tr></thead>
            <tbody>
              {pkg.requirements.map((r) => (
                <tr key={r.requirement_id}>
                  <td>{r.stage ?? 'Major'}</td>
                  <td>{r.section_name ?? '—'}</td>
                  <td>{r.equipment ?? r.template_name}{r.is_required ? '' : ' (optional)'}</td>
                  <td className="cell-muted">
                    {r.carried_from_requirement_id ? 'carried forward' : r.evidence_not_before ? 'fresh evidence required' : '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <button type="button" className="btn btn-secondary btn-small" onClick={() => setPkg(null)}>Close package</button>
        </div>
      )}
    </div>
  )
}
