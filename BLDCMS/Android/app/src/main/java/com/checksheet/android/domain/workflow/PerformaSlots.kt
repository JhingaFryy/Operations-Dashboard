package com.checksheet.android.domain.workflow

/**
 * Alternative performas of ONE physical slot, presented as one work-list row.
 *
 * The server returns one inspection item per performa until one of them has a checksheet (see
 * backend checksheet_work_service): with the common Pantograph source that is seven items for
 * "Pantograph PT-1" and seven for "Pantograph PT-2". Listing them as fourteen rows would suggest
 * fourteen jobs; the requirement is the PHYSICAL SLOT. This groups them back into one entry per
 * slot and decides which type, if any, the slot is already committed to:
 *
 *  - [SlotSelection.ServerFixed] - a checksheet exists on the server (draft, submitted, rejected...).
 *    The type is fixed: the server offers only that performa and refuses a second one for the slot.
 *    No type change is ever offered.
 *  - [SlotSelection.LocalDraft] - no server checksheet yet, but this technician has unsent answers
 *    on this device for one of the performas. Reopening resumes that type; choosing another type
 *    requires the explicit "Discard draft and change type" action.
 *  - [SlotSelection.None] - nothing started: tapping the slot asks "Select Pantograph Type" first.
 *
 * Grouping is keyed on the slot's equipment id alone, so PT-1 and PT-2 are always two entries and
 * a choice on one can never select, satisfy or change the other. Pure function - no Android types,
 * unit-testable on the JVM.
 */
sealed interface InspectionEntry {
    data class Single(val item: MinorScheduleWorkItem) : InspectionEntry

    data class PerformaSlot(
        val slotId: Int,
        val label: String,
        val options: List<MinorScheduleWorkItem>,
        val selection: SlotSelection,
    ) : InspectionEntry {
        /** The item a tap opens directly, or null when the type must be chosen first. */
        val selectedItem: MinorScheduleWorkItem?
            get() = when (selection) {
                is SlotSelection.ServerFixed -> selection.item
                is SlotSelection.LocalDraft -> selection.item
                SlotSelection.None -> null
            }

        /** Only an unsent LOCAL draft may be discarded to choose another type. */
        val canChangeType: Boolean get() = selection is SlotSelection.LocalDraft

        val state: WorkItemState get() = selectedItem?.state ?: options.first().state

        val templateIds: Set<Int> get() = options.map { it.templateId }.toSet()
    }
}

sealed interface SlotSelection {
    data object None : SlotSelection
    data class LocalDraft(val item: MinorScheduleWorkItem) : SlotSelection
    data class ServerFixed(val item: MinorScheduleWorkItem) : SlotSelection
}

/** True for an item that is one of several alternative performas of a physical slot. */
val MinorScheduleWorkItem.isPerformaAlternative: Boolean
    get() = minorInspectionEquipmentId != null && performaVariant != null

/**
 * Groups alternative-performa items into one [InspectionEntry.PerformaSlot] per equipment id, at
 * the position of the slot's first item; every other item stays a [InspectionEntry.Single] in the
 * server's order. [hasLocalDraft] answers "does this technician have unsent answers for this
 * template on this visit".
 */
fun groupInspectionItems(
    items: List<MinorScheduleWorkItem>,
    hasLocalDraft: (templateId: Int) -> Boolean,
): List<InspectionEntry> {
    val slots = items.filter { it.isPerformaAlternative }.groupBy { it.minorInspectionEquipmentId!! }
    val emitted = mutableSetOf<Int>()
    val out = mutableListOf<InspectionEntry>()
    for (item in items) {
        if (!item.isPerformaAlternative) {
            out += InspectionEntry.Single(item)
            continue
        }
        val slotId = item.minorInspectionEquipmentId!!
        if (!emitted.add(slotId)) continue
        val options = slots.getValue(slotId)
        val serverItem = options.firstOrNull { it.existingChecksheetId != null }
        // More than one drafted type can only come from a device that predates this screen; the
        // first (server order) is resumed, and the explicit discard action clears every one of them.
        val drafted = options.firstOrNull { hasLocalDraft(it.templateId) }
        val selection = when {
            serverItem != null -> SlotSelection.ServerFixed(serverItem)
            drafted != null -> SlotSelection.LocalDraft(drafted)
            else -> SlotSelection.None
        }
        out += InspectionEntry.PerformaSlot(
            slotId = slotId,
            label = item.slotLabel ?: item.templateName,
            options = options,
            selection = selection,
        )
    }
    return out
}

/** Dialog title for a slot's type selector. */
fun typeSelectorTitle(slotLabel: String): String =
    if (slotLabel.contains("Pantograph", ignoreCase = true)) "Select Pantograph Type" else "Select Type"
