"""Response schema for GET /shed-visits/active (app/api/shed_visit.py) - BL-DCMS Integration
Phase 5B.4C. This is the human-authenticated counterpart of Operations Dashboard's own internal
GET /api/internal/shed-visits/active: same underlying visit data (shed_visit_id, loco_number,
schedule_family, schedule_variant, status, arrival_at), fetched from Dashboard via
app/services/operations_dashboard_client.fetch_active_shed_visits(), then enriched here with
BL-DCMS's own authoritative locomotive lookup (app/services/locomotive_service.py) - Dashboard's
own endpoint deliberately does not attempt this (see its own docstring: "no locomotive-technology
field, since that isn't available in this read path without a new Loco Master call this endpoint
must not make"). locomotive_type/technology are nullable: a shed visit for a loco_number with no
matching local Locomotive record is still returned, just without enrichment - never dropped, and
never backfilled with a guess."""

from datetime import datetime

from pydantic import BaseModel


class ActiveShedVisitResponse(BaseModel):
    shed_visit_id: int
    loco_number: str
    schedule_family: str | None = None
    schedule_variant: str | None = None
    status: str
    arrival_at: datetime

    # Operations Dashboard migration 012 (MINOR workflow refinement). None = an older Dashboard that
    # does not report it, in which case BL-DCMS applies no gate based on it (never guesses).
    test_before_status: str | None = None
    test_before_skipped: bool | None = None
    # Schedule started under the previous workflow without a completed/skipped Test Before: Dashboard
    # grandfathers it, so Test Before is not outstanding for Test After. Never true for a new visit.
    test_before_legacy_waived: bool | None = None
    inspection_completed: bool | None = None
    inspection_completed_at: datetime | None = None

    # BL-DCMS-local enrichment - absent (null) when no local Locomotive row matches loco_number.
    locomotive_type: str | None = None
    technology: str | None = None
