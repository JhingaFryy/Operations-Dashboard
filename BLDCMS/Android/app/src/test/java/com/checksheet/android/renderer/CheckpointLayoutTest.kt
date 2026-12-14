package com.checksheet.android.renderer

import com.checksheet.android.data.model.TemplateField
import com.checksheet.android.ui.checksheet.checksheetPageSections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * ONE CHECKPOINT PER VISUAL ROW, for Minor and Major alike.
 *
 * Minor and Major checksheets are rendered by the SAME screen and the SAME renderer
 * (ChecksheetScreen -> GroupComponent/DynamicFieldRenderer); there is no second layout path for
 * Major, so what is pinned here holds for both. Each case names the family it stands for.
 *
 * These are JVM tests over the pure layout decision ([groupLayoutFor], [checksheetPageSections])
 * plus a structural guard over the rendering sources - this project has no Compose UI test
 * harness. Behaviour (validation, drafts, resume, submission) is unchanged by this work and stays
 * covered by ChecksheetViewModelTest and the workspace tests.
 */
class CheckpointLayoutTest {

    private fun field(
        id: Int,
        label: String,
        type: String = "NUMBER",
        order: Int = id,
        parent: Int? = null,
        page: Int = 1,
        metadata: Boolean = false,
        groupLabel: String? = null,
    ) = TemplateField(
        id = id, templateId = 1, fieldKey = "f$id", fieldLabel = label, fieldType = type,
        displayOrder = order, required = false, isActive = true, parentFieldId = parent,
        pageNumber = page, instanceMetadata = metadata, sourceGroupLabel = groupLabel,
    )

    private val group = field(1, "Electrical Checks", type = "GROUP")

    // --- 1/2/3: every checkpoint is its own row ------------------------------------------------

    @Test
    fun `three consecutive checkpoints produce three separate rows`() {
        val fields = listOf(
            group,
            field(10, "Checkpoint 1", parent = 1),
            field(11, "Checkpoint 2", parent = 1),
            field(12, "Checkpoint 3", parent = 1),
        )

        val layout = groupLayoutFor(group, fields)

        assertEquals(3, layout.checkpoints.size)
        assertEquals(
            listOf("Checkpoint 1", "Checkpoint 2", "Checkpoint 3"),
            layout.checkpoints.map { it.fieldLabel },
        )
    }

    @Test
    fun `the layout type cannot express two checkpoints sharing a row`() {
        // GroupLayout.checkpoints is a flat List<TemplateField> - one element per row. A grid would
        // need a List<List<...>>, which this contract does not offer, so the rule cannot regress by
        // accident. Asserted on the declared type, not on a value.
        val checkpoints = groupLayoutFor(group, listOf(group, field(10, "A", parent = 1))).checkpoints
        val element: TemplateField = checkpoints.single()   // compiles only if rows hold ONE field

        assertEquals("A", element.fieldLabel)
    }

    @Test
    fun `a three-phase style group U V W is three rows, not one line of three`() {
        // The exact shape that used to be chunked 3-to-a-Row on Minor TB/TA and Major alike.
        val fields = listOf(group) + listOf("U", "V", "W").mapIndexed { i, phase ->
            field(20 + i, "$phase Phase Current", parent = 1, order = i)
        }

        val layout = groupLayoutFor(group, fields)

        assertEquals(listOf("U Phase Current", "V Phase Current", "W Phase Current"),
            layout.checkpoints.map { it.fieldLabel })
    }

    // --- 4: long checkpoint text ---------------------------------------------------------------

    @Test
    fun `a long checkpoint label is carried through whole, never truncated`() {
        val long = "Check that the pantograph auto-drop valve operates correctly and the " +
            "carbon strip wear is within the permissible limit specified in the maintenance manual"
        val fields = listOf(group, field(10, long, parent = 1))

        val layout = groupLayoutFor(group, fields)

        // No ellipsis, no clipping, no shortening anywhere in the layout decision - the label
        // reaches the renderer intact and wraps there (DynamicFieldRenderer gives it the row).
        assertEquals(long, layout.checkpoints.single().fieldLabel)
        assertFalse(layout.checkpoints.single().fieldLabel.contains("…"))
    }

    // --- 5: no horizontal grouping left anywhere in the rendering path -------------------------

    @Test
    fun `no horizontal checkpoint grouping remains in the checksheet rendering sources`() {
        // Gradle runs unit tests with the MODULE as the working directory; resolved by walking up
        // so the test works from the module dir or the repo root.
        val moduleRoot = generateSequence(File("").absoluteFile) { it.parentFile }
            .firstOrNull { File(it, "src/main/java/com/checksheet/android/renderer").isDirectory }
            ?: generateSequence(File("").absoluteFile) { it.parentFile }
                .firstOrNull { File(it, "app/src/main/java/com/checksheet/android/renderer").isDirectory }
                ?.let { File(it, "app") }
        assertTrue("could not locate the Android module sources", moduleRoot != null)

        val sources = listOf("renderer", "ui/checksheet")
            .map { File(moduleRoot, "src/main/java/com/checksheet/android/$it") }
            .flatMap { it.walkTopDown().filter { file -> file.extension == "kt" } }
        assertTrue("rendering sources must be readable", sources.isNotEmpty())

        val banned = listOf("chunked(", "windowed(", "FlowRow", "LazyRow", "LazyVerticalGrid",
                            "LazyHorizontalGrid")
        val offenders = sources.flatMap { file ->
            val text = file.readText()
            banned.filter { it in text }.map { "${file.name}: $it" }
        }

        assertEquals("checkpoints must never be laid out horizontally", emptyList<String>(), offenders)
    }

    // --- 6: group headings stay headings --------------------------------------------------------

    @Test
    fun `a group heading is never an editable checkpoint row`() {
        val nested = field(2, "Run Test After Assembly", type = "GROUP", parent = 1)
        val fields = listOf(group, nested, field(10, "Checkpoint 1", parent = 1),
                            field(20, "No Load Current", parent = 2))

        val layout = groupLayoutFor(group, fields)

        assertEquals(listOf("Checkpoint 1"), layout.checkpoints.map { it.fieldLabel })
        assertEquals(listOf("Run Test After Assembly"), layout.subGroups.map { it.fieldLabel })
        // The heading's own children are rendered by that heading's section, one per row there.
        assertEquals(listOf("No Load Current"), groupLayoutFor(nested, fields).checkpoints.map { it.fieldLabel })
    }

    // --- 7: instance metadata stays above the checkpoints ---------------------------------------

    @Test
    fun `instance metadata is kept out of the checkpoints and grouped under its server label`() {
        val fields = listOf(
            field(1, "PT S.N.", type = "TEXT", order = 1, metadata = true, groupLabel = "PT Details"),
            field(2, "PT Mfg.", type = "TEXT", order = 2, metadata = true, groupLabel = "PT Details"),
            field(3, "Checkpoint 1", order = 3),
            field(4, "Checkpoint 2", order = 4),
        )

        val sections = checksheetPageSections(fields, page = 1)

        assertEquals(listOf("PT Details"), sections.metadataGroups.map { it.title })
        assertEquals(listOf("PT S.N.", "PT Mfg."), sections.metadataGroups.single().fields.map { it.fieldLabel })
        assertEquals(listOf("Checkpoint 1", "Checkpoint 2"), sections.checkpoints.map { it.fieldLabel })
    }

    // --- 8: order is the template's, unchanged --------------------------------------------------

    @Test
    fun `checkpoint order is the template display order, whatever order the fields arrive in`() {
        val fields = listOf(
            group,
            field(30, "Third", parent = 1, order = 3),
            field(10, "First", parent = 1, order = 1),
            field(20, "Second", parent = 1, order = 2),
        )

        val layout = groupLayoutFor(group, fields)

        assertEquals(listOf("First", "Second", "Third"), layout.checkpoints.map { it.fieldLabel })
        // Focus traversal follows this list top to bottom, so checkpoint order IS focus order.
    }

    @Test
    fun `only this group's own children are rendered in it`() {
        val other = field(2, "Mechanical Checks", type = "GROUP")
        val fields = listOf(group, other, field(10, "Mine", parent = 1), field(20, "Theirs", parent = 2))

        assertEquals(listOf("Mine"), groupLayoutFor(group, fields).checkpoints.map { it.fieldLabel })
        assertEquals(listOf("Theirs"), groupLayoutFor(other, fields).checkpoints.map { it.fieldLabel })
    }

    // --- 12/13/14/15/16/17: the same rule, per checksheet kind ----------------------------------
    //
    // Minor TB / Minor Inspection / Minor TA and Major A / B / C all reach the same renderer, so
    // each case below is that renderer applied to that kind's own field shape. Field types,
    // validation, ordering and provenance are untouched - only the number of checkpoints per row.

    @Test
    fun `minor test before group renders one checkpoint per row`() {
        val fields = listOf(group,
            field(10, "MR Pressure", type = "NUMBER", parent = 1),
            field(11, "BP Pressure", type = "NUMBER", parent = 1),
            field(12, "Result", type = "DROPDOWN", parent = 1))

        val layout = groupLayoutFor(group, fields)

        assertEquals(3, layout.checkpoints.size)
        assertEquals(listOf("NUMBER", "NUMBER", "DROPDOWN"), layout.checkpoints.map { it.fieldType })
    }

    @Test
    fun `minor inspection group renders one checkpoint per row`() {
        val fields = listOf(group,
            field(10, "Visual check", type = "CHECKBOX", parent = 1),
            field(11, "Remarks", type = "MULTILINE", parent = 1))

        assertEquals(listOf("Visual check", "Remarks"),
            groupLayoutFor(group, fields).checkpoints.map { it.fieldLabel })
    }

    @Test
    fun `minor test after group renders one checkpoint per row`() {
        val fields = listOf(group,
            field(10, "No Load Current U", parent = 1),
            field(11, "No Load Current V", parent = 1),
            field(12, "No Load Current W", parent = 1),
            field(13, "Temperature Rise", parent = 1))

        assertEquals(4, groupLayoutFor(group, fields).checkpoints.size)
    }

    @Test
    fun `major pattern A equipment checksheet renders one checkpoint per row`() {
        val fields = listOf(group,
            field(10, "Bearing condition", type = "DROPDOWN", parent = 1),
            field(11, "Insulation resistance", type = "NUMBER", parent = 1),
            field(12, "Observation", type = "MULTILINE", parent = 1))

        assertEquals(3, groupLayoutFor(group, fields).checkpoints.size)
    }

    @Test
    fun `major pattern B direct section checksheet renders one checkpoint per row`() {
        val fields = listOf(group,
            field(10, "Cable continuity", parent = 1),
            field(11, "Terminal tightness", parent = 1))

        assertEquals(listOf("Cable continuity", "Terminal tightness"),
            groupLayoutFor(group, fields).checkpoints.map { it.fieldLabel })
    }

    @Test
    fun `major pattern C maintenance-type checksheet renders one checkpoint per row`() {
        // Pattern C differs only in WHICH template is opened (GC vs Overhaul) - once open, its
        // checkpoints lay out exactly like every other checksheet's.
        val fields = listOf(group,
            field(10, "Commutator condition", parent = 1),
            field(11, "Brush wear", parent = 1),
            field(12, "Armature test", parent = 1))

        assertEquals(3, groupLayoutFor(group, fields).checkpoints.size)
    }

    @Test
    fun `a group with no leaf checkpoints renders no checkpoint rows`() {
        val nested = field(2, "Sub-section", type = "GROUP", parent = 1)

        val layout = groupLayoutFor(group, listOf(group, nested))

        assertEquals(emptyList<TemplateField>(), layout.checkpoints)
        assertEquals(listOf("Sub-section"), layout.subGroups.map { it.fieldLabel })
    }
}
