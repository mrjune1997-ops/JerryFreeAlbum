import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
    id("com.google.devtools.ksp")
}

android {
    namespace = "com.jerry.freealbum"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.jerry.freealbum"
        minSdk = 26
        targetSdk = 35
        // 1.3.0：与 Windows 同步服务配对协议细化，明确校验 QR 参数与设备/服务端响应。
        // 1.6.0：任何页面常驻「回主页」按钮（需求 ANDROID §1）。
        versionCode = 17
        versionName = "1.11.2"

        // 同步服务的默认端口，仅作兜底；真实端口一律以二维码 p 字段为准。
        buildConfigField("int", "DEFAULT_SYNC_PORT", "8899")
        buildConfigField("String", "SYNC_SERVICE_TAG", "\"free-album-sync\"")
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
            applicationIdSuffix = ".debug"
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            // 签名配置从 keystore.properties 读，不入库。
            // 文件缺失时保持未签名，release 构建照常产出 unsigned apk 供 CI 签名。
            val ksProps = rootProject.file("keystore.properties")
            if (ksProps.exists()) {
                // 顶部已 import java.util.Properties。不能在这里直接写
                // java.util.Properties()：Kotlin DSL 脚本里 `java` 这个名字
                // 已被 JavaPluginExtension 扩展占住，会被解析成
                // 「java 扩展的 util 属性」而不是包名。
                val p = Properties()
                    .apply { ksProps.inputStream().use { load(it) } }
                signingConfigs.create("release") {
                    storeFile = rootProject.file(p.getProperty("storeFile"))
                    storePassword = p.getProperty("storePassword")
                    keyAlias = p.getProperty("keyAlias")
                    keyPassword = p.getProperty("keyPassword")
                }
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }
}

ksp {
    // Room 需要知道 schema 输出位置，才能做迁移校验。
    arg("room.schemaLocation", "$projectDir/schemas")
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.10.01")
    implementation(composeBom)
    androidTestImplementation(composeBom)

    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")

    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    debugImplementation("androidx.compose.ui:ui-tooling")

    // 导航：单 Activity + Compose Navigation。
    implementation("androidx.navigation:navigation-compose:2.8.4")

    // Room：离线优先的本地副本。
    implementation("androidx.room:room-runtime:2.6.1")
    implementation("androidx.room:room-ktx:2.6.1")
    ksp("androidx.room:room-compiler:2.6.1")

    // DataStore：设备令牌、同步状态与进度。
    implementation("androidx.datastore:datastore-preferences:1.1.1")

    // 网络：文档 §9 明确选 OkHttp + kotlinx.serialization。
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")

    // 图片：Coil 原生支持磁盘缓存，与 sha1/ETag 校验方案契合。
    implementation("io.coil-kt:coil-compose:2.7.0")

    // 后台同步：带 WiFi 约束、可续传。
    implementation("androidx.work:work-runtime-ktx:2.9.1")

    // 二维码扫描：文档指定 journeyapps 的 ZXing 封装。
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")

    // 读取 EXIF 方向标记。手机上传的图必须按 Orientation 转正后再裁方，
    // 否则竖拍的灯会躺着进画册。androidx 版无需额外权限，也不引 ICU 依赖。
    implementation("androidx.exifinterface:exifinterface:1.3.7")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.xerial:sqlite-jdbc:3.41.2.2")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.8.1")
}
