/**
 * Locomotive models a record may use, in BL-DCMS's stored spelling, with the ONLY technology each
 * may carry. Mirrors the backend's CREATABLE_LOCO_MODELS / LOCO_TECHNOLOGY (app/services/
 * locomotive_service.py), which re-validates every save - this list only drives the form, so an
 * arbitrary model/technology combination cannot even be chosen.
 */
export const LOCOMOTIVE_MODELS: ReadonlyArray<{ model: string; technology: string }> = [
  { model: 'WAG9HC', technology: '3_PHASE' },
  { model: 'WAP-7', technology: '3_PHASE' },
  { model: 'WAP-5', technology: '3_PHASE' },
  { model: 'WAP-4', technology: 'CONVENTIONAL' },
];

/** Technologies the form may offer for a model: exactly one for a known model, none otherwise. */
export function technologiesForModel(model: string): string[] {
  return LOCOMOTIVE_MODELS.filter((m) => m.model === model).map((m) => m.technology);
}

/** Digits only, 4-10 long, after trimming - the backend's rule for a locomotive number. */
export function isValidLocoNumber(value: string): boolean {
  return /^\d{4,10}$/.test(value.trim());
}

/** What the locomotive page may show, from the SERVER-computed capabilities (never re-derived from
 * role/section here). Falls back to "Admin manages everything" only for a backend that predates the
 * capability keys, which was the previous behaviour. */
export function locomotivePermissions(
  user: { role?: string; capabilities?: { can_manage_locomotives?: boolean | null; can_administer_locomotives?: boolean | null } | null } | null,
): { canManage: boolean; canAdminister: boolean } {
  const caps = user?.capabilities ?? undefined;
  const isAdmin = user?.role === 'Admin';
  return {
    canManage: typeof caps?.can_manage_locomotives === 'boolean' ? caps.can_manage_locomotives : isAdmin,
    canAdminister: typeof caps?.can_administer_locomotives === 'boolean' ? caps.can_administer_locomotives : isAdmin,
  };
}
