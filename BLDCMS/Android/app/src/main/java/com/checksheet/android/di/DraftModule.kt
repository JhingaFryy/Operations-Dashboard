package com.checksheet.android.di

import android.content.Context
import androidx.room.Room
import com.checksheet.android.data.booking.RoomStagedBookingStore
import com.checksheet.android.data.booking.StagedBookingDao
import com.checksheet.android.data.draft.ChecksheetDraftDao
import com.checksheet.android.data.draft.ChecksheetDraftDatabase
import com.checksheet.android.data.draft.RoomChecksheetDraftStore
import com.checksheet.android.data.session.SessionCurrentEmployeeProvider
import com.checksheet.android.domain.booking.BookingDispatchClient
import com.checksheet.android.domain.booking.StagedBookingStore
import com.checksheet.android.data.api.BookingApi
import com.checksheet.android.data.booking.RemoteBookingDispatchClient
import com.checksheet.android.data.booking.RemoteBookingReferenceRepository
import com.checksheet.android.domain.booking.BookingReferenceRepository
import retrofit2.Retrofit
import com.checksheet.android.domain.draft.ChecksheetDraftStore
import com.checksheet.android.domain.draft.CurrentEmployeeProvider
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import javax.inject.Singleton

/**
 * Wiring for local (unsent) checksheet drafts only. Scoped narrowly on purpose: this database holds
 * exactly one table of form values, never a copy of backend checksheet/template/master data.
 */
@Module
@InstallIn(SingletonComponent::class)
object DraftModule {

    @Provides
    @Singleton
    fun provideChecksheetDraftDatabase(@ApplicationContext context: Context): ChecksheetDraftDatabase =
        Room.databaseBuilder(context, ChecksheetDraftDatabase::class.java, ChecksheetDraftDatabase.NAME)
            // No destructive migration fallback: losing a technician's unsent work on a schema
            // bump would defeat the whole point of this store. A future schema change must ship a
            // real Migration - MIGRATION_1_2 (adding staged_bookings) is exactly that.
            .addMigrations(ChecksheetDraftDatabase.MIGRATION_1_2, ChecksheetDraftDatabase.MIGRATION_2_3)
            .build()

    @Provides
    @Singleton
    fun provideChecksheetDraftDao(database: ChecksheetDraftDatabase): ChecksheetDraftDao =
        database.checksheetDraftDao()

    @Provides
    @Singleton
    fun provideChecksheetDraftStore(store: RoomChecksheetDraftStore): ChecksheetDraftStore = store

    @Provides
    @Singleton
    fun provideCurrentEmployeeProvider(provider: SessionCurrentEmployeeProvider): CurrentEmployeeProvider =
        provider

    @Provides
    @Singleton
    fun provideStagedBookingDao(database: ChecksheetDraftDatabase): StagedBookingDao =
        database.stagedBookingDao()

    @Provides
    @Singleton
    fun provideStagedBookingStore(store: RoomStagedBookingStore): StagedBookingStore = store

    @Provides
    @Singleton
    fun provideBookingApi(retrofit: Retrofit): BookingApi = retrofit.create(BookingApi::class.java)

    /** BL-DCMS POST /bookings, idempotent by client_booking_id. */
    @Provides
    @Singleton
    fun provideBookingDispatchClient(client: RemoteBookingDispatchClient): BookingDispatchClient = client

    /** Defect types + Loco Master equipment hierarchy for the booking form, read live via BL-DCMS. */
    @Provides
    @Singleton
    fun provideBookingReferenceRepository(repository: RemoteBookingReferenceRepository): BookingReferenceRepository =
        repository
}
