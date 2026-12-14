package com.checksheet.android.data.draft

import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The values_json column codec. Pure JVM - no Room/SQLite involved, so it runs in this project's
 * existing unit test source set.
 */
class ChecksheetDraftValuesCodecTest {

    // The same configuration di/NetworkModule.provideJson supplies at runtime.
    private val json = Json { ignoreUnknownKeys = true; coerceInputValues = true }

    @Test
    fun `values round-trip through the TEXT column`() {
        val values = mapOf(1 to "42", 2 to "note with, comma", 3 to "")
        assertEquals(values, ChecksheetDraftValuesCodec.decode(json, ChecksheetDraftValuesCodec.encode(json, values)))
    }

    @Test
    fun `an empty map round-trips`() {
        assertTrue(ChecksheetDraftValuesCodec.decode(json, ChecksheetDraftValuesCodec.encode(json, emptyMap())).isEmpty())
    }

    @Test
    fun `a corrupted row decodes to empty rather than throwing`() {
        assertTrue(ChecksheetDraftValuesCodec.decode(json, "not json at all").isEmpty())
    }

    @Test
    fun `a non-numeric field key is dropped rather than throwing`() {
        assertEquals(mapOf(1 to "ok"), ChecksheetDraftValuesCodec.decode(json, """{"1":"ok","x":"bad"}"""))
    }
}
