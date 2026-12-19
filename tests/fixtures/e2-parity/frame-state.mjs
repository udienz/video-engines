// Prints the HyperFrames frame state of one fixture at named frames, as JSON.
// Usage: node frame-state.mjs SCENE_STATE_JS PROPS_JSON FRAME[,FRAME...]
// The Python parity test (tests/unit/test_render_parity.py) compares the output with the golden
// file beside this script, so a change in the shared caption/scene rule is a test failure on both
// renderers rather than a quiet difference between them.
import {readFileSync} from "node:fs";
import {pathToFileURL} from "node:url";

const [stateModule, propsFile, frameList] = process.argv.slice(2);
const {frameState} = await import(pathToFileURL(stateModule).href);
const props = JSON.parse(readFileSync(propsFile, "utf8"));
const frames = frameList.split(",").map(Number);
const out = frames.map((frame) => ({frame, state: frameState(props, frame)}));
process.stdout.write(JSON.stringify(out));
