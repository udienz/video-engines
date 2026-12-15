import {loadSculta} from "./package/lib/index.mjs";
import fs from "node:fs";

const session = (await loadSculta()).createSession();
const result = session.eval(fs.readFileSync(0, "utf8"), {strict: true});
if (!result.ok) process.exit(3);
fs.writeFileSync("alpha.png", session.exportViewPngBytes({
  scene: true, view: "iso", size: Number(process.argv[2] ?? 1080), transparent: true, labels: false,
}));
