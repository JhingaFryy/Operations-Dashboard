package com.checksheet.android.util

import android.util.Log
import com.checksheet.android.BuildConfig

/**
 * Thin wrapper around [Log]. Centralizes the debug/release gate in one place instead of
 * scattering `if (BuildConfig.DEBUG)` checks - release builds must not emit verbose logs (never
 * log password/OTP/JWT/Authorization header values through this or any logger).
 *
 * [e] is deliberately NOT gated behind BuildConfig.DEBUG, unlike [d]: every existing call site
 * passes only an exception's class/message/HTTP code (audited - none pass a request/response
 * body, password, OTP, or Authorization header), so there is nothing release builds need to
 * suppress here. Before this, a release build's unexpected-error path (e.g. a login failure that
 * doesn't cleanly map to "wrong password" or "no network") was a complete black box - nothing was
 * logged anywhere, not even to logcat, making it impossible to diagnose without a debug rebuild.
 * `Log.e` itself always reaches logcat regardless of BuildConfig.DEBUG - only this wrapper's own
 * gate was suppressing it.
 */
object AppLogger {
    fun d(tag: String, message: String) {
        if (BuildConfig.DEBUG) {
            Log.d(tag, message)
        }
    }

    fun e(tag: String, message: String, throwable: Throwable? = null) {
        Log.e(tag, message, throwable)
    }
}
