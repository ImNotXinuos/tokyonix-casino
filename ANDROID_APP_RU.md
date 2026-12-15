# TOKYONIX Android APK

Android build uses Capacitor 7. The existing Telegram Mini App build remains unchanged.

## Authentication

The native APK starts Telegram Login using Authorization Code + PKCE. The backend validates Telegram's signed ID token and issues a short-lived app session. The app keeps the session token in memory only; closing the process requires signing in again. Telegram Mini App authentication continues to use signed initData.

Render environment:
- TELEGRAM_LOGIN_CLIENT_ID
- TELEGRAM_LOGIN_CLIENT_SECRET
- TELEGRAM_LOGIN_REDIRECT_URI = https://tokyonix-casino.onrender.com/api/auth/telegram/callback
- ANDROID_APP_URL_SCHEME = com.tokyonix.project

## Build

GitHub Actions builds a debug APK and publishes it as the `tokyonix-android-debug` artifact. The callback deep link is added to the generated Android manifest during the workflow.
