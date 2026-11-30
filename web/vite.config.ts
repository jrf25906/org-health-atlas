import fs from 'node:fs';
import path from 'node:path';
import { execFile } from 'node:child_process';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

const ALLOWED_TAXONOMIES = new Set([
  'Healthy Reset',
  'Managed Transition',
  'Acute Strain',
  'Structural Rot',
]);
const ALLOWED_CONVICTIONS = new Set(['high', 'medium', 'watch']);

function editorialNotesApiPlugin(): Plugin {
  const repoRoot = path.resolve(__dirname, '..');
  const notesPath = path.join(repoRoot, 'data', 'editorial_notes.json');
  const syncScript = path.join(repoRoot, 'pipeline', 'sync_editorial_notes.py');

  return {
    name: 'org-health-atlas-editorial-notes-api',
    configureServer(server) {
      server.middlewares.use('/api/editorial-notes', (req, res) => {
        if (req.method !== 'GET') {
          res.statusCode = 405;
          res.end(JSON.stringify({ error: 'Method not allowed' }));
          return;
        }
        try {
          const raw = fs.existsSync(notesPath) ? fs.readFileSync(notesPath, 'utf-8') : '{}';
          res.setHeader('Content-Type', 'application/json');
          res.end(raw);
        } catch (err) {
          res.statusCode = 500;
          res.end(JSON.stringify({ error: String(err) }));
        }
      });

      server.middlewares.use('/api/editorial-note', (req, res) => {
        if (req.method !== 'POST') {
          res.statusCode = 405;
          res.end(JSON.stringify({ error: 'Method not allowed' }));
          return;
        }
        let body = '';
        req.on('data', (chunk) => {
          body += chunk;
          if (body.length > 64_000) {
            res.statusCode = 413;
            res.end(JSON.stringify({ error: 'Payload too large' }));
            req.destroy();
          }
        });
        req.on('end', () => {
          try {
            const payload = JSON.parse(body || '{}');
            const companyId = String(payload.company_id || '').trim().toLowerCase();
            if (!/^[a-z0-9]{1,12}$/.test(companyId)) {
              res.statusCode = 400;
              res.end(JSON.stringify({ error: 'Invalid company_id' }));
              return;
            }
            const taxonomyRaw = payload.taxonomy ? String(payload.taxonomy).trim() : null;
            if (taxonomyRaw !== null && !ALLOWED_TAXONOMIES.has(taxonomyRaw)) {
              res.statusCode = 400;
              res.end(JSON.stringify({ error: 'Invalid taxonomy value' }));
              return;
            }
            const convictionRaw = String(payload.conviction || 'medium').trim().toLowerCase();
            const conviction = ALLOWED_CONVICTIONS.has(convictionRaw) ? convictionRaw : 'medium';
            const headline = String(payload.headline || '').trim().slice(0, 180);
            const noteBody = String(payload.note_body || '').trim().slice(0, 4000);

            const current: Record<string, unknown> = fs.existsSync(notesPath)
              ? JSON.parse(fs.readFileSync(notesPath, 'utf-8') || '{}')
              : {};

            if (!taxonomyRaw && !headline && !noteBody) {
              delete current[companyId];
            } else {
              current[companyId] = {
                company_id: companyId,
                taxonomy: taxonomyRaw,
                conviction,
                headline,
                note_body: noteBody,
                updated_at: new Date().toISOString(),
              };
            }

            fs.mkdirSync(path.dirname(notesPath), { recursive: true });
            fs.writeFileSync(notesPath, JSON.stringify(current, null, 2) + '\n', 'utf-8');

            // Sync into SQLite editorial_notes & atlas.json cleanly in background
            if (fs.existsSync(syncScript)) {
              execFile('python3', [syncScript], { cwd: repoRoot }, () => {});
            }

            res.setHeader('Content-Type', 'application/json');
            res.end(JSON.stringify({ ok: true, note: current[companyId] ?? null }));
          } catch (err) {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: String(err) }));
          }
        });
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), editorialNotesApiPlugin()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
  },
});
