# TOKYONIX Android APK

The Android wrapper uses Capacitor 7 and packages the existing React application. The Telegram Mini App build remains unchanged.

## Build locally

From `frontend-next`:

1. Install dependencies: `npm install`
2. Build the Android web bundle: `npm run build:capacitor`
3. Generate the Android project once: `npm run android:add`
4. Sync web assets and plugins: `npm run android:sync`
5. Open the project in Android Studio: `npm run android:open`

In Android Studio, build the debug APK or create a signed release APK.

## Automated build

The GitHub Actions workflow `.github/workflows/android-apk.yml` builds a debug APK on pull requests affecting the frontend and on manual workflow dispatch. The APK is published as the `tokyonix-android-debug` workflow artifact.

## Authentication limitation — do not bypass

The current TOKYONIX backend authenticates players using Telegram Web App `initData`. The standalone Capacitor app does not receive Telegram `initData` automatically. Therefore this first packaging stage creates the Android shell and build pipeline, but standalone sign-in is not complete yet.

Do not fabricate `initData`, trust a client-supplied Telegram user ID, or disable backend authentication. A separate secure native sign-in flow and server-side token/session validation must be designed before the APK can be used as an independent client. The Telegram Mini App authentication path must remain unchanged.
