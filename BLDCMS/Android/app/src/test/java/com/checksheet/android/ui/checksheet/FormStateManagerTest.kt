package com.checksheet.android.ui.checksheet

import com.checksheet.android.data.model.TemplateField
import org.junit.Assert.assertEquals
import org.junit.Test

class FormStateManagerTest {

    private fun field(id: Int, defaultValue: String? = null) = TemplateField(
        id = id,
        templateId = 1,
        fieldKey = "field_$id",
        fieldLabel = "Field $id",
        fieldType = "TEXT",
        displayOrder = id,
        required = false,
        defaultValue = defaultValue,
        isActive = true
    )

    @Test
    fun `initializeWithValues seeds from existing stored values, not template defaults`() {
        val manager = FormStateManager()
        val fields = listOf(field(1, defaultValue = "template-default"), field(2))

        manager.initializeWithValues(fields, existingValues = mapOf(1 to "stored-value"))

        assertEquals("stored-value", manager.getValue(1))
        // Field 2 has no stored value and no template default - falls back to blank.
        assertEquals("", manager.getValue(2))
    }

    @Test
    fun `initializeWithValues falls back to template default when a field has no stored value`() {
        val manager = FormStateManager()
        val fields = listOf(field(1, defaultValue = "template-default"))

        manager.initializeWithValues(fields, existingValues = emptyMap())

        assertEquals("template-default", manager.getValue(1))
    }
}
