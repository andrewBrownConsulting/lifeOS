# Storage

The 1 TB USB drive (ext4, label `storage`) mounts at `/mnt/storage` from fstab (`nofail`).

- `storage-reattach` + `storage-reattach.service`: runs whenever the drive appears; if `/mnt/storage` isn't mounted it mounts it and restarts every container that binds a path under it (Immich).
- `docker-wait-storage.conf`: drop-in for docker.service so containers start after the drive is mounted at boot.

Install:

    sudo install -m 755 storage-reattach /usr/local/bin/
    sudo install -m 644 storage-reattach.service /etc/systemd/system/
    sudo install -D -m 644 docker-wait-storage.conf /etc/systemd/system/docker.service.d/wait-storage.conf
    sudo systemctl daemon-reload && sudo systemctl enable storage-reattach.service
