package com.checksheet.android

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedContentTransitionScope
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.windowsizeclass.ExperimentalMaterial3WindowSizeClassApi
import androidx.compose.material3.windowsizeclass.calculateWindowSizeClass
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.checksheet.android.notification.SystemNotifier
import com.checksheet.android.theme.ChecksheetTheme
import com.checksheet.android.ui.components.ProvideWindowSizeClass
import com.checksheet.android.ui.booking.BookingScreen
import com.checksheet.android.ui.checksheet.ChecksheetScreen
import com.checksheet.android.ui.checksheetdetail.ChecksheetDetailScreen
import com.checksheet.android.ui.history.HistoryScreen
import com.checksheet.android.ui.home.HomeScreen
import com.checksheet.android.ui.login.LoginScreen
import com.checksheet.android.ui.majorschedule.MajorScheduleWorkspaceScreen
import com.checksheet.android.ui.minorschedule.MinorScheduleWorkspaceScreen
import com.checksheet.android.ui.notifications.NotificationEventsViewModel
import com.checksheet.android.ui.notifications.NotificationScreen
import com.checksheet.android.ui.profile.ProfileScreen
import com.checksheet.android.ui.schedule.ScheduleSelectionScreen
import com.checksheet.android.ui.session.SessionWatcherViewModel
import com.checksheet.android.ui.settings.SettingsScreen
import com.checksheet.android.ui.splash.SplashScreen
import dagger.hilt.android.AndroidEntryPoint
import java.net.URLDecoder
import java.net.URLEncoder
import java.nio.charset.StandardCharsets

@AndroidEntryPoint
class MainActivity : ComponentActivity() {

    // Set by a tapped system notification (see SystemNotifier) - read reactively from
    // ChecksheetNavHost to navigate to Notifications once the app has an authenticated screen to
    // push it on top of. androidx.compose.runtime's `by` delegate works on any Kotlin property,
    // not just inside @Composable functions, and reading it from setContent{}'s composition below
    // is what makes changes here trigger recomposition.
    private var openNotificationsRequested by mutableStateOf(false)

    @OptIn(ExperimentalMaterial3WindowSizeClassApi::class)
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleNotificationIntent(intent)
        setContent {
            val windowSizeClass = calculateWindowSizeClass(this)
            ChecksheetTheme {
                ProvideWindowSizeClass(windowSizeClass) {
                    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                        ChecksheetNavHost(
                            openNotificationsRequested = openNotificationsRequested,
                            onOpenNotificationsHandled = { openNotificationsRequested = false }
                        )
                    }
                }
            }
        }
    }

    // singleTop launch mode (see AndroidManifest.xml) routes a tapped notification here instead of
    // spawning a second Activity instance, while the app is already running.
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleNotificationIntent(intent)
    }

    private fun handleNotificationIntent(intent: Intent?) {
        if (intent?.getBooleanExtra(SystemNotifier.EXTRA_OPEN_NOTIFICATIONS, false) == true) {
            openNotificationsRequested = true
        }
    }
}

private val PRE_AUTH_ROUTE_PREFIXES = listOf("splash", "login")

// Module 31: subtle, fast (220ms) fade + short slide - a screen transition that reads as
// "responsive" rather than something the user consciously watches happen.
private const val NAV_ANIM_DURATION_MS = 220
private val NavEnterTransition: AnimatedContentTransitionScope<androidx.navigation.NavBackStackEntry>.() -> androidx.compose.animation.EnterTransition =
    { fadeIn(tween(NAV_ANIM_DURATION_MS)) + slideInHorizontally(tween(NAV_ANIM_DURATION_MS)) { fullWidth -> fullWidth / 8 } }
private val NavExitTransition: AnimatedContentTransitionScope<androidx.navigation.NavBackStackEntry>.() -> androidx.compose.animation.ExitTransition =
    { fadeOut(tween(NAV_ANIM_DURATION_MS)) }
private val NavPopEnterTransition: AnimatedContentTransitionScope<androidx.navigation.NavBackStackEntry>.() -> androidx.compose.animation.EnterTransition =
    { fadeIn(tween(NAV_ANIM_DURATION_MS)) }
private val NavPopExitTransition: AnimatedContentTransitionScope<androidx.navigation.NavBackStackEntry>.() -> androidx.compose.animation.ExitTransition =
    { fadeOut(tween(NAV_ANIM_DURATION_MS)) + slideOutHorizontally(tween(NAV_ANIM_DURATION_MS)) { fullWidth -> fullWidth / 8 } }

@Composable
fun ChecksheetNavHost(
    openNotificationsRequested: Boolean = false,
    onOpenNotificationsHandled: () -> Unit = {}
) {
    val navController = rememberNavController()
    val sessionWatcherViewModel: SessionWatcherViewModel = hiltViewModel()
    val hasValidSession by sessionWatcherViewModel.hasValidSession.collectAsStateWithLifecycle()
    val currentBackStackEntry by navController.currentBackStackEntryAsState()

    // A 401 anywhere in the app clears the stored session (see AuthInterceptor); this bounces the
    // user back to Login from wherever they are, rather than leaving them stuck on a screen that
    // can no longer load data. Pre-auth screens handle their own token checks and are excluded so
    // this never fights with Splash's own navigation or a Login/OTP attempt's own error handling.
    LaunchedEffect(hasValidSession, currentBackStackEntry) {
        val currentRoute = currentBackStackEntry?.destination?.route
        val isPreAuthRoute = currentRoute == null ||
            PRE_AUTH_ROUTE_PREFIXES.any { currentRoute.startsWith(it) }
        if (!hasValidSession && !isPreAuthRoute) {
            navController.navigate("login") {
                popUpTo("splash") { inclusive = true }
                launchSingleTop = true
            }
        }
    }

    // Tapping a system notification (Module 26) before the app has settled on an authenticated
    // screen (e.g. a cold start still sitting on Splash) must wait - navigating straight there
    // could get silently wiped out by Splash's own popUpTo("splash") once it finishes. Once the
    // user is anywhere past pre-auth, this fires and pushes Notifications on top of wherever they
    // currently are - matching what tapping a system notification is expected to do.
    LaunchedEffect(openNotificationsRequested, currentBackStackEntry) {
        val currentRoute = currentBackStackEntry?.destination?.route
        val isPreAuthRoute = currentRoute == null ||
            PRE_AUTH_ROUTE_PREFIXES.any { currentRoute.startsWith(it) }
        if (openNotificationsRequested && !isPreAuthRoute && currentRoute != "notifications") {
            navController.navigate("notifications") { launchSingleTop = true }
            onOpenNotificationsHandled()
        }
    }

    // A single app-wide SnackbarHost (rather than one per screen) so a new-notification Snackbar
    // (Module 26) can show up regardless of which screen the user is currently on - several of
    // those screens (History, Fill Checksheet, Profile, Settings) are off-limits to modify for
    // this module, so this is the only place such a cross-screen Snackbar can be wired in. No
    // topBar/bottomBar is set here, so this Scaffold only contributes the floating snackbar slot
    // and doesn't affect any individual screen's own layout underneath it.
    val notificationEventsViewModel: NotificationEventsViewModel = hiltViewModel()
    val snackbarHostState = remember { SnackbarHostState() }
    LaunchedEffect(Unit) {
        notificationEventsViewModel.newNotificationEvents.collect { notification ->
            snackbarHostState.showSnackbar(message = "${notification.title}: ${notification.message}")
        }
    }

    Scaffold(
        snackbarHost = { SnackbarHost(snackbarHostState) }
    ) { innerPadding ->
        NavHost(
            navController = navController,
            startDestination = "splash",
            modifier = Modifier.padding(innerPadding),
            enterTransition = NavEnterTransition,
            exitTransition = NavExitTransition,
            popEnterTransition = NavPopEnterTransition,
            popExitTransition = NavPopExitTransition
        ) {
            composable("splash") {
                SplashScreen(
                    onNavigateToLogin = {
                        navController.navigate("login") {
                            popUpTo("splash") { inclusive = true }
                            launchSingleTop = true
                        }
                    },
                    onNavigateToHome = {
                        navController.navigate("home") {
                            popUpTo("splash") { inclusive = true }
                            launchSingleTop = true
                        }
                    }
                )
            }
            composable("login") {
                LoginScreen(onLoginSuccess = {
                    navController.navigate("home") {
                        popUpTo("login") { inclusive = false }
                        launchSingleTop = true
                    }
                })
            }
            composable("home") {
                HomeScreen(
                    onNavigateToProfile = {
                        navController.navigate("profile")
                    },
                    onNavigateToFilledChecksheets = {
                        navController.navigate("history")
                    },
                    onNavigateToNotifications = {
                        navController.navigate("notifications")
                    },
                    onNavigateToSettings = {
                        navController.navigate("settings")
                    },
                    onNavigateToScheduleSelection = {
                        navController.navigate("schedule-selection")
                    }
                )
            }
            composable("settings") {
                SettingsScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    },
                    onLogout = {
                        navController.navigate("login") {
                            popUpTo("splash") { inclusive = true }
                            launchSingleTop = true
                        }
                    }
                )
            }
            composable("profile") {
                ProfileScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    },
                    onLogout = {
                        navController.navigate("login") {
                            popUpTo("splash") { inclusive = true }
                            launchSingleTop = true
                        }
                    }
                )
            }
            composable(
                // The old manual "Fill Checksheet" chooser (loco number entry -> equipment ->
                // work type -> template) that used to navigate here from "fill-checksheet" has
                // been removed (task brief item 12: that route was unreachable from anywhere in
                // the nav graph - Home's single checksheet tile has led to "schedule-selection"
                // since the shed-visit-driven redesign - and its screen/ViewModel/UiState were
                // deleted). shedVisitId/scheduleFamily/scheduleVariant/workflowStageType/
                // checksheetId are optional query-style args supplied only by
                // MinorScheduleWorkspaceScreen's onOpenChecksheet (below).
                route = "checksheet/{templateId}/{locomotiveId}/{sectionId}/{workType}" +
                    "?equipmentId={equipmentId}&tmNumber={tmNumber}&maintenanceType={maintenanceType}" +
                    "&checksheetId={checksheetId}&shedVisitId={shedVisitId}&scheduleFamily={scheduleFamily}" +
                    "&scheduleVariant={scheduleVariant}&workflowStageType={workflowStageType}" +
                    "&locomotiveType={locomotiveType}",
                arguments = listOf(
                    navArgument("equipmentId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("tmNumber") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("maintenanceType") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("checksheetId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("shedVisitId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("scheduleFamily") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("scheduleVariant") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("workflowStageType") { type = NavType.StringType; nullable = true; defaultValue = null },
                    // The visit locomotive's model, carried from the work queue that already knows
                    // it. The form uses it only to scope answer options that the server marks as
                    // model-specific; the server remains authoritative.
                    navArgument("locomotiveType") { type = NavType.StringType; nullable = true; defaultValue = null }
                )
            ) {
                ChecksheetScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    },
                    onSubmitSuccess = {
                        navController.popBackStack(route = "home", inclusive = false)
                    },
                    // Add Booking is a Compose destination in this same single-Activity NavHost -
                    // not a new Activity - so the checksheet stays on the back stack underneath and
                    // Cancel/Save simply pops back onto the exact same checksheet entry. If that
                    // entry is destroyed while Booking is in front, the checksheet's local draft
                    // (written before this navigate) restores the form on the way back.
                    onAddBooking = { args ->
                        val query = listOfNotNull(
                            args.locomotiveId?.let { "locomotiveId=$it" },
                            args.locomotiveNumber?.let {
                                "locomotiveNumber=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            },
                            args.shedVisitId?.let { "shedVisitId=$it" },
                            args.scheduleFamily?.let { "scheduleFamily=$it" },
                            args.scheduleVariant?.let { "scheduleVariant=$it" },
                            args.workflowStageType?.let { "workflowStageType=$it" },
                            args.templateId?.let { "templateId=$it" },
                            args.sectionId?.let { "sectionId=$it" },
                            args.equipmentId?.let { "equipmentId=$it" },
                            // The draft key is a composite string containing '=' and '|', so it is
                            // URL-encoded here and decoded by the nav framework on the other side.
                            args.draftKey?.let {
                                "draftKey=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            }
                        ).joinToString("&")
                        navController.navigate(if (query.isEmpty()) "booking" else "booking?$query")
                    }
                )
            }
            composable(
                route = "booking?locomotiveId={locomotiveId}&locomotiveNumber={locomotiveNumber}" +
                    "&shedVisitId={shedVisitId}&scheduleFamily={scheduleFamily}" +
                    "&scheduleVariant={scheduleVariant}" +
                    "&workflowStageType={workflowStageType}&templateId={templateId}" +
                    "&sectionId={sectionId}&equipmentId={equipmentId}&draftKey={draftKey}",
                arguments = listOf(
                    navArgument("locomotiveId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("locomotiveNumber") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("shedVisitId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("scheduleFamily") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("scheduleVariant") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("workflowStageType") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("templateId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("sectionId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("equipmentId") { type = NavType.StringType; nullable = true; defaultValue = null },
                    // The owning local checksheet draft's composite key - the FK-ish link that ties
                    // every staged booking to the exact draft the technician is filling.
                    navArgument("draftKey") { type = NavType.StringType; nullable = true; defaultValue = null }
                )
            ) {
                BookingScreen(
                    // Both Save and Cancel end here: a plain pop back onto the checksheet entry
                    // that is still on the stack. Nothing is auto-submitted, no checksheet is
                    // created, and the selected template/locomotive/stage is never changed.
                    onNavigateBack = { navController.popBackStack() }
                )
            }
            composable("schedule-selection") {
                ScheduleSelectionScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    },
                    onOpenMinorSchedule = { args ->
                        // Active Shed Locomotives is the single entry point into the checksheet
                        // work-queue screen below - every path/query arg here comes straight from
                        // the selected GET /shed-visits/active row (via
                        // ScheduleSelectionViewModel.onVisitSelected), never fabricated.
                        // technology/scheduleVariant are optional query args (not required path
                        // segments) since the work-queue endpoint derives both server-side and a
                        // visit missing either (e.g. MAJOR, which has no IA/IB/IC variant) must
                        // still be selectable - see MinorScheduleNavArgs.
                        val base = "minor-schedule/${args.locomotiveId}/${args.shedVisitId}"
                        val query = listOfNotNull(
                            "locomotiveNumber=${URLEncoder.encode(args.locomotiveNumber, StandardCharsets.UTF_8.toString())}",
                            args.locomotiveType?.let {
                                "locomotiveType=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            },
                            args.technology?.let {
                                "technology=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            },
                            args.scheduleVariant?.let {
                                "scheduleVariant=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            }
                        ).joinToString("&")
                        navController.navigate("$base?$query")
                    },
                    onOpenMajorSchedule = { args ->
                        // Family dispatch (task brief item 2): a MAJOR active shed visit navigates
                        // to a completely separate destination ("major-schedule/...", below) -
                        // never "minor-schedule/...". Same argument shape/sourcing as Minor's own
                        // branch above - everything comes from the selected GET /shed-visits/active
                        // row, nothing fabricated.
                        val base = "major-schedule/${args.locomotiveId}/${args.shedVisitId}"
                        val query = listOfNotNull(
                            "locomotiveNumber=${URLEncoder.encode(args.locomotiveNumber, StandardCharsets.UTF_8.toString())}",
                            args.locomotiveType?.let {
                                "locomotiveType=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            },
                            args.technology?.let {
                                "technology=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            },
                            args.scheduleVariant?.let {
                                "scheduleVariant=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            }
                        ).joinToString("&")
                        navController.navigate("$base?$query")
                    }
                )
            }
            composable(
                // Checksheet work-queue screen (task brief). Reached exclusively from Active Shed
                // Locomotives (ScheduleSelectionScreen) above, via GET /shed-visits/active - the
                // human-authenticated source of "which locomotives are active in shed". This screen
                // itself then calls GET /shed-visits/{shedVisitId}/checksheet-work (see
                // MinorScheduleViewModel) and renders exactly what the server returns.
                route = "minor-schedule/{locomotiveId}/{shedVisitId}" +
                    "?locomotiveNumber={locomotiveNumber}&locomotiveType={locomotiveType}" +
                    "&technology={technology}&scheduleVariant={scheduleVariant}",
                arguments = listOf(
                    navArgument("locomotiveNumber") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("locomotiveType") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("technology") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("scheduleVariant") { type = NavType.StringType; nullable = true; defaultValue = null }
                )
            ) { backStackEntry ->
                val args = backStackEntry.arguments
                val locomotiveId = args?.getString("locomotiveId")
                val shedVisitId = args?.getString("shedVisitId")
                // Only ever used to build the reused checksheet-fill route below when the server's
                // work queue actually returned an openable item - see the comment on that route's
                // scheduleFamily query arg further down.
                val scheduleFamily = com.checksheet.android.domain.workflow.ScheduleFamily.MINOR
                val scheduleVariant = args?.getString("scheduleVariant")
                val locomotiveType = args?.getString("locomotiveType")
                MinorScheduleWorkspaceScreen(
                    onNavigateBack = { navController.popBackStack() },
                    onOpenChecksheet = { item ->
                        // Defensive: a work item whose applicability row carried no section_id is
                        // already rendered as LOCKED (see MinorScheduleWorkflow.
                        // MISSING_SECTION_REASON) and therefore has no onClick, so this callback
                        // cannot be reached with a null sectionId. The guard exists so the route
                        // string can never be built with a literal "null" path segment even if
                        // that tap-gating were ever changed.
                        val itemSectionId = item.sectionId ?: return@MinorScheduleWorkspaceScreen
                        // work_type (task brief: an existing, unrelated, free-text required field -
                        // see the audit report) is populated with the schedule variant (IA/IB/IC)
                        // for a Minor Schedule checksheet, since IOH/TOH (the generic flow's own
                        // work_type vocabulary) is major-schedule terminology that does not apply
                        // here and the backend places no other constraint on this field's contents.
                        val base = "checksheet/${item.templateId}/$locomotiveId/$itemSectionId/${scheduleVariant ?: scheduleFamily}"
                        val query = listOfNotNull(
                            item.equipmentId?.let { "equipmentId=$it" },
                            item.existingChecksheetId?.let { "checksheetId=$it" },
                            shedVisitId?.let { "shedVisitId=$it" },
                            "scheduleFamily=$scheduleFamily",
                            scheduleVariant?.let { "scheduleVariant=$it" },
                            "workflowStageType=${item.workflowStageType}",
                            locomotiveType?.let {
                                "locomotiveType=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            }
                        ).joinToString("&")
                        navController.navigate("$base?$query")
                    }
                )
            }
            composable(
                // MAJOR (IOH/TOH) checksheet work queue - the family-dispatch counterpart to
                // "minor-schedule/..." above (task brief item 2). Reached exclusively from Active
                // Shed Locomotives when the selected visit's own schedule_family is MAJOR (see
                // ScheduleSelectionViewModel.onVisitSelected). Calls the SAME GET
                // /shed-visits/{shedVisitId}/checksheet-work endpoint as Minor, discriminated by the
                // response's own major_status (see MajorScheduleViewModel) - never routed through
                // MinorScheduleWorkflow, never given fake TB/SI/TA stages.
                route = "major-schedule/{locomotiveId}/{shedVisitId}" +
                    "?locomotiveNumber={locomotiveNumber}&locomotiveType={locomotiveType}" +
                    "&technology={technology}&scheduleVariant={scheduleVariant}",
                arguments = listOf(
                    navArgument("locomotiveNumber") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("locomotiveType") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("technology") { type = NavType.StringType; nullable = true; defaultValue = null },
                    navArgument("scheduleVariant") { type = NavType.StringType; nullable = true; defaultValue = null }
                )
            ) { backStackEntry ->
                val args = backStackEntry.arguments
                val locomotiveId = args?.getString("locomotiveId")
                val shedVisitId = args?.getString("shedVisitId")
                val scheduleFamily = com.checksheet.android.domain.workflow.ScheduleFamily.MAJOR
                val locomotiveType = args?.getString("locomotiveType")
                MajorScheduleWorkspaceScreen(
                    onNavigateBack = { navController.popBackStack() },
                    onOpenChecksheet = { selection ->
                        // Defensive, mirroring Minor's own guard: a selection can never actually
                        // reach here with a null sectionId (MajorScheduleUiState.sectionId comes
                        // straight from the response's required section_id field), but the route
                        // requires a real path segment, so this never builds one with a literal
                        // "null" section.
                        val itemSectionId = selection.sectionId ?: return@MajorScheduleWorkspaceScreen
                        // work_type (an existing, unrelated, free-text required backend field - see
                        // MinorScheduleWorkspaceScreen's own comment on the same field) is populated
                        // with the schedule variant (IOH/TOH) here - task brief item 8: displayed and
                        // sent as IOH/TOH, never "MAJOR IOH".
                        val workType = selection.scheduleVariant ?: scheduleFamily
                        val base = "checksheet/${selection.templateId}/$locomotiveId/$itemSectionId/$workType"
                        val query = listOfNotNull(
                            selection.equipmentId?.let { "equipmentId=$it" },
                            selection.maintenanceType?.let {
                                "maintenanceType=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            },
                            selection.existingChecksheetId?.let { "checksheetId=$it" },
                            shedVisitId?.let { "shedVisitId=$it" },
                            "scheduleFamily=$scheduleFamily",
                            selection.scheduleVariant?.let { "scheduleVariant=$it" },
                            locomotiveType?.let {
                                "locomotiveType=${URLEncoder.encode(it, StandardCharsets.UTF_8.toString())}"
                            }
                        ).joinToString("&")
                        navController.navigate("$base?$query")
                    }
                )
            }
            composable("history") {
                HistoryScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    },
                    onOpenChecksheet = { checksheetId ->
                        navController.navigate("checksheet-detail/$checksheetId")
                    }
                )
            }
            composable("checksheet-detail/{checksheetId}") {
                ChecksheetDetailScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    }
                )
            }
            composable("notifications") {
                NotificationScreen(
                    onNavigateBack = {
                        navController.popBackStack()
                    },
                    onOpenChecksheet = { checksheetId ->
                        navController.navigate("checksheet-detail/$checksheetId")
                    }
                )
            }
        }
    }
}
