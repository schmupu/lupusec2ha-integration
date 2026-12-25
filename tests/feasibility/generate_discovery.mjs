// Writes discovery.json: what the add-on publishes for a few invented devices,
// produced by the add-on's own code. Needs Node 22.6+ and an add-on checkout
// (read only): node generate_discovery.mjs <path to schmupu/lupusec2ha>
import { cpSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const source = join(process.argv[2], 'packages/daemon/src');
const work = mkdtempSync(join(tmpdir(), 'discovery-'));
for (const name of ['discovery.ts', 'mapping.ts']) {
  cpSync(join(source, name), join(work, name));
  const code = readFileSync(join(work, name), 'utf8');
  writeFileSync(join(work, name), code.replaceAll("from './mapping.js'", "from './mapping.ts'"));
}
const d = await import(join(work, 'discovery.ts'));
const m = await import(join(work, 'mapping.ts'));

const topics = {
  baseTopic: 'lupusec2ha', discoveryPrefix: 'homeassistant', instance: 'lupusec',
  version: '0.5.3', panelUrl: 'http://192.0.2.20',
};
const controls = new Set(m.ALL_CONTROLS);
const device = (zone, type, typeName, family, name, values) => ({
  id: `1-00${zone}-${String(type).padStart(2, '0')}`, panelId: `XX:00aa000${zone}`,
  type, typeName, family, name, area: 1, zone, values,
});
const ok = { battery_ok: true, tamper_ok: true, reachable: true, rssi: 7 };
const panel = m.panelAsDevice({
  modes: { 1: 0, 2: 0 }, alarmEx: 0, doorContactsClosed: true,
  batteryOk: true, tamperOk: true, rssi: 1,
});
const devices = [
  [panel, m.panelSpecs(panel, true, controls)],
  ...[
    device(1, 4, 'Door/window contact', 'type_contact', 'Test Contact', { status_ex: false, alarm_status_ex: false, ...ok }),
    device(3, 48, 'Power switch meter', 'type_switch_power', 'Test Plug', { status_ex: false, power: 0, powertotal: 1, ...ok }),
    device(7, 57, 'Nuki', 'type_nuki', 'Test Lock', { nuki_state: 1, battery_ok: true }),
  ].map(x => [x, m.specsFor(x, true, controls)]),
];
const out = devices.map(([dev, specs]) => ({
  config_topic: d.configTopic(topics, dev.id),
  config: d.buildDiscovery(topics, dev, specs),
  state_topic: d.stateTopic(topics, dev.id),
  state: d.buildState(dev, specs),
}));
writeFileSync(
  new URL('discovery.json', import.meta.url),
  JSON.stringify({ status_topic: d.statusTopic(topics), devices: out }, null, 2) + '\n',
);
rmSync(work, { recursive: true });
