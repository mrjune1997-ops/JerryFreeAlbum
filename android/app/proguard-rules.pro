# 保留 kotlinx.serialization 生成的序列化器
-keepattributes *Annotation*, InnerClasses
-dontnote kotlinx.serialization.AnnotationsKt

-keepclassmembers class **$$serializer { *; }
-keepclasseswithmembers class kotlinx.serialization.json.** {
    kotlinx.serialization.KSerializer serializer(...);
}
-keep,includedescriptorclasses class com.jerry.freealbum.**$$serializer { *; }
-keepclassmembers class com.jerry.freealbum.data.remote.** {
    *** Companion;
}
-keepclasseswithmembers class com.jerry.freealbum.data.remote.** {
    kotlinx.serialization.KSerializer serializer(...);
}

# OkHttp 平台相关实现（反射加载）
-dontwarn okhttp3.**
-dontwarn okio.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**

# ZXing 扫码
-keep class com.journeyapps.barcodescanner.** { *; }
-keep class com.google.zxing.** { *; }
