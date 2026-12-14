package com.checksheet.android.di

import com.checksheet.android.data.api.ChecksheetApplicabilityApi
import com.checksheet.android.data.repository.ChecksheetApplicabilityRepositoryImpl
import com.checksheet.android.domain.repository.ChecksheetApplicabilityRepository
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import retrofit2.Retrofit
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object ChecksheetApplicabilityModule {

    @Provides
    @Singleton
    fun provideChecksheetApplicabilityApi(retrofit: Retrofit): ChecksheetApplicabilityApi =
        retrofit.create(ChecksheetApplicabilityApi::class.java)

    @Provides
    @Singleton
    fun provideChecksheetApplicabilityRepository(
        api: ChecksheetApplicabilityApi
    ): ChecksheetApplicabilityRepository =
        ChecksheetApplicabilityRepositoryImpl(api)
}
