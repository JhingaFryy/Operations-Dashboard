import { Navigate, Route, Routes } from 'react-router-dom';
import LoginPage from '../pages/LoginPage';
import DashboardPage from '../pages/DashboardPage';
import ProtectedRoute from '../components/ProtectedRoute';
import NotFoundPage from '../pages/NotFoundPage';
import ForbiddenPage from '../pages/ForbiddenPage';
import AppLayout from '../components/AppLayout';
import UsersPage from '../pages/UsersPage';
import SectionsPage from '../pages/SectionsPage';
import LocomotivesPage from '../pages/LocomotivesPage';
import EquipmentPage from '../pages/EquipmentPage';
import TemplatesPage from '../pages/TemplatesPage';
import MinorInspectionEquipmentPage from '../pages/MinorInspectionEquipmentPage';
import ChecksheetBuilderPage from '../pages/ChecksheetBuilderPage';
import TemplateFieldsPage from '../pages/TemplateFieldsPage';
import ApplicabilityPage from '../pages/ApplicabilityPage';
import MappingPage from '../pages/MappingPage';
import PendingChecksheetsPage from '../pages/PendingChecksheetsPage';
import ShedVisitHistoryPage from '../pages/ShedVisitHistoryPage';
import ChecksheetsPage from '../pages/ChecksheetsPage';
import ReportsPage from '../pages/ReportsPage';
import SettingsPage from '../pages/SettingsPage';
import SystemHealthPage from '../pages/SystemHealthPage';
import ActivityTimelinePage from '../pages/ActivityTimelinePage';
import SchedulePlanningEntryPage from '../pages/SchedulePlanningEntryPage';
import type { UserRole } from '../types';

// The default for every dashboard route - a Technician is never given a session at all (see
// AuthContext.login), but this is enforced again here at the route level as defense in depth per
// Requirement 5: hiding a sidebar link is not access control, only this is.
const STAFF_ROLES: UserRole[] = ['Admin', 'Supervisor'];
const ADMIN_ONLY: UserRole[] = ['Admin'];

const ProtectedLayout = ({ children, allowedRoles = STAFF_ROLES }: { children: React.ReactNode; allowedRoles?: UserRole[] }) => (
  <ProtectedRoute allowedRoles={allowedRoles}>
    <AppLayout>{children}</AppLayout>
  </ProtectedRoute>
);

export default function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/forbidden" element={<ForbiddenPage />} />
      <Route path="/dashboard" element={<ProtectedLayout><DashboardPage /></ProtectedLayout>} />
      <Route path="/users" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><UsersPage /></ProtectedLayout>} />
      <Route path="/sections" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><SectionsPage /></ProtectedLayout>} />
      <Route path="/locomotives" element={<ProtectedLayout><LocomotivesPage /></ProtectedLayout>} />
      <Route path="/equipment" element={<ProtectedLayout><EquipmentPage /></ProtectedLayout>} />
      <Route path="/templates" element={<ProtectedLayout><TemplatesPage /></ProtectedLayout>} />
      {/* Checksheet Builder: Admin + Supervisor (backend scopes Supervisors to their section; publish is Admin-only). */}
      <Route path="/checksheet-builder" element={<ProtectedLayout><ChecksheetBuilderPage /></ProtectedLayout>} />
      <Route path="/minor-inspection-equipment" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><MinorInspectionEquipmentPage /></ProtectedLayout>} />
      <Route path="/template-fields" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><TemplateFieldsPage /></ProtectedLayout>} />
      {/* The template applicability editor (Admin): which schedule variants / stages each template applies
          to. Its old path now serves Pending Checksheets, so it lives here. Source-generated Minor
          templates are editable too; the backend refuses any mapping that would leave a Minor
          requirement with nothing to fill. */}
      <Route path="/template-applicability" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><ApplicabilityPage /></ProtectedLayout>} />
      <Route path="/section-equipment-map" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><MappingPage /></ProtectedLayout>} />
      {/* Route path kept for bookmark/Nginx-SPA compatibility; the page it serves is now the
          operational Pending Checksheets panel, not the global applicability editor. Admin and
          Supervisor: the backend scopes a Supervisor to their own section and keeps every
          configuration action Admin-only. */}
      <Route path="/checksheet-applicability" element={<ProtectedLayout><PendingChecksheetsPage /></ProtectedLayout>} />
      {/* Read-only archive of every shed visit. Admin and Supervisor; the backend scopes a
          Supervisor's bookings and checksheets to their own section. */}
      <Route path="/shed-visit-history" element={<ProtectedLayout><ShedVisitHistoryPage /></ProtectedLayout>} />
      <Route path="/checksheets" element={<ProtectedLayout><ChecksheetsPage /></ProtectedLayout>} />
      <Route path="/reports" element={<ProtectedLayout><ReportsPage /></ProtectedLayout>} />
      <Route path="/settings" element={<ProtectedLayout><SettingsPage /></ProtectedLayout>} />
      {/* PPIO Schedule Planning entry (opens the Operations Dashboard page). Staff route; the page
          offers the handoff only to accounts the server marks can_plan_schedules. */}
      <Route path="/schedule-planning" element={<ProtectedLayout><SchedulePlanningEntryPage /></ProtectedLayout>} />
      <Route path="/system-health" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><SystemHealthPage /></ProtectedLayout>} />
      {/* Module 30: Admin-only ("Audit Logs") - a Supervisor previously saw this section-scoped
          per Module 29, but that access is explicitly revoked here. */}
      <Route path="/activity-timeline" element={<ProtectedLayout allowedRoles={ADMIN_ONLY}><ActivityTimelinePage /></ProtectedLayout>} />
      <Route path="/" element={<Navigate to="/login" replace />} />
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
