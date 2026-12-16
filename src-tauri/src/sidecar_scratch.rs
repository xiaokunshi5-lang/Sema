//! Per-launch workspace for the Windows PyInstaller bootloader.

use std::fs::{self, File, OpenOptions, TryLockError};
use std::io;
use std::os::windows::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x400;
const LEASE_NAME: &str = "lease";
const RUN_PREFIX: &str = "run-";
static RUN_SEQUENCE: AtomicU64 = AtomicU64::new(0);

pub(super) struct Scratch {
    directory: PathBuf,
    lease: Option<File>,
}

impl Scratch {
    pub(super) fn new(project: &Path) -> io::Result<Self> {
        let root = project.join("sidecar-scratch");
        match fs::create_dir(&root) {
            Ok(()) => (),
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => (),
            Err(error) => return Err(error),
        }
        if !regular_directory(&root)? {
            return Err(io::Error::other("invalid Sidecar scratch directory"));
        }

        // Serialize lease publication and recovery scans across host instances.
        let gate_path = root.join("cleanup.lock");
        let gate = open_lock(&gate_path, true)?;
        if let Err(error) = gate.try_lock() {
            return Err(io::Error::other(format!(
                "Sidecar scratch directory is busy: {error}"
            )));
        }
        sweep(&root)?;
        let timestamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let sequence = RUN_SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let directory = root.join(format!(
            "{RUN_PREFIX}{:08x}-{timestamp:032x}-{sequence:016x}",
            std::process::id()
        ));
        fs::create_dir(&directory)?;
        let mut scratch = Self {
            directory,
            lease: None,
        };
        let lease = open_lock(&scratch.directory.join(LEASE_NAME), true)?;
        lease.lock()?;
        scratch.lease = Some(lease);
        Ok(scratch)
    }

    pub(super) fn path(&self) -> &Path {
        &self.directory
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        // The caller has terminated the owned job by this point. A transient
        // file lock can leave this directory for a later launch to recover.
        if let Err(error) = remove_run(&self.directory, self.lease.take()) {
            if error.kind() != io::ErrorKind::NotFound {
                tracing::warn!(%error, "could not remove Sidecar scratch directory");
            }
        }
    }
}

fn open_lock(path: &Path, create: bool) -> io::Result<File> {
    use std::os::windows::fs::OpenOptionsExt;
    // Open the entry itself and reject reparse points. Opening a lock must not
    // resolve a symlink or other externally redirected file.
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(create)
        .truncate(false)
        .custom_flags(0x0020_0000) // FILE_FLAG_OPEN_REPARSE_POINT
        .open(path)?;
    let metadata = file.metadata()?;
    if !metadata.is_file() || metadata.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
        return Err(io::Error::other("invalid Sidecar scratch lock"));
    }
    Ok(file)
}

fn regular_directory(path: &Path) -> io::Result<bool> {
    let metadata = fs::symlink_metadata(path)?;
    Ok(metadata.is_dir() && metadata.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT == 0)
}

fn is_run_name(name: &str) -> bool {
    let Some(suffix) = name.strip_prefix(RUN_PREFIX) else {
        return false;
    };
    let parts: Vec<_> = suffix.split('-').collect();
    parts.len() == 3
        && [8, 32, 16].into_iter().zip(parts).all(|(length, part)| {
            part.len() == length && part.bytes().all(|byte| byte.is_ascii_hexdigit())
        })
}

fn remove_run(path: &Path, lease: Option<File>) -> io::Result<()> {
    if !regular_directory(path)? {
        return Err(io::Error::other("invalid Sidecar scratch run"));
    }
    // Keep the lease until the run contents are gone so partial cleanup can
    // be retried on the next launch.
    for entry in fs::read_dir(path)? {
        let entry = entry?;
        if entry.file_name() == LEASE_NAME {
            continue;
        }
        if entry.file_type()?.is_dir() {
            fs::remove_dir_all(entry.path())?;
        } else {
            fs::remove_file(entry.path())?;
        }
    }
    if lease.is_some() {
        fs::remove_file(path.join(LEASE_NAME))?;
    }
    drop(lease);
    fs::remove_dir(path)
}

fn sweep(root: &Path) -> io::Result<()> {
    for entry in fs::read_dir(root)? {
        let entry = entry?;
        if !entry.file_name().to_str().is_some_and(is_run_name) {
            continue;
        }
        let path = entry.path();
        if !regular_directory(&path).unwrap_or(false) {
            continue;
        }
        let Ok(lease) = open_lock(&path.join(LEASE_NAME), false) else {
            continue;
        };
        match lease.try_lock() {
            Ok(()) => {
                // The root gate prevents another host from creating or
                // scanning runs while the abandoned directory is removed.
                if let Err(error) = remove_run(&path, Some(lease)) {
                    if error.kind() != io::ErrorKind::NotFound {
                        tracing::warn!(%error, "could not recover Sidecar scratch directory");
                    }
                }
            }
            Err(TryLockError::WouldBlock) => (),
            Err(TryLockError::Error(error)) => {
                tracing::warn!(%error, "could not inspect Sidecar scratch lease")
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scratch_recovers_only_abandoned_runs_with_leases() {
        let project = std::env::temp_dir().join(format!(
            "sema scratch 验收 {}-{}",
            std::process::id(),
            RUN_SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&project).unwrap();
        let first = Scratch::new(&project).unwrap();
        let root = first.path().parent().unwrap();
        let abandoned = root.join(format!("{RUN_PREFIX}{:08x}-{:032x}-{:016x}", 1, 2, 3));
        let unmarked = root.join(format!("{RUN_PREFIX}{:08x}-{:032x}-{:016x}", 1, 2, 4));
        let unrelated = root.join("_MEI123456");
        for directory in [&abandoned, &unmarked, &unrelated] {
            fs::create_dir(directory).unwrap();
            fs::write(directory.join("sentinel"), b"data").unwrap();
        }
        File::create(abandoned.join(LEASE_NAME)).unwrap();
        let second = Scratch::new(&project).unwrap();
        let second_path = second.path().to_owned();
        assert!(second_path.starts_with(root));
        assert!(first.path().is_dir());
        assert!(!abandoned.exists());
        assert!(unmarked.join("sentinel").is_file());
        assert!(unrelated.join("sentinel").is_file());
        drop(second);
        assert!(!second_path.exists());
        let first_path = first.path().to_owned();
        drop(first);
        assert!(!first_path.exists());
        fs::remove_dir_all(project).unwrap();
    }
}
