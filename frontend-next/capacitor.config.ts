import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.tokyonix.project',
  appName: 'TOKYONIX',
  // Bundle the web app inside the APK. API calls still go to Render from src/api.ts.
  // A remote server.url bypasses this bundle and can leave Android WebView blank.
  webDir: 'dist',
  android: { allowMixedContent: false }
};
export default config;
