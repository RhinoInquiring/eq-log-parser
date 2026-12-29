# Relay for linked damage meters

A small Cloudflare Worker (free plan) that passes damage totals between the apps in a room. It keeps them in memory
for 30 seconds, stores nothing and cannot read them: the apps encrypt them. Needs Node.js 22 or newer.

1. `npx wrangler@4 login`
2. In the Cloudflare dashboard, Workers & Pages: pick a neutral name under "Your subdomain". It is part of the address.
3. In this folder: `npx wrangler@4 deploy --name <a name nobody would guess>`

Keep the address to your group: anyone who has it can use up your free daily requests. If it gets out, deploy under
another name and remove the old one with `npx wrangler@4 delete --name <old name>`.
