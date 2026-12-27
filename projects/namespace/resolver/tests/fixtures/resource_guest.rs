#![no_std]
use core::panic::PanicInfo;
#[panic_handler]
fn panic(_: &PanicInfo) -> ! {
    core::arch::wasm32::unreachable()
}

#[link(wasm_import_module = "wasi_snapshot_preview1")]
extern "C" {
    fn fd_prestat_get(fd: u32, info: *mut u32) -> u32;
    fn fd_prestat_dir_name(fd: u32, name: *mut u8, len: usize) -> u32;
    fn path_open(
        fd: u32,
        flags: u32,
        name: *const u8,
        len: usize,
        oflags: u32,
        rights: u64,
        inherit: u64,
        fdflags: u32,
        out: *mut u32,
    ) -> u32;
    fn fd_read(fd: u32, vec: *const usize, count: u32, size: *mut usize) -> u32;
    fn fd_close(fd: u32) -> u32;
}

static mut BUFFER: [u8; 512] = [0; 512];
#[no_mangle]
pub fn abi_buffer(_: usize) -> usize {
    (&raw mut BUFFER) as usize
}

#[no_mangle]
pub unsafe fn echo(size: usize) -> u64 {
    ((abi_buffer(0) as u64) << 32) | size as u64
}

unsafe fn open(dir: u32, name: &[u8], rights: u64) -> u32 {
    let mut fd = 0;
    if path_open(dir, 0, name.as_ptr(), name.len(), 0, rights, 0, 0, &mut fd) == 0 {
        fd
    } else {
        0
    }
}

#[no_mangle]
pub unsafe fn probe(_: usize) -> u64 {
    let mut info = [0; 2];
    let mut name = [0; 10];
    let dir = (3..32)
        .find(|&fd| {
            fd_prestat_get(fd, info.as_mut_ptr()) == 0
                && info == [0, 10]
                && fd_prestat_dir_name(fd, name.as_mut_ptr(), 10) == 0
                && &name == b"/resources"
        })
        .unwrap();
    assert_eq!(open(dir, b"../model", 2), 0);
    assert_eq!(open(dir, b"admin", 2), 0);
    assert_eq!(open(dir, b"model", 64), 0);
    let withdrawn = BUFFER[0] == b'!';
    BUFFER[0] = dir as u8;
    let base = open(dir, b"base_url", 2);
    let model = open(dir, b"model", 2);
    if base == 0 {
        assert_eq!(model, 0);
        return echo(1);
    }
    assert_ne!(model, 0);
    if withdrawn {
        assert_eq!(open(dir, b"base_url", 2), 0);
        assert_eq!(open(dir, b"model", 2), 0);
    }
    let mut used = 1;
    for fd in [base, model] {
        let mut size = 0;
        let vec = [abi_buffer(0) + used, 128];
        assert_eq!(fd_read(fd, vec.as_ptr(), 1, &mut size), 0);
        used += size;
        assert_eq!(fd_close(fd), 0);
    }
    echo(used)
}
