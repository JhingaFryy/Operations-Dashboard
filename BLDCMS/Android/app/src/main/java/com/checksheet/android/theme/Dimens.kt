package com.checksheet.android.theme

import androidx.compose.ui.unit.dp

/** Module 31: one shared spacing scale so padding/gaps stay consistent across every screen
 * instead of each screen picking its own ad hoc dp values. */
object Spacing {
    val xs = 4.dp
    val sm = 8.dp
    val md = 16.dp
    val lg = 24.dp
    val xl = 32.dp
    val xxl = 48.dp
}

/** Minimum touch target size per Material 3 accessibility guidance - used for icon buttons and
 * any custom tappable row that doesn't already get this for free from a standard component. */
val MinTouchTarget = 48.dp

/**
 * Height for the app's primary/secondary action buttons (Login, Submit, Previous, Logout, ...).
 * Comfortably above [MinTouchTarget] because these are pressed on a shed floor, often with gloves.
 */
val ActionButtonHeight = 52.dp

/**
 * Reduced-emphasis alpha for content that is deliberately locked or read-only (a locked stage
 * card, a read-only checksheet's fields). Always paired with a lock/read-only icon and explanatory
 * text, so "you can't act on this" never rests on dimming (or colour) alone.
 */
const val DisabledContentAlpha = 0.55f
