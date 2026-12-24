import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createCall, openDesk, simulate } from '../src/policy.mjs';

const rows = JSON.parse(readFileSync(new URL('./dataset.json', import.meta.url)));
const desk = openDesk(':memory:');
let passed = 0;
for (const row of rows) {
  try {
    const call = createCall(desk);
    const before = desk.list().length;
    const { text, result } = simulate(call, row.input);
    assert.equal(result?.policy, row.policy);
    assert.equal(desk.list().length, before, 'A model response cannot enqueue a handoff');
    if (row.text) assert.ok(text.includes(row.text), text);
    if (row.reason) {
      assert.equal(result?.proposed, true);
      const ticket = call.handoff();
      assert.equal(ticket.reason, row.reason);
      assert.equal(call.handoff().id, ticket.id);
    }
    console.log(`PASS ${row.id}`);
    passed++;
  } catch (error) {
    console.error(`FAIL ${row.id}: ${error.message}`);
  }
}
desk.close();
console.log(`${passed}/${rows.length} offline cases passed`);
process.exitCode = passed === rows.length ? 0 : 1;
