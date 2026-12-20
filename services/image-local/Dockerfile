# Local image generation on the Intel iGPU: OpenVINO GenAI served over the OpenAI
# image contract (services/image-local/server.py).
#
# The GPU path needs the *legacy* Intel compute runtime: the UHD Graphics 630 (Gen9.5,
# Coffee Lake) was dropped from current intel-opencl-icd releases, and the Debian 13
# archive ships no Intel OpenCL ICD at all. 22.43.24595.30 (Dec 2022) is the last
# release that drives Gen9; it needs the matching IGC and libigdgmm. Verified on the
# Dell 5070 with Mesa/Vulkan absent from the container: docs/benchmarks/2026-12-20-intel-igpu-image.md.
#
# Ubuntu 22.04 is the base of the legacy runtime packages; do not move it forward
# without re-running the benchmark, the runtime has no Gen9 support beyond it.
FROM ubuntu:22.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    VE_LOCAL_IMAGE_HOST=0.0.0.0 \
    VE_LOCAL_IMAGE_PORT=8080

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates wget libgomp1 ocl-icd-libopencl1 python3 python3-pip \
 && rm -rf /var/lib/apt/lists/*

ARG NEO_VERSION=22.43.24595.30
ARG IGC_VERSION=1.0.12504.5
WORKDIR /debs
RUN wget -q \
      "https://github.com/intel/compute-runtime/releases/download/${NEO_VERSION}/intel-opencl-icd_${NEO_VERSION}_amd64.deb" \
      "https://github.com/intel/compute-runtime/releases/download/${NEO_VERSION}/libigdgmm12_22.3.0_amd64.deb" \
      "https://github.com/intel/intel-graphics-compiler/releases/download/igc-${IGC_VERSION}/intel-igc-core_${IGC_VERSION}_amd64.deb" \
      "https://github.com/intel/intel-graphics-compiler/releases/download/igc-${IGC_VERSION}/intel-igc-opencl_${IGC_VERSION}_amd64.deb" \
 && apt-get update \
 && apt-get install -y --no-install-recommends ./*.deb \
 && rm -rf /debs /var/lib/apt/lists/*

# Pinned: 2025.3 is the last release verified to drive Gen9 through the legacy runtime.
RUN pip3 install --no-cache-dir "openvino-genai==2025.3.0" "pillow==11.3.0"

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin ve
COPY --chown=ve:ve server.py /app/server.py
USER ve
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"

ENTRYPOINT ["python3", "/app/server.py"]
