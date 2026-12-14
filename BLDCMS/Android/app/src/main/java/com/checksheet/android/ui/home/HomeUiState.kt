package com.checksheet.android.ui.home

import com.checksheet.android.data.model.UserProfileResponse

data class HomeUiState(
    val loading: Boolean = true,
    val user: UserProfileResponse? = null,
    val errorMessage: String? = null,
    val unreadNotificationCount: Int = 0,
)
