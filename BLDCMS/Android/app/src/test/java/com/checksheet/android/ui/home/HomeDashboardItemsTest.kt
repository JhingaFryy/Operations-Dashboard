package com.checksheet.android.ui.home

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Goal 3 regression cover: the Supervisor/Admin "Pending Approvals" tile and the two approval
 * screens behind it were dead code (Home only showed the tile to Supervisor/Admin, and those roles
 * are rejected at login/session restore; backend approval also requires a separate
 * digital-signature endpoint, so the PATCH-status path Android used was already rejected).
 *
 * This project has no instrumentation or Compose UI test harness, so the tile list is asserted
 * through the plain [buildDashboardItems] function the composable now delegates to, and the
 * removal of the screens is asserted by class-loading (a resurrected class would fail this test).
 *
 * Unified checksheet entry (shed-visit-driven redesign): the former separate "Minor Schedule" tile
 * and the old manual "Fill Checksheet" (Work Type / Loco Number / Equipment chooser) tile have
 * collapsed into exactly one "Fill Checksheet" tile that opens Active Shed Locomotives
 * (onNavigateToScheduleSelection) - see HomeScreen.buildDashboardItems' own doc comment.
 */
class HomeDashboardItemsTest {

    @Test
    fun `home tiles are exactly these four, in order, with exactly one Fill Checksheet entry`() {
        val titles = buildDashboardItems().map { it.title }
        assertEquals(
            listOf("Fill Checksheet", "Filled Checksheets", "Profile", "Settings"),
            titles
        )
        assertEquals(1, titles.count { it == "Fill Checksheet" })
    }

    @Test
    fun `no Minor Schedule tile is offered`() {
        assertTrue(buildDashboardItems().none { it.title == "Minor Schedule" })
    }

    @Test
    fun `the single Fill Checksheet tile navigates into Active Shed Locomotives`() {
        var scheduleSelectionInvoked = false
        val items = buildDashboardItems(
            onNavigateToScheduleSelection = { scheduleSelectionInvoked = true }
        )
        items.first { it.title == "Fill Checksheet" }.onClick()
        assertTrue(scheduleSelectionInvoked)
    }

    @Test
    fun `no approval tile is offered`() {
        assertTrue(
            buildDashboardItems().none { it.title.contains("Approval", ignoreCase = true) }
        )
    }

    @Test
    fun `the approval screens and view models no longer exist`() {
        val removed = listOf(
            "com.checksheet.android.ui.pendingapprovals.PendingApprovalsViewModel",
            "com.checksheet.android.ui.pendingapprovals.PendingApprovalsUiState",
            "com.checksheet.android.ui.approvalreview.ApprovalReviewViewModel",
            "com.checksheet.android.ui.approvalreview.ApprovalReviewUiState",
            "com.checksheet.android.ui.approvalreview.SignatureStatus",
            "com.checksheet.android.data.api.UserApi",
            "com.checksheet.android.domain.repository.UserRepository",
            "com.checksheet.android.di.UserModule"
        )
        val stillPresent = removed.filter { name ->
            runCatching { Class.forName(name, false, javaClass.classLoader) }.isSuccess
        }
        assertEquals(emptyList<String>(), stillPresent)
    }

    @Test
    fun `the checksheet repository exposes no approval operations`() {
        val methodNames = com.checksheet.android.domain.repository.ChecksheetRepository::class.java
            .methods.map { it.name }
        assertTrue(methodNames.none { it in setOf("approveChecksheet", "rejectChecksheet", "getPendingApprovals") })
    }
}
