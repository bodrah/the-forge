# The Forge for Android

A phone and tablet app for The Forge server. Android 8.0 (API 26) or newer.

## Get it

Download `TheForge-android.apk` from the latest GitHub release and install it.
On first start, type your server address (for example `http://192.168.1.50:7860`
or a Tailscale name) and sign in.

The app talks plain `http`, like the server. Use it on your own network or a VPN
such as Tailscale, never across the open internet.

## Build it yourself

You need JDK 17 and the Android SDK (Android Studio brings both).

```bash
cd android
./gradlew assembleDebug          # Windows: gradlew.bat assembleDebug
```

The APK lands in `app/build/outputs/apk/debug/`. Android Studio works too:
open the `android/` folder.

## Release builds and your own signing key

Release builds are signed with **your** key. Android only accepts an update that
is signed with the same key as the installed app, so make the key once and keep it safe.

1. Make a key (`keytool` comes with the JDK):

   ```bash
   keytool -genkeypair -v -keystore my-forge.jks -alias forge -keyalg RSA -keysize 4096 -validity 10000
   ```

2. Copy `keystore.properties.example` to `keystore.properties` and fill it in.
   Both files (`*.jks` and `keystore.properties`) are in `.gitignore`: never commit them.
3. Build:

   ```bash
   ./gradlew assembleRelease
   ```

Without `keystore.properties`, `assembleRelease` makes an unsigned APK.

## In-app updates

The app asks the server for `/static/apk/version.json`. To offer an update to
everyone, put your signed APK on the server as
`server/prompt_factory/web/static/apk/forge.apk` and write next to it:

```json
{ "url": "/static/apk/forge.apk", "versionCode": 2, "versionName": "1.0.01", "notes": "What changed." }
```

`versionCode` must be higher than the installed one (see `app/build.gradle.kts`).
