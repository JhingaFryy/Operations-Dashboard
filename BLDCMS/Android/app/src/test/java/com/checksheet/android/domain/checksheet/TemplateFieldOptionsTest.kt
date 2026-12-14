package com.checksheet.android.domain.checksheet

import com.checksheet.android.data.model.ChecksheetTemplate
import com.checksheet.android.data.model.TemplateField
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * M7-HR 3_PHASE points 18-18.3 are printed for every 3_PHASE locomotive but are real work only on a
 * WAP-5. Every model sees the row; only a WAP-5 is denied the "N/A" answer.
 */
class TemplateFieldOptionsTest {

    private fun field(options: String?, requiredFor: List<String>? = null) = TemplateField(
        id = 1, templateId = 1, fieldKey = "cp_18", fieldLabel = "Brake cylinder actuator",
        fieldType = "select", displayOrder = 18, required = true, options = options,
        isActive = true, requiredForLocoModels = requiredFor
    )

    private val restricted = field("OK, Not OK, N/A", listOf("WAP5"))

    @Test
    fun `a WAP-5 is not offered N A`() {
        for (spelling in listOf("WAP-5", "WAP5", "wap-5", " WAP5 ")) {
            assertEquals(listOf("OK", "Not OK"), TemplateFieldOptions.optionsFor(restricted, spelling))
            assertFalse(TemplateFieldOptions.isNotApplicableAllowed(restricted, spelling))
        }
    }

    @Test
    fun `every other 3-phase model keeps N A`() {
        for (model in listOf("WAP-7", "WAP7", "WAG9", "WAG9H", "WAG9HC")) {
            assertEquals(listOf("OK", "Not OK", "N/A"), TemplateFieldOptions.optionsFor(restricted, model))
            assertTrue(TemplateFieldOptions.isNotApplicableAllowed(restricted, model))
        }
    }

    @Test
    fun `an unknown model is offered everything and the server decides`() {
        for (model in listOf(null, "", "   ")) {
            assertEquals(listOf("OK", "Not OK", "N/A"), TemplateFieldOptions.optionsFor(restricted, model))
        }
    }

    @Test
    fun `an unrestricted field is never touched`() {
        val plain = field("Ensured, Not Ensured")
        for (model in listOf("WAP-5", "WAG9HC", null)) {
            assertEquals(listOf("Ensured", "Not Ensured"), TemplateFieldOptions.optionsFor(plain, model))
            assertTrue(TemplateFieldOptions.isNotApplicableAllowed(plain, model))
        }
    }

    @Test
    fun `a field with no options at all stays empty`() {
        assertEquals(emptyList<String>(), TemplateFieldOptions.optionsFor(field(null), "WAP-5"))
    }

    // =============================================== the template as it is answered for one loco ==

    private fun template(vararg fields: TemplateField) = ChecksheetTemplate(
        id = 1, templateCode = "MINSP-M7HR-3PH-PNEUMATIC", version = 1, equipmentId = null,
        sectionId = 12, technology = "3_PHASE", templateName = "Pneumatic", isActive = true,
        fields = fields.toList()
    )

    @Test
    fun `a WAP-5 form drops N A from the restricted rows only`() {
        val plain = field("Ensured, Not Ensured").copy(id = 2, fieldKey = "cp_02")
        val scoped = template(restricted, plain).withOptionsFor("WAP-5")

        assertEquals("OK, Not OK", scoped.fields.first { it.id == 1 }.options)
        assertEquals("Ensured, Not Ensured", scoped.fields.first { it.id == 2 }.options)
        // Nothing is hidden, reordered or otherwise altered.
        assertEquals(2, scoped.fields.size)
        assertEquals(listOf(1, 2), scoped.fields.map { it.id })
        assertEquals("Brake cylinder actuator", scoped.fields.first { it.id == 1 }.fieldLabel)
        assertTrue(scoped.fields.all { it.required })
    }

    @Test
    fun `every other model keeps the printed options and the template object itself`() {
        val original = template(restricted)
        for (model in listOf("WAP-7", "WAG9", "WAG9H", "WAG9HC")) {
            val scoped = original.withOptionsFor(model)
            assertEquals("OK, Not OK, N/A", scoped.fields.single().options)
            assertSame("nothing changed, so the same instance is returned", original, scoped)
        }
    }

    @Test
    fun `an unknown model changes nothing and does not crash`() {
        val original = template(restricted)
        for (model in listOf(null, "", "   ", "WAG12")) {
            val scoped = original.withOptionsFor(model)
            assertEquals("OK, Not OK, N/A", scoped.fields.single().options)
        }
    }

    @Test
    fun `a template with no model-ruled field is returned untouched`() {
        val original = template(field("Ensured, Not Ensured"), field(null).copy(id = 3, fieldType = "text"))
        for (model in listOf("WAP-5", "WAG9HC", null)) {
            assertSame(original, original.withOptionsFor(model))
        }
    }

    @Test
    fun `the checksheet route carries the locomotive model end to end`() {
        // The form can only scope options if the model actually reaches it: the checksheet route
        // declares the argument, both work queues put it on the query string, and the ViewModel
        // reads it under the same name.
        val main = java.io.File("src/main/java/com/checksheet/android/MainActivity.kt").readText()
        assertTrue(main.contains("&locomotiveType={locomotiveType}"))
        // Four places put the model on a query string: the two work-queue routes that already did
        // (Minor and Major, opened from Active Shed Locomotives), and the two checksheet-route
        // builders added here so the form itself receives it.
        assertEquals(4, Regex("""locomotiveType=\$\{URLEncoder\.encode\(it""").findAll(main).count())
        assertTrue(main.contains("""navArgument("locomotiveType")"""))
        val viewModel = java.io.File(
            "src/main/java/com/checksheet/android/ui/checksheet/ChecksheetViewModel.kt").readText()
        assertTrue(viewModel.contains("""savedStateHandle.get<String>("locomotiveType")"""))
        assertTrue(viewModel.contains(".withOptionsFor(locomotiveType)"))
    }

}
