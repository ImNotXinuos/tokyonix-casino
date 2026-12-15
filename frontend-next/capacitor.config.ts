import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.tokyonix.project',
  appName: 'TOKYONIX',
  webDir: 'dist',
  // Load the same deployed Next frontend used by the Telegram Mini App.
  // This avoids Android WebView blank screens caused by local asset resolution
  // while keeping the native Capacitor bridge and Telegram deep-link flow.
  server: {
    url: 'https://tokyonix-casino.onrender.com',
    cleartext: false
  },
  android: { allowMixedContent: false }
};
export default config;
