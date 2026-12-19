import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Версія програми = версія всього проєкту (файл VERSION у корені, той самий, що й тег
// релізу). versionCode росте з кожним релізом: 1.3.0 -> 10300 — інакше Android не
// поставить нову збірку поверх старої.
val appVersion: String = rootProject.file("../VERSION").takeIf { it.isFile }
    ?.readText()?.trim()?.removePrefix("v")?.ifEmpty { null } ?: "0.1.0"
val appVersionCode: Int = appVersion.split(".").map { p -> p.filter { it.isDigit() }.toIntOrNull() ?: 0 }
    .let { (it + listOf(0, 0, 0)).take(3) }
    .let { (major, minor, patch) -> major * 10000 + minor * 100 + patch }
    .coerceAtLeast(2)

// Постійний ключ підпису: без нього кожна збірка CI підписана новим debug-ключем,
// і Android відмовляється ставити оновлення поверх. Джерела (перше знайдене):
//   змінні середовища SCRCPY_KEYSTORE / _PASSWORD / SCRCPY_KEY_ALIAS / SCRCPY_KEY_PASSWORD (CI);
//   android/keystore.properties (локально; робить scripts/setup_android_signing.ps1).
val signingProps = Properties().apply {
    val f = rootProject.file("keystore.properties")
    if (f.isFile) f.inputStream().use { load(it) }
}
fun signingValue(env: String, prop: String): String? =
    System.getenv(env)?.ifBlank { null } ?: signingProps.getProperty(prop)?.ifBlank { null }
val keystorePath = signingValue("SCRCPY_KEYSTORE", "storeFile")
val hasReleaseKey = keystorePath != null && file(keystorePath).isFile

android {
    namespace = "com.scrcpywifi.tunnel"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.scrcpywifi.tunnel"
        minSdk = 26
        targetSdk = 35
        versionCode = appVersionCode
        versionName = appVersion
    }

    signingConfigs {
        if (hasReleaseKey) {
            create("release") {
                storeFile = file(keystorePath!!)
                storePassword = signingValue("SCRCPY_KEYSTORE_PASSWORD", "storePassword")
                keyAlias = signingValue("SCRCPY_KEY_ALIAS", "keyAlias")
                keyPassword = signingValue("SCRCPY_KEY_PASSWORD", "keyPassword")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Без ключа — debug-підпис, щоб локальна збірка все одно працювала
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    testImplementation("junit:junit:4.13.2")
    // org.json є в Android, але в JVM-тестах це заглушка — тут справжня реалізація
    testImplementation("org.json:json:20240303")
}
