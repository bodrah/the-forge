import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("org.jetbrains.kotlin.plugin.serialization")
}

android {
    namespace = "org.theforge.app"
    compileSdk = 35

    defaultConfig {
        applicationId = "org.theforge.app"
        minSdk = 26
        targetSdk = 35
        // versionCode only ever counts up — Android uses it to decide what is
        // newer, and it must never go backwards.
        versionCode = 1
        // Version naming: 1.MAJOR.FIX
        //   the middle number moves only for a real new feature
        //   the last number moves for fixes, and is zero-padded (.01 .02 .03)
        versionName = "1.0.00"
    }

    // Your own signing key. Make it once (see android/README.md) and keep it
    // safe: Android refuses an update signed with a different key. The
    // passwords live in keystore.properties, which git never sees. With no
    // keystore.properties, release builds come out unsigned.
    val keyProps = Properties()
    val keyFile = rootProject.file("keystore.properties")
    if (keyFile.exists()) keyFile.inputStream().use { keyProps.load(it) }
    val hasKey = keyProps.getProperty("storeFile", "").isNotBlank()

    signingConfigs {
        if (hasKey) {
            create("forge") {
                storeFile = rootProject.file(keyProps.getProperty("storeFile"))
                storePassword = keyProps.getProperty("storePassword")
                keyAlias = keyProps.getProperty("keyAlias", "forge")
                keyPassword = keyProps.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            if (hasKey) signingConfig = signingConfigs.getByName("forge")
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
    }
    packaging {
        resources.excludes += "/META-INF/{AL2.0,LGPL2.1}"
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2024.12.01")
    implementation(composeBom)

    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.7")

    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    // Window size classes: how the app tells phone-portrait from tablet-landscape.
    implementation("androidx.compose.material3:material3-window-size-class")

    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:1.7.3")

    // Coil shares our OkHttp client, so gallery images carry the session cookie.
    implementation("io.coil-kt:coil-compose:2.7.0")
    // Animated WebP - most of the LTX output is animated, not still.
    implementation("io.coil-kt:coil-gif:2.7.0")

    debugImplementation("androidx.compose.ui:ui-tooling")
}












