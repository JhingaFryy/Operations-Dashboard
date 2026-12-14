package com.checksheet.android.ui.home

import com.checksheet.android.data.session.SettingsPreferences
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * The application's own one-time device-management consent dialog is gone.
 *
 * WHAT WAS REMOVED: an in-app AlertDialog shown once per device the first time a technician
 * reached Home after logging in. It gated nothing technically - it requested no Android runtime
 * permission, performed no initialization, and nothing server-side ever refused a request because
 * a device had not acknowledged it (`device_info.disclosure_acknowledged_at` is recorded and shown
 * in the admin CLI, never checked). Removing it therefore changes presentation only.
 *
 * WHAT WAS NOT TOUCHED: Android's own package-install warnings, Play Protect, Unknown Sources, the
 * POST_NOTIFICATIONS runtime permission prompt (HomeScreen, unchanged), TLS/network security,
 * authentication and JWT/session handling. The tests below pin the removal itself and the fact
 * that the permission prompt and the startup routing survive it.
 *
 * These are JVM source-level guards - this module has no Compose UI test harness (see
 * CheckpointLayoutTest for the same approach).
 */
class DeviceNoticeRemovalTest {

    private val moduleRoot: File = requireNotNull(
        generateSequence(File("").absoluteFile) { it.parentFile }
            .firstOrNull { File(it, "src/main/java/com/checksheet/android").isDirectory }
            ?: generateSequence(File("").absoluteFile) { it.parentFile }
                .firstOrNull { File(it, "app/src/main/java/com/checksheet/android").isDirectory }
                ?.let { File(it, "app") }
    ) { "could not locate the Android module sources" }

    private fun main(path: String) = File(moduleRoot, "src/main/java/com/checksheet/android/$path")

    private val mainSources: List<File> =
        File(moduleRoot, "src/main/java").walkTopDown().filter { it.extension == "kt" }.toList()

    // --- 1/5: the screen and its route are gone, with nothing left to reach -------------------

    @Test
    fun `the consent dialog composable no longer exists`() {
        assertFalse(
            "DeviceManagementNoticeDialog.kt must be deleted, not merely unreferenced",
            main("ui/components/DeviceManagementNoticeDialog.kt").exists(),
        )
    }

    @Test
    fun `nothing in the app references the consent dialog any more`() {
        val offenders = mainSources.filter { "DeviceManagementNotice" in it.readText() }
            .map { it.name }
        assertEquals("no dead reference to the removed dialog may remain", emptyList<String>(), offenders)
    }

    @Test
    fun `there is no consent route a user could navigate to`() {
        // It was never a NavHost destination, and it must not become one. The nav graph's
        // destinations are the only reachable screens.
        val navHost = main("../../../MainActivity.kt").takeIf { it.exists() }
            ?: File(moduleRoot, "src/main/java/com/checksheet/android/MainActivity.kt")
        val text = navHost.readText()
        assertFalse("consent must not appear as a navigation destination",
            Regex("""composable\(\s*"(consent|notice|warning|disclaimer)""").containsMatchIn(text))
    }

    // --- 4: no acceptance state is required or stored ------------------------------------------

    @Test
    fun `no acceptance preference is read, written or declared`() {
        val offenders = mainSources
            .filter { "deviceManagementNoticeSeen" in it.readText() || "device_management_notice_seen" in it.readText() }
            .map { it.name }
        assertEquals("the acceptance flag must be gone entirely", emptyList<String>(), offenders)
    }

    @Test
    fun `SettingsPreferences no longer exposes an acceptance flow`() {
        val methods = SettingsPreferences::class.java.methods.map { it.name }
        assertFalse("deviceManagementNoticeSeenFlow" in methods.joinToString())
        assertFalse("setDeviceManagementNoticeSeen" in methods.joinToString())
        // Theme preference - the other thing this class owns - is untouched.
        assertTrue("saveThemeMode" in methods.joinToString())
    }

    @Test
    fun `clearing app data still wipes every preference this app owns`() {
        // The acceptance key can still be on disk on a device upgrading from an older build.
        // clearAll() now clears the whole preference store rather than a hand-listed set, so a
        // key left behind by a removed feature is removed too.
        val text = main("data/session/SettingsPreferences.kt").readText()
        assertTrue("clearAll must clear the store wholesale", "preferences.clear()" in text)
    }

    @Test
    fun `the acknowledgement call is gone from the app's API surface`() {
        val offenders = mainSources.filter { "acknowledgeDeviceNotice" in it.readText() }.map { it.name }
        assertEquals(emptyList<String>(), offenders)
    }

    // --- 2/3/7: startup routing and authentication are untouched -------------------------------

    @Test
    fun `startup still routes by session state alone`() {
        val text = main("ui/splash/SplashViewModel.kt").readText()
        // A missing/blank token goes to login; a restored session goes to home. No consent branch.
        assertTrue("token.isNullOrBlank()" in text)
        assertTrue("shouldNavigateToLogin = true" in text)
        assertTrue("shouldNavigateToHome = true" in text)
        assertFalse("consent must not gate startup", "Consent" in text || "notice" in text.lowercase())
    }

    @Test
    fun `Home shows no blocking dialog before the technician can work`() {
        val text = main("ui/home/HomeScreen.kt").readText()
        assertFalse("AlertDialog(" in text)
    }

    @Test
    fun `no replacement confirmation dialog was added anywhere`() {
        // The brief: do not add another confirmation elsewhere. Only the pre-existing dialogs
        // remain, and none of them is a startup/consent gate.
        val offenders = mainSources
            .filter { f -> Regex("""I (Understand|Agree|Accept)""").containsMatchIn(f.readText()) }
            .map { it.name }
        assertEquals(emptyList<String>(), offenders)
    }

    // --- 6: Android's own security surfaces are untouched --------------------------------------

    @Test
    fun `the notification runtime permission is still requested exactly as before`() {
        val text = main("ui/home/HomeScreen.kt").readText()
        assertTrue("POST_NOTIFICATIONS" in text)
        assertTrue("rememberLauncherForActivityResult" in text)
        assertTrue("notificationPermissionLauncher.launch" in text)
    }

    @Test
    fun `the manifest still declares the same permissions`() {
        val manifest = File(moduleRoot, "src/main/AndroidManifest.xml").readText()
        for (permission in listOf("INTERNET", "POST_NOTIFICATIONS", "ACCESS_NETWORK_STATE")) {
            assertTrue("$permission must still be declared", permission in manifest)
        }
    }

    @Test
    fun `session and token handling are untouched by this change`() {
        val splash = main("ui/splash/SplashViewModel.kt").readText()
        assertTrue("a 401 still clears the session", "e.code() == 401" in splash)
        assertTrue("sessionRepository.clearSession()" in splash)
        // A non-401 still leaves a valid session alone rather than forcing re-login.
        assertTrue("showRetry = true" in splash)
    }
}
