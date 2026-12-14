package com.checksheet.android.renderer

import com.checksheet.android.data.model.TemplateField
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * One checkpoint per row - the parts CheckpointLayoutTest does not already pin.
 *
 * That test covers the layout decision itself (how many checkpoints share a row, in what order,
 * for every checksheet family). This one covers what the brief additionally asks for: that the
 * vertical layout is keyed by FIELD IDENTITY rather than list position - so an answer cannot be
 * attached to, or swapped with, the wrong checkpoint - that every field type still reaches its own
 * component, that a group cannot enter a multi-column mode by any route, and that nothing in the
 * rendering path is specific to a section or template.
 *
 * JVM source-level guards; this module has no Compose UI test harness.
 */
class CheckpointRowStateSafetyTest {

    private val moduleRoot: File = requireNotNull(
        generateSequence(File("").absoluteFile) { it.parentFile }
            .firstOrNull { File(it, "src/main/java/com/checksheet/android/renderer").isDirectory }
            ?: generateSequence(File("").absoluteFile) { it.parentFile }
                .firstOrNull { File(it, "app/src/main/java/com/checksheet/android/renderer").isDirectory }
                ?.let { File(it, "app") }
    ) { "could not locate the Android module sources" }

    private fun source(path: String) = File(moduleRoot, "src/main/java/com/checksheet/android/$path").readText()

    private val renderingSources: List<File> = listOf("renderer", "ui/checksheet")
        .map { File(moduleRoot, "src/main/java/com/checksheet/android/$it") }
        .flatMap { it.walkTopDown().filter { f -> f.extension == "kt" } }

    private fun field(id: Int, label: String, type: String = "TEXT", order: Int = id, parent: Int? = null) =
        TemplateField(
            id = id, templateId = 1, fieldKey = "f$id", fieldLabel = label, fieldType = type,
            displayOrder = order, required = false, isActive = true, parentFieldId = parent,
        )

    private val group = field(1, "Electrical Checks", type = "GROUP")

    // --- a five-child group, and every child rendered exactly once -----------------------------

    @Test
    fun `a group with five children renders five separate rows, each exactly once`() {
        val fields = listOf(group) + (1..5).map { field(10 + it, "Checkpoint $it", parent = 1, order = it) }

        val checkpoints = groupLayoutFor(group, fields).checkpoints

        assertEquals(5, checkpoints.size)
        assertEquals(listOf(11, 12, 13, 14, 15), checkpoints.map { it.id })
        assertEquals("no checkpoint may be rendered twice", 5, checkpoints.map { it.id }.toSet().size)
    }

    @Test
    fun `the group heading is rendered once, by its own section, never as a child of itself`() {
        val fields = listOf(group, field(10, "Checkpoint 1", parent = 1))

        val layout = groupLayoutFor(group, fields)

        assertFalse("a group is never its own checkpoint", layout.checkpoints.any { it.id == group.id })
        assertFalse("a group is never its own sub-group", layout.subGroups.any { it.id == group.id })
    }

    // --- state safety: identity, not position --------------------------------------------------

    @Test
    fun `answers are addressed by field id, never by list index`() {
        // GroupComponent reads values[child.id] and reports onValueChange(child.id, ...). If it
        // indexed the list instead, reordering or filtering a row would silently move an answer
        // onto the neighbouring checkpoint.
        val text = source("renderer/components/GroupComponent.kt")
        assertTrue("values must be looked up by field id", "values[child.id]" in text)
        assertTrue("changes must be reported by field id", "onValueChange(child.id," in text)
        assertTrue("errors must be looked up by field id", "errors[child.id]" in text)
        assertFalse("no positional indexing of the checkpoint list",
            Regex("""checkpoints\[\s*(i|index|idx)\s*\]""").containsMatchIn(text))
        assertFalse("no forEachIndexed over checkpoints", "layout.checkpoints.forEachIndexed" in text)
    }

    @Test
    fun `lazy list items are keyed by field id so recomposition cannot swap rows`() {
        val text = source("ui/checksheet/ChecksheetScreen.kt")
        assertTrue("checkpoint items must be keyed by id", "key = { it.id }" in text)
        assertFalse("items must not be keyed by index",
            Regex("""key\s*=\s*\{\s*(index|i)\s*(->|,)""").containsMatchIn(text))
    }

    @Test
    fun `collapse state is remembered per field id, not per position`() {
        val text = source("renderer/components/GroupComponent.kt")
        assertTrue("rememberSaveable(field.id)" in text)
    }

    @Test
    fun `the draft stores answers in a field-id keyed map`() {
        // Draft save/restore therefore survives any layout change: nothing about a draft records
        // where on screen a checkpoint appeared.
        assertTrue("val values: Map<Int, String>" in source("domain/draft/LocalChecksheetDraft.kt"))
    }

    @Test
    fun `a value change for an unknown field is refused rather than applied positionally`() {
        val text = source("ui/checksheet/ChecksheetViewModel.kt")
        assertTrue("template?.fields?.none { it.id == fieldId }" in text)
    }

    // --- every field type still reaches its own component ---------------------------------------

    @Test
    fun `dropdown, text and the other supported types all resolve to a component`() {
        // Registry-driven: the vertical layout does not change which component a type gets.
        for (type in listOf("select", "radio", "text", "textarea", "number", "date", "boolean")) {
            val resolved = FieldType.fromBackendValue(type)
            assertTrue(
                "$type must resolve to a renderable component",
                FieldRendererRegistry.resolve(resolved) != null,
            )
        }
    }

    @Test
    fun `a select checkpoint is still a dropdown`() {
        assertEquals(FieldType.DROPDOWN, FieldType.fromBackendValue("select"))
        assertEquals(FieldType.DROPDOWN, FieldType.fromBackendValue("radio"))
    }

    @Test
    fun `legacy boolean templates still render, and no new boolean UI was introduced`() {
        // Old templates may still carry boolean; it keeps its historical component. Nothing new
        // was added for it - this task changed layout only.
        val resolved = FieldType.fromBackendValue("boolean")
        assertTrue(FieldRendererRegistry.resolve(resolved) != null)
    }

    @Test
    fun `mixed field types in one group each keep their own type and their own row`() {
        val fields = listOf(group,
            field(10, "Result", type = "select", parent = 1, order = 1),
            field(11, "Reading", type = "number", parent = 1, order = 2),
            field(12, "Remarks", type = "textarea", parent = 1, order = 3))

        val checkpoints = groupLayoutFor(group, fields).checkpoints

        assertEquals(3, checkpoints.size)
        assertEquals(listOf("select", "number", "textarea"), checkpoints.map { it.fieldType })
    }

    // --- no multi-column mode exists, and none can be entered ------------------------------------

    @Test
    fun `the API carries no layout metadata, so no structured grid can be requested`() {
        // The brief allows an explicitly-declared structured reading grid to keep its layout. No
        // such declaration exists: TemplateField has no column/grid/layout field at all, so there
        // is nothing to preserve and every group is vertical. If layout metadata is ever added,
        // this test fails and the decision is revisited deliberately.
        val text = source("data/model/TemplateField.kt")
        for (banned in listOf("columns", "column_count", "grid", "layout", "structured")) {
            assertFalse("TemplateField must carry no layout metadata (found $banned)",
                Regex("""val \w*${banned}\w*""", RegexOption.IGNORE_CASE).containsMatchIn(text))
        }
    }

    @Test
    fun `parent membership alone can never produce a horizontal arrangement`() {
        val text = source("renderer/components/GroupComponent.kt")
        // The children are emitted by a plain forEach into a Column. There is no branch on how
        // many children there are, how short their labels are, or how wide the screen is.
        assertTrue("layout.checkpoints.forEach" in text)
        assertFalse("no count-based branching", Regex("""checkpoints\.size\s*[><=]""").containsMatchIn(text))
        assertFalse("no width-based branching", "LocalConfiguration" in text || "BoxWithConstraints" in text)
        assertFalse("no label-length branching", "fieldLabel.length" in text)
    }

    @Test
    fun `no rendering source can lay checkpoints out horizontally`() {
        val banned = listOf("chunked(", "windowed(", "FlowRow", "LazyRow", "LazyVerticalGrid",
            "LazyHorizontalGrid", "HorizontalPager")
        val offenders = renderingSources.flatMap { f ->
            val text = f.readText(); banned.filter { it in text }.map { "${f.name}: $it" }
        }
        assertEquals(emptyList<String>(), offenders)
    }

    // --- generic: nothing here knows about a section or template --------------------------------

    /** Kotlin source with comments stripped - a section named in an explanatory comment is
     * documentation, not a branch, and must not fail a test about behaviour. */
    private fun codeOf(file: File): String = file.readText()
        .replace(Regex("""/\*.*?\*/""", RegexOption.DOT_MATCHES_ALL), " ")
        .lines().joinToString("\n") { it.substringBefore("//") }

    @Test
    fun `no section or template is hardcoded anywhere in the rendering path`() {
        val banned = Regex("""M\d+-HR|M35-|MINSP-|BOGIE_AND_UNDERFRAME|template_code|templateCode\s*==""")
        val offenders = renderingSources
            .filter { banned.containsMatchIn(codeOf(it)) }
            .map { it.name }
        assertEquals("the renderer must be generic", emptyList<String>(), offenders)
    }

    @Test
    fun `the renderer decides layout from field type and parent alone`() {
        // The only inputs to groupLayoutFor are the field's id/parentFieldId/displayOrder/type.
        // Two groups with identical shapes but different section provenance lay out identically.
        val m6 = field(1, "HB Cubicle", type = "GROUP")
        val bogie = field(1, "Bogie & Underframe", type = "GROUP")
        val children = (1..3).map { field(10 + it, "Checkpoint $it", parent = 1, order = it) }

        assertEquals(
            groupLayoutFor(m6, listOf(m6) + children).checkpoints.map { it.id },
            groupLayoutFor(bogie, listOf(bogie) + children).checkpoints.map { it.id },
        )
    }
}
