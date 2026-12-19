import {readFileSync} from "node:fs";
import {tobaSvg} from "./src/shared/scene-story.js";
const g = JSON.parse(readFileSync("src/shared/scene-story.golden.json"));
const plans = [
  {toba: true, environment: "lake", actors: {"toba": ["fish", "transform", "shout", "speak", "speak"], "samosir": ["fish", "startle", "run", "smile", "speak"]}},
  {toba: true, environment: "hill", actors: {"putri": ["walk", "speak", "walk", "speak", "walk"], "samosir": ["walk", "run", "startle", "walk", "run"], "toba": ["walk", "shout", "climb", "walk", "climb"]}},
  {toba: true, environment: "village", actors: {"toba": ["eat", "give", "speak", "point", "speak"], "putri": ["eat", "receive", "smile", "nod", "speak"]}},
];
const cues = [{start:0,frames:60},{start:60,frames:60},{start:120,frames:60},{start:180,frames:60},{start:240,frames:60}];
for (const record of g.toba) {
  plans.forEach((plan, k) => {
    const want = record.markup[k];
    const out = tobaSvg({plan, cues, frame: record.frame, frames: 300});
    let i = 0;
    while (i < Math.min(out.length, want.length) && out[i] === want[i]) i++;
    if (out !== want) {
      console.log(`frame ${record.frame} plan ${k} diff at ${i} (${out.length} vs ${want.length})`);
      console.log("A:", out.slice(Math.max(0, i - 100), i + 100));
      console.log("B:", want.slice(Math.max(0, i - 100), i + 100));
    }
  });
}
