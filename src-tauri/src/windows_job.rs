//! Windows job-object ownership for Tauri-launched Sidecar process trees.
//!
//! The Sidecar is a PyInstaller bootloader that owns the Python server and, on
//! the overlay path, a second native process. Closing the host-side stdin pipe
//! only asks a healthy Python process to shut down: it cannot run when the host
//! is terminated abruptly and it never reaches grandchildren. A job object
//! gives the kernel ownership instead. The job is created with
//! `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, so closing the last handle - which the
//! kernel does for every handle when the host exits, including
//! `TerminateProcess` - terminates every process still assigned to the job.
//!
//! The owned child is created atomically inside the job with
//! `PROC_THREAD_ATTRIBUTE_JOB_LIST` and `STARTUPINFOEXW`, so there is no window
//! between process creation and job assignment and an abruptly killed host
//! cannot leave a suspended orphan. Only the sidecar's stdin/stdout pipes and
//! the inherited stderr are passed through `PROC_THREAD_ATTRIBUTE_HANDLE_LIST`.
//! Descendants join the job by inheritance and cannot break away because the
//! job does not set `JOB_OBJECT_LIMIT_BREAKAWAY_OK`. Attached (externally
//! started) backends are never placed in a job; only children this host spawns
//! are owned.

use std::ffi::{c_void, OsStr};
use std::fs::File;
use std::io;
use std::mem::{size_of, zeroed};
use std::os::windows::ffi::OsStrExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::os::windows::process::ExitStatusExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus};
use std::ptr::{null, null_mut};

use windows_sys::Win32::Foundation::{
    CloseHandle, DuplicateHandle, DUPLICATE_SAME_ACCESS, GENERIC_WRITE, HANDLE,
    INVALID_HANDLE_VALUE, WAIT_FAILED, WAIT_OBJECT_0, WAIT_TIMEOUT,
};
use windows_sys::Win32::Security::SECURITY_ATTRIBUTES;
use windows_sys::Win32::Storage::FileSystem::{
    CreateFileW, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING,
};
use windows_sys::Win32::System::Console::{GetStdHandle, STD_ERROR_HANDLE};
use windows_sys::Win32::System::Environment::{FreeEnvironmentStringsW, GetEnvironmentStringsW};
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectBasicProcessIdList,
    JobObjectExtendedLimitInformation, QueryInformationJobObject, SetInformationJobObject,
    TerminateJobObject, JOBOBJECT_BASIC_PROCESS_ID_LIST, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows_sys::Win32::System::Pipes::CreatePipe;
use windows_sys::Win32::System::Threading::{
    CreateProcessW, DeleteProcThreadAttributeList, GetCurrentProcess, GetExitCodeProcess,
    InitializeProcThreadAttributeList, TerminateProcess, UpdateProcThreadAttribute,
    WaitForSingleObject, CREATE_UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO_PRESENT, INFINITE,
    LPPROC_THREAD_ATTRIBUTE_LIST, PROCESS_INFORMATION, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
    PROC_THREAD_ATTRIBUTE_JOB_LIST, STARTF_USESTDHANDLES, STARTUPINFOEXW,
};

/// Upper bound for one `JobObjectBasicProcessIdList` snapshot. A Sidecar tree
/// is the bootloader, the Python server and at most a handful of helpers.
const PROCESS_ID_LIST_CAPACITY: usize = 64;

/// A kernel job object that terminates its members when the last handle closes.
pub struct JobObject {
    handle: HANDLE,
}

// A job handle is a process-wide kernel handle with no thread affinity. The
// manager shares it between the Tauri thread and the child watcher, always
// behind its own mutex.
unsafe impl Send for JobObject {}
unsafe impl Sync for JobObject {}

impl JobObject {
    /// Create an unnamed, non-inheritable job with kill-on-close semantics.
    pub fn new_kill_on_close() -> io::Result<Self> {
        Self::create(None)
    }

    /// Create a named job for tests that must prove the child joined this
    /// exact job rather than a job inherited from the host.
    #[cfg(test)]
    pub fn new_named_kill_on_close(name: &str) -> io::Result<Self> {
        let name = wide_null(OsStr::new(name));
        Self::create(Some(&name))
    }

    fn create(name: Option<&[u16]>) -> io::Result<Self> {
        let handle = unsafe { CreateJobObjectW(null(), name.map_or(null(), |name| name.as_ptr())) };
        if handle.is_null() {
            return Err(io::Error::last_os_error());
        }
        let job = Self { handle };
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let configured = unsafe {
            SetInformationJobObject(
                job.handle,
                JobObjectExtendedLimitInformation,
                std::ptr::addr_of!(limits).cast::<c_void>(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if configured == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(job)
    }

    /// Spawn `command` so that it is a member of this job from the moment
    /// `CreateProcessW` returns.
    pub fn spawn_owned(
        &self,
        command: &mut Command,
        creation_flags: u32,
    ) -> Result<OwnedChild, OwnedSpawnError> {
        let program = resolve_program(command.get_program()).map_err(OwnedSpawnError::Program)?;
        let program_wide = wide_null(program.as_os_str());
        let mut command_line = build_command_line(&program, command.get_args());
        let environment =
            build_environment_block(command.get_envs()).map_err(OwnedSpawnError::Environment)?;
        let current_dir = match command.get_current_dir() {
            Some(dir) => {
                let absolute = std::path::absolute(dir).map_err(OwnedSpawnError::CurrentDir)?;
                Some(wide_null(absolute.as_os_str()))
            }
            None => None,
        };

        let (stdin_read, stdin_write) = inheritable_pipe().map_err(OwnedSpawnError::Pipe)?;
        let (stdout_read, stdout_write) = inheritable_pipe().map_err(OwnedSpawnError::Pipe)?;
        let stderr_write = inheritable_stderr().map_err(OwnedSpawnError::Stderr)?;

        let handles = [
            stdin_read.as_raw_handle() as HANDLE,
            stdout_write.as_raw_handle() as HANDLE,
            stderr_write.as_raw_handle() as HANDLE,
        ];
        let job_handles = [self.handle];

        let mut attributes = AttributeList::new(2).map_err(OwnedSpawnError::AttributeList)?;
        attributes
            .update(
                PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                handles.as_ptr().cast(),
                size_of_val(&handles),
            )
            .map_err(OwnedSpawnError::AttributeList)?;
        attributes
            .update(
                PROC_THREAD_ATTRIBUTE_JOB_LIST,
                job_handles.as_ptr().cast(),
                size_of_val(&job_handles),
            )
            .map_err(OwnedSpawnError::AttributeList)?;

        let mut startup: STARTUPINFOEXW = unsafe { zeroed() };
        startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        startup.StartupInfo.hStdInput = stdin_read.as_raw_handle() as HANDLE;
        startup.StartupInfo.hStdOutput = stdout_write.as_raw_handle() as HANDLE;
        startup.StartupInfo.hStdError = stderr_write.as_raw_handle() as HANDLE;
        startup.lpAttributeList = attributes.list;

        let mut process: PROCESS_INFORMATION = unsafe { zeroed() };
        let created = unsafe {
            CreateProcessW(
                program_wide.as_ptr(),
                command_line.as_mut_ptr(),
                null(),
                null(),
                1,
                creation_flags | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
                environment.as_ptr().cast(),
                current_dir.as_ref().map_or(null(), |dir| dir.as_ptr()),
                &startup.StartupInfo,
                &mut process,
            )
        };
        if created == 0 {
            return Err(OwnedSpawnError::Spawn(io::Error::last_os_error()));
        }

        // The child is already a job member; there is no assignment step.
        drop(unsafe { OwnedHandle::from_raw_handle(process.hThread) });
        // The child ends close when `stdin_read`, `stdout_write` and
        // `stderr_write` drop at the end of this function; only the parent ends
        // become `OwnedChild` I/O.
        Ok(OwnedChild {
            process: unsafe { OwnedHandle::from_raw_handle(process.hProcess) },
            pid: process.dwProcessId,
            stdin: Some(File::from(stdin_write)),
            stdout: Some(File::from(stdout_read)),
        })
    }

    /// Assign an already-spawned child. Production uses the atomic job list;
    /// this remains for the job primitive tests.
    pub fn assign_child(&self, child: &Child) -> io::Result<()> {
        let assigned =
            unsafe { AssignProcessToJobObject(self.handle, child.as_raw_handle() as HANDLE) };
        if assigned == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    /// Terminate every process currently assigned to the job.
    pub fn terminate(&self, exit_code: u32) -> io::Result<()> {
        let terminated = unsafe { TerminateJobObject(self.handle, exit_code) };
        if terminated == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    /// Snapshot the process ids currently assigned to the job. Used by tests to
    /// prove that a grandchild inherited membership and was reaped.
    pub fn process_ids(&self) -> io::Result<Vec<u32>> {
        let mut buffer = vec![0usize; process_id_list_words()];
        let mut returned = 0u32;
        let queried = unsafe {
            QueryInformationJobObject(
                self.handle,
                JobObjectBasicProcessIdList,
                buffer.as_mut_ptr().cast::<c_void>(),
                (buffer.len() * size_of::<usize>()) as u32,
                &mut returned,
            )
        };
        if queried == 0 {
            return Err(io::Error::last_os_error());
        }
        let list = buffer.as_ptr().cast::<JOBOBJECT_BASIC_PROCESS_ID_LIST>();
        let count =
            unsafe { (*list).NumberOfProcessIdsInList as usize }.min(PROCESS_ID_LIST_CAPACITY);
        let ids = unsafe { (*list).ProcessIdList.as_ptr() };
        Ok((0..count)
            .map(|index| unsafe { *ids.add(index) } as u32)
            .collect())
    }
}

fn process_id_list_words() -> usize {
    let header = size_of::<JOBOBJECT_BASIC_PROCESS_ID_LIST>() - size_of::<usize>();
    (header + PROCESS_ID_LIST_CAPACITY * size_of::<usize>()).div_ceil(size_of::<usize>())
}

impl Drop for JobObject {
    fn drop(&mut self) {
        // Closing the last handle triggers kill-on-close for any member that is
        // still alive, which is what makes an abrupt host exit safe.
        unsafe {
            CloseHandle(self.handle);
        }
    }
}

/// A Windows child that owns only the parent ends of the sidecar's pipes and a
/// process handle. It mirrors the `Child` methods used by the sidecar manager:
/// `id`, `wait`, `try_wait`, `kill`, and the public `stdin`/`stdout` fields.
pub struct OwnedChild {
    process: OwnedHandle,
    pid: u32,
    pub stdin: Option<File>,
    pub stdout: Option<File>,
}

impl OwnedChild {
    pub fn id(&self) -> u32 {
        self.pid
    }

    pub fn wait(&mut self) -> io::Result<ExitStatus> {
        let status =
            unsafe { WaitForSingleObject(self.process.as_raw_handle() as HANDLE, INFINITE) };
        if status == WAIT_FAILED {
            return Err(io::Error::last_os_error());
        }
        self.exit_status()
    }

    pub fn try_wait(&mut self) -> io::Result<Option<ExitStatus>> {
        let status = unsafe { WaitForSingleObject(self.process.as_raw_handle() as HANDLE, 0) };
        match status {
            WAIT_OBJECT_0 => self.exit_status().map(Some),
            WAIT_TIMEOUT => Ok(None),
            WAIT_FAILED => Err(io::Error::last_os_error()),
            _ => Err(io::Error::last_os_error()),
        }
    }

    pub fn kill(&mut self) -> io::Result<()> {
        let killed = unsafe { TerminateProcess(self.process.as_raw_handle() as HANDLE, 1) };
        if killed == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }

    fn exit_status(&self) -> io::Result<ExitStatus> {
        let mut code = 0u32;
        let ok = unsafe { GetExitCodeProcess(self.process.as_raw_handle() as HANDLE, &mut code) };
        if ok == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(ExitStatus::from_raw(code))
    }
}

/// Failure while creating a job-owned child.
#[derive(Debug)]
pub enum OwnedSpawnError {
    CreateJob(io::Error),
    Program(io::Error),
    Environment(io::Error),
    CurrentDir(io::Error),
    Pipe(io::Error),
    Stderr(io::Error),
    AttributeList(io::Error),
    Spawn(io::Error),
}

impl std::fmt::Display for OwnedSpawnError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::CreateJob(error) => write!(f, "failed to create sidecar job object: {error}"),
            Self::Program(error) => write!(f, "failed to resolve sidecar program path: {error}"),
            Self::Environment(error) => write!(f, "failed to build sidecar environment: {error}"),
            Self::CurrentDir(error) => {
                write!(f, "failed to resolve sidecar working directory: {error}")
            }
            Self::Pipe(error) => write!(f, "failed to create sidecar pipe: {error}"),
            Self::Stderr(error) => write!(f, "failed to prepare sidecar stderr: {error}"),
            Self::AttributeList(error) => {
                write!(f, "failed to configure sidecar process attributes: {error}")
            }
            Self::Spawn(error) => write!(f, "failed to spawn job-owned sidecar: {error}"),
        }
    }
}

impl std::error::Error for OwnedSpawnError {}

/// Spawn a child that is a member of a fresh kill-on-close job from birth.
pub fn spawn_owned(
    command: &mut Command,
    creation_flags: u32,
) -> Result<(OwnedChild, JobObject), OwnedSpawnError> {
    let job = JobObject::new_kill_on_close().map_err(OwnedSpawnError::CreateJob)?;
    let child = job.spawn_owned(command, creation_flags)?;
    Ok((child, job))
}

struct AttributeList {
    // The list points into this allocation; keep it alive for the list's
    // lifetime. The underscore suppresses the unused-field lint.
    _buffer: Vec<u8>,
    list: LPPROC_THREAD_ATTRIBUTE_LIST,
}

impl AttributeList {
    fn new(attributes: u32) -> io::Result<Self> {
        let mut size = 0usize;
        unsafe {
            InitializeProcThreadAttributeList(null_mut(), attributes, 0, &mut size);
        }
        if size == 0 {
            return Err(io::Error::last_os_error());
        }
        let mut buffer = vec![0u8; size];
        let list = buffer.as_mut_ptr().cast::<c_void>();
        let initialized =
            unsafe { InitializeProcThreadAttributeList(list, attributes, 0, &mut size) };
        if initialized == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(Self {
            _buffer: buffer,
            list,
        })
    }

    fn update(&mut self, attribute: u32, value: *const c_void, size: usize) -> io::Result<()> {
        let updated = unsafe {
            UpdateProcThreadAttribute(
                self.list,
                0,
                attribute as usize,
                value,
                size,
                null_mut(),
                null(),
            )
        };
        if updated == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok(())
    }
}

impl Drop for AttributeList {
    fn drop(&mut self) {
        unsafe {
            DeleteProcThreadAttributeList(self.list);
        }
    }
}

fn resolve_program(program: &OsStr) -> io::Result<PathBuf> {
    let path = Path::new(program);
    if path.is_absolute() {
        return Ok(path.to_path_buf());
    }
    Err(io::Error::new(
        io::ErrorKind::InvalidInput,
        "owned spawn requires an absolute program path; PATH search is not used",
    ))
}

fn wide_null(value: &OsStr) -> Vec<u16> {
    value.encode_wide().chain(std::iter::once(0)).collect()
}

fn inheritable_pipe() -> io::Result<(OwnedHandle, OwnedHandle)> {
    let attributes = SECURITY_ATTRIBUTES {
        nLength: size_of::<SECURITY_ATTRIBUTES>() as u32,
        lpSecurityDescriptor: null_mut(),
        bInheritHandle: 1,
    };
    let mut read = null_mut();
    let mut write = null_mut();
    let created = unsafe { CreatePipe(&mut read, &mut write, &attributes, 0) };
    if created == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(unsafe {
        (
            OwnedHandle::from_raw_handle(read),
            OwnedHandle::from_raw_handle(write),
        )
    })
}

fn inheritable_stderr() -> io::Result<OwnedHandle> {
    let stderr = unsafe { GetStdHandle(STD_ERROR_HANDLE) };
    if !stderr.is_null() && stderr != INVALID_HANDLE_VALUE {
        return duplicate_inheritable(stderr);
    }
    // A GUI host can have no stderr. `NUL` preserves the write-stderr contract
    // without making the sidecar spawn fail.
    let name = wide_null(OsStr::new("NUL"));
    let nul = unsafe {
        CreateFileW(
            name.as_ptr(),
            GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            null(),
            OPEN_EXISTING,
            0,
            null_mut(),
        )
    };
    if nul == INVALID_HANDLE_VALUE {
        return Err(io::Error::last_os_error());
    }
    let nul = unsafe { OwnedHandle::from_raw_handle(nul) };
    duplicate_inheritable(nul.as_raw_handle() as HANDLE)
}

fn duplicate_inheritable(handle: HANDLE) -> io::Result<OwnedHandle> {
    let mut duplicate = null_mut();
    let duplicated = unsafe {
        DuplicateHandle(
            GetCurrentProcess(),
            handle,
            GetCurrentProcess(),
            &mut duplicate,
            0,
            1,
            DUPLICATE_SAME_ACCESS,
        )
    };
    if duplicated == 0 {
        return Err(io::Error::last_os_error());
    }
    Ok(unsafe { OwnedHandle::from_raw_handle(duplicate) })
}

fn build_command_line<'a>(program: &Path, args: impl Iterator<Item = &'a OsStr>) -> Vec<u16> {
    let mut command_line = Vec::new();
    append_quoted(&mut command_line, program.as_os_str());
    for arg in args {
        command_line.push(b' ' as u16);
        append_quoted(&mut command_line, arg);
    }
    command_line.push(0);
    command_line
}

/// Append one argument using the CRT/MSVC quoting rules. The executable path is
/// passed separately as `lpApplicationName`, so this only has to produce a
/// faithful `lpCommandLine` for the child's `argv`.
fn append_quoted(command_line: &mut Vec<u16>, argument: &OsStr) {
    let argument: Vec<u16> = argument.encode_wide().collect();
    let needs_quotes = argument.is_empty()
        || argument
            .iter()
            .any(|unit| *unit == b' ' as u16 || *unit == b'\t' as u16 || *unit == b'"' as u16);
    if needs_quotes {
        command_line.push(b'"' as u16);
    }
    let mut backslashes = 0usize;
    for unit in argument {
        if unit == b'\\' as u16 {
            backslashes += 1;
            command_line.push(unit);
            continue;
        }
        if unit == b'"' as u16 {
            // 2n backslashes followed by a quote become n literal backslashes
            // and an escaped quote. The n originals are already written.
            for _ in 0..backslashes {
                command_line.push(b'\\' as u16);
            }
            command_line.push(b'\\' as u16);
        }
        backslashes = 0;
        command_line.push(unit);
    }
    if needs_quotes {
        // 2n trailing backslashes before the closing quote become n literal
        // backslashes and the delimiter. The n originals are already written.
        for _ in 0..backslashes {
            command_line.push(b'\\' as u16);
        }
        command_line.push(b'"' as u16);
    }
}

fn build_environment_block<'a>(
    overrides: impl Iterator<Item = (&'a OsStr, Option<&'a OsStr>)>,
) -> io::Result<Vec<u16>> {
    let block = unsafe { GetEnvironmentStringsW() };
    if block.is_null() {
        return Err(io::Error::last_os_error());
    }
    let mut entries: Vec<Vec<u16>> = Vec::new();
    let mut cursor = block;
    loop {
        let mut length = 0usize;
        while unsafe { *cursor.add(length) } != 0 {
            length += 1;
        }
        if length == 0 {
            break;
        }
        entries.push(unsafe { std::slice::from_raw_parts(cursor, length) }.to_vec());
        cursor = unsafe { cursor.add(length + 1) };
    }
    unsafe { FreeEnvironmentStringsW(block) };

    for (key, value) in overrides {
        let key = key.encode_wide().collect::<Vec<u16>>();
        entries.retain(|entry| !eq_key_ignore_case(entry_key(entry), &key));
        if let Some(value) = value {
            let mut entry = key.clone();
            entry.push(b'=' as u16);
            entry.extend(value.encode_wide());
            entries.push(entry);
        }
    }

    entries.sort_by(|left, right| {
        let left = entry_key(left);
        let right = entry_key(right);
        left.iter()
            .map(|unit| ascii_lower(*unit))
            .cmp(right.iter().map(|unit| ascii_lower(*unit)))
    });

    let mut result = Vec::new();
    for entry in entries {
        result.extend_from_slice(&entry);
        result.push(0);
    }
    result.push(0);
    Ok(result)
}

fn entry_key(entry: &[u16]) -> &[u16] {
    // Drive-letter entries such as `=C:=C:\...` are not names we override.
    if entry.first() == Some(&(b'=' as u16)) {
        return entry;
    }
    match entry.iter().position(|unit| *unit == b'=' as u16) {
        Some(index) => &entry[..index],
        None => entry,
    }
}

fn eq_key_ignore_case(left: &[u16], right: &[u16]) -> bool {
    left.len() == right.len()
        && left
            .iter()
            .zip(right)
            .all(|(left, right)| ascii_lower(*left) == ascii_lower(*right))
}

fn ascii_lower(unit: u16) -> u16 {
    if (b'A' as u16..=b'Z' as u16).contains(&unit) {
        unit + 32
    } else {
        unit
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::process::Stdio;
    use std::sync::atomic::{AtomicU32, Ordering};
    use std::thread;
    use std::time::{Duration, Instant};
    use windows_sys::Win32::System::JobObjects::{IsProcessInJob, OpenJobObjectW};
    use windows_sys::Win32::System::Threading::{
        OpenProcess, WaitForSingleObject, CREATE_NO_WINDOW,
    };

    const SYNCHRONIZE: u32 = 0x0010_0000;
    /// `JOB_OBJECT_QUERY`; windows-sys 0.61.2 does not export the access-right
    /// constants, and the child helper only needs to open the job for a query.
    const JOB_OBJECT_QUERY: u32 = 0x0004;

    fn cmd_path() -> PathBuf {
        std::env::var_os("COMSPEC")
            .map(PathBuf::from)
            .unwrap_or_else(|| PathBuf::from(r"C:\Windows\System32\cmd.exe"))
    }

    fn disposable_command() -> Command {
        let mut command = Command::new(cmd_path());
        command.args(["/C", "ping -n 120 127.0.0.1"]);
        command
    }

    fn wait_for_job_members(job: &JobObject, minimum: usize) -> Vec<u32> {
        let deadline = Instant::now() + Duration::from_secs(20);
        loop {
            let ids = job.process_ids().expect("query job process list");
            if ids.len() >= minimum {
                return ids;
            }
            assert!(
                Instant::now() < deadline,
                "job never contained {minimum} processes; saw {ids:?}"
            );
            thread::sleep(Duration::from_millis(50));
        }
    }

    fn wait_until_dead(pid: u32, timeout: Duration) -> bool {
        let deadline = Instant::now() + timeout;
        loop {
            let handle = unsafe { OpenProcess(SYNCHRONIZE, 0, pid) };
            if handle.is_null() {
                return true;
            }
            let status = unsafe { WaitForSingleObject(handle, 0) };
            unsafe {
                CloseHandle(handle);
            }
            if status == 0 {
                return true;
            }
            if Instant::now() >= deadline {
                return false;
            }
            thread::sleep(Duration::from_millis(50));
        }
    }

    fn next_job_id() -> u32 {
        static COUNTER: AtomicU32 = AtomicU32::new(0);
        COUNTER.fetch_add(1, Ordering::Relaxed)
    }

    fn locked_python() -> Option<PathBuf> {
        if let Some(path) = std::env::var_os("SEMA_TEST_PYTHON").map(PathBuf::from) {
            if path.is_absolute() && path.is_file() {
                return Some(path);
            }
        }
        let path = std::env::var_os("PATH")?;
        for dir in std::env::split_paths(&path) {
            let candidate = dir.join("python.exe");
            if candidate.is_file() {
                return Some(candidate);
            }
        }
        None
    }

    #[test]
    fn closing_the_job_handle_terminates_child_and_grandchild() {
        let mut command = disposable_command();
        let (mut child, job) = spawn_owned(&mut command, CREATE_NO_WINDOW).expect("owned child");
        let ids = wait_for_job_members(&job, 2);
        assert!(ids.contains(&child.id()), "job must own the direct child");

        // The kernel closes this handle on abrupt host termination.
        drop(job);

        for pid in &ids {
            assert!(
                wait_until_dead(*pid, Duration::from_secs(10)),
                "pid {pid} survived job-handle close"
            );
        }
        let _ = child.wait();
    }

    #[test]
    fn terminating_the_job_kills_the_tree_with_the_requested_code() {
        let mut command = disposable_command();
        let (mut child, job) = spawn_owned(&mut command, CREATE_NO_WINDOW).expect("owned child");
        let ids = wait_for_job_members(&job, 2);

        job.terminate(7).expect("terminate job");
        let status = child.wait().expect("reap direct child");
        assert_eq!(
            status.code(),
            Some(7),
            "job termination code must propagate"
        );
        for pid in &ids {
            assert!(
                wait_until_dead(*pid, Duration::from_secs(10)),
                "pid {pid} survived explicit job termination"
            );
        }
    }

    #[test]
    fn child_observes_the_named_new_job_at_startup() {
        let name = format!("SEMA_TEST_JOB_{}_{}", std::process::id(), next_job_id());
        let job = JobObject::new_named_kill_on_close(&name).expect("named job");
        let exe = std::env::current_exe().expect("test exe");
        let mut command = Command::new(exe);
        command
            .args([
                "--exact",
                "windows_job::tests::helper_child_reports_named_job_membership",
                "--nocapture",
            ])
            .env("SEMA_TEST_JOB_NAME", &name);
        let mut child = job
            .spawn_owned(&mut command, CREATE_NO_WINDOW)
            .expect("owned helper");
        let status = child.wait().expect("wait helper");
        assert_eq!(
            status.code(),
            Some(0),
            "helper did not observe the specified new job at startup"
        );
    }

    #[test]
    fn helper_child_reports_named_job_membership() {
        let Ok(name) = std::env::var("SEMA_TEST_JOB_NAME") else {
            return;
        };
        let name = wide_null(OsStr::new(&name));
        let job = unsafe { OpenJobObjectW(JOB_OBJECT_QUERY, 0, name.as_ptr()) };
        if job.is_null() {
            std::process::exit(4);
        }
        let mut in_job = 0;
        let checked = unsafe { IsProcessInJob(GetCurrentProcess(), job, &mut in_job) };
        unsafe {
            CloseHandle(job);
        }
        if checked == 0 {
            std::process::exit(5);
        }
        std::process::exit(if in_job != 0 { 0 } else { 3 });
    }

    #[test]
    fn program_path_with_spaces_and_unicode_runs() {
        let dir =
            std::env::temp_dir().join(format!("sema owned spawn 测试 {}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("temp dir");
        let program = dir.join("cmd.exe");
        std::fs::copy(cmd_path(), &program).expect("copy cmd.exe");

        let mut command = Command::new(&program);
        command.args(["/C", "echo hello world"]);
        let (mut child, _job) = spawn_owned(&mut command, CREATE_NO_WINDOW).expect("owned child");
        let mut output = String::new();
        child
            .stdout
            .take()
            .expect("stdout")
            .read_to_string(&mut output)
            .expect("read stdout");
        let status = child.wait().expect("wait");
        assert!(status.success(), "child failed: {status:?}");
        assert!(
            output.contains("hello world"),
            "unexpected output: {output:?}"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
    #[test]
    fn arguments_with_spaces_and_quotes_and_stdin_eof() {
        let Some(python) = locked_python() else {
            eprintln!("skipping arguments test: no locked python interpreter");
            return;
        };
        let script = "import sys, json; data = sys.stdin.buffer.read(); print(json.dumps(sys.argv[1:])); print(len(data))";
        let payload = vec![
            "a b".to_string(),
            "q\"uote".to_string(),
            "back\\slash".to_string(),
            String::new(),
        ];
        let mut command = Command::new(python);
        command.arg("-c").arg(script).args(&payload);
        let (mut child, job) = spawn_owned(&mut command, CREATE_NO_WINDOW).expect("owned child");
        {
            let mut stdin = child.stdin.take().expect("stdin");
            stdin.write_all(b"hello").expect("write stdin");
        }
        let mut output = String::new();
        child
            .stdout
            .take()
            .expect("stdout")
            .read_to_string(&mut output)
            .expect("read stdout");
        let status = child.wait().expect("wait");
        assert!(status.success(), "python failed: {status:?}");
        let mut lines = output.lines();
        let args: Vec<String> =
            serde_json::from_str(lines.next().expect("argv line")).expect("json argv");
        assert_eq!(args, payload);
        assert_eq!(lines.next(), Some("5"));
        drop(job);
    }

    #[test]
    fn unrelated_process_survives_job_close() {
        let mut unrelated = Command::new(cmd_path());
        unrelated
            .args(["/C", "ping -n 120 127.0.0.1"])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        let mut unrelated = unrelated.spawn().expect("unrelated child");
        let unrelated_pid = unrelated.id();

        let mut command = disposable_command();
        let (mut child, job) = spawn_owned(&mut command, CREATE_NO_WINDOW).expect("owned child");
        let owned_pid = child.id();
        drop(job);

        assert!(
            wait_until_dead(owned_pid, Duration::from_secs(10)),
            "owned child survived job close"
        );
        assert!(
            !wait_until_dead(unrelated_pid, Duration::from_millis(500)),
            "unrelated process was killed with the job"
        );
        let _ = child.wait();
        let _ = unrelated.kill();
        let _ = unrelated.wait();
    }

    #[test]
    fn assigning_an_already_exited_child_is_rejected() {
        let mut child = Command::new(cmd_path());
        child.args(["/C", "exit 0"]);
        let mut child = child.spawn().expect("spawn short-lived child");
        child.wait().expect("reap short-lived child");

        let job = JobObject::new_kill_on_close().expect("create job");
        assert!(
            job.assign_child(&child).is_err(),
            "assigning a terminated process must not report success"
        );
    }

    #[test]
    fn append_quoted_matches_crt_rules() {
        let cases: &[(&str, &str)] = &[
            ("plain", "plain"),
            ("a b", "\"a b\""),
            ("q\"uote", "\"q\\\"uote\""),
            ("back\\slash", "back\\slash"),
            ("trailing\\", "trailing\\"),
            ("a trailing\\", "\"a trailing\\\\\""),
            ("", "\"\""),
        ];
        for (input, expected) in cases {
            let mut buffer = Vec::new();
            append_quoted(&mut buffer, OsStr::new(input));
            let rendered = String::from_utf16(&buffer).expect("utf16");
            assert_eq!(rendered, *expected, "input {input:?}");
        }
    }
}
