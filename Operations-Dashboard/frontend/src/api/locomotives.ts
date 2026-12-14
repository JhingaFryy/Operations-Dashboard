import { apiFetch } from './client'
import type { Locomotive, LocomotiveModelOption } from '../types'

export function searchLocomotives(query: string, limit?: number): Promise<Locomotive[]> {
  const params = new URLSearchParams({ q: query })
  if (limit != null) params.set('limit', String(limit))
  return apiFetch<Locomotive[]>(`/api/locomotives/search?${params.toString()}`)
}

/** The model/technology pairs a new locomotive may use (BL-DCMS's canonical list). */
export function listLocomotiveModels(): Promise<LocomotiveModelOption[]> {
  return apiFetch<LocomotiveModelOption[]>('/api/locomotives/models')
}

/** Adds a locomotive to the BL-DCMS master. Creates NO shed visit. */
export function addLocomotive(payload: { loco_number: string; loco_model: string; technology: string }): Promise<Locomotive> {
  return apiFetch<Locomotive>('/api/locomotives', { method: 'POST', body: JSON.stringify(payload) })
}
