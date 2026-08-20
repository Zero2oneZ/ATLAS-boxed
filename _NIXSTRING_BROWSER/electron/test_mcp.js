#!/usr/bin/env node
// test_mcp.js — quick sanity test of the MCP endpoint

const http = require('http');

function rpc(method, params) {
  return new Promise((resolve, reject) => {
    const body = JSON.stringify({ jsonrpc: '2.0', id: 1, method, params });
    const req = http.request({
      hostname: '127.0.0.1',
      port: 7930,
      path: '/mcp',
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(body) }
    }, (res) => {
      let data = '';
      res.on('data', c => data += c);
      res.on('end', () => {
        try { resolve(JSON.parse(data)); } catch (e) { resolve(data); }
      });
    });
    req.on('error', reject);
    req.write(body);
    req.end();
  });
}

(async () => {
  console.log('Testing MCP endpoint on :7930…');
  try {
    const tools = await rpc('tools/list', {});
    console.log('tools/list:', JSON.stringify(tools, null, 2).substring(0, 800));

    const state = await rpc('tools/call', { name: 'browser_state', arguments: {} });
    console.log('browser_state:', JSON.stringify(state, null, 2).substring(0, 800));
  } catch (e) {
    console.error('MCP test failed:', e.message);
    process.exit(1);
  }
})();
