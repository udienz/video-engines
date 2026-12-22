// Only the image build supplies modules. Never resolve package names from a skill.
import {readFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {BoxGeometry} from 'three';
import {interpolate} from 'remotion';
import {createElement} from 'react';

const raw = readFileSync('package-lock.json');
const locked = JSON.parse(raw).packages;
const declared = JSON.parse(readFileSync('package.json')).dependencies;
const packages = {};
for (const name of ['three', 'remotion', 'react', '@remotion/three', '@react-three/fiber']) {
  const key = 'node_modules/' + name;
  const installed = JSON.parse(readFileSync(key + '/package.json'));
  if (installed.name !== name || !locked[key].integrity || installed.version !== locked[key].version ||
      declared[name] !== installed.version || locked[''].dependencies[name] !== installed.version) {
    throw new Error(`Unverified renderer dependency: ${name}`);
  }
  await import(name);
  packages[name] = installed.version;
}
if (new BoxGeometry().attributes.position.count !== 24 ||
    interpolate(0.5,[0,1],[0,10]) !== 5 || createElement('div').type !== 'div') {
  throw new Error('Renderer runtime smoke failed');
}
console.log(JSON.stringify({packages, lock: createHash('sha256').update(raw).digest('hex')}));
