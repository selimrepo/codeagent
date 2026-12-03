plugins {
    kotlin("jvm") version "2.0.21"
    id("org.jetbrains.intellij.platform") version "2.2.1"
}

group = "com.codeagent"
version = "1.0.0"

repositories {
    mavenCentral()
    intellijPlatform { defaultRepositories() }
}

dependencies {
    intellijPlatform {
        intellijIdeaCommunity("2024.2")
        instrumentationTools()
        pluginVerifier()
    }
}

kotlin { jvmToolchain(21) }

tasks {
    patchPluginXml {
        sinceBuild.set("242")
        untilBuild.set provider { null }
    }
}
