package com.checksheet.android.data.draft

import com.checksheet.android.domain.draft.ChecksheetDraftContext
import com.checksheet.android.domain.draft.ChecksheetDraftStore
import com.checksheet.android.domain.draft.LocalChecksheetDraft
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Room-backed [ChecksheetDraftStore]. All work is moved off the caller's thread onto
 * [Dispatchers.IO] (Room's own suspend DAO already does this, but this makes the JSON
 * encode/decode off-main too).
 */
@Singleton
class RoomChecksheetDraftStore @Inject constructor(
    private val dao: ChecksheetDraftDao,
    private val json: Json
) : ChecksheetDraftStore {

    private val ioDispatcher: CoroutineDispatcher = Dispatchers.IO

    override suspend fun save(draft: LocalChecksheetDraft) = withContext(ioDispatcher) {
        dao.upsert(draft.toEntity(json))
    }

    override suspend fun find(employeeId: String, draftKey: String): LocalChecksheetDraft? =
        withContext(ioDispatcher) { dao.find(employeeId, draftKey)?.toDomain(json) }

    override suspend fun delete(employeeId: String, draftKey: String) = withContext(ioDispatcher) {
        dao.delete(employeeId, draftKey)
    }

    override suspend fun listForEmployee(employeeId: String): List<LocalChecksheetDraft> =
        withContext(ioDispatcher) { dao.listForEmployee(employeeId).map { it.toDomain(json) } }
}

internal fun LocalChecksheetDraft.toEntity(json: Json): ChecksheetDraftEntity = ChecksheetDraftEntity(
    draftKey = draftKey,
    employeeId = context.employeeId,
    templateId = context.templateId,
    templateName = templateName,
    locomotiveId = context.locomotiveId,
    sectionId = context.sectionId,
    equipmentId = context.equipmentId,
    workType = context.workType,
    tractionMotorNumber = context.tractionMotorNumber,
    maintenanceType = context.maintenanceType,
    shedVisitId = context.shedVisitId,
    scheduleFamily = context.scheduleFamily,
    scheduleVariant = context.scheduleVariant,
    workflowStageType = context.workflowStageType,
    checksheetId = checksheetId,
    valuesJson = ChecksheetDraftValuesCodec.encode(json, values),
    updatedAtMillis = updatedAtMillis
)

internal fun ChecksheetDraftEntity.toDomain(json: Json): LocalChecksheetDraft = LocalChecksheetDraft(
    context = ChecksheetDraftContext(
        employeeId = employeeId,
        templateId = templateId,
        locomotiveId = locomotiveId,
        sectionId = sectionId,
        equipmentId = equipmentId,
        workType = workType,
        tractionMotorNumber = tractionMotorNumber,
        maintenanceType = maintenanceType,
        shedVisitId = shedVisitId,
        scheduleFamily = scheduleFamily,
        scheduleVariant = scheduleVariant,
        workflowStageType = workflowStageType
    ),
    values = ChecksheetDraftValuesCodec.decode(json, valuesJson),
    templateName = templateName,
    checksheetId = checksheetId,
    updatedAtMillis = updatedAtMillis
)
