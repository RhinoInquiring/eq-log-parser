// Relay for linked damage meters. An app POSTs {"id": its random id, "data": its encrypted totals} to /<room> every few
// seconds and gets everyone else's back. Held in memory only: nothing is stored, and the relay cannot read the totals.
import { DurableObject } from 'cloudflare:workers';

const MAX_BODY = 8192, MAX_PLAYERS = 12, GONE = 30_000;   // bytes, per room, ms without a word
const reply = (status, body = '') => new Response(body, { status, headers: { 'content-type': 'application/json', 'cache-control': 'no-store' } });

export class Room extends DurableObject {
  players = new Map();   // id -> { data, t }

  async fetch(request) {
    let id, data;
    try {
      ({ id, data } = await request.json());
    } catch {
      return reply(400);
    }
    if (!/^[0-9a-f]{16}$/.test(id) || typeof data !== 'string') return reply(400);
    const now = Date.now();
    for (const [k, p] of this.players) if (now - p.t > GONE) this.players.delete(k);
    if (!this.players.has(id) && this.players.size >= MAX_PLAYERS) return reply(409);
    this.players.set(id, { data, t: now });
    return reply(200, JSON.stringify([...this.players].filter(([k]) => k !== id).map(([k, p]) => ({ id: k, data: p.data, age: now - p.t }))));
  }
}

export default {
  async fetch(request, env) {
    const room = new URL(request.url).pathname.slice(1);
    if (request.method !== 'POST' || !/^[0-9a-f]{32}$/.test(room)) return reply(404);
    const body = await request.arrayBuffer();
    if (body.byteLength > MAX_BODY) return reply(413);
    return env.ROOMS.get(env.ROOMS.idFromName(room)).fetch('https://room/', { method: 'POST', body });
  },
};
