import React from "react";
import { Composition, registerRoot } from "remotion";
import { Chase } from "./ChaseScene";

registerRoot(() => (
    <Composition id="Chase" component={Chase} width={360} height={640} fps={30} durationInFrames={300} />
));
