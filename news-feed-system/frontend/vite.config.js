import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: 'localhost',
    port: 5173,
    proxy: {
      '/api': process.env.NEWSAGENT_API || 'http://localhost:8080',
      '/assets/default-news.png': process.env.NEWSAGENT_API || 'http://localhost:8080',
    },
  },
});
