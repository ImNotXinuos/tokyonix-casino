import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => {
  const isCapacitor = mode === 'capacitor';

  return {
    plugins: [react()],
    base: isCapacitor ? './' : '/static/next-engine/',
    build: {
      outDir: isCapacitor ? 'dist' : '../static/next-engine',
      emptyOutDir: isCapacitor,
      sourcemap: false,
      target: 'es2022'
    }
  };
});
