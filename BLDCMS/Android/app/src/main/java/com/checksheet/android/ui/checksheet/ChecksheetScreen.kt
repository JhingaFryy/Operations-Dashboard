package com.checksheet.android.ui.checksheet

import com.checksheet.android.domain.checksheet.SubmitOutcome
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.border
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.unit.dp
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.domain.workflow.buildTbTaComparisonRows
import com.checksheet.android.domain.workflow.toComparisonValues
import com.checksheet.android.renderer.DynamicFieldRenderer
import com.checksheet.android.renderer.FieldType
import com.checksheet.android.renderer.components.GroupComponent
import com.checksheet.android.theme.DisabledContentAlpha
import com.checksheet.android.theme.Spacing
import com.checksheet.android.ui.components.AppCard
import com.checksheet.android.ui.components.AppTopBar
import com.checksheet.android.ui.components.ChecksheetStatusChip
import com.checksheet.android.ui.components.ErrorState
import com.checksheet.android.ui.components.FormSection
import com.checksheet.android.ui.components.LoadingState
import com.checksheet.android.ui.components.LockedNotice
import com.checksheet.android.ui.components.PrimaryActionButton
import com.checksheet.android.ui.components.ReadOnlyNotice
import com.checksheet.android.ui.components.RejectionBanner
import com.checksheet.android.ui.components.SecondaryActionButton
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChecksheetScreen(
    viewModel: ChecksheetViewModel = hiltViewModel(),
    onNavigateBack: () -> Unit = {},
    onSubmitSuccess: () -> Unit = {},
    onAddBooking: (ChecksheetBookingArgs) -> Unit = {}
) {
    val state by viewModel.uiState.collectAsStateWithLifecycle()
    val template = state.template
    val formState = state.formState
    val snackbarHostState = remember { SnackbarHostState() }
    val listState = rememberLazyListState()
    val coroutineScope = rememberCoroutineScope()
    var showSubmitConfirmDialog by remember { mutableStateOf(false) }
    var showDiscardDraftDialog by remember { mutableStateOf(false) }

    // Leaving an unfinished, editable checksheet must never silently lose what has been typed.
    // Every exit from this screen goes through persistDraftThen { ... }, which cancels the pending
    // autosave debounce, awaits the local write, and only then performs the navigation. This applies
    // equally to Major (IOH/TOH) and Minor (IA/IB/IC) checksheets - the checksheet screen is shared.
    val leaveScreen: () -> Unit = { viewModel.persistDraftThen(onNavigateBack) }

    val busy = state.isSubmitting
    val isLastPage = state.currentPage >= state.totalPages

    // The system/gesture back must behave exactly like the Back button below - persist, then leave.
    // Disabled once the checksheet is submitting or already submitted, so back falls through to the
    // default behaviour and this can never interfere with the post-submit navigation.
    BackHandler(enabled = !busy && !state.submitSuccess) {
        if (state.currentPage > 1) viewModel.previousPage() else leaveScreen()
    }

    // Module 29.5: multi-page templates - only this page's top-level fields are shown; grouped
    // fields' children render recursively inside their parent's GroupComponent, not as separate items.
    // Minor Inspection instance metadata (e.g. PT S.N.) renders in its own server-labelled block(s)
    // ahead of "Checking Points"; it is optional and never presented as a checking point.
    val pageSections = remember(template, state.currentPage) {
        checksheetPageSections(template?.fields, state.currentPage)
    }
    val currentPageFields = pageSections.checkpoints

    // How many non-field items the content list renders before the first field, so "scroll to the
    // first invalid field" lands on the right row. Purely a rendering concern.
    val headerItemCount = (if (state.hasLocalDraft && !state.isReadOnly) 1 else 0) +
        (if (state.checksheetStatus != null) 1 else 0) +
        (if (state.workflowStageType == WorkflowStageType.TEST_AFTER) 1 else 0) +
        pageSections.metadataItemCount +
        1 // the "Checking Points" section header

    val fieldCard: @Composable (TemplateField) -> Unit = { field ->
        // Module 31: every top-level field (checking point or instance metadata) sits inside
        // its own rounded "section card" - much easier to visually track one
        // checking point at a time than the previous bare, unbounded list.
        val hasError = field.id in formState.modifiedFields && formState.errors.containsKey(field.id)
        val cinematic = com.checksheet.android.theme.RailwayTheme.cinematicColors
        AppCard(
            modifier = Modifier
                .fillMaxWidth()
                // A read-only checksheet's fields are deliberately de-emphasised
                // (paired with the "Read-only" notice above, so the meaning is
                // never carried by dimming alone).
                .alpha(if (state.isReadOnly) DisabledContentAlpha else 1f)
                .border(
                    width = 1.dp,
                    color = if (hasError) MaterialTheme.colorScheme.error else cinematic.trackSteelDim,
                    shape = MaterialTheme.shapes.medium,
                ),
            containerColor = if (hasError) {
                MaterialTheme.colorScheme.errorContainer.copy(alpha = 0.15f)
            } else {
                MaterialTheme.colorScheme.surface
            },
        ) {
            Box(modifier = Modifier.padding(Spacing.md)) {
                DynamicFieldRenderer(
                    field = field,
                    value = formState.values[field.id].orEmpty(),
                    onValueChange = { newValue -> viewModel.onFieldValueChanged(field.id, newValue) },
                    errorMessage = if (field.id in formState.modifiedFields) {
                        formState.errors[field.id]
                    } else {
                        null
                    }
                )
            }
        }
    }

    LaunchedEffect(state.currentPage) {
        listState.scrollToItem(0)
    }

    // Re-read this draft's staged bookings whenever the screen comes back to the foreground - most
    // importantly on the way back from the Booking screen, so "Bookings (N)" is always the real
    // Room row count rather than a stale snapshot from when the screen first loaded.
    LifecycleResumeEffect(Unit) {
        viewModel.refreshStagedBookings()
        onPauseOrDispose { }
    }

    LaunchedEffect(state.submitSuccess) {
        if (state.submitSuccess) {
            // The dispatch summary is used verbatim when there were staged bookings: it names how
            // many are still pending synchronization rather than implying everything went through.
            snackbarHostState.showSnackbar(
                SubmitOutcome.successMessage(state.submittedProvisionally, state.bookingDispatchMessage)
            )
            onSubmitSuccess()
        }
    }

    LaunchedEffect(state.combinedPdfError) {
        val message = state.combinedPdfError
        if (message != null) {
            snackbarHostState.showSnackbar(message)
            viewModel.onCombinedPdfErrorShown()
        }
    }

    LaunchedEffect(state.submitError) {
        val message = state.submitError
        if (message != null) {
            val result = snackbarHostState.showSnackbar(
                message = message,
                actionLabel = "Retry"
            )
            viewModel.onSubmitErrorMessageShown()
            if (result == SnackbarResult.ActionPerformed) {
                viewModel.submitChecksheet()
            }
        }
    }

    Scaffold(
        topBar = {
            Column {
                AppTopBar(
                    title = template?.templateName ?: "Checksheet",
                    subtitle = if (template != null && state.totalPages > 1) {
                        "Page ${state.currentPage} of ${state.totalPages}"
                    } else {
                        null
                    },
                    onNavigateBack = leaveScreen,
                    backEnabled = !busy,
                    actions = {
                        // Discard Draft lives here (rather than in the crowded bottom action row)
                        // so it can never be mistaken for the Previous/Submit pair. It is only
                        // offered when there is actually a local draft to discard, and never for a
                        // read-only checksheet.
                        if (!state.isReadOnly && state.hasLocalDraft) {
                            TextButton(
                                onClick = { showDiscardDraftDialog = true },
                                enabled = !busy,
                            ) {
                                Text("Discard Draft")
                            }
                        }
                    },
                )
                // Module 31: a sticky progress indicator - part of the TopAppBar column, so it never
                // scrolls away with the page's content, giving a persistent sense of how far along
                // a multi-page checksheet the technician is.
                if (template != null && state.totalPages > 1) {
                    com.checksheet.android.ui.components.cinematic.ProgressTimeline(
                        currentPage = state.currentPage,
                        totalPages = state.totalPages,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }
        },
        snackbarHost = { SnackbarHost(snackbarHostState) },
        bottomBar = {
            // Task brief item 8: SUBMITTED/UNDER_REVIEW/APPROVED checksheets are immutable - there
            // is nothing to page through or submit, so the action bar is omitted entirely rather
            // than shown disabled.
            if (!state.isReadOnly) {
                Surface(shadowElevation = 4.dp) {
                    Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
                    // Add Booking - Minor Schedule (TEST_BEFORE / SCHEDULE_INSPECTION / TEST_AFTER)
                    // only. state.isBookingEligible is decided in the ViewModel from the
                    // authoritative nav args (see MinorScheduleWorkflow.isBookingEligible), which
                    // requires scheduleFamily == MINOR - a Major IOH/TOH checksheet's own nav args
                    // carry scheduleFamily=MAJOR (and no workflowStageType at all, since Major has
                    // no TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER stage concept), so this button
                    // can never render for it.
                    if (state.isBookingEligible) {
                        // The count comes straight from Room rows for this draft
                        // (ChecksheetViewModel.refreshStagedBookings) - never fabricated, never
                        // optimistically incremented.
                        SecondaryActionButton(
                            text = if (state.stagedBookingCount > 0) {
                                "Bookings (${state.stagedBookingCount})"
                            } else {
                                "Add Booking"
                            },
                            onClick = {
                                // The draft is written BEFORE leaving, so returning from Booking
                                // restores the exact form state even if this ViewModel/back-stack
                                // entry is destroyed while the Booking screen is in front. The
                                // booking rows themselves are owned by that draft's key.
                                viewModel.persistDraftThen {
                                    onAddBooking(
                                        ChecksheetBookingArgs(
                                            locomotiveId = state.locomotiveId,
                                            locomotiveNumber = null,
                                            shedVisitId = state.shedVisitId,
                                            scheduleFamily = state.scheduleFamily,
                                            scheduleVariant = state.scheduleVariant,
                                            workflowStageType = state.workflowStageType,
                                            templateId = state.templateId,
                                            sectionId = state.sectionId,
                                            equipmentId = state.equipmentId,
                                            draftKey = state.draftKey,
                                        )
                                    )
                                }
                            },
                            enabled = !busy && !state.submitSuccess,
                            modifier = Modifier.fillMaxWidth()
                        )
                        Spacer(modifier = Modifier.height(Spacing.sm))
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(Spacing.sm)
                    ) {
                        // Deliberately different weights, not two identical-looking buttons: the
                        // back/step action is outlined (secondary) and the committing action is
                        // filled (primary), so Submit can't be hit by muscle memory for "Next".
                        SecondaryActionButton(
                            text = if (state.currentPage > 1) "Previous" else "Back",
                            onClick = {
                                if (state.currentPage > 1) {
                                    viewModel.previousPage()
                                } else {
                                    // Persist-then-leave, never silent discard.
                                    leaveScreen()
                                }
                            },
                            enabled = !busy && !state.submitSuccess,
                            modifier = Modifier.weight(1f)
                        )
                        PrimaryActionButton(
                            text = if (isLastPage) "Submit" else "Next",
                            loading = state.isSubmitting,
                            onClick = onClick@{
                                if (!isLastPage) {
                                    viewModel.nextPage()
                                    return@onClick
                                }

                                if (viewModel.validateForSubmit()) {
                                    showSubmitConfirmDialog = true
                                } else {
                                    coroutineScope.launch {
                                        snackbarHostState.showSnackbar("Please complete all mandatory fields.")
                                    }
                                    val firstInvalidField = template?.fields?.firstOrNull { it.id in formState.errors }
                                    if (firstInvalidField != null) {
                                        if (firstInvalidField.pageNumber != state.currentPage) {
                                            viewModel.goToPage(firstInvalidField.pageNumber)
                                        } else {
                                            val idx = currentPageFields.indexOfFirst { it.id == firstInvalidField.id }
                                            if (idx >= 0) {
                                                coroutineScope.launch {
                                                    // Offset past the banner/comparison/section-header
                                                    // items that precede the field items in this list.
                                                    listState.animateScrollToItem(idx + headerItemCount)
                                                }
                                            }
                                        }
                                    }
                                }
                            },
                            enabled = template != null && !busy && !state.submitSuccess,
                            modifier = Modifier.weight(1f)
                        )
                    }
                    }
                }
            }
        }
    ) { innerPadding ->
        when {
            state.loading -> {
                LoadingState(
                    modifier = Modifier.padding(innerPadding).padding(Spacing.md),
                    message = "Loading checksheet…",
                    rows = 4,
                )
            }

            state.errorMessage != null && template == null -> {
                ErrorState(
                    message = state.errorMessage ?: "Unable to load checksheet template",
                    onRetry = viewModel::retry,
                    modifier = Modifier.fillMaxSize().padding(innerPadding),
                )
            }

            state.submitSuccess -> {
                // The form becomes read-only by no longer rendering any editable input at all -
                // DynamicFieldRenderer/components are never given a "disabled" mode (that would mean
                // touching the renderer, which this module must not do), so this screen simply stops
                // showing the interactive form once submitted, right before navigating away.
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding),
                    contentAlignment = Alignment.Center
                ) {
                    com.checksheet.android.ui.components.loading.SavingSignalCelebration()
                }
            }

            template != null -> {
                LazyColumn(
                    state = listState,
                    modifier = Modifier
                        .fillMaxSize()
                        .padding(innerPadding),
                    contentPadding = PaddingValues(Spacing.md),
                    verticalArrangement = Arrangement.spacedBy(Spacing.md)
                ) {
                    // Minor Schedule workflow status/rejection banner (task brief item 8): shown
                    // for any checksheet that already exists on the backend (has a status at all).
                    // Local (unsent) draft notice. Deliberately worded so it can never be mistaken
                    // for the backend DRAFT status: it says this device is holding unsent work,
                    // never that anything reached the server.
                    if (state.hasLocalDraft && !state.isReadOnly) {
                        item(key = "local-draft-notice") {
                            LockedNotice(
                                reason = "Draft - Pending Completion. Your entries are saved on this " +
                                    "device only and have not been submitted.",
                                icon = Icons.Filled.Save,
                            )
                        }
                    }

                    val checksheetStatus = state.checksheetStatus
                    if (checksheetStatus != null) {
                        item(key = "status-banner") {
                            ChecksheetStatusHeader(
                                status = checksheetStatus,
                                rejectionReason = state.rejectionReason,
                                isReadOnly = state.isReadOnly,
                                // "Continue Correction" simply moves the technician down to the
                                // form they are already in - this is the SAME checksheet row
                                // reopened by the workspace, never a newly created one.
                                onContinueCorrection = {
                                    coroutineScope.launch { listState.animateScrollToItem(1) }
                                },
                            )
                        }
                    }

                    // Already-submitted Test Before / Test After with bookings still on this device
                    // (e.g. the network dropped during submission): an explicit resend. Idempotent
                    // server-side (client_booking_id). Read-only checksheets only - so it never
                    // shifts the editable form's scroll offsets - and never on Minor Inspection.
                    if (state.isReadOnly && state.isBookingEligible && state.stagedBookingCount > 0) {
                        item(key = "pending-bookings") {
                            AppCard(modifier = Modifier.fillMaxWidth()) {
                                Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
                                    Text(
                                        text = "${state.stagedBookingCount} booking(s) from this checksheet have not reached " +
                                            "the Operations Dashboard yet. They are saved on this device.",
                                        style = MaterialTheme.typography.bodyMedium,
                                    )
                                    state.bookingDispatchMessage?.let {
                                        Text(text = it, style = MaterialTheme.typography.bodySmall)
                                    }
                                    Spacer(modifier = Modifier.height(Spacing.sm))
                                    PrimaryActionButton(
                                        text = "Send Pending Bookings",
                                        onClick = viewModel::sendPendingBookings,
                                        loading = state.isSendingPendingBookings,
                                        enabled = !state.isSendingPendingBookings,
                                        modifier = Modifier.fillMaxWidth(),
                                    )
                                }
                            }
                        }
                    }

                    // Combined Test Before + Test After PDF (Priority 7): only offered once this
                    // screen's own Test After checksheet actually exists and is read-only - see
                    // ChecksheetUiState.isCombinedPdfEligible. The existing single-checksheet PDF
                    // (ChecksheetDetailViewModel, reached from History) remains the only PDF action
                    // everywhere else, unchanged.
                    if (state.isCombinedPdfEligible) {
                        item(key = "combined-pdf-action") {
                            SecondaryActionButton(
                                text = if (state.isCombinedPdfBusy) "Preparing PDF…" else "View Combined TB + TA PDF",
                                onClick = { viewModel.viewCombinedPdf() },
                                enabled = !state.isCombinedPdfBusy,
                                modifier = Modifier.fillMaxWidth()
                            )
                        }
                    }

                    // Test Before vs Test After comparison (task brief item 6) - only ever shown
                    // for a TEST_AFTER checksheet, and only ever built from a fresh server read of
                    // Test Before (state.tbReferenceValues) crossed with this screen's own *live*
                    // Test After form state - never from a cached snapshot, and the Test After side
                    // is never overwritten by it.
                    if (state.workflowStageType == WorkflowStageType.TEST_AFTER) {
                        item(key = "tb-ta-comparison") {
                            TbTaComparisonSection(
                                isLoading = state.isLoadingComparison,
                                unavailableReason = state.comparisonUnavailableReason,
                                rows = buildTbTaComparisonRows(
                                    testBeforeValues = state.tbReferenceValues,
                                    testAfterValues = toComparisonValues(template.fields, formState.values)
                                )
                            )
                        }
                    }

                    pageSections.metadataGroups.forEachIndexed { groupIndex, group ->
                        item(key = "metadata-header-$groupIndex") {
                            FormSection(title = group.title, caption = "Optional")
                        }
                        items(group.fields, key = { it.id }) { field -> fieldCard(field) }
                    }

                    item(key = "checking-points-header") {
                        FormSection(
                            title = "Checking Points",
                            caption = if (state.totalPages > 1) {
                                "Page ${state.currentPage} of ${state.totalPages}"
                            } else {
                                null
                            },
                        )
                    }

                    items(currentPageFields, key = { it.id }) { field ->
                        if (FieldType.fromBackendValue(field.fieldType) == FieldType.GROUP) {
                            GroupComponent(
                                field = field,
                                allFields = template.fields,
                                values = formState.values,
                                errors = formState.errors,
                                modifiedFields = formState.modifiedFields,
                                onValueChange = { fieldId, newValue -> viewModel.onFieldValueChanged(fieldId, newValue) }
                            )
                        } else {
                            fieldCard(field)
                        }
                    }
                }
            }
        }
    }

    if (showSubmitConfirmDialog) {
        AlertDialog(
            onDismissRequest = { showSubmitConfirmDialog = false },
            title = { Text("Submit Checksheet") },
            text = { Text("Once submitted, this checksheet can no longer be edited.") },
            confirmButton = {
                TextButton(onClick = {
                    showSubmitConfirmDialog = false
                    viewModel.submitChecksheet()
                }) {
                    Text("Submit")
                }
            },
            dismissButton = {
                TextButton(onClick = { showSubmitConfirmDialog = false }) {
                    Text("Cancel")
                }
            }
        )
    }

    // Discard Draft is always explicit and always confirmed. It deletes ONLY this checksheet's
    // local row - it never deletes a backend DRAFT/REJECTED checksheet, never touches any other
    // draft, and leaves the technician free to fill a fresh form immediately.
    if (showDiscardDraftDialog) {
        AlertDialog(
            onDismissRequest = { showDiscardDraftDialog = false },
            title = { Text("Discard Draft") },
            text = {
                // Brief Part N: when the draft owns unsent bookings, the warning is STRONGER and
                // names the exact count, because discarding destroys defect records that exist
                // nowhere else. state.stagedBookingCount is read from Room, never guessed.
                Text(
                    if (state.stagedBookingCount > 0) {
                        "This draft has ${state.stagedBookingCount} unsent booking(s). " +
                            "Discarding the draft will also remove these unsent bookings, and they " +
                            "cannot be recovered.\n\n" +
                            "This removes the entries saved on this device for this checksheet. " +
                            "Nothing that has already been submitted is affected."
                    } else {
                        "This removes the entries saved on this device for this checksheet. " +
                            "Nothing that has already been submitted is affected."
                    }
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    showDiscardDraftDialog = false
                    viewModel.discardLocalDraft()
                }) {
                    Text("Discard")
                }
            },
            dismissButton = {
                TextButton(onClick = { showDiscardDraftDialog = false }) {
                    Text("Cancel")
                }
            }
        )
    }
}

/**
 * The checksheet context handed to the Booking destination. Every value is echoed from the
 * navigation arguments this screen was already opened with - nothing is re-resolved or invented,
 * and no identifier the client should not see is introduced.
 *
 * Note [equipmentId] is BL-DCMS's own equipment id, NOT a Loco Master `equipment_node_id` - the
 * booking target is chosen on the Booking screen from the Loco Master hierarchy.
 */
data class ChecksheetBookingArgs(
    val locomotiveId: Int?,
    val locomotiveNumber: String?,
    val shedVisitId: Int?,
    val scheduleFamily: String?,
    val scheduleVariant: String?,
    val workflowStageType: String?,
    val templateId: Int?,
    val sectionId: Int?,
    val equipmentId: Int?,
    /**
     * The owning local draft's composite key, passed verbatim rather than recomputed on the Booking
     * side. Recomputing it there from a subset of the nav args could differ by one component and
     * silently attach the technician's bookings to a draft that does not exist.
     */
    val draftKey: String?
)

/**
 * The header block of an existing checksheet: its status as an icon+label+color
 * [ChecksheetStatusChip], a "Read-only" notice when the backend's own editability rule says this
 * row can no longer be edited, and - for a REJECTED row - the [RejectionBanner] carrying the
 * reviewer's reason verbatim plus a "Continue Correction" affordance.
 *
 * Nothing here decides anything: [status], [rejectionReason] and [isReadOnly] all come straight
 * from [ChecksheetUiState] (whose `isReadOnly` is the existing
 * [com.checksheet.android.domain.workflow.ChecksheetStatus] rule - DRAFT/REJECTED editable,
 * everything else read-only).
 */
@Composable
private fun ChecksheetStatusHeader(
    status: String,
    rejectionReason: String?,
    isReadOnly: Boolean,
    onContinueCorrection: (() -> Unit)? = null,
) {
    Column(modifier = Modifier.fillMaxWidth()) {
        ChecksheetStatusChip(rawStatus = status)

        if (isReadOnly) {
            Spacer(modifier = Modifier.height(Spacing.sm))
            ReadOnlyNotice(
                reason = "Read-only - this checksheet has been submitted and can no longer be edited."
            )
        }

        if (status == "REJECTED" && !rejectionReason.isNullOrBlank()) {
            Spacer(modifier = Modifier.height(Spacing.sm))
            RejectionBanner(
                reason = rejectionReason,
                // Correcting reopens THIS checksheet - the workspace already handed this screen
                // the same backend row. No new checksheet is ever created.
                onContinueCorrection = onContinueCorrection,
            )
        }
    }
}

/**
 * The Test Before reference beside the Test After entry, laid out for a phone: one block per
 * checkpoint - the checkpoint name, then a muted, clearly-labelled read-only TEST BEFORE value,
 * then the TEST AFTER value the technician is currently entering below - stacked vertically rather
 * than squeezed into a three-column table.
 *
 * The Test After side shown here is a live *mirror* of the editable fields further down the screen
 * (via [com.checksheet.android.domain.workflow.toComparisonValues]); editing only ever happens in
 * those fields. A Test Before value is never written into, or pre-filled from, the Test After side -
 * see [com.checksheet.android.domain.workflow.buildTbTaComparisonRows], which this only renders.
 */
@Composable
private fun TbTaComparisonSection(
    isLoading: Boolean,
    unavailableReason: String?,
    rows: List<com.checksheet.android.domain.workflow.TbTaComparisonRow>
) {
    AppCard(
        modifier = Modifier.fillMaxWidth(),
        containerColor = MaterialTheme.colorScheme.surfaceContainer,
    ) {
        Column(modifier = Modifier.fillMaxWidth().padding(Spacing.md)) {
            FormSection(
                title = "Test Before reference",
                caption = "Read-only values recorded before the schedule. Test After is entered below.",
            )
            when {
                isLoading -> Text(
                    text = "Loading Test Before values\u2026",
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )

                unavailableReason != null -> Text(
                    text = unavailableReason,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )

                else -> Column(verticalArrangement = Arrangement.spacedBy(Spacing.sm)) {
                    rows.forEach { row ->
                        TbTaComparisonRowBlock(
                            checkpointLabel = row.checkpointLabel,
                            testBeforeValue = row.testBeforeValue,
                            testAfterValue = row.testAfterValue,
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun TbTaComparisonRowBlock(
    checkpointLabel: String,
    testBeforeValue: String?,
    testAfterValue: String?,
) {
    Column(modifier = Modifier.fillMaxWidth()) {
        Text(text = checkpointLabel, style = MaterialTheme.typography.titleSmall)
        Spacer(modifier = Modifier.height(Spacing.xs))

        // TEST BEFORE - reference only: muted surface, read-only icon, never an input.
        Surface(
            modifier = Modifier.fillMaxWidth(),
            shape = MaterialTheme.shapes.small,
            color = MaterialTheme.colorScheme.surfaceContainerHigh,
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(Spacing.sm),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    imageVector = Icons.Filled.Lock,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.size(16.dp),
                )
                Spacer(modifier = Modifier.size(Spacing.sm))
                Column(modifier = Modifier.weight(1f)) {
                    Text(
                        text = "TEST BEFORE",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        text = testBeforeValue?.ifBlank { "Not recorded" } ?: "Not recorded",
                        style = MaterialTheme.typography.bodyLarge,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        }

        Spacer(modifier = Modifier.height(Spacing.xs))

        // TEST AFTER - the active side. Its value is whatever the technician has entered in the
        // field below; it is never seeded from the Test Before value above.
        Surface(
            modifier = Modifier.fillMaxWidth(),
            shape = MaterialTheme.shapes.small,
            color = MaterialTheme.colorScheme.surface,
        ) {
            Column(modifier = Modifier.fillMaxWidth().padding(Spacing.sm)) {
                Text(
                    text = "TEST AFTER",
                    style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.primary,
                )
                Text(
                    text = testAfterValue?.ifBlank { "Not entered yet" } ?: "Not entered yet",
                    style = MaterialTheme.typography.bodyLarge,
                )
            }
        }
    }
}
