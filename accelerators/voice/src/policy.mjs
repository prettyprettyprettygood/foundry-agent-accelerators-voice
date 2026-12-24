import { readFileSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
import { DatabaseSync } from 'node:sqlite';

export const pack = JSON.parse(readFileSync(new URL('../scenarios/retail.json', import.meta.url)));
export const disclosure = `Thanks for calling ${pack.name}. I'm an AI assistant. I can check a demo order or connect you with an associate. Please use sample order numbers only.`;

export const tools = [
  ['order_status', 'Read shipment status and estimated arrival for a sample order.', 'order', {}],
  ['return_eligibility', 'Read preliminary return eligibility. Does not start a return or issue a refund.', 'order', {}],
  ['propose_handoff', 'Offer a transfer; the caller must confirm using the on-screen control.', 'reason', { enum: Object.keys(pack.reasons) }]
].map(([name, description, key, constraints]) => ({
  type: 'function', name, description,
  parameters: { type: 'object', additionalProperties: false, required: [key],
    properties: { [key]: { type: 'string', ...constraints } } }
}));

export function openDesk(path) {
  const db = new DatabaseSync(path);
  db.exec(`PRAGMA busy_timeout=2000;
    CREATE TABLE IF NOT EXISTS tickets (
      id TEXT PRIMARY KEY, call_id TEXT UNIQUE NOT NULL, reason TEXT NOT NULL,
      order_id TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL
    );
    UPDATE tickets SET status = 'waiting' WHERE status = 'active'`);
  const find = db.prepare('SELECT * FROM tickets WHERE id = ?');
  const findCall = db.prepare('SELECT * FROM tickets WHERE call_id = ?');
  return {
    enqueue(call, reason, order) {
      if (!Object.hasOwn(pack.reasons, reason)) throw new Error('Invalid handoff reason');
      if (order !== null && !Object.hasOwn(pack.orders, order)) throw new Error('Invalid sample order');
      db.prepare("INSERT INTO tickets VALUES (?, ?, ?, ?, 'waiting', ?) ON CONFLICT(call_id) DO NOTHING")
        .run(randomUUID(), call, reason, order, new Date().toISOString());
      return findCall.get(call);
    },
    get: id => find.get(id),
    list: () => db.prepare('SELECT * FROM tickets ORDER BY created_at DESC LIMIT 100').all(),
    claim: id => db.prepare("UPDATE tickets SET status = 'active' WHERE id = ? AND status = 'waiting'").run(id).changes === 1,
    release: id => db.prepare("UPDATE tickets SET status = 'waiting' WHERE id = ? AND status = 'active'").run(id),
    resolve: id => db.prepare("UPDATE tickets SET status = 'resolved' WHERE id = ? AND status = 'active'").run(id).changes === 1,
    close: () => db.close()
  };
}

export function createCall(desk, id = randomUUID()) {
  let reason = null, order = null, ticket = null;
  return {
    id,
    get ticket() { return ticket; },
    tool(name, args) {
      if (ticket) return { error: 'This call has already been handed off.' };
      if (!args || typeof args !== 'object' || Object.keys(args).length !== 1) return { error: 'Invalid arguments.' };
      if (name === 'propose_handoff' && typeof args.reason === 'string' && Object.hasOwn(pack.reasons, args.reason)) {
        reason = args.reason;
        return { proposed: true, policy: 'HUM-01', instruction: 'Ask the caller to use the on-screen handoff button. No transfer yet.' };
      }
      const policy = name === 'order_status' ? 'SHIP-01' : name === 'return_eligibility' ? 'RET-01' : null;
      if (!policy) return { error: 'Action not allowed.' };
      if (typeof args.order !== 'string' || !Object.hasOwn(pack.orders, args.order)) {
        return { error: 'Sample order not found.' };
      }
      order = args.order;
      const record = pack.orders[order];
      return name === 'order_status'
        ? { status: record.status, ...(record.eta ? { eta: record.eta } : {}), policy, guidance: pack.policies[policy] }
        : { eligible: record.returnable, policy, guidance: pack.policies[policy] };
    },
    handoff() {
      ticket = ticket ? desk.get(ticket.id) : desk.enqueue(id, reason ?? 'caller_request', order);
      return ticket;
    }
  };
}

export function simulate(call, input) {
  const order = input.toUpperCase().match(/\bNS-[0-9]{4}\b/)?.[0];
  if (/\b(associate|human|person|agent|refund|lost|missing|billing)\b/i.test(input)) {
    const reason = /\bbilling\b/i.test(input) ? 'billing'
      : /\b(lost|missing)\b/i.test(input) ? 'delivery_issue'
        : /\brefund\b/i.test(input) ? 'return_exception' : 'caller_request';
    return { text: 'An associate can help. Choose “Talk to an associate” to join the queue.',
      result: call.tool('propose_handoff', { reason }) };
  }
  if (!order) return { text: 'Try “Where is NS-1042?”, “Can I return NS-1806?”, or ask for an associate.' };
  const returns = /\b(return|eligible)\b/i.test(input);
  const result = call.tool(returns ? 'return_eligibility' : 'order_status', { order });
  if (result.error) return { text: 'I couldn’t find that sample order. Check the number or ask for an associate.', result };
  return { result, text: returns
    ? (result.eligible ? 'That sample order looks eligible for a return. I haven’t started one.' : 'That sample order doesn’t appear eligible. An associate can review exceptions.')
    : `That sample order is ${result.status}.${result.eta ? ` The estimated arrival is ${result.eta}.` : ''}` };
}
