import { Composition } from "remotion";
import { Main } from "./Main";

// The plan arrives as input props; its size, fps and length set the composition.
export const Root = () => (
  <Composition
    id="Main"
    component={Main}
    width={1080}
    height={1920}
    fps={30}
    durationInFrames={30}
    defaultProps={{ plan: null as any }}
    calculateMetadata={({ props }) => ({
      width: props.plan.width,
      height: props.plan.height,
      fps: props.plan.fps,
      durationInFrames: props.plan.total_frames,
    })}
  />
);
