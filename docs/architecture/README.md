# architecture

Control Plane/Execution Plane, service boundaries, worker communication, artifact lifecycle and recovery design.


## Key architecture decisions

- [MVP Storage Model](../decisions/mvp-storage-model.md) — NAS for durable shared artifacts, local SSD for worker workspace/scratch, and Google Drive for off-site backup.
