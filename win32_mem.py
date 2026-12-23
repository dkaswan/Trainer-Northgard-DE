"""Pure-ctypes Win32 64-bit process memory & hotkey utilities."""

import ctypes
from ctypes import wintypes
import struct

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_VM_OPERATION = 0x0008
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_ACCESS = (
    PROCESS_VM_OPERATION
    | PROCESS_VM_READ
    | PROCESS_VM_WRITE
    | PROCESS_QUERY_INFORMATION
)

MEM_COMMIT = 0x1000
PAGE_NOACCESS = 0x01
PAGE_READONLY = 0x02
PAGE_READWRITE = 0x04
PAGE_WRITECOPY = 0x08
PAGE_EXECUTE = 0x10
PAGE_EXECUTE_READ = 0x20
PAGE_EXECUTE_READWRITE = 0x40
PAGE_EXECUTE_WRITECOPY = 0x80
PAGE_GUARD = 0x100

READABLE_PAGES = (
    PAGE_READONLY
    | PAGE_READWRITE
    | PAGE_WRITECOPY
    | PAGE_EXECUTE_READ
    | PAGE_EXECUTE_READWRITE
    | PAGE_EXECUTE_WRITECOPY
)


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulonglong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_uint64),
        ("AllocationBase", ctypes.c_uint64),
        ("AllocationProtect", wintypes.DWORD),
        ("__alignment1", wintypes.DWORD),
        ("RegionSize", ctypes.c_uint64),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("__alignment2", wintypes.DWORD),
    ]


kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.ReadProcessMemory.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.ReadProcessMemory.restype = wintypes.BOOL

kernel32.WriteProcessMemory.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.WriteProcessMemory.restype = wintypes.BOOL

kernel32.VirtualQueryEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.POINTER(MEMORY_BASIC_INFORMATION64),
    ctypes.c_size_t,
]
kernel32.VirtualQueryEx.restype = ctypes.c_size_t

kernel32.VirtualProtectEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.c_size_t,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.VirtualProtectEx.restype = wintypes.BOOL

kernel32.FlushInstructionCache.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.c_size_t,
]
kernel32.FlushInstructionCache.restype = wintypes.BOOL

kernel32.VirtualAllocEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.c_size_t,
    wintypes.DWORD,
    wintypes.DWORD,
]
kernel32.VirtualAllocEx.restype = ctypes.c_uint64

kernel32.VirtualFreeEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_uint64,
    ctypes.c_size_t,
    wintypes.DWORD,
]
kernel32.VirtualFreeEx.restype = wintypes.BOOL

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL

kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short


def find_process_pid(exe_name: str = "Northgard.exe") -> int | None:
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        return None
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not kernel32.Process32FirstW(snap, ctypes.byref(entry)):
            return None
        target = exe_name.lower()
        while True:
            if entry.szExeFile.lower() == target:
                return int(entry.th32ProcessID)
            if not kernel32.Process32NextW(snap, ctypes.byref(entry)):
                break
        return None
    finally:
        kernel32.CloseHandle(snap)


def is_key_just_pressed(vk_code: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk_code) & 0x0001)


class ProcessMemory:
    def __init__(self, pid: int):
        self.pid = pid
        self.handle = kernel32.OpenProcess(PROCESS_ACCESS, False, pid)
        if not self.handle:
            err = ctypes.get_last_error()
            raise PermissionError(f"OpenProcess failed for PID {pid} (WinError {err})")

    def close(self):
        if self.handle:
            kernel32.CloseHandle(self.handle)
            self.handle = None

    def is_alive(self) -> bool:
        if not self.handle:
            return False
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(self.handle, ctypes.byref(code)):
            return code.value == 259  # STILL_ACTIVE
        return False

    def read_bytes(self, addr: int, size: int) -> bytes | None:
        if not addr or size <= 0:
            return None
        buf = ctypes.create_string_buffer(size)
        read_sz = ctypes.c_size_t(0)
        ok = kernel32.ReadProcessMemory(
            self.handle, ctypes.c_uint64(addr), buf, size, ctypes.byref(read_sz)
        )
        if not ok or read_sz.value == 0:
            return None
        return buf.raw[: read_sz.value]

    def write_bytes(self, addr: int, data: bytes) -> bool:
        if not addr or not data:
            return False
        written = ctypes.c_size_t(0)
        ok = kernel32.WriteProcessMemory(
            self.handle, ctypes.c_uint64(addr), data, len(data), ctypes.byref(written)
        )
        return bool(ok and written.value == len(data))

    def protect_and_write(self, addr: int, data: bytes) -> bool:
        if not addr or not data:
            return False
        old_prot = wintypes.DWORD(0)
        if not kernel32.VirtualProtectEx(
            self.handle,
            ctypes.c_uint64(addr),
            len(data),
            PAGE_EXECUTE_READWRITE,
            ctypes.byref(old_prot),
        ):
            return False
        try:
            ok = self.write_bytes(addr, data)
            if ok:
                kernel32.FlushInstructionCache(
                    self.handle, ctypes.c_uint64(addr), len(data)
                )
            return ok
        finally:
            tmp = wintypes.DWORD(0)
            kernel32.VirtualProtectEx(
                self.handle,
                ctypes.c_uint64(addr),
                len(data),
                old_prot.value,
                ctypes.byref(tmp),
            )

    def alloc_exec(self, size: int = 256) -> int:
        return int(
            kernel32.VirtualAllocEx(
                self.handle, 0, size, 0x3000, PAGE_EXECUTE_READWRITE
            )
            or 0
        )

    def free_exec(self, addr: int):
        if addr:
            kernel32.VirtualFreeEx(self.handle, ctypes.c_uint64(addr), 0, 0x8000)

    def read_u8(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 1)
        return b[0] if b and len(b) == 1 else None

    def read_i32(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 4)
        return struct.unpack("<i", b)[0] if b and len(b) == 4 else None

    def read_u32(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 4)
        return struct.unpack("<I", b)[0] if b and len(b) == 4 else None

    def read_u64(self, addr: int) -> int | None:
        b = self.read_bytes(addr, 8)
        return struct.unpack("<Q", b)[0] if b and len(b) == 8 else None

    def read_f64(self, addr: int) -> float | None:
        b = self.read_bytes(addr, 8)
        return struct.unpack("<d", b)[0] if b and len(b) == 8 else None

    def write_u8(self, addr: int, val: int) -> bool:
        return self.write_bytes(addr, struct.pack("<B", val & 0xFF))

    def write_i32(self, addr: int, val: int) -> bool:
        return self.write_bytes(addr, struct.pack("<i", int(val)))

    def write_f64(self, addr: int, val: float) -> bool:
        return self.write_bytes(addr, struct.pack("<d", float(val)))

    def read_hl_string(self, str_obj_addr: int) -> str | None:
        """Read a HashLink String object: { hl_type* t; uchar* bytes; int length; }."""
        if not str_obj_addr:
            return None
        bytes_ptr = self.read_u64(str_obj_addr + 8)
        length = self.read_i32(str_obj_addr + 16)
        if not bytes_ptr or length is None or length < 0 or length > 4096:
            return None
        if length == 0:
            return ""
        raw = self.read_bytes(bytes_ptr, length * 2)
        if not raw:
            return None
        return raw.decode("utf-16-le", errors="replace")

    def scan_pattern(
        self, pattern: bytes, min_addr: int = 0x10000, max_addr: int = 0x7FFFFFFFFFFF
    ) -> list[int]:
        """Scan all committed readable memory regions for exact byte pattern."""
        results = []
        mbi = MEMORY_BASIC_INFORMATION64()
        mbi_size = ctypes.sizeof(mbi)
        addr = min_addr
        while addr < max_addr:
            ret = kernel32.VirtualQueryEx(
                self.handle, ctypes.c_uint64(addr), ctypes.byref(mbi), mbi_size
            )
            if ret == 0:
                break
            region_end = mbi.BaseAddress + mbi.RegionSize
            if (
                mbi.State == MEM_COMMIT
                and (mbi.Protect & READABLE_PAGES)
                and not (mbi.Protect & (PAGE_GUARD | PAGE_NOACCESS))
                and mbi.RegionSize <= 256 * 1024 * 1024
            ):
                data = self.read_bytes(mbi.BaseAddress, mbi.RegionSize)
                if data:
                    start = 0
                    while True:
                        idx = data.find(pattern, start)
                        if idx == -1:
                            break
                        results.append(mbi.BaseAddress + idx)
                        start = idx + 1
            addr = region_end
        return results
