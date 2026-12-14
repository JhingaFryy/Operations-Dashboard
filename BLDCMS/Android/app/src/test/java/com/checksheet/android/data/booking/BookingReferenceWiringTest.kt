package com.checksheet.android.data.booking

import androidx.lifecycle.SavedStateHandle
import com.checksheet.android.data.api.BookingApi
import com.checksheet.android.domain.booking.BookingReferenceRepository
import com.checksheet.android.domain.workflow.WorkflowStageType
import com.checksheet.android.ui.booking.BookingViewModel
import com.checksheet.android.ui.checksheet.FakeStagedBookingStore
import com.checksheet.android.ui.checksheet.FixedEmployeeProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.Retrofit
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread

/**
 * The REAL production wiring - the same Json configuration, converter factory, Retrofit instance and
 * [BookingApi] the app builds in di/NetworkModule + di/DraftModule - against a recording HTTP server.
 * A fake repository cannot catch a fault between the repository interface and the socket.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class BookingReferenceWiringTest {

    private lateinit var server: ServerSocket
    val requested = CopyOnWriteArrayList<String>()
    private lateinit var repository: BookingReferenceRepository
    @Volatile private var running = true
    /** Set to reproduce production: the reverse proxy answers this path with the web app's HTML. */
    @Volatile var serveHtmlForEquipment = false

    /** Minimal HTTP/1.1 responder: records the request line's path and answers with one JSON body. */
    private fun bodyFor(path: String): String = when {
        path.startsWith("/booking-defect-types") -> """[{"id":1,"code":"MECH","name":"Mechanical"}]"""
        path.startsWith("/booking-equipment/nodes") ->
            """[{"id":1843,"family_id":1,"parent_id":null,"name":"Aux Converter","node_type":"EQUIPMENT","has_children":false}]"""
        else -> "[]"
    }

    @Before
    fun setUp() {
        server = ServerSocket(0, 0, InetSocketAddress("127.0.0.1", 0).address)
        thread(isDaemon = true) {
            while (running) {
                val socket = try { server.accept() } catch (e: Exception) { break }
                thread(isDaemon = true) {
                    socket.use {
                        val reader = it.getInputStream().bufferedReader()
                        val requestLine = reader.readLine() ?: return@use
                        val path = requestLine.split(" ").getOrElse(1) { "" }
                        requested += path
                        var line = reader.readLine()
                        var contentLength = 0
                        while (!line.isNullOrBlank()) {
                            if (line!!.startsWith("Content-Length:", ignoreCase = true)) {
                                contentLength = line!!.substringAfter(":").trim().toInt()
                            }
                            line = reader.readLine()
                        }
                        if (contentLength > 0) reader.read(CharArray(contentLength))
                        val html = serveHtmlForEquipment && path.startsWith("/booking-equipment/nodes")
                        val body = if (html) "<!doctype html><html><body>BL-DCMS Dashboard</body></html>" else bodyFor(path)
                        val contentType = if (html) "text/html" else "application/json"
                        val out = it.getOutputStream()
                        out.write(
                            ("HTTP/1.1 200 OK\r\nContent-Type: $contentType\r\n" +
                                "Content-Length: ${body.toByteArray().size}\r\nConnection: close\r\n\r\n")
                                .toByteArray()
                        )
                        out.write(body.toByteArray())
                        out.flush()
                    }
                }
            }
        }

        // Exactly what di/NetworkModule builds.
        val json = Json { ignoreUnknownKeys = true; coerceInputValues = true }
        val retrofit = Retrofit.Builder()
            .baseUrl("http://127.0.0.1:${server.localPort}/")
            .client(OkHttpClient.Builder().build())
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
        repository = RemoteBookingReferenceRepository(retrofit.create(BookingApi::class.java))
    }

    @After
    fun tearDown() {
        running = false
        server.close()
    }

    @Test
    fun `defect types are fetched over the real stack`() = runTest {
        val types = repository.defectTypes()
        assertEquals(listOf("Mechanical"), types.map { it.name })
        assertTrue(requested.contains("/booking-defect-types"))
    }

    @Test
    fun `search uses locomotive scoped endpoint with encoded query`() = runTest {
        repository.searchEquipment(3, "Carbon Strip")
        val request = requested.single { it.startsWith("/booking-equipment/nodes/search") }
        assertTrue(request.contains("locomotive_id=3"))
        assertTrue(request.contains("q=Carbon%20Strip") || request.contains("q=Carbon+Strip"))
        assertTrue(!request.contains("family="))
    }

    @Test
    fun `equipment is fetched by locomotive, and never by family, over the real stack`() = runTest {
        val roots = repository.equipmentChildren(locomotiveId = 3, parentId = null)
        assertEquals(listOf(1843L), roots.map { it.id })
        repository.equipmentChildren(locomotiveId = 3, parentId = 2101L)

        val equipmentRequests = requested.filter { it.startsWith("/booking-equipment/nodes") }
        assertEquals(2, equipmentRequests.size)
        assertTrue(equipmentRequests[0], equipmentRequests[0].contains("locomotive_id=3"))
        assertTrue("a child load must stay scoped to the locomotive", equipmentRequests[1].contains("locomotive_id=3"))
        assertTrue(equipmentRequests[1].contains("parent_id=2101"))
        // The wire carries no technology at all: it is the server's to decide.
        assertTrue(equipmentRequests.none { it.contains("family=") || it.contains("technology=") })
    }

    // --- the real ViewModel over the real repository ------------------------------------------

    private fun viewModel(stage: String = WorkflowStageType.TEST_BEFORE) = BookingViewModel(
        FakeStagedBookingStore(),
        FixedEmployeeProvider("EMP-A"),
        repository,
        SavedStateHandle(
            mapOf(
                "locomotiveId" to "3",
                "shedVisitId" to "88",
                "scheduleFamily" to "MINOR",
                "scheduleVariant" to "IA",
                "workflowStageType" to stage,
                "templateId" to "10",
                "sectionId" to "7",
                "draftKey" to "emp=EMP-A|tpl=10"
            )
        )
    )

    /** Waits for real I/O: the coroutines here do genuine socket work, not virtual-time work. */
    private fun awaitUntil(timeoutMillis: Long = 5_000, condition: () -> Boolean) {
        val deadline = System.currentTimeMillis() + timeoutMillis
        while (System.currentTimeMillis() < deadline && !condition()) Thread.sleep(25)
    }

    @Test
    fun `opening the editor issues BOTH reference requests over the real stack`() {
        Dispatchers.setMain(Dispatchers.Default)
        try {
            val vm = viewModel()
            vm.openNewBookingEditor()
            awaitUntil { vm.uiState.value.defectTypes.isNotEmpty() && vm.uiState.value.equipmentLevels.isNotEmpty() }

            assertTrue("GET /booking-defect-types must be issued", requested.contains("/booking-defect-types"))
            assertTrue(
                "GET /booking-equipment/nodes must be issued for this locomotive",
                requested.any { it.startsWith("/booking-equipment/nodes") && it.contains("locomotive_id=3") }
            )
            assertEquals(listOf("Mechanical"), vm.uiState.value.defectTypes.map { it.name })
            assertEquals(listOf("Aux Converter"), vm.uiState.value.equipmentLevels.single().options.map { it.name })
            assertEquals(null, vm.uiState.value.defectTypesError)
            assertEquals(null, vm.uiState.value.equipmentError)
        } finally {
            Dispatchers.resetMain()
        }
    }

    @Test
    fun `production regression - an HTML reply on the equipment path does not stop the defect types`() {
        // The exact production fault: nginx did not forward /booking-equipment/ to BL-DCMS, so the SPA
        // fallback answered 200 text/html. The app must still issue the request, keep the data that did
        // load, and say the response was unexpected rather than blaming the connection.
        serveHtmlForEquipment = true
        Dispatchers.setMain(Dispatchers.Default)
        try {
            val vm = viewModel()
            vm.openNewBookingEditor()
            awaitUntil { vm.uiState.value.defectTypes.isNotEmpty() && vm.uiState.value.equipmentError != null }

            assertTrue(requested.any { it.startsWith("/booking-equipment/nodes") })
            assertEquals(listOf("Mechanical"), vm.uiState.value.defectTypes.map { it.name })
            assertEquals(null, vm.uiState.value.defectTypesError)
            val error = vm.uiState.value.equipmentError!!
            assertTrue(error, error.contains("Equipment could not be loaded"))
            assertTrue(error, error.contains("unexpected response"))
        } finally {
            Dispatchers.resetMain()
        }
    }
}
