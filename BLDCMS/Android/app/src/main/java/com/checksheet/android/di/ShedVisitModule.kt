package com.checksheet.android.di

import com.checksheet.android.data.api.ShedVisitApi
import com.checksheet.android.data.repository.ShedVisitRepositoryImpl
import com.checksheet.android.domain.repository.ShedVisitRepository
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.components.SingletonComponent
import retrofit2.Retrofit
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object ShedVisitModule {

    @Provides
    @Singleton
    fun provideShedVisitApi(retrofit: Retrofit): ShedVisitApi =
        retrofit.create(ShedVisitApi::class.java)

    @Provides
    @Singleton
    fun provideShedVisitRepository(api: ShedVisitApi): ShedVisitRepository =
        ShedVisitRepositoryImpl(api)
}
