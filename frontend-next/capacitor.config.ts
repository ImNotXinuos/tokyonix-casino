import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'com.tokyonix.project',
  appName: 'TOKYONIX',
  webDir: 'dist',
  android: {
    allowMixedContent: false
  }
};

export default config;
