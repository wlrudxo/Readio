plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// A separate process keeps test dependencies out of the app and its R8 rules.
android {
    namespace = "com.audiobookmaker.releasesmoke"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.audiobookmaker.releasesmoke"
        minSdk = 36
        targetSdk = 36
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    sourceSets.getByName("main").res.srcDir("../app/src/main/res")
    sourceSets.getByName("androidTest").assets.srcDir("../app/src/androidTest/assets")
}

dependencies {
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test.uiautomator:uiautomator:2.3.0")
}
