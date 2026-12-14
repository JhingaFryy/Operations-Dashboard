import { useEffect, useMemo, useState } from 'react'
import { addLocomotive, listLocomotiveModels } from '../../api/locomotives'
import { ApiError, friendlyErrorMessage } from '../../api/client'
import type { Locomotive, LocomotiveModelOption } from '../../types'

/** Adds a locomotive to the BL-DCMS locomotive master from the Shed In form (Admin and SHIFT/PPIO
 * Supervisors only - the caller decides whether to render this; the server enforces it). Model and
 * technology come from BL-DCMS's canonical list, and technology only ever offers the value that
 * belongs to the chosen model. Creates NO shed visit: the new locomotive is handed back to be
 * selected for a normal Shed In, which still applies every Shed In check. */
export function AddLocomotiveForm({
  initialNumber,
  onAdded,
  onCancel,
}: {
  initialNumber: string
  onAdded: (locomotive: Locomotive) => void
  onCancel: () => void
}) {
  const [models, setModels] = useState<LocomotiveModelOption[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [number, setNumber] = useState(/^\d+$/.test(initialNumber.trim()) ? initialNumber.trim() : '')
  const [model, setModel] = useState('')
  const [technology, setTechnology] = useState('')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    listLocomotiveModels()
      .then(setModels)
      .catch((err) => setLoadError(err instanceof ApiError ? err.message : friendlyErrorMessage(err)))
  }, [])

  const technologies = useMemo(
    () => (models ?? []).filter((m) => m.loco_model === model).map((m) => m.technology),
    [models, model],
  )

  useEffect(() => {
    setTechnology(technologies.length === 1 ? technologies[0] : '')
  }, [technologies])

  const numberValid = /^\d{4,10}$/.test(number.trim())
  const canSave = numberValid && model !== '' && technology !== '' && !saving

  function submit() {
    if (!canSave) return
    setSaving(true)
    setError(null)
    addLocomotive({ loco_number: number.trim(), loco_model: model, technology })
      .then(onAdded)
      .catch((err) => setError(err instanceof ApiError ? err.message : friendlyErrorMessage(err)))
      .finally(() => setSaving(false))
  }

  return (
    <div className="add-locomotive" role="group" aria-label="Add locomotive">
      <div className="field-hint">
        Adds the locomotive to the BL-DCMS locomotive master. It does not shed it in.
      </div>
      {loadError && (
        <div className="form-error" role="alert">
          {loadError}
        </div>
      )}
      <div className="field">
        <label className="field-label field-label-required" htmlFor="new-loco-number">
          Locomotive number
        </label>
        <input
          id="new-loco-number"
          inputMode="numeric"
          value={number}
          onChange={(e) => setNumber(e.target.value)}
        />
        {number.trim() !== '' && !numberValid && <div className="field-hint">4 to 10 digits.</div>}
      </div>
      <div className="field">
        <label className="field-label field-label-required" htmlFor="new-loco-model">
          Model
        </label>
        <select id="new-loco-model" value={model} onChange={(e) => setModel(e.target.value)} disabled={!models}>
          <option value="">Select model…</option>
          {(models ?? []).map((m) => (
            <option key={m.loco_model} value={m.loco_model}>
              {m.loco_model}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label className="field-label field-label-required" htmlFor="new-loco-technology">
          Technology
        </label>
        <select
          id="new-loco-technology"
          value={technology}
          onChange={(e) => setTechnology(e.target.value)}
          disabled={technologies.length === 0}
        >
          <option value="">{model ? 'Select technology…' : 'Choose a model first'}</option>
          {technologies.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <div className="form-error" role="alert">
          {error}
        </div>
      )}
      <div className="form-actions">
        <button type="button" className="btn btn-primary btn-small" onClick={submit} disabled={!canSave}>
          {saving ? 'Adding…' : 'Add locomotive'}
        </button>
        <button type="button" className="btn btn-secondary btn-small" onClick={onCancel} disabled={saving}>
          Cancel
        </button>
      </div>
    </div>
  )
}
