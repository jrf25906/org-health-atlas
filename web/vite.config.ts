import fs from 'node:fs';
import path from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

const execFileAsync = promisify(execFile);

const ALLOWED_TAXONOMIES = new Set([
  'Healthy Reset',
  'Managed Transition',
  'Acute Strain',
  'Structural Rot',
]);
const ALLOWED_CONVICTIONS = new Set(['high', 'medium', 'watch']);
const ALLOWED_HOSTS = new Set(['127.0.0.1:5173', 'localhost:5173']);
const ALLOWED_ORIGINS = new Set(['http://127.0.0.1:5173', 'http://localhost:5173']);

function editorialNotesApiPlugin(): Plugin {
  const repoRoot = path.resolve(__dirname, '..');
  const notesPath = path.join(repoRoot, 'data', 'editorial_notes.json');
  const companiesPath = path.join(repoRoot, 'pipeline', 'companies.json');
  const syncScript = path.join(repoRoot, 'pipeline', 'sync_editorial_notes.py');

  // Load valid roster IDs so unknown company_id values are rejected cleanly with 400
  const validCompanyIds = new Set<string>(
    fs.existsSync(companiesPath)
      ? (JSON.parse(fs.readFileSync(companiesPath, 'utf-8')) as Array<{ id: string }>).map((c) => c.id)
      : [],
  );

  // Serialize all mutations + SQLite/JSON syncs through one promise chain (zero concurrent write races)
  let writeChain: Promise<void> = Promise.resolve();

  return {
    name: 'org-health-atlas-editorial-notes-api',
    configureServer(server) {
      server.middlewares.use('/api/editorial-notes', (req, res) => {
        if (req.method !== 'GET') {
          res.statusCode = 405;
          res.setHeader('Content-Type', 'application/json');
          res.end(JSON.stringify({ error: 'Method not allowed' }));
          return;
        }
        try {
          const raw = fs.existsSync(notesPath) ? fs.readFileSync(notesPath, 'utf-8') : '{}';
          JSON.parse(raw); // Verify valid JSON before serving
          res.setHeader('Content-Type', 'application/json');
          res.end(raw);
        } catch (err) {
          res.statusCode = 500;
          res.setHeader('Content-Type', 'application/json');
          res.end(JSON.stringify({ error: String(err) }));
        }
      });

      server.middlewares.use('/api/editorial-note', (req, res) => {
        res.setHeader('Content-Type', 'application/json');
        if (req.method !== 'POST') {
          res.statusCode = 405;
          res.end(JSON.stringify({ error: 'Method not allowed' }));
          return;
        }

        // Strict loopback host + exact same-origin + exact application/json enforcement
        const host = String(req.headers.host || '').toLowerCase();
        if (!ALLOWED_HOSTS.has(host)) {
          res.statusCode = 403;
          res.end(JSON.stringify({ error: 'Forbidden host' }));
          return;
        }
        const origin = req.headers.origin ? String(req.headers.origin).toLowerCase() : '';
        if (!origin || origin !== `http://${host}` || !ALLOWED_ORIGINS.has(origin)) {
          res.statusCode = 403;
          res.end(JSON.stringify({ error: 'Forbidden origin (must exactly match local Atlas host)' }));
          return;
        }
        const mediaType = String(req.headers['content-type'] || '').split(';')[0].trim().toLowerCase();
        if (mediaType !== 'application/json') {
          res.statusCode = 415;
          res.end(JSON.stringify({ error: 'Content-Type must be application/json' }));
          return;
        }

        let body = '';
        let tooLarge = false;
        req.on('data', (chunk) => {
          body += chunk;
          if (body.length > 64_000) {
            tooLarge = true;
            res.statusCode = 413;
            res.end(JSON.stringify({ error: 'Payload too large' }));
            req.destroy();
          }
        });
        req.on('end', () => {
          if (tooLarge) return;
          let payload: Record<string, unknown>;
          try {
            const parsed = JSON.parse(body || '{}');
            if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
              res.statusCode = 400;
              res.end(JSON.stringify({ error: 'Request body must be a JSON object' }));
              return;
            }
            payload = parsed as Record<string, unknown>;
          } catch {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'Malformed JSON body' }));
            return;
          }

          const allowedPayloadKeys = new Set(['company_id', 'taxonomy', 'conviction', 'headline', 'note_body']);
          for (const k of Object.keys(payload)) {
            if (!allowedPayloadKeys.has(k)) {
              res.statusCode = 400;
              res.end(JSON.stringify({ error: `Unknown field '${k}'` }));
              return;
            }
          }

          if (typeof payload.company_id !== 'string') {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'company_id must be a string' }));
            return;
          }
          const companyId = payload.company_id.trim().toLowerCase();
          if (!validCompanyIds.has(companyId)) {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: `Unknown company_id '${companyId}'` }));
            return;
          }

          if (payload.taxonomy !== undefined && payload.taxonomy !== null && typeof payload.taxonomy !== 'string') {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'taxonomy must be a string or null' }));
            return;
          }
          const taxonomyRaw = typeof payload.taxonomy === 'string' && payload.taxonomy.trim()
            ? payload.taxonomy.trim()
            : null;
          if (taxonomyRaw !== null && !ALLOWED_TAXONOMIES.has(taxonomyRaw)) {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'Invalid taxonomy value' }));
            return;
          }

          if (payload.conviction !== undefined && typeof payload.conviction !== 'string') {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'conviction must be a string' }));
            return;
          }
          const convictionRaw = (typeof payload.conviction === 'string' ? payload.conviction : 'medium').trim().toLowerCase();
          if (!ALLOWED_CONVICTIONS.has(convictionRaw)) {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'Invalid conviction value' }));
            return;
          }

          if (payload.headline !== undefined && typeof payload.headline !== 'string') {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'headline must be a string' }));
            return;
          }
          if (payload.note_body !== undefined && typeof payload.note_body !== 'string') {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'note_body must be a string' }));
            return;
          }
          const headline = (typeof payload.headline === 'string' ? payload.headline : '').trim();
          const noteBody = (typeof payload.note_body === 'string' ? payload.note_body : '').trim();
          if (headline.length > 180) {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'Headline exceeds 180 character limit' }));
            return;
          }
          if (noteBody.length > 4000) {
            res.statusCode = 400;
            res.end(JSON.stringify({ error: 'Note body exceeds 4000 character limit' }));
            return;
          }

          // Queue serialized atomic JSON write + awaited SQLite/atlas.json sync
          writeChain = writeChain
            .catch(() => {})
            .then(async () => {
              let current: Record<string, unknown> = {};
              if (fs.existsSync(notesPath)) {
                const rawExisting = fs.readFileSync(notesPath, 'utf-8');
                if (!rawExisting.trim()) {
                  throw new Error('Refusing to overwrite empty editorial_notes.json (restore or initialize with {})');
                }
                const parsed = JSON.parse(rawExisting);
                if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
                  throw new Error('Refusing to overwrite malformed editorial_notes.json');
                }
                current = parsed as Record<string, unknown>;
              }

              if (!taxonomyRaw && !headline && !noteBody) {
                delete current[companyId];
              } else {
                current[companyId] = {
                  company_id: companyId,
                  taxonomy: taxonomyRaw,
                  conviction: convictionRaw,
                  headline,
                  note_body: noteBody,
                  updated_at: new Date().toISOString(),
                };
              }

              // Atomic temp-file write + rename
              fs.mkdirSync(path.dirname(notesPath), { recursive: true });
              const tmpNotes = `${notesPath}.tmp.${process.pid}.${Date.now()}`;
              fs.writeFileSync(tmpNotes, JSON.stringify(current, null, 2) + '\n', 'utf-8');
              fs.renameSync(tmpNotes, notesPath);

              // Await SQLite + atlas.json sync BEFORE acknowledging 200 OK
              await execFileAsync('python3', [syncScript], { cwd: repoRoot, timeout: 25_000 });

              res.statusCode = 200;
              res.end(JSON.stringify({ ok: true, note: current[companyId] ?? null }));
            })
            .catch((err) => {
              res.statusCode = 500;
              res.end(JSON.stringify({ error: `Persistence sync failed: ${String(err)}` }));
            });
        });
      });
    },
  };
}

export default defineConfig({
  base: './',
  plugins: [react(), editorialNotesApiPlugin()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
  },
});
