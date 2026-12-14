# Default AGP-generated file for adding project-specific ProGuard/R8 rules.
# https://developer.android.com/build/shrink-code

# Suppresses warnings from the KSP-based Hilt annotation processor.
-dontwarn com.google.devtools.ksp.**

# Retrofit, OkHttp, kotlinx.serialization and Hilt all ship their own consumer ProGuard rules
# bundled in their AARs/JARs (META-INF/proguard), which R8 applies automatically - this file only
# adds rules specific to this app's own classes.
#
# Root cause of the release-only login crash (java.lang.ClassCastException: java.lang.Class
# cannot be cast to java.lang.reflect.ParameterizedType, thrown from inside Retrofit's dynamic
# proxy on the very first suspend API call): Retrofit resolves a suspend function's real return
# type reflectively via its generic Continuation<? super T> parameter at call time - it needs the
# class's generic *Signature* attribute intact to do that. R8 strips that attribute by default;
# `-keep` alone (on the interface below) preserves the class/methods but NOT their generic
# signatures unless this attribute is explicitly kept. Retrofit's own bundled consumer rules are
# evidently not sufficient for this project's Retrofit/R8 version combination - these are
# Retrofit's own officially documented required rules (https://square.github.io/retrofit/,
# "R8 / ProGuard" section), added explicitly rather than relied upon implicitly.
-keepattributes Signature
-keepattributes Exceptions
-keepattributes *Annotation*
-keepattributes InnerClasses
-keepattributes EnclosingMethod
-keepclassmembers,allowobfuscation interface * {
    @retrofit2.http.* <methods>;
}
-if interface * { @retrofit2.http.* <methods>; }
-keep,allowobfuscation interface <1>

# Missing piece (confirmed via retrace against the actual crash: retrofit2.HttpServiceMethod.
# parseAnnotations, called from Retrofit's dynamic proxy on the app's very first suspend API
# call) - Retrofit's suspend-function support determines a function's real return type by
# reflecting on the generic type argument of its `Continuation<? super T>` parameter. Even with
# Signature kept as an attribute (above), R8 full mode (AGP 8.x default) still strips the generic
# signature of `kotlin.coroutines.Continuation` itself unless the class is explicitly kept -
# `-keepattributes Signature` alone only says "preserve this attribute on classes that are kept
# for other reasons," it does not by itself keep Continuation. This exact pair of rules is
# Retrofit's own documented fix for R8 full mode + suspend functions.
-keep,allowobfuscation,allowshrinking interface retrofit2.Call
-keep,allowobfuscation,allowshrinking class retrofit2.Response
-keep class kotlin.coroutines.Continuation

# Keep this app's Retrofit service interfaces and their annotations.
-keep interface com.checksheet.android.data.api.** { *; }

# Keep this app's @Serializable request/response models and their generated serializers - the
# generic kotlinx.serialization consumer rule already covers any @Serializable class by wildcard,
# this just makes the intent explicit for the package Retrofit actually serializes.
-keep @kotlinx.serialization.Serializable class com.checksheet.android.data.model.** { *; }
-keepclassmembers class com.checksheet.android.data.model.** {
    *** Companion;
}
-keep,includedescriptorclasses class com.checksheet.android.data.model.**$$serializer { *; }
