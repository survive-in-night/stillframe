import java.net.URI
plugins { id("com.android.application") version "9.5.0" }

val site = providers.gradleProperty("StillframeSiteUrl").orNull.orEmpty()
if (!gradle.startParameter.taskNames.all { it == "wrapper" } || site.isNotEmpty()) {
    require(Regex("""https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?""").matches(site) &&
        URI(site).host != null && URI(site).port in -1..65535) {
        "Set -PStillframeSiteUrl=https://photos.example.com (HTTPS origin only)"
    }
}
android {
    namespace = "org.stillframe.admin"
    compileSdk = 36
    defaultConfig {
        applicationId = "org.stillframe.admin"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
        buildConfigField("String", "SITE", "\"" + site.trimEnd('/') + "\"")
    }
    buildFeatures { buildConfig = true }
}
