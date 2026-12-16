import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  // Load `.env*` files (all prefixes) so VITE_API_URL is available during config.
  const env = loadEnv(mode, process.cwd(), '');

  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        '/api': {
          target: env.VITE_API_URL || 'http://localhost:8001',
          changeOrigin: true,
        },
      },
    },
    build: {
      // Recharts is intentionally isolated behind a lazy route; allow its vendor chunk.
      chunkSizeWarningLimit: 700,
      rollupOptions: {
        output: {
          // Split large, rarely-changing vendors into cacheable chunks.
          manualChunks(id) {
            if (!id.includes('node_modules')) return undefined;
            if (id.includes('recharts') || id.includes('d3-')) return 'charts-vendor';
            if (
              id.includes('react-markdown') ||
              id.includes('remark') ||
              id.includes('micromark') ||
              id.includes('mdast') ||
              id.includes('hast') ||
              id.includes('unified')
            ) {
              return 'markdown-vendor';
            }
            if (id.includes('lucide-react')) return 'icons-vendor';
            if (
              id.includes('react-dom') ||
              id.includes('scheduler') ||
              id.includes('/react/') ||
              id.includes('/react@')
            ) {
              return 'react-vendor';
            }
            return undefined;
          },
        },
      },
    },
  };
});
