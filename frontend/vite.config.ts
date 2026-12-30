import { cpSync } from 'node:fs';
import { resolve } from 'node:path';
import { defineConfig } from 'vite';

export default defineConfig({
  build: { assetsDir: 'static' },
  // Keep CJK maps, standard fonts and image decoders on the same origin as the report.
  plugins: [{
    name: 'original-report-resources',
    writeBundle(options) {
      for (const dir of ['cmaps', 'standard_fonts', 'wasm', 'iccs']) {
        cpSync(resolve('node_modules/pdfjs-dist', dir), resolve(options.dir!, 'static/pdfjs', dir), {recursive:true});
      }
    },
  }],
  server: { proxy: { '/api': 'http://127.0.0.1:8080' } },
});
