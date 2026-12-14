package com.checksheet.android.security

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * The Android client must NEVER carry an Operations-Dashboard-internal service-to-service API key.
 * Service-to-service auth (the `X-Internal-API-Key` header - see Operations Dashboard's
 * app/core/dependencies.require_internal_api_key) is strictly a server-to-server trust domain;
 * anything an APK ships is readable by anyone holding the APK.
 *
 * This scans the app's own Kotlin sources and Gradle/manifest configuration for that header name
 * and for any internal-key-looking BuildConfig/local.properties wiring. It is a guard rail, not a
 * proof of secrecy - but it fails loudly the moment someone tries to thread such a key through the
 * client.
 */
class NoInternalApiKeyInAndroidTest {

    private val forbiddenNeedles = listOf(
        "X-Internal-API-Key",
        "x-internal-api-key",
        "INTERNAL_API_KEY",
        "OPERATIONS_INTERNAL_API_KEY"
    )

    private fun moduleRoot(): File {
        // Unit tests run with the Gradle module directory (app/) as the working directory.
        var candidate = File(".").canonicalFile
        repeat(4) {
            if (File(candidate, "src/main/java").isDirectory) return candidate
            candidate = candidate.parentFile ?: return candidate
        }
        return File(".").canonicalFile
    }

    @Test
    fun `no Operations Dashboard internal API key is referenced anywhere in the Android client`() {
        val root = moduleRoot()
        val scanned = listOfNotNull(
            File(root, "src/main").takeIf { it.isDirectory },
            File(root, "build.gradle.kts").takeIf { it.isFile }
        )
        assertTrue("expected to find the app module's sources to scan", scanned.isNotEmpty())

        val offenders = scanned
            .flatMap { path -> if (path.isDirectory) path.walkTopDown().toList() else listOf(path) }
            .filter { it.isFile && it.extension in setOf("kt", "kts", "xml", "properties", "json") }
            .filter { file ->
                val text = file.readText()
                forbiddenNeedles.any { text.contains(it) }
            }
            .map { it.path }

        assertTrue("internal API key material referenced in: $offenders", offenders.isEmpty())
    }
}
