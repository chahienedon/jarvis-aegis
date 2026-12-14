#!/usr/bin/env node
/**
 * ECC Control Pane Server
 * Simple HTTP server for control pane dashboard
 */

const http = require('http');
const fs = require('fs');
const path = require('path');

const PORT = process.env.CONTROL_PANE_PORT || 8767;
const ECC_ROOT = process.env.ECC_ROOT || process.cwd();

const MIME_TYPES = {
  '.html': 'text/html',
  '.js': 'application/javascript',
  '.css': 'text/css',
  '.json': 'application/json',
  '.md': 'text/markdown',
};

const server = http.createServer((req, res) => {
  let filePath = path.join(ECC_ROOT, req.url === '/' ? '/docs/control-pane.html' : req.url);
  
  // Security: prevent directory traversal
  filePath = path.normalize(filePath);
  if (!filePath.startsWith(ECC_ROOT)) {
    res.writeHead(403);
    res.end('Forbidden');
    return;
  }
  
  fs.readFile(filePath, (err, content) => {
    if (err) {
      res.writeHead(404);
      res.end('Not Found');
      return;
    }
    
    const ext = path.extname(filePath);
    res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
    res.end(content);
  });
});

server.listen(PORT, () => {
  console.log(`Control Pane server running on http://localhost:${PORT}`);
});