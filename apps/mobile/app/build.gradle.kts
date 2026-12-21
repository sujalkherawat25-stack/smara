import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.syntarus.smara"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.syntarus.smara"
        minSdk = 26
        targetSdk = 36
        versionCode = 5
        versionName = "0.3.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        vectorDrawables.useSupportLibrary = true

        // Where Smara is. For a server on this computer: -Psmara.server=http://10.0.2.2:8099 (test builds only).
        val text = { name: String, default: String -> "\"" + (providers.gradleProperty(name).orNull ?: default) + "\"" }
        buildConfigField("String", "SERVER", text("smara.server", "https://ai.syntarus.com/smara"))
        // Firebase, only to wake the phone. Empty: no push, the app looks for news by itself about every 15 minutes.
        buildConfigField("String", "FCM_PROJECT", text("smara.fcm.project", ""))
        buildConfigField("String", "FCM_APP_ID", text("smara.fcm.appId", ""))
        buildConfigField("String", "FCM_API_KEY", text("smara.fcm.apiKey", ""))
        buildConfigField("String", "FCM_SENDER", text("smara.fcm.sender", ""))
    }

    // The release key never lives in the repository. Its file and passwords are in a properties file outside it:
    // -Psmara.signing=<path>, or ~/smara-secrets/android/signing.properties on the release PC. Without one, a release build is
    // left unsigned (and cannot be installed), so a test key can never be published by mistake.
    val signing = (providers.gradleProperty("smara.signing").orNull?.let(::File)
        ?: File(System.getProperty("user.home"), "smara-secrets/android/signing.properties")).takeIf { it.isFile }
    signingConfigs {
        if (signing != null) create("release") {
            val p = Properties().apply { signing.inputStream().use(::load) }
            storeFile = signing.parentFile.resolve(p.getProperty("storeFile"))
            storePassword = p.getProperty("storePassword")
            keyAlias = p.getProperty("keyAlias")
            keyPassword = p.getProperty("keyPassword")
        }
    }

    buildTypes {
        release {
            if (signing != null) signingConfig = signingConfigs.getByName("release")
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    packaging.resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2026.06.00")

    implementation(composeBom)
    androidTestImplementation(composeBom)

    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.9.4")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.9.4")
    implementation("androidx.lifecycle:lifecycle-process:2.9.4")
    implementation("androidx.work:work-runtime-ktx:2.11.2")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation(platform("com.google.firebase:firebase-bom:35.3.0"))
    implementation("com.google.firebase:firebase-messaging")

    debugImplementation("androidx.compose.ui:ui-tooling")
    debugImplementation("androidx.compose.ui:ui-test-manifest")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
}
