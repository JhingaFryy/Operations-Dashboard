package com.checksheet.android.data.draft

import kotlinx.serialization.builtins.MapSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json

/**
 * Encodes/decodes a checksheet form's `field_id -> value` map for the `values_json` TEXT column,
 * using the same kotlinx.serialization [Json] instance the network layer already uses
 * (di/NetworkModule.provideJson) so encoding behaviour stays consistent across the app.
 *
 * JSON object keys are strings, so the Int field ids are serialized as their decimal string form
 * and parsed back with toIntOrNull; an unparseable key is dropped rather than throwing, so a
 * corrupted row can never make the checksheet screen unopenable.
 */
object ChecksheetDraftValuesCodec {

    private val serializer = MapSerializer(String.serializer(), String.serializer())

    fun encode(json: Json, values: Map<Int, String>): String =
        json.encodeToString(serializer, values.mapKeys { it.key.toString() })

    fun decode(json: Json, valuesJson: String): Map<Int, String> =
        try {
            json.decodeFromString(serializer, valuesJson)
                .mapNotNull { (key, value) -> key.toIntOrNull()?.let { it to value } }
                .toMap()
        } catch (e: Exception) {
            emptyMap()
        }
}
