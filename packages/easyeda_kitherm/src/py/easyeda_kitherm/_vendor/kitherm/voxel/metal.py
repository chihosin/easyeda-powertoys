"""Apple Metal from plain Python: ctypes onto macOS's own libraries, nothing to install.

The voxel solve needs about fifteen Metal calls: a device, a command queue,
a library compiled from MSL source, compute pipelines, shared-storage
buffers, and command buffers with one compute encoder each. They are
Objective-C methods, so each call goes through the Objective-C runtime's
objc_msgSend (libobjc), cast to the method's exact C signature; the device
itself comes from the C function MTLCreateSystemDefaultDevice. Every Mac
has these libraries, so this works with any Python (Homebrew's, python.org's,
a venv, uv's) and needs no PyObjC.

Memory: objects made by new... / alloc are released explicitly (Buffer.__del__,
Metal.close); autoreleased ones (command buffers, encoders, strings) live
in an autorelease pool that is pushed when a command buffer opens and popped
after it completes.

    M = Metal()                                   # raises MetalError without a GPU
    lib = M.compile(msl_source)                   # {kernel name: pipeline}
    buf = M.buffer(n_bytes)                       # buf.ptr, numpy view via buf.array(dtype, shape)
    M.dispatch(pipeline, [buf, ...], threads)     # queued into the open command buffer
    M.sync()                                      # commit, wait, raise on a GPU error
"""
from __future__ import annotations

import ctypes
import ctypes.util

import numpy as np

_id = ctypes.c_void_p
_SEL = ctypes.c_void_p
_UINT = ctypes.c_ulong            # NSUInteger (64-bit)


class MetalError(RuntimeError):
    pass


class MTLSize(ctypes.Structure):
    _fields_ = [("width", _UINT), ("height", _UINT), ("depth", _UINT)]


class _ObjC:
    """objc_msgSend with a C signature per (restype, argtypes), cached."""

    def __init__(self):
        path = ctypes.util.find_library("objc") or "/usr/lib/libobjc.A.dylib"
        self.lib = ctypes.cdll.LoadLibrary(path)
        self.lib.objc_getClass.restype = _id
        self.lib.objc_getClass.argtypes = [ctypes.c_char_p]
        self.lib.sel_registerName.restype = _SEL
        self.lib.sel_registerName.argtypes = [ctypes.c_char_p]
        self.lib.objc_autoreleasePoolPush.restype = ctypes.c_void_p
        self.lib.objc_autoreleasePoolPop.argtypes = [ctypes.c_void_p]
        self._send = ctypes.cast(self.lib.objc_msgSend, ctypes.c_void_p).value
        self._fns, self._sels = {}, {}

    def cls(self, name: str):
        c = self.lib.objc_getClass(name.encode())
        if not c:
            raise MetalError(f"Objective-C class {name} not found")
        return c

    def sel(self, name: str):
        s = self._sels.get(name)
        if s is None:
            s = self._sels[name] = self.lib.sel_registerName(name.encode())
        return s

    def __call__(self, obj, sel: str, *args, restype=_id, argtypes=()):
        key = (restype, tuple(argtypes))
        fn = self._fns.get(key)
        if fn is None:
            fn = self._fns[key] = ctypes.CFUNCTYPE(restype, _id, _SEL, *argtypes)(self._send)
        return fn(obj, self.sel(sel), *args)

    def string(self, s: str):
        """An autoreleased NSString."""
        return self(self.cls("NSString"), "stringWithUTF8String:", s.encode(), argtypes=(ctypes.c_char_p,))

    def text(self, nsobj) -> str:
        """str of an NSString (or of an object's description)."""
        if not nsobj:
            return ""
        r = self(nsobj, "UTF8String", restype=ctypes.c_char_p)
        return r.decode(errors="replace") if r else ""

    def error_text(self, err) -> str:
        return self.text(self(err, "localizedDescription")) if err else "unknown error"


class Buffer:
    """An MTLBuffer in shared storage: the GPU and NumPy read the same memory."""

    def __init__(self, metal: "Metal", nbytes: int):
        self._m = metal
        self.nbytes = max(int(nbytes), 4)
        self.ptr = metal.objc(metal.device, "newBufferWithLength:options:", self.nbytes, 0,   # 0: shared storage
                              argtypes=(_UINT, _UINT))
        if not self.ptr:
            raise MetalError(f"could not allocate a GPU buffer of {self.nbytes} bytes")
        self.addr = metal.objc(self.ptr, "contents", restype=ctypes.c_void_p)

    def array(self, dtype, shape):
        n = int(np.prod(shape)) * np.dtype(dtype).itemsize
        raw = (ctypes.c_char * n).from_address(self.addr)
        # the array does not keep the buffer alive: hold the Buffer while using it
        # (MetalBackend keeps both together; the solver copies results out)
        return np.frombuffer(raw, dtype=dtype).reshape(shape)

    def __del__(self):
        try:
            if self.ptr:
                self._m.objc(self.ptr, "release", restype=None)
                self.ptr = None
        except Exception:                      # noqa: BLE001  interpreter shutdown
            pass


class Metal:
    def __init__(self):
        import platform
        if platform.system() != "Darwin":
            raise MetalError("Metal needs macOS")
        self.objc = _ObjC()
        try:
            ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Foundation.framework/Foundation")
            mtl = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/Metal.framework/Metal")
        except OSError as e:
            raise MetalError(f"the Metal framework could not be loaded: {e}") from None
        mtl.MTLCreateSystemDefaultDevice.restype = _id
        self.device = mtl.MTLCreateSystemDefaultDevice()
        if not self.device:
            raise MetalError("no Metal GPU found")
        self.name = self.objc.text(self.objc(self.device, "name"))
        try:                            # bytes the GPU can use without hurting the system (unified memory)
            self.working_set = int(self.objc(self.device, "recommendedMaxWorkingSetSize", restype=ctypes.c_uint64))
        except Exception:               # noqa: BLE001
            self.working_set = 0
        self.queue = self.objc(self.device, "newCommandQueue")
        self._cmd = self._enc = self._pool = None

    # ------------------------------------------------------------ compile
    def compile(self, source: str, fast_math=False) -> dict:
        """{kernel name: (pipeline, max threads per threadgroup)} for every kernel in source."""
        o = self.objc
        pool = o.lib.objc_autoreleasePoolPush()
        try:
            opts = o(o(o.cls("MTLCompileOptions"), "alloc"), "init")
            try:
                o(opts, "setFastMathEnabled:", fast_math, restype=None, argtypes=(ctypes.c_bool,))
            except Exception:                  # noqa: BLE001
                pass
            err = _id()
            lib = o(self.device, "newLibraryWithSource:options:error:", o.string(source), opts, ctypes.byref(err),
                    argtypes=(_id, _id, ctypes.POINTER(_id)))
            o(opts, "release", restype=None)
            if not lib:
                raise MetalError("the kernels did not compile: " + o.error_text(err.value))
            names = o(lib, "functionNames")
            out = {}
            for i in range(o(names, "count", restype=_UINT)):
                name = o.text(o(names, "objectAtIndex:", i, argtypes=(_UINT,)))
                fn = o(lib, "newFunctionWithName:", o.string(name), argtypes=(_id,))
                err = _id()
                pso = o(self.device, "newComputePipelineStateWithFunction:error:", fn, ctypes.byref(err),
                        argtypes=(_id, ctypes.POINTER(_id)))
                o(fn, "release", restype=None)
                if not pso:
                    raise MetalError(f"kernel {name}: " + o.error_text(err.value))
                out[name] = (pso, int(o(pso, "maxTotalThreadsPerThreadgroup", restype=_UINT)))
            o(lib, "release", restype=None)
            return out
        finally:
            o.lib.objc_autoreleasePoolPop(pool)

    # ------------------------------------------------------------ run
    def buffer(self, nbytes: int) -> Buffer:
        return Buffer(self, nbytes)

    def dispatch(self, pipeline, buffers, threads: int, group: int = 256):
        """Queue one kernel over `threads` threads into the open command buffer
        (opened here when needed; dispatches run in order)."""
        o = self.objc
        if self._enc is None:
            self._pool = o.lib.objc_autoreleasePoolPush()
            self._cmd = o(self.queue, "commandBuffer")
            self._enc = o(self._cmd, "computeCommandEncoder")
        pso, tmax = pipeline
        o(self._enc, "setComputePipelineState:", pso, restype=None, argtypes=(_id,))
        for i, b in enumerate(buffers):
            o(self._enc, "setBuffer:offset:atIndex:", b.ptr, 0, i, restype=None, argtypes=(_id, _UINT, _UINT))
        o(self._enc, "dispatchThreads:threadsPerThreadgroup:", MTLSize(int(threads), 1, 1),
          MTLSize(min(tmax, group), 1, 1), restype=None, argtypes=(MTLSize, MTLSize))

    def sync(self):
        """Commit the open command buffer and wait for it; raise if the GPU reports an error."""
        if self._enc is None:
            return
        o = self.objc
        o(self._enc, "endEncoding", restype=None)
        o(self._cmd, "commit", restype=None)
        o(self._cmd, "waitUntilCompleted", restype=None)
        err = o(self._cmd, "error")
        msg = o.error_text(err) if err else None
        o.lib.objc_autoreleasePoolPop(self._pool)
        self._cmd = self._enc = self._pool = None
        if msg:
            raise MetalError("the GPU command buffer failed: " + msg)
