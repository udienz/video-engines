# Worker Hardware Profile and Media Images

- Status: Implemented in Milestone 5. The iGPU probe has not yet run on the owner's hardware.
- Code: [`packages/worker-sdk/src/ve_worker/profile.py`](../../packages/worker-sdk/src/ve_worker/profile.py), [`infrastructure/docker/worker-media.Dockerfile`](../../infrastructure/docker/worker-media.Dockerfile), [`infrastructure/compose/compose.igpu.yaml`](../../infrastructure/compose/compose.igpu.yaml)
- Decisions: [MVP Hardware Discovery](../decisions/mvp-hardware-discovery.md), [MVP Worker Runtime](../decisions/mvp-worker-runtime.md), [MVP Worker Scheduling](../decisions/mvp-worker-scheduling.md)

Nobody fills in an inventory. A worker measures its own machine and proves what it claims.

## What a worker measures

| Measure | How | Reported as |
|---|---|---|
| CPU | The affinity mask, capped by a cgroup CPU quota | `cpu_cores_total`, `cpu_cores_free` (cores minus the container's own use since the last heartbeat when it has a CPU quota, else minus the one-minute load of the host) |
| Memory | `/proc/meminfo`, replaced by the cgroup limit and usage when the container has one | `memory_mb_total`, `memory_mb_free` |
| Devices | Render nodes under `/dev/dri` | `devices_free`, and `render_nodes` in the runtime attributes |
| Storage | The store's markers and a write in its staging area; a write and free space in local scratch | `storage_ready`, `scratch_mb_free` |

These are the keys the scheduler reads ([Task Execution](task-execution.md)). A worker sends them with every worker heartbeat. Missing or stale values make the worker ineligible for resource-sensitive tasks; the Orchestrator never assumes capacity. A shared store is a mount path: SMB or NFS is the operating system's concern, and the marker files prove that the mount is there ([Artifact Storage](artifact-storage.md)).

## What a worker proves

Seeing `/dev/dri` proves nothing. A media worker runs two probes and reports each as its own capability:

- `ffmpeg.vaapi`: `vainfo` must succeed on the render node, then FFmpeg must hardware-encode a generated test pattern with `h264_vaapi`. Only then is the capability `validated`, with the path actually used (`vaapi`), the device, the driver, and the encoder.
- `ffmpeg.software`: a software `libx264` encode of the same pattern. It says the CPU path works.

A probe that cannot run to success is reported `failed` with a reason code, and the Worker Gateway revokes the capability: `probe.no_device`, `probe.vainfo_failed`, `probe.encode_failed`, `probe.tool_missing`, or `probe.timeout`. Because acceleration is a capability of its own, a task that requires `ffmpeg.vaapi` is never placed on a worker whose probe failed, and a CPU fallback cannot pass as hardware. A task may allow the CPU path by requiring `ffmpeg.software` instead.

Probes run at startup and again every `VE_PROBE_INTERVAL_SECONDS` (default one hour). A driver that breaks after a host update withdraws its capability at the next probe.

## Images and device passthrough

`worker-media.Dockerfile` builds the media worker image: FFmpeg, `vainfo`, the Intel media driver, the worker SDK, and the [media adapters](../../workers/media/README.md). It holds no database or broker client and starts no privileged process. Its default command only prints this profile.

An iGPU is granted at run time with one render node and the render group, nothing else:

```bash
make probe                                                    # any host: the CPU path, no device
VE_RENDER_GID=$(getent group render | cut -d: -f3) make probe-igpu   # a host with an Intel iGPU
```

`compose.igpu.yaml` passes `/dev/dri/renderD128` and adds the group. There is no `privileged`, no `/dev` bind, and no network. Both commands print the profile as JSON and exit.

## Validating on the owner's hardware

Run `make probe-igpu` on each node with an Intel iGPU. The output must show `ffmpeg.vaapi` as `validated` with `path: vaapi`. If it shows `failed`, the reason code says which layer to fix (device permissions, driver, or the encode). We did not run this on the owner's hardware in Milestone 5; the probe was tested against fake devices and failing probes, and the CPU path was run in the image. Benchmarks that set real concurrency and timeouts are Milestone 8.
