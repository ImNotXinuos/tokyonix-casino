import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({plugins:[react()],base:'/static/next-engine/',build:{outDir:'../static/next-engine',emptyOutDir:false,sourcemap:false,target:'es2022'}});
