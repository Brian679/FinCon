import org.jetbrains.compose.desktop.application.dsl.TargetFormat
import org.jetbrains.kotlin.gradle.dsl.JvmTarget

plugins {
    alias(libs.plugins.kotlinMultiplatform)
    alias(libs.plugins.androidApplication)
    alias(libs.plugins.composeMultiplatform)
    alias(libs.plugins.composeCompiler)
    alias(libs.plugins.kotlinSerialization)
}

kotlin {
    androidTarget {
        compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
    }
    jvm("desktop") {
        compilerOptions { jvmTarget.set(JvmTarget.JVM_17) }
    }
    listOf(iosX64(), iosArm64(), iosSimulatorArm64()).forEach {
        it.binaries.framework {
            baseName = "ClientApp"
            isStatic = true
            linkerOpts.add("-lsqlite3")
        }
    }
    sourceSets {
        all {
            languageSettings.optIn("androidx.compose.material3.ExperimentalMaterial3Api")
            languageSettings.optIn("kotlin.uuid.ExperimentalUuidApi")
        }
        commonMain.dependencies {
            implementation(project(":shared"))
            implementation(compose.components.resources)
        }
        val desktopMain by getting {
            dependencies {
                implementation(compose.desktop.currentOs)
                implementation(libs.kotlinx.coroutines.swing)
            }
        }
        androidMain.dependencies {
            implementation(libs.androidx.activity.compose)
            implementation(libs.androidx.work.runtime)
        }
    }
}

// Fonts bundled with the app (Liberation Serif – metric-compatible with Times New Roman, SIL Open Font License) for printed-style letters.
compose.resources {
    packageOfResClass = "zw.gov.chipingerdc.client.resources"
}

// Instant notifications: the Firebase values for this app come from google-services.json (Firebase console → Project settings →
// your Android apps → google-services.json), placed in the mobile/ folder or in this app's folder. Without it push is off.
fun firebaseValues(pkg: String): List<String> {
    val file = listOf(project.file("google-services.json"), rootProject.file("google-services.json")).firstOrNull { it.exists() }
        ?: return listOf("", "", "", "")
    @Suppress("UNCHECKED_CAST")
    val json = groovy.json.JsonSlurper().parse(file) as Map<String, Any?>
    val info = json["project_info"] as Map<String, Any?>
    val client = (json["client"] as List<Map<String, Any?>>).firstOrNull {
        ((it["client_info"] as Map<String, Any?>)["android_client_info"] as Map<String, Any?>)["package_name"] == pkg
    } ?: return listOf("", "", "", "")
    val appId = (client["client_info"] as Map<String, Any?>)["mobilesdk_app_id"]?.toString() ?: ""
    val key = ((client["api_key"] as List<Map<String, Any?>>).firstOrNull()?.get("current_key"))?.toString() ?: ""
    return listOf(appId, key, info["project_number"]?.toString() ?: "", info["project_id"]?.toString() ?: "")
}

android {
    namespace = "zw.gov.chipingerdc.client"
    compileSdk = libs.versions.android.compileSdk.get().toInt()
    defaultConfig {
        applicationId = "zw.gov.chipingerdc.client"
        minSdk = libs.versions.android.minSdk.get().toInt()
        targetSdk = libs.versions.android.targetSdk.get().toInt()
        versionCode = 1
        versionName = "1.0.0"
        buildConfigField("String", "SERVER_URL", "\"${project.findProperty("councilServerUrl") ?: "https://crdc.pythonanywhere.com"}\"")
        val fb = firebaseValues("zw.gov.chipingerdc.client")
        buildConfigField("String", "FIREBASE_APP_ID", "\"${fb[0]}\"")
        buildConfigField("String", "FIREBASE_API_KEY", "\"${fb[1]}\"")
        buildConfigField("String", "FIREBASE_SENDER_ID", "\"${fb[2]}\"")
        buildConfigField("String", "FIREBASE_PROJECT_ID", "\"${fb[3]}\"")
    }
    buildFeatures { buildConfig = true }
    buildTypes {
        getByName("release") {
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    packaging { resources { excludes += "/META-INF/{AL2.0,LGPL2.1}" } }
}

// Desktop application: ./gradlew :clientApp:run   ·   installers: ./gradlew :clientApp:packageDistributionForCurrentOS
compose.desktop {
    application {
        mainClass = "zw.gov.chipingerdc.client.MainKt"
        nativeDistributions {
            modules("java.sql", "java.naming", "jdk.crypto.ec")
            targetFormats(TargetFormat.Msi, TargetFormat.Exe, TargetFormat.Dmg, TargetFormat.Deb)
            packageName = "ChipingeRDC-Client"
            packageVersion = "1.0.0"
            description = "Chipinge RDC – Online services"
            vendor = "Chipinge Rural District Council"
            macOS { iconFile.set(project.file("icons/icon.icns")) }
            linux { iconFile.set(project.file("icons/icon.png")) }
            windows { iconFile.set(project.file("icons/icon.ico")); menuGroup = "Chipinge RDC"; shortcut = true; perUserInstall = true }
        }
    }
}
