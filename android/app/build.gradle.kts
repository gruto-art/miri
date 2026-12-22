plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.miri.android"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.miri.android"
        minSdk = 30
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    packaging {
        resources {
            excludes += setOf(
                "META-INF/DEPENDENCIES",
                "META-INF/LICENSE*",
                "META-INF/NOTICE*",
                "META-INF/INDEX.LIST",
                "META-INF/*.md",
                "META-INF/versions/**",
                "META-INF/io.netty.versions.properties"
            )
        }
    }
}

dependencies {
    // Official Anthropic Java SDK (works from Kotlin)
    implementation("com.anthropic:anthropic-java:3.19.0")
    // Encrypted storage for the API key
    implementation("androidx.security:security-crypto:1.1.0-alpha06")
    // Shizuku: run shell commands as the adb shell user
    implementation("dev.rikka.shizuku:api:13.1.5")
    implementation("dev.rikka.shizuku:provider:13.1.5")

    testImplementation("junit:junit:4.13.2")
}
